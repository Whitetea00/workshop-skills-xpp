#!/usr/bin/env python3
"""Run resumable Workshop market rounds and project their SQLite data for review."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, timedelta
import fcntl
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
from urllib.parse import urlsplit

import market
from market_sources import SITE_CURRENCY, asin as child_asin, listed, month as natural_month, number, site_code, unpack

OPERATIONS = {
    "search": "get_keyword_analysis_monthly",
    "reverse": "get_asin_keywords_monthly",
    "aba": "get_keyword_aba_trends",
    "sales": "asin_sales_trend",
}
LABELS = {"采纳": "include", "排除": "exclude", "待核": "pending"}
METHODS = {"search": (50, "orRank", "asc"), "reverse": (20, "organicTraffic", "desc")}
DAY = timedelta(days=1)


def day(value):
    return date.fromisoformat(str(value)[:10]).isoformat()


def term_key(term):
    market.check(isinstance(term, str) and term.strip(), "keyword is required")
    return " ".join(term.split()).casefold()


def text_value(value, field):
    market.check(isinstance(value, str) and value.strip(), field + " is required")
    return value.strip()


def site(value):
    code = site_code(value)
    market.check(code in ("UK", "US"), "V3.0 supports UK and US")
    return code


def code_matches(record, expected):
    for field in ("country", "site", "marketplace"):
        if record.get(field):
            market.check(site_code(record[field]) == expected, f"{field} differs from request")


def organic_ranks(row):
    for rank in listed(row.get("ranks") or []):
        pos = rank.get("totalRank")
        if rank.get("position") == "or" and type(pos) is int and pos > 0 and rank.get("rankTime"):
            day(rank["rankTime"])
            yield rank["rankTime"], pos


def present_number(value):
    return None if value is None or value == "" else number(value)


def has_study(case):
    db_path = Path(case) / "market" / "market.sqlite"
    if not db_path.is_file():
        return False
    with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='round_study'").fetchone()
                    and db.execute("SELECT 1 FROM round_study").fetchone())


class Study:
    def __init__(self, case, read_only=False):
        self.read_only = read_only
        self.case = Path(case)
        self.root = self.case / "market"
        self.raw = self.root / "round-originals"

    def __enter__(self):
        self.project = market.load(self.case / "project.json")
        if self.read_only:
            self.lock = None
            self.db = sqlite3.connect((self.root / "market.sqlite").resolve().as_uri() + "?mode=ro", uri=True)
            self.db.row_factory = sqlite3.Row
            self.db.execute("BEGIN")
            return self
        self.raw.mkdir(parents=True, exist_ok=True)
        self.lock = (self.root / ".market.lock").open("a")
        fcntl.flock(self.lock, fcntl.LOCK_EX)
        try:
            self.db = sqlite3.connect(self.root / "market.sqlite")
            self.db.row_factory = sqlite3.Row
            market.schema(self.db)
            self.db.executescript(Path(__file__).with_name("round_schema.sql").read_text(encoding="utf-8"))
        except BaseException:
            if hasattr(self, "db"):
                self.db.close()
            self.lock.close()
            raise
        return self

    def __exit__(self, *_):
        self.db.close()
        if self.lock:
            self.lock.close()

    def rows(self, sql, args=()):
        return [dict(row) for row in self.db.execute(sql, args)]

    def one(self, sql, args=()):
        row = self.db.execute(sql, args).fetchone()
        return dict(row) if row is not None else None

    def archive(self, content):
        digest = market.digest(content)
        target = self.raw / digest
        if not target.exists():
            market.write_atomic(target, content)
        return digest

    def original(self, digest):
        content = (self.raw / digest).read_bytes()
        market.check(market.digest(content) == digest, "archived original was changed: " + digest)
        return content

    @property
    def config(self):
        config = self.one("SELECT category_id,category,site,start_month,end_month FROM round_study")
        market.check(config, "configure the market study first")
        return config

    def configure(self, config):
        row = {key: text_value(config[key], key) for key in ("category_id", "category")}
        row["site"] = site(config["site"])
        market.check(row["site"] == site(self.project["site"]), "study site differs from project site")
        for key in ("start_month", "end_month"):
            row[key] = natural_month(config[key])
        market.check(row["start_month"] <= row["end_month"], "invalid study month range")
        if self.one("SELECT 1 FROM round_study"):
            market.check(self.config == row, "the study scope is already registered")
        else:
            with self.db:
                self.db.execute("INSERT INTO round_study VALUES (1,?,?,?,?,?)", tuple(row.values()))
        return row

    def definition(self, definition):
        version = text_value(str(definition["version"]), "version")
        start = definition["from_round"]
        market.check(type(start) is int and start >= 1, "invalid first round of definition")
        examples = definition.get("examples", [])
        market.check(isinstance(examples, (str, list)), "examples must be text or an array")
        values = (version, day(definition["defined_on"]), text_value(definition["definition"], "definition"),
                  market.packed(examples), start)
        existing = self.db.execute("SELECT * FROM round_definition WHERE version=?", (version,)).fetchone()
        if existing:
            market.check(tuple(existing) == values, "retain the old definition and add a new version")
            return version
        last = self.db.execute("SELECT max(round) FROM round_batch").fetchone()[0] or 0
        prior = self.db.execute("SELECT max(from_round) FROM round_definition").fetchone()[0] or 0
        market.check(start > max(last, prior) and (prior or start == 1), "definition must start in a future round")
        with self.db:
            self.db.execute("INSERT INTO round_definition VALUES (?,?,?,?,?)", values)
        return version

    def batch(self, n):
        row = self.one("SELECT * FROM round_batch WHERE round=?", (n,))
        market.check(row, f"round {n} is not open")
        return row

    def open_round(self, n, month, words):
        config = self.config
        month = natural_month(month)
        market.check(type(n) is int and n >= 1 and config["start_month"] <= month <= config["end_month"],
                     "invalid round or month outside the study")
        registered = {}
        for entry in words:
            word = {"keyword": entry} if isinstance(entry, str) else entry
            keyword = text_value(word["keyword"], "keyword")
            registered.setdefault(term_key(keyword), (keyword, word.get("chinese")))
        market.check(registered, "this round needs at least one search term")
        existing = self.one("SELECT * FROM round_batch WHERE round=?", (n,))
        if existing:
            keys = {row["word_key"] for row in self.rows("SELECT word_key FROM round_word WHERE round=?", (n,))}
            market.check(existing["month"] == month and keys == registered.keys(), "round already has a registered scope")
            return self.status(n)
        market.check(n == 1, "use expand to register the next round")
        with self.db:
            self._open(n, month, [(k, *v, None, None) for k, v in registered.items()])
        return self.status(n)

    def _open(self, n, month, words):
        version = self.one(
            "SELECT version FROM round_definition WHERE from_round<=? ORDER BY from_round DESC LIMIT 1", (n,))
        market.check(version, "register the category definition before opening a round")
        self.db.execute("INSERT INTO round_batch(round,month,version) VALUES (?,?,?)", (n, month, version["version"]))
        self.db.executemany("INSERT INTO round_word VALUES (?,?,?,?,?,?)", ((n, *w) for w in words))

    def request(self, operation, n, subject):
        country = self.config["site"]
        if operation == "sales":
            return {"marketplace": country, "asin": child_asin(subject)}
        market.check(n is not None, "a round number is required for search and reverse")
        month = self.batch(n)["month"]
        size, sort, order = METHODS[operation]
        key = "keyword" if operation == "search" else "asin"
        return {"country": country, key: subject, "start_month": month, "end_month": month,
                "page": 1, "page_size": size, "sort_field": sort, "sort_order": order}

    def cached_call(self, operation, params):
        key = self.cache_key(operation, params)
        return self.one("SELECT * FROM round_call WHERE cache_key=? ORDER BY attempt DESC LIMIT 1", (key,))

    @staticmethod
    def cache_key(operation, params):
        normalized = dict(params)
        if "keyword" in normalized:
            normalized["keyword"] = term_key(normalized["keyword"])
        if "keywords" in normalized:
            normalized["keywords"] = sorted(term_key(word) for word in normalized["keywords"])
        return market.digest(market.packed([operation, normalized]).encode())

    def subject(self, operation, n, subject):
        if operation == "search":
            word = self.one("SELECT keyword FROM round_word WHERE round=? AND word_key=?", (n, term_key(subject)))
            market.check(word, "search term is not registered in this round")
            subject = word["keyword"]
        elif operation == "reverse":
            market.check(self.one("SELECT 1 FROM round_sample WHERE round=? AND asin=?", (n, child_asin(subject))),
                         "ASIN is not in this round's reverse plan")
        elif operation == "sales":
            product = self.one("SELECT first_round FROM round_product WHERE asin=?", (child_asin(subject),))
            market.check(product, "unknown child ASIN")
            judgment = self.latest_judgment(product["first_round"], subject)
            market.check(judgment and judgment["label"] in ("include", "pending"), "sales needs an included or pending ASIN")
        return self.request(operation, n, subject)

    def claim(self, operation, n, subject, request=None, offline=False):
        params = self.aba_params(request) if operation == "aba" else self.subject(operation, n, subject)
        check_request(params, request)
        previous = self.cached_call(operation, params)
        legacy = self.legacy_sale(params) if operation == "sales" and not previous and not offline else None
        if legacy:
            manifest, directory = legacy
            source_request = market.load(directory / "request.json")
            imported = self.claim(operation, n, subject, source_request, offline=True)
            stored = self.settle(imported["id"], directory / "response", manifest["at"])
            return {**stored, "reused": True}
        if previous and previous["state"] == "saved":
            self.original(previous["raw_hash"])
            if operation == "search":
                with self.db:
                    self._search(n, params, previous["id"], self.original(previous["raw_hash"]))
            return self.describe_call(previous, reused=True)
        market.check(not previous or previous["state"] == "retryable",
                     "request already submitted; reconcile the result before sending again")
        if not offline and n:
            market.check(self.batch(n)["user_state"] == "active", "user ended this round")
        attempt = previous["attempt"] + 1 if previous else 1
        key = self.cache_key(operation, params)
        call_id = f"{key}-{attempt}"
        context = {"round": n, "params": params, "request_source": "historical_scope" if offline and not request else "recorded"}
        body = dict(params) if request is None else request
        with self.db:
            self.db.execute(
                "INSERT INTO round_call(id,operation,cache_key,request,context,attempt,state) VALUES(?,?,?,?,?,?,?)",
                (call_id, operation, key, market.packed(body), market.packed(context), attempt, "submitted"))
        return self.describe_call(self.call(call_id))

    def call(self, call_id):
        market.check(re.fullmatch(r"[a-f0-9]{64}-[1-9][0-9]*", call_id), "invalid call ID")
        row = self.one("SELECT * FROM round_call WHERE id=?", (call_id,))
        market.check(row, "call ID not found")
        return row

    def describe_call(self, row, reused=False):
        return {"id": row["id"], "operation": OPERATIONS[row["operation"]], "state": row["state"],
                "request": json.loads(row["request"]), "reused": reused}

    def pending_file(self, call_id):
        return self.raw / (call_id + ".receipt.json")

    def settle(self, call_id, path, queried_on, points=None):
        row = self.call(call_id)
        content = Path(path).read_bytes()
        receipt = {"id": call_id, "raw_hash": market.digest(content), "queried_on": day(queried_on), "points": points}
        if row["state"] == "saved":
            market.check(row["raw_hash"] == receipt["raw_hash"], "this request already has a different saved response")
            return self.describe_call(row, reused=True)
        market.check(row["state"] == "submitted", "only a submitted call can receive a response")
        self.archive(content)
        target = self.pending_file(call_id)
        if target.exists():
            market.check(market.load(target) == receipt, "a response is already archived for this call")
        else:
            market.write_atomic(target, market.packed(receipt).encode())
        return self._apply(receipt)

    def _apply(self, receipt):
        call_id = receipt["id"]
        row = self.call(call_id)
        if row["state"] == "saved":
            market.check(row["raw_hash"] == receipt["raw_hash"], "receipt differs from saved result")
            self.pending_file(call_id).unlink(missing_ok=True)
            return self.describe_call(row, reused=True)
        market.check(row["state"] == "submitted", "receipt requires an unresolved call")
        content = self.original(receipt["raw_hash"])
        operation = row["operation"]
        context = json.loads(row["context"])
        params, n = context["params"], context["round"]
        points = receipt["points"]
        try:
            payload = provider_payload(content, params)
            points = payload.get("cost_credits", receipt["points"])
            market.check(receipt["points"] is None or receipt["points"] == points, "actual credits disagree with receipt")
            market.check(points is None or type(points) is int and points >= 0, "invalid actual credits")
            with self.db:
                self.db.execute("UPDATE round_call SET queried_on=?,points=?,raw_hash=?,error=NULL WHERE id=?",
                                (receipt["queried_on"], points, receipt["raw_hash"], call_id))
                if operation == "search":
                    self._search(n, params, call_id, content, payload)
                elif operation == "reverse":
                    self._reverse(params, call_id, payload)
                elif operation == "aba":
                    self._aba(params, call_id, payload)
                else:
                    self._sales(params, call_id, payload)
                self.db.execute("UPDATE round_call SET state='saved' WHERE id=?", (call_id,))
        except (ValueError, KeyError, TypeError, IndexError, AttributeError) as error:
            with self.db:
                self.db.execute("UPDATE round_call SET raw_hash=?,queried_on=?,points=?,error=? WHERE id=?",
                                (receipt["raw_hash"], receipt["queried_on"],
                                 points if type(points) is int and points >= 0 else None, str(error), call_id))
            raise
        self.pending_file(call_id).unlink(missing_ok=True)
        return self.describe_call(self.call(call_id))

    def recover(self):
        recovered, unresolved = [], []
        for path in sorted(self.raw.glob("*.receipt.json")):
            receipt = market.load(path)
            try:
                if self.call(receipt["id"])["state"] == "retryable":
                    path.unlink(missing_ok=True)
                    continue
                recovered.append(self._apply(receipt))
            except (ValueError, KeyError, TypeError, IndexError, AttributeError) as error:
                unresolved.append({"id": receipt["id"], "error": str(error)})
        captures = 0
        for directory in sorted((self.root / "copy-captures").glob("*")):
            if not directory.name.isdecimal():
                continue
            n = int(directory.name)
            for path in sorted(directory.glob("pass-*-*.json")):
                match = re.fullmatch(r"pass-([1-3])-\d+\.json", path.name)
                if match:
                    try:
                        captures += self.import_collection(n, int(match[1]), path)
                    except (ValueError, KeyError, TypeError, IndexError, AttributeError) as error:
                        unresolved.append({"file": str(path.relative_to(self.root)), "error": str(error)})
        return {"recovered": recovered, "unresolved": unresolved, "copy_rows_recovered": captures}

    def allow_retry(self, call_id, proof, reason):
        row = self.call(call_id)
        market.check(row["state"] == "submitted", "only an unresolved call can be reconciled")
        evidence = self.archive(Path(proof).read_bytes())
        explanation = text_value(reason, "evidence of no send or confirmed safe retry")
        with self.db:
            self.db.execute("UPDATE round_call SET state='retryable',error=? WHERE id=?",
                            (market.packed({"prior": row["error"], "proof": evidence, "reason": explanation}), call_id))
        self.pending_file(call_id).unlink(missing_ok=True)

    def _import(self, operation, n, subject, path, queried_on, points, request_path):
        content = Path(path).read_bytes()
        source = json.loads(content)
        request = market.load(request_path) if request_path else source.get("request") if isinstance(source, dict) else None
        params = self.aba_params(request) if operation == "aba" else self.subject(operation, n, subject)
        existing = self.cached_call(operation, params)
        if existing and existing["state"] == "submitted":
            # An archive may be supplied after the provider call returned or after an interruption.
            check_request(params, request)
            call_id = existing["id"]
        else:
            result = self.claim(operation, n, subject, request, offline=True)
            call_id = result["id"]
        return self.settle(call_id, path, queried_on, points)

    def search(self, n, keyword, raw_path, queried_on, points=None, request_path=None):
        return self._import("search", n, keyword, raw_path, queried_on, points, request_path)

    def reverse(self, n, asin, raw_path, queried_on, points=None, request_path=None):
        return self._import("reverse", n, asin, raw_path, queried_on, points, request_path)

    def aba(self, request_path, raw_path, queried_on, points=None):
        return self._import("aba", None, None, raw_path, queried_on, points, request_path)

    def sales(self, asin, raw_path, queried_on, request_path=None):
        return self._import("sales", None, asin, raw_path, queried_on, None, request_path)

    def _search(self, n, params, call_id, content, payload=None):
        key, country = term_key(params["keyword"]), params["country"]
        if self.one("SELECT 1 FROM round_search WHERE round=? AND word_key=?", (n, key)):
            return
        body = (payload or provider_payload(content, params))["data"]
        entries = listed(body["list"])
        market.check(len(entries) <= params["page_size"], "provider returned more than the first 50 search rows")
        ranked = set()
        rows = []
        for entry in entries:
            code_matches(entry, country)
            asin = child_asin(entry["asin"])
            info = entry.get("asinInfo") or {}
            code_matches(info, country)
            market.check(info.get("asin", asin) == asin, "search row ASIN differs from item details")
            ranks = list(organic_ranks(entry))
            if ranks:
                ranked.add(asin)
            rows.append((asin, info, ranks, entry))
        self.db.execute("INSERT INTO round_search VALUES (?,?,?,?,?)", (n, key, call_id, len(rows), len(ranked)))
        for i, (asin, info, ranks, entry) in enumerate(rows):
            self.db.execute("INSERT OR IGNORE INTO round_product VALUES (?,?,?)", (country, asin, n))
            self.db.execute("INSERT INTO round_hit VALUES (?,?,?,?,?,?,?,?)",
                            (n, key, country, asin, i, present_number(info.get("price")), info.get("currency"), market.packed(entry)))
            self.db.executemany("INSERT INTO round_rank VALUES (?,?,?,?,?,?)",
                                ((n, key, i, j, stamp, rank) for j, (stamp, rank) in enumerate(ranks)))

    def _reverse(self, params, call_id, payload):
        data = payload["data"]
        entries = listed(data["list"])
        market.check(len(entries) <= params["page_size"], "provider returned more than the first 20 reverse words")
        total = data.get("total")
        if total is not None:
            market.check(type(total) is int and total >= len(entries), "invalid reverse total")
            market.check(len(entries) == min(total, params["page_size"]), "truncated reverse result")
        for i, entry in enumerate(entries):
            code_matches(entry, params["country"])
            if entry.get("asin"):
                market.check(entry["asin"] == params["asin"], "reverse row ASIN differs from request")
            list(organic_ranks(entry))
            word = entry["searchTerm"]
            self.db.execute("INSERT INTO round_reverse VALUES (?,?,?,?,?,?)",
                            (call_id, i, term_key(word), word, entry.get("searchTermZh"), market.packed(entry)))

    def latest_copy(self, n, asin):
        return self.one("SELECT * FROM round_copy WHERE round=? AND asin=? ORDER BY pass_no DESC LIMIT 1", (n, asin))

    def latest_judgment(self, n, asin):
        return self.one("SELECT * FROM round_judgment WHERE round=? AND asin=? ORDER BY revision DESC LIMIT 1", (n, asin))

    def search_complete(self, n):
        return not self.one(
            "SELECT 1 FROM round_word w LEFT JOIN round_search s USING(round,word_key)"
            " WHERE w.round=? AND s.call_id IS NULL LIMIT 1", (n,))

    def capture_copy(self, n, asin, raw_path, captured_on, pass_no, row=None):
        asin = child_asin(asin)
        country = self.config["site"]
        market.check(type(pass_no) is int and 1 <= pass_no <= 3, "collection pass must be 1, 2, or 3")
        product = self.one("SELECT first_round FROM round_product WHERE site=? AND asin=?", (country, asin))
        market.check(product and product["first_round"] == n and self.search_complete(n),
                     "collect the newly registered ASINs after all round searches are saved")
        content = Path(raw_path).read_bytes()
        payload = json.loads(content)
        market.check(payload.get("version") in ("2.5", "V2.5", "3.0.0", "V3.0", "3.0"),
                     "use the V3.0 collector")
        entries = listed(payload.get("results", [payload]))
        matches = [(i, entry) for i, entry in enumerate(entries) if entry.get("requested_asin") == asin]
        market.check(len(matches) == 1, "capture bundle must contain exactly one matching requested ASIN")
        locator, entry = matches[0]
        market.check(row is None or row == locator or row == entry, "capture row differs from original")
        captured_on = day(captured_on)
        attempt = entry.get("attempts") or []
        if attempt and attempt[-1].get("completed_at"):
            # V3.0 timestamps are UTC, while the supplied date is the operator's local capture date.
            delta = date.fromisoformat(captured_on) - date.fromisoformat(day(attempt[-1]["completed_at"]))
            market.check(abs(delta.days) <= 1, "capture date differs from collector timestamp")
        if self.one("SELECT 1 FROM round_copy WHERE round=? AND asin=? AND pass_no=?", (n, asin, pass_no)):
            existing = self.one("SELECT raw_hash,captured_on FROM round_copy WHERE round=? AND asin=? AND pass_no=?",
                                (n, asin, pass_no))
            market.check(existing == {"raw_hash": market.digest(content), "captured_on": captured_on},
                         "existing capture pass has different evidence")
            return self.latest_copy(n, asin)
        previous = self.latest_copy(n, asin)
        market.check((previous["pass_no"] + 1 if previous else 1) == pass_no and
                     (not previous or previous["reason"]), "only the unresolved items proceed to the next pass")
        if pass_no > 1:
            market.check(not self.one(
                "SELECT 1 FROM round_product p LEFT JOIN round_copy c ON c.round=p.first_round AND c.asin=p.asin "
                "WHERE p.first_round=? GROUP BY p.asin HAVING coalesce(max(c.pass_no),0) < ? "
                "AND coalesce(sum(c.reason IS NULL AND c.pass_no IS NOT NULL),0)=0", (n, pass_no - 1)),
                "finish the preceding pass for all unresolved products first")
        expected_host = "amazon.co.uk" if country == "UK" else "amazon.com"
        host = urlsplit(entry.get("final_url") or "").hostname or ""
        verified = (site_code(entry.get("site")) == country and entry.get("identity_verified") is True
                    and entry.get("actual_asin") == asin and (host == expected_host or host == "www." + expected_host))
        title, highlight, bullets = None, None, []
        if verified:
            title = entry.get("title")
            highlight = entry.get("item_highlights", entry.get("title_highlight"))
            bullets = listed(entry.get("bullets") or [])
            market.check(all(isinstance(x, str) for x in bullets), "invalid page bullet")
        if not verified:
            reason = entry.get("message") or entry.get("status") or "网页站点或子 ASIN 身份待核"
        elif not isinstance(title, str) or not title.strip():
            reason = "网页标题缺失"
        elif not any(x.strip() for x in bullets):
            reason = "网页要点缺失"
        else:
            reason = None
        raw_hash = self.archive(content)
        with self.db:
            self.db.execute("INSERT INTO round_copy VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                            (n, country, asin, pass_no, captured_on, raw_hash, title, highlight,
                             market.packed(bullets), reason, locator))
            if reason and pass_no == 3 and not self.latest_judgment(n, asin):
                self.db.execute("INSERT INTO round_judgment VALUES (?,?,?,?,?,?,?,?)",
                                (n, country, asin, 1, "pending", reason, "collector", raw_hash))
        result = self.latest_copy(n, asin)
        return {**result, "bullets": json.loads(result["bullets"])}

    def judge(self, n, asin, label, reason, author="manual", source_path=None):
        country = self.config["site"]
        asin = child_asin(asin)
        label = LABELS.get(label, label)
        market.check(label in LABELS.values(), "use include, exclude, pending, or the equivalent Chinese label")
        author = text_value(author, "author")
        reason = text_value(reason, "reason grounded in the page text")
        copy = self.latest_copy(n, asin)
        market.check(copy and (not copy["reason"] or (copy["pass_no"] == 3 and label == "pending")),
                     "judgment needs validated page content, or a failed third pass for pending")
        raw_hash = self.archive(Path(source_path).read_bytes()) if source_path else copy["raw_hash"]
        prior = self.latest_judgment(n, asin)
        if prior:
            if all(prior[k] == v for k, v in {"label": label, "reason": reason, "author": author, "raw_hash": raw_hash}.items()):
                return prior
            if prior["author"] not in ("automation", "collector") and author in ("automation", "collector"):
                return prior
        revision = prior["revision"] + 1 if prior else 1
        with self.db:
            self.db.execute("INSERT INTO round_judgment VALUES (?,?,?,?,?,?,?,?)",
                            (n, country, asin, revision, label, reason, author, raw_hash))
        return self.latest_judgment(n, asin)

    def plan_reverse(self, n):
        batch = self.batch(n)
        if not batch["planned"]:
            state = self.status(n)
            market.check(state["route_state"] == "reversing", "complete round search, web copy and judgments first")
            with self.db:
                self.db.execute("""
                INSERT INTO round_sample
                WITH matching AS (
                    SELECT r.round,r.word_key,h.site,h.asin,r.rank,r.rank_date,
                        row_number() OVER (PARTITION BY r.word_key,h.asin ORDER BY r.rank,r.rank_date,r.row_no,r.rank_no) AS per_asin
                    FROM round_rank r JOIN round_hit h USING(round,word_key,row_no)
                    JOIN round_product p ON h.site=p.site AND h.asin=p.asin AND p.first_round=r.round
                    JOIN round_judgment j ON j.round=r.round AND j.site=h.site AND j.asin=h.asin
                    WHERE r.round=? AND j.label='include' AND j.revision=(
                        SELECT max(v.revision) FROM round_judgment v WHERE v.round=j.round AND v.site=j.site AND v.asin=j.asin
                    )
                ), eligible AS (
                    SELECT *,row_number() OVER (PARTITION BY word_key ORDER BY rank,asin) AS selection
                    FROM matching WHERE per_asin=1
                )
                SELECT round,word_key,site,asin,rank,rank_date FROM eligible WHERE selection<=10
                """, (n,))
                self.db.execute("UPDATE round_batch SET planned=1 WHERE round=?", (n,))
        return self.status(n)

    def sample_data(self, n):
        country = self.config["site"]
        user_ended = self.batch(n)["user_state"] == "user_ended"
        samples = self.rows(
            "SELECT m.round,m.site,w.keyword AS source_keyword,m.asin,m.source_rank,m.rank_date "
            "FROM round_sample m JOIN round_word w USING(round,word_key) "
            "WHERE m.round=? ORDER BY w.keyword,m.source_rank,m.asin", (n,))
        by_asin = {}
        for sample in samples:
            asin = sample["asin"]
            if asin not in by_asin:
                call = self.cached_call("reverse", self.request("reverse", n, asin))
                terms = self.rows("SELECT * FROM round_reverse WHERE call_id=? ORDER BY row_no", (call["id"],)) if call and call["state"] == "saved" else []
                by_asin[asin] = (call, terms)
            call, _ = by_asin[asin]
            sample["state"] = call["state"] if call else "unverified" if user_ended else "not_sent"
        group_counts = defaultdict(Counter)
        group_words = defaultdict(dict)
        all_searched = {r["word_key"] for r in self.rows("SELECT DISTINCT word_key FROM round_search WHERE round<=?", (n,))}
        details = []
        for sample in samples:
            source = sample["source_keyword"]
            count = group_counts[source]
            count["planned"] += 1
            if sample["state"] != "saved":
                continue
            count["completed"] += 1
            call, terms = by_asin[sample["asin"]]
            for item in terms:
                group_words[source].setdefault(item["word_key"], (item["keyword"], item["chinese"], set()))[2].add(sample["asin"])
                data = json.loads(item["raw"])
                summary = data.get("trafficSummary") or {}
                traffic = summary.get("traffic") or {}
                ranks = sorted(organic_ranks(data), key=lambda x: (x[1], x[0]))
                stamp, rank = ranks[0] if ranks else (None, None)
                details.append({
                    **sample, "source_rank_date": sample["rank_date"], "keyword": item["keyword"], "chinese": item["chinese"],
                    "rank_date": stamp, "rank": rank, "month": self.batch(n)["month"], "queried_on": call["queried_on"],
                    "traffic": present_number(traffic.get("organic")), "traffic_total": present_number(traffic.get("total")),
                    "traffic_advertising": present_number(traffic.get("advertising")),
                    "share": present_number((summary.get("trafficDistribution") or {}).get("organic")), "raw": data,
                })
        groups, candidates = [], []
        for source, counts in group_counts.items():
            completed, planned = counts["completed"], counts["planned"]
            group = {"round": n, "site": country, "source_keyword": source, "planned": planned, "completed": completed}
            groups.append(group)
            for word_key, (word, chinese, asins) in sorted(group_words[source].items()):
                hits = len(asins)
                candidates.append({**group, "keyword": word, "chinese": chinese, "hits": hits, "sample": completed,
                                   "qualified": 2 * hits >= completed, "temporary": completed < planned,
                                   "already_searched": word_key in all_searched})
        completed = sum(bool(call and call["state"] == "saved") for call, _ in by_asin.values())
        return {"samples": samples, "source_groups": groups, "candidates": candidates, "reverse_details": details,
                "reverse_planned": len(by_asin), "reverse_completed": completed,
                "reverse_raw_rows": sum(len(terms) for _, terms in by_asin.values()), "reverse_expanded_rows": len(details)}

    def next_words(self, candidates):
        words = {}
        for row in candidates:
            if row["qualified"] and not row["already_searched"]:
                key = term_key(row["keyword"])
                # Where several groups qualify, show the highest backed fraction and retain all source rows.
                prior = words.get(key)
                ratio = (row["hits"] / row["sample"], row["sample"])
                if not prior or ratio > prior[0]:
                    words[key] = (ratio, row["keyword"], row["chinese"], row["hits"], row["sample"])
        return [(key, *data[1:]) for key, data in sorted(words.items())]

    def expand(self, n, month=None):
        batch = self.batch(n)
        if batch["expanded"]:
            return self.status(n)
        market.check(batch["user_state"] == "active", "user ended this round")
        state = self.status(n)
        market.check(state["route_state"] in ("new_words", "no_new_words"), "finish the reverse plan before expanding")
        target_month = natural_month(month or batch["month"])
        config = self.config
        market.check(config["start_month"] <= target_month <= config["end_month"], "next month outside study")
        words = self.next_words(self.sample_data(n)["candidates"])
        with self.db:
            if words:
                self._open(n + 1, target_month, words)
            self.db.execute("UPDATE round_batch SET expanded=1 WHERE round=?", (n,))
        return self.status(n)

    def finish(self, n, state, reason):
        market.check(state == "user_ended", "only the user can explicitly finish this experiment")
        self.batch(n)
        with self.db:
            self.db.execute("UPDATE round_batch SET user_state=?,reason=? WHERE round=?",
                            (state, text_value(reason, "reason"), n))
        return self.status(n)

    def aba_params(self, request):
        country = self.config["site"]
        market.check(site(request["country"]) == country, "ABA site differs from study")
        first, last = [date.fromisoformat(request[k]) for k in ("start_week", "end_week")]
        market.check(first.weekday() == 6 and last.weekday() == 5 and 0 <= (last-first).days < 52*7,
                     "ABA accepts up to 52 complete Sunday–Saturday weeks")
        words = listed(request["keywords"])
        keys = {term_key(word) for word in words}
        known = {r["word_key"] for r in self.rows("SELECT DISTINCT word_key FROM round_word")}
        market.check(1 <= len(keys) == len(words) <= 100 and keys <= known, "ABA requires 1–100 distinct registered words")
        return {"country": country, "keywords": words, "start_week": first.isoformat(), "end_week": last.isoformat()}

    def aba_plan(self, as_of, start=None, end=None):
        as_of = date.fromisoformat(day(as_of))
        sunday = as_of - timedelta(days=(as_of.weekday()+1) % 7)
        last = date.fromisoformat(end) if end else sunday - DAY
        first = date.fromisoformat(start) if start else last - timedelta(days=52*7-1)
        market.check(first <= last < sunday and first.weekday() == 6 and last.weekday() == 5,
                     "request only complete Sunday–Saturday weeks with explicit boundaries")
        words = [row["keyword"] for row in self.rows(
            "SELECT keyword FROM round_word GROUP BY word_key ORDER BY min(round),word_key")]
        results = []
        while first <= last:
            boundary = min(last, first + timedelta(days=52*7-1))
            for offset in range(0, len(words), 100):
                params = {"country": self.config["site"], "keywords": words[offset:offset+100],
                          "start_week": first.isoformat(), "end_week": boundary.isoformat()}
                call = self.cached_call("aba", params)
                results.append({"request": params, **job_state(call)})
            first = boundary + DAY
        return results

    def _aba(self, params, call_id, payload):
        country = params["country"]
        first, last = [date.fromisoformat(params[k]) for k in ("start_week", "end_week")]
        words = {term_key(word): word for word in params["keywords"]}
        observed = {}
        for entity in listed(payload["data"]["entities"]):
            code_matches(entity, country)
            term = term_key(entity["searchTerm"])
            market.check(term in words, "ABA returned an unrequested word")
            for row in listed(entity["trends"]):
                code_matches(row, country)
                start, end = [date.fromisoformat(row[k]) for k in ("reportFromDate", "reportToDate")]
                market.check(first <= start <= end <= last and start.weekday() == 6 and end-start == timedelta(days=6),
                             "invalid ABA report week")
                market.check(term_key(row.get("searchTerm", entity["searchTerm"])) == term, "ABA row term disagrees")
                key = (term, start)
                market.check(key not in observed, "duplicate ABA report week")
                for field in ("weeklySearchVolume", "searchFrequencyRank"):
                    present_number(row.get(field))
                observed[key] = row
        for key, word in words.items():
            start = first
            while start <= last:
                row = observed.get((key, start))
                self.db.execute(
                    "INSERT INTO round_aba VALUES (?,?,?,?,?,?,?) ON CONFLICT(site,word_key,week_start) DO UPDATE SET "
                    "raw=excluded.raw,call_id=excluded.call_id WHERE excluded.raw IS NOT NULL",
                    (country, key, word, start.isoformat(), (start+timedelta(days=6)).isoformat(),
                     market.packed(row) if row is not None else None, call_id))
                start += timedelta(days=7)

    def _sales(self, params, call_id, payload):
        country, asin = params["marketplace"], params["asin"]
        data = payload["data"]
        info = data["asin"]
        code_matches(info, country)
        market.check(child_asin(info["asin"]) == asin, "sales trend returned another ASIN")
        parent = info.get("parent") or info.get("parentAsin")
        points = listed(data["salesTrendPoints"])
        known_fields = {"childUnitSales", "childSalesRevenue", "parentUnitSales", "parentSalesRevenue"}
        market.check(not points or any(known_fields.intersection(entry) for entry in points), "unknown sales-trend fields")
        for entry in points:
            code_matches(entry, country)
            market.check(entry.get("asin", asin) == asin, "sales trend row returned another ASIN")
            currency = entry.get("currency") or info.get("currency") or SITE_CURRENCY.get(country)
            for product, kind in ((asin, "child"), (parent, "parent")):
                if product:
                    units = present_number(entry.get(kind+"UnitSales"))
                    revenue = present_number(entry.get(kind+"SalesRevenue"))
                    self.db.execute("INSERT INTO round_sales VALUES (?,?,?,?,?,?,?,?,?)", (
                        country, child_asin(product), natural_month(entry["month"]), kind, asin, currency, units, revenue, call_id))

    def legacy_sales(self):
        root = self.root / "raw"
        sales = {}
        for row in self.rows("SELECT id,manifest FROM attempts WHERE operation=? AND status IN ('ok','empty')",
                             (OPERATIONS["sales"],)):
            manifest = json.loads(row["manifest"])
            directory = root / row["id"]
            if manifest.get("usable") == "no" or "response" not in manifest["sha256"] or not directory.is_dir():
                continue
            request = market.load(directory / "request.json")
            if request.get("asin") and not request.get("returnFields"):
                key = (site_code(request.get("marketplace")), request["asin"])
                if key not in sales or manifest["at"] > sales[key][0]["at"]:
                    sales[key] = (manifest, directory)
        return sales

    def legacy_sale(self, params):
        cached = self.legacy_sales().get((params["marketplace"], params["asin"]))
        if cached:
            market.verify(self.root, cached[0])
        return cached

    def sales_plan(self):
        result = []
        existing = self.legacy_sales()
        for row in self.rows("SELECT * FROM round_product ORDER BY first_round,asin"):
            judgment = self.latest_judgment(row["first_round"], row["asin"])
            if judgment and judgment["label"] in ("include", "pending"):
                params = self.request("sales", None, row["asin"])
                call = self.cached_call("sales", params)
                job = job_state(call)
                if not call and (params["marketplace"], row["asin"]) in existing:
                    job["state"] = "legacy_archive"
                result.append({"request": params, "label": judgment["label"], **job})
        return result

    def market_state(self):
        evidence = [json.loads(row["data"]) for row in self.rows("SELECT data FROM sampling_current")]
        label, reasons = market.sampling_result(sorted(evidence, key=lambda row: row["order"]),
                                               self.project.get("market", {}).get("thresholds", {}))
        states = {"正常停手": "closed", "有限估算": "limited", "待补证": "pending", "继续扩样": "continue"}
        return states[label], reasons

    def jobs(self, n=None):
        if n is None:
            n = self.db.execute("SELECT max(round) FROM round_batch").fetchone()[0]
        if n is None:
            return []
        batch = self.batch(n)
        jobs = []
        for entry in self.rows("SELECT keyword FROM round_word WHERE round=? ORDER BY word_key", (n,)):
            params = self.request("search", n, entry["keyword"])
            call = self.cached_call("search", params)
            jobs.append({"round": n, "operation": OPERATIONS["search"], "request": params, **job_state(call)})
        if self.search_complete(n):
            jobs.extend({"round": n, "operation": "get_ASIN_info_V3.0", **row} for row in self.copy_jobs(n))
        if batch["planned"]:
            for entry in self.rows("SELECT DISTINCT asin FROM round_sample WHERE round=? ORDER BY asin", (n,)):
                params = self.request("reverse", n, entry["asin"])
                call = self.cached_call("reverse", params)
                jobs.append({"round": n, "operation": OPERATIONS["reverse"], "request": params, **job_state(call)})
        return jobs

    def copy_jobs(self, n):
        jobs = []
        for product in self.rows("SELECT asin,site FROM round_product WHERE first_round=? ORDER BY asin", (n,)):
            last = self.latest_copy(n, product["asin"])
            if not last or (last["reason"] and last["pass_no"] < 3):
                jobs.append({**product, "pass_no": 1 if not last else last["pass_no"] + 1, "state": "not_sent"})
        if jobs:
            active_pass = min(row["pass_no"] for row in jobs)
            return [row for row in jobs if row["pass_no"] == active_pass]
        return jobs

    def status(self, n=None, products=None, sample=None):
        if n is None:
            n = self.db.execute("SELECT max(round) FROM round_batch").fetchone()[0]
        if n is None:
            return None
        batch = self.batch(n)
        products = products if products is not None else self.products()
        scoped = [p for p in products if p["first_round"] == n]
        counts = Counter(row["label"] for row in scoped)
        sample = sample if sample is not None else self.sample_data(n)
        total, searched, returned = tuple(self.db.execute("""
            SELECT count(*),count(s.call_id),coalesce(sum(s.returned),0)
            FROM round_word w LEFT JOIN round_search s USING(round,word_key) WHERE w.round=?
            """, (n,)).fetchone())
        unique = self.db.execute("SELECT count(DISTINCT asin) FROM round_hit WHERE round=?", (n,)).fetchone()[0]
        missing = sum(p["capture_status"] != "ok" for p in scoped)
        reviewing = counts[None] or any(p["capture_status"] in ("uncollected", "retry") for p in scoped)
        if searched < total:
            route = "searching"
        elif reviewing:
            route = "reviewing"
        elif not batch["planned"] or sample["reverse_completed"] < sample["reverse_planned"]:
            route = "reversing"
        elif self.next_words(sample["candidates"]):
            route = "new_words"
        else:
            route = "no_new_words"
        market_state, market_reasons = self.market_state()
        unresolved = sorted({row["asin"] for row in sample["samples"] if row["state"] != "saved"})
        return dict(round=n, site=self.config["site"], month=batch["month"], version=batch["version"],
                    words_total=total, words_queried=searched, returned=returned, unique_products=unique,
                    new_products=len(scoped), already_known=unique-len(scoped),
                    cumulative_products=sum(p["first_round"] <= n for p in products), include=counts["include"],
                    exclude=counts["exclude"], pending=counts["pending"], unjudged=counts[None], copy_missing=missing,
                    **{key: val for key, val in sample.items() if key.startswith("reverse_") and isinstance(val, int)},
                    reverse_missing=unresolved, sample_relationships=len(sample["samples"]),
                    next_words=0 if route != "new_words" else len(self.next_words(sample["candidates"])),
                    route_state=route, market_state=market_state, market_reasons=market_reasons, expanded=bool(batch["expanded"]),
                    user_state=batch["user_state"], reason=batch["reason"])

    def products(self):
        result = []
        for product in self.rows("SELECT * FROM round_product ORDER BY first_round,site,asin"):
            n, asin = product["first_round"], product["asin"]
            copy = self.latest_copy(n, asin) or {}
            judge = self.latest_judgment(n, asin) or {}
            hit = self.one(
                "SELECT h.price,h.currency,h.provider_data,c.queried_on FROM round_hit h "
                "JOIN round_search s USING(round,word_key) JOIN round_call c ON c.id=s.call_id "
                "WHERE h.asin=? ORDER BY c.queried_on DESC,h.round DESC,h.word_key,h.row_no LIMIT 1", (asin,)) or {}
            info = (json.loads(hit["provider_data"]).get("asinInfo") or {}) if hit else {}
            status = "uncollected" if not copy else "ok" if not copy["reason"] else "anomaly" if copy["pass_no"] == 3 else "retry"
            result.append({**product, "title": copy.get("title"), "highlight": copy.get("highlight"),
                           "bullets": json.loads(copy.get("bullets", "[]")), "captured_on": copy.get("captured_on"),
                           "capture_status": status, "capture_reason": copy.get("reason"), "capture_pass": copy.get("pass_no"),
                           "label": judge.get("label"), "reason": judge.get("reason"), "revision": judge.get("revision"),
                           "author": judge.get("author"), "version": self.batch(n)["version"], "price": hit.get("price"),
                           "currency": hit.get("currency"), "price_queried_on": hit.get("queried_on"),
                           "stars": info.get("stars"), "ratings": info.get("ratings"), "url": info.get("amazonUrl"),
                           "image_url": info.get("picUrl")})
        return result

    def snapshot(self):
        config = self.config
        country = config["site"]
        rounds = [row["round"] for row in self.rows("SELECT round FROM round_batch ORDER BY round")]
        data = {name: [] for name in ("rounds", "definitions", "searches", "products", "keywords", "rankings",
                                      "candidates", "reverse_details", "samples", "source_groups", "aba", "history", "parent_history")}
        data.update(config)
        data["schema"] = 1
        definitions = self.rows("SELECT *,lead(from_round) OVER (ORDER BY from_round)-1 AS to_round "
                                "FROM round_definition ORDER BY from_round")
        data["definitions"] = [{**config, **row, "examples": json.loads(row["examples"])} for row in definitions]
        data["products"] = self.products()
        for n in rounds:
            sample = self.sample_data(n)
            data["rounds"].append(self.status(n, products=data["products"], sample=sample))
            for name in ("samples", "source_groups", "candidates", "reverse_details"):
                data[name].extend(sample[name])
        for r in self.rows("""
            SELECT w.round,w.word_key,w.keyword,w.chinese,w.hits,w.sample,b.version,b.month,
                   s.call_id,s.returned,s.ranked,c.queried_on,c.points
            FROM round_word w JOIN round_batch b USING(round) LEFT JOIN round_search s USING(round,word_key)
            LEFT JOIN round_call c ON c.id=s.call_id ORDER BY w.round,w.word_key
        """):
            common = {"round": r["round"], "site": country, "keyword": r["keyword"]}
            data["keywords"].append({**common, **{k: r[k] for k in ("chinese", "hits", "sample")}, "queried": bool(r["call_id"])})
            call = self.cached_call("search", self.request("search", r["round"], r["keyword"]))
            state = "saved" if r["call_id"] else (call or {}).get("state", "not_sent")
            total = None
            if call and call["state"] == "saved":
                total = provider_payload(self.original(call["raw_hash"]), self.request("search", r["round"], r["keyword"]))["data"].get("total")
            data["searches"].append({**common, **{k: r[k] for k in ("version", "month", "queried_on", "returned", "ranked", "points")},
                                     "state": state, "total": total})
        data["rankings"] = self.rows("""
            SELECT r.round,h.site,h.asin,w.keyword,r.rank_date,r.rank,b.month,c.queried_on
            FROM round_rank r JOIN round_hit h USING(round,word_key,row_no) JOIN round_word w USING(round,word_key)
            JOIN round_batch b USING(round) JOIN round_search s USING(round,word_key) JOIN round_call c ON c.id=s.call_id
            ORDER BY r.round,r.word_key,r.rank,r.rank_date,r.row_no,r.rank_no
        """)
        for row in self.rows("SELECT * FROM round_aba ORDER BY word_key,week_start"):
            raw = json.loads(row["raw"]) if row["raw"] is not None else None
            fields = raw or {}
            data["aba"].append({**row, "raw": raw, "observed": raw is not None,
                                "volume": present_number(fields.get("weeklySearchVolume")),
                                "rank": present_number(fields.get("searchFrequencyRank")), "top": fields.get("topAsins")})
        for row in self.rows("SELECT * FROM round_sales ORDER BY kind,site,asin,month,query_asin"):
            units, revenue = row["units"], row["revenue"]
            row["average_price"] = revenue / units if units is not None and units > 0 and revenue is not None and row["currency"] else None
            data["history" if row["kind"] == "child" else "parent_history"].append(row)
        data["aba_batches"] = [
            {**json.loads(row["context"])["params"], "queried_on": row["queried_on"], "points": row["points"]}
            for row in self.rows("SELECT context,queried_on,points FROM round_call "
                                 "WHERE operation='aba' AND state='saved' ORDER BY queried_on,id")
        ]
        data["call_summary"] = self.rows("SELECT operation,state,count(*) AS calls,sum(points) AS points FROM round_call GROUP BY operation,state ORDER BY operation,state")
        return data

    def verify(self):
        errors = []
        integrity = [row[0] for row in self.db.execute("PRAGMA integrity_check")]
        if integrity != ["ok"]:
            errors.extend(integrity)
        errors.extend("foreign key: " + str(tuple(row)) for row in self.db.execute("PRAGMA foreign_key_check"))
        originals = {row[0] for row in self.db.execute("""
            SELECT raw_hash FROM round_call WHERE raw_hash IS NOT NULL
            UNION SELECT raw_hash FROM round_copy UNION SELECT raw_hash FROM round_judgment WHERE raw_hash IS NOT NULL
        """)}
        for row in self.rows("SELECT error FROM round_call WHERE state='retryable'"):
            originals.add(json.loads(row["error"])["proof"])
        for digest in sorted(originals):
            try:
                self.original(digest)
            except (OSError, ValueError) as error:
                errors.append(f"{digest}: {error}")
        return {"ok": not errors, "errors": errors, "originals": len(originals), "rounds": [
            row["round"] for row in self.rows("SELECT round FROM round_batch ORDER BY round")]}

    def publish(self):
        snapshot = self.snapshot()
        report = ["# 逐轮市场研究", "", f"{snapshot['category']} · {snapshot['site']} · {snapshot['start_month']} 至 {snapshot['end_month']}"]
        for row in snapshot["rounds"]:
            route = {"searching": "商品搜索中", "reviewing": "采集或判断中", "reversing": "反查仍有缺口",
                     "new_words": "有新达标词", "no_new_words": "本路线没有新达标词"}[row["route_state"]]
            market_state = {"closed": "达到正式市场收轮标准", "limited": "有限估算", "pending": "待补证", "continue": "继续扩样"}[row["market_state"]]
            report.extend(["", f"## 第 {row['round']} 轮", "",
                           f"已查 {row['words_queried']}/{row['words_total']} 词，回包 {row['returned']} 条，"
                           f"按站点和子 ASIN 去重为 {row['unique_products']} 款。本轮新增 {row['new_products']} 款，累计 {row['cumulative_products']} 款。",
                           f"新增款采纳 {row['include']}，排除 {row['exclude']}，待核 {row['pending']}，未判断 {row['unjudged']}。采集缺口 {row['copy_missing']} 款。",
                           f"反查计划 {row['reverse_planned']} 款，已保存 {row['reverse_completed']} 款。"
                           f"原始商品词 {row['reverse_raw_rows']} 条，按来源词展开 {row['reverse_expanded_rows']} 条。",
                           f"扩词路线为「{route}」，市场估算为「{market_state}」。" + "。".join(row["market_reasons"]) + "。"])
            if row["reverse_missing"]:
                report.append("反查仍待核的子 ASIN 为 " + "、".join(row["reverse_missing"]) + "。")
            if row["user_state"] == "user_ended":
                report.append("用户主动结束实验。原因是" + row["reason"].rstrip("。") + "。")
        report.extend(["", "词组覆盖分母为当前成功反查的不同子 ASIN。缺回包的来源组显示临时分母。",
                       "西柚回包价格保留原币种，以查询日期为观察日。历史销量另按卖家精灵子款月观测展示。", ""])
        report_path = self.root / "逐轮市场研究.md"
        market.write_atomic(report_path, "\n".join(report).encode())
        path = self.root / "round-progress.json"
        market.write_atomic(path, (market.packed(snapshot) + "\n").encode())
        return path

    def collect(self, n, pass_no, collector, python):
        market.check(self.batch(n)["user_state"] == "active" and self.search_complete(n),
                     "complete round search before collecting page copy")
        folder = self.root / "copy-captures" / str(n)
        folder.mkdir(parents=True, exist_ok=True)
        # V3.0 writes atomic per-item checkpoints. Import an interrupted output before selecting the remaining work.
        attempt_paths = sorted(folder.glob(f"pass-{pass_no}-*.json"))
        for path in attempt_paths:
            self.import_collection(n, pass_no, path)
        remaining = self.copy_jobs(n)
        if not remaining or remaining[0]["pass_no"] != pass_no:
            return {"submitted": 0, "next_copy_jobs": remaining}
        run_id = len(list(folder.glob(f"pass-{pass_no}-*.txt"))) + 1
        inputs = folder / f"pass-{pass_no}-{run_id:03d}.txt"
        output = inputs.with_suffix(".json")
        market.write_atomic(inputs, ("\n".join(row["asin"] for row in remaining) + "\n").encode())
        command = [python, str(Path(collector).resolve()), "--input", str(inputs.resolve()), "--site", self.config["site"],
                   "--output", str(output.resolve()), "--cache-dir", str((folder / ".cache").resolve()),
                   "--single-pass", "--refresh"]
        with inputs.with_suffix(".log").open("w", encoding="utf-8") as log:
            result = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, check=False, pass_fds=(self.lock.fileno(),))
        if output.is_file():
            self.import_collection(n, pass_no, output)
        return {"submitted": len(remaining), "exit_code": result.returncode, "next_copy_jobs": self.copy_jobs(n)}

    def import_collection(self, n, pass_no, path, captured_on=None):
        bundle = market.load(path)
        imported = 0
        for entry in listed(bundle["results"]):
            attempts = entry.get("attempts") or []
            completed = (attempts[-1].get("completed_at") if attempts else None) or captured_on
            if not completed:
                match = re.match(r"^(\d{4})(\d{2})(\d{2})-", bundle.get("run_id", ""))
                market.check(match, "collector bundle has no capture date")
                completed = "-".join(match.groups())
            exists = self.one("SELECT 1 FROM round_copy WHERE round=? AND asin=? AND pass_no=?",
                              (n, entry["requested_asin"], pass_no))
            self.capture_copy(n, entry["requested_asin"], path, day(completed), pass_no)
            imported += not bool(exists)
        return imported


def check_request(params, request):
    if request is None:
        return
    if "marketplace" in params:
        market.check(not request.get("returnFields"), "sales trend requires all fields and all available months")
    for key, value in params.items():
        actual = request.get(key)
        if key == "keyword" and isinstance(actual, str):
            market.check(term_key(actual) == term_key(value), "request scope differs: " + key)
        elif key in ("country", "marketplace") and actual:
            market.check(site_code(actual) == value, "request site differs")
        else:
            market.check(actual == value, "request scope differs: " + key)


def provider_payload(content, params):
    value = json.loads(content)
    if isinstance(value, dict) and "request" in value and "response" in value:
        check_request(params, value["request"])
        content = market.packed(value["response"]).encode()
    payload = unpack(content)
    body = payload["data"]
    expected = params.get("country", params.get("marketplace"))
    for record in (body, body.get("queryPeriod") or {}):
        code_matches(record, expected)
        if record.get("asin") and isinstance(record["asin"], str) and "asin" in params:
            market.check(record["asin"] == params["asin"], "returned child ASIN differs from request")
        if "keyword" in params:
            echoed = record.get("searchTerm") or record.get("keyword")
            market.check(not echoed or term_key(echoed) == term_key(params["keyword"]), "returned keyword differs from request")
    if "start_month" in params:
        period = body.get("queryPeriod") or {}
        market.check(period.get("granularity", "monthly") == "monthly", "expected a monthly result")
        for raw_key, request_key in (("startMonth", "start_month"), ("endMonth", "end_month")):
            if period.get(raw_key):
                market.check(natural_month(period[raw_key]) == params[request_key], "returned month differs from request")
    return payload


def job_state(call):
    return {"state": call["state"] if call else "not_sent", "id": call["id"] if call else None,
            "error": call["error"] if call else None}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("status", "jobs", "verify", "publish", "recover", "sales-plan", "plan-reverse", "expand", "finish",
                 "definition", "claim", "settle", "allow-retry", "judge", "copy-import", "copy-collect", "aba-plan", "export"):
        command = commands.add_parser(name)
        if name in ("status", "jobs", "claim", "plan-reverse", "expand", "finish", "judge", "copy-collect", "copy-import"):
            command.add_argument("--round", type=int, required=name not in ("status", "jobs", "claim"))
        if name in ("claim", "judge"):
            command.add_argument("subject", nargs="?" if name == "claim" else None)
        if name == "claim":
            command.add_argument("--kind", choices=OPERATIONS, required=True)
            command.add_argument("--request", type=Path, required=True, help="complete request JSON including connector task fields")
        if name in ("settle", "allow-retry"):
            command.add_argument("call_id")
        if name == "settle":
            command.add_argument("response", type=Path)
            command.add_argument("--queried-on", required=True)
            command.add_argument("--points", type=int)
        if name in ("finish", "judge", "allow-retry"):
            command.add_argument("--reason", required=True)
        if name == "allow-retry":
            command.add_argument("--proof", type=Path, required=True)
        if name == "definition":
            command.add_argument("input", type=Path)
        if name == "expand":
            command.add_argument("--month")
        if name == "judge":
            command.add_argument("--label", required=True)
            command.add_argument("--author", default="manual")
        if name in ("copy-collect", "copy-import"):
            command.add_argument("--pass-no", type=int, choices=(1, 2, 3), required=True)
        if name == "copy-collect":
            command.add_argument("--collector", type=Path, required=True, help="已授权的兼容 V3.0 采集器脚本路径")
            command.add_argument("--python", default=sys.executable)
        if name == "copy-import":
            command.add_argument("--raw", type=Path, required=True)
            command.add_argument("--captured-on")
        if name == "aba-plan":
            command.add_argument("--as-of", required=True)
            command.add_argument("--start-week")
            command.add_argument("--end-week")
        if name == "export":
            command.add_argument("--output", type=Path)
            command.add_argument("--node", type=Path)
            command.add_argument("--artifact-module", type=Path)
    args = parser.parse_args(argv)
    n = getattr(args, "round", None)
    with Study(args.project, read_only=args.command in ("status", "jobs", "verify", "aba-plan", "sales-plan")) as study:
        actions = {
            "status": lambda: study.status(n), "jobs": lambda: study.jobs(n), "verify": study.verify,
            "publish": lambda: str(study.publish()), "recover": study.recover, "sales-plan": study.sales_plan,
            "plan-reverse": lambda: study.plan_reverse(n), "expand": lambda: study.expand(n, args.month),
            "finish": lambda: study.finish(n, "user_ended", args.reason),
            "definition": lambda: study.definition(market.load(args.input)),
            "claim": lambda: study.claim(args.kind, n, args.subject, market.load(args.request)),
            "settle": lambda: study.settle(args.call_id, args.response, args.queried_on, args.points),
            "allow-retry": lambda: study.allow_retry(args.call_id, args.proof, args.reason),
            "judge": lambda: study.judge(n, args.subject, args.label, args.reason, args.author),
            "copy-import": lambda: study.import_collection(n, args.pass_no, args.raw, args.captured_on),
            "copy-collect": lambda: study.collect(n, args.pass_no, args.collector, args.python),
            "aba-plan": lambda: study.aba_plan(args.as_of, args.start_week, args.end_week),
            "export": lambda: str(study.publish()),
        }
        result = actions[args.command]()
    if args.command == "export":
        command = [sys.executable, str(Path(__file__).with_name("round_export.py")), "--project", str(args.project)]
        for field in ("output", "node", "artifact_module"):
            if getattr(args, field):
                command.extend(["--" + field.replace("_", "-"), str(getattr(args, field))])
        return subprocess.run(command, check=False).returncode
    print(market.packed(result))
    return 1 if args.command == "verify" and not result["ok"] else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, OSError, sqlite3.Error) as exc:
        sys.exit(f"market rounds: {exc}")
