#!/usr/bin/env python3
"""Archive calls, import reviewed records, and rebuild an evidenced market study."""
import argparse
from collections import Counter, defaultdict
import csv
import datetime as dt
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
import tempfile

KINDS = {
    "product": ("title", "decision", "reason"),
    "keyword": (),
    "scene": ("task",),
    "observation": ("object_type", "object", "period", "period_kind", "metric", "unit", "method"),
    "position": ("query", "rank", "placement", "batch"),
    "product_keyword": ("product", "keyword", "role"),
    "product_scene": ("product", "scene", "role"),
    "keyword_scene": ("keyword", "scene", "role"),
    "coverage": ("product", "operation", "status"),
    "decision": ("topic", "status", "denominator", "reason", "gap", "next"),
    "comparison": ("task", "queries"),
    "sampling": ("order", "scope", "probe", "D", "U", "N", "core"),
    "event": ("date", "region", "event"),
}
STATUSES = ("ok", "partial", "empty", "failed", "blocked")
CHECK_TOPICS = ("structure", "keywords", "sales", "scene_purchase", "willingness_to_pay")
SAFE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,159}")
FRAME_FIELDS = ("site", "period", "location", "language", "device", "sort", "depth")


def revenue_total(values):
    """Keep integer records exact and make decimal-price sums stable across Python versions."""
    amounts = list(values)
    if all(isinstance(value, int) for value in amounts):
        return sum(amounts)
    return math.fsum(amounts)


def packed(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def write_atomic(path, buf):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        try:
            f.write(buf)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            temp.unlink(missing_ok=True)
            raise
    os.replace(temp, path)


def schema(db):
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("CREATE TABLE IF NOT EXISTS attempts (id TEXT PRIMARY KEY, source TEXT NOT NULL,"
               "operation TEXT NOT NULL, status TEXT NOT NULL, manifest TEXT NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS imports (digest TEXT PRIMARY KEY, attempt TEXT REFERENCES attempts)")
    for kind in KINDS:
        db.execute(f'CREATE TABLE IF NOT EXISTS "{kind}" (key TEXT NOT NULL, revision INTEGER NOT NULL,'
                   'attempt TEXT NOT NULL REFERENCES attempts, locator TEXT NOT NULL, data TEXT NOT NULL,'
                   'PRIMARY KEY(key, revision))')
        db.execute(f'CREATE VIEW IF NOT EXISTS "{kind}_current" AS SELECT * FROM "{kind}" x '
                   f'WHERE x.revision=(SELECT max(y.revision) FROM "{kind}" y WHERE y.key=x.key)')


def verify(root, manifest):
    directory = root / "raw" / manifest["id"]
    for name, sha in manifest["sha256"].items():
        check(name in ("request.json", "response"), "unexpected archived filename")
        check(digest((directory / name).read_bytes()) == sha, f"damaged original: {directory / name}")


def register(db, manifest):
    fields = [manifest[x] for x in ("id", "source", "operation", "status")] + [packed(manifest)]
    existing = db.execute("SELECT manifest FROM attempts WHERE id=?", (fields[0],)).fetchone()
    if existing:
        check(existing[0] == fields[-1], "attempt manifest changed: " + fields[0])
    else:
        db.execute("INSERT INTO attempts VALUES (?,?,?,?,?)", fields)


def capture(root, project, db, args):
    check(SAFE_ID.fullmatch(args.attempt), "invalid attempt ID")
    directory = root / "raw" / args.attempt
    check(not directory.exists(), "attempt already exists; use a fresh ID for every retry")
    check(args.raw or args.status in ("failed", "blocked"), "raw response is required")
    check(args.raw or args.reason, "failed attempt requires a response or an explicit reason")
    request = Path(args.request).read_bytes()
    check(isinstance(json.loads(request), dict), "request must be a JSON object")
    content = {"request.json": request}
    if args.raw:
        content["response"] = Path(args.raw).read_bytes()
    manifest = dict(id=args.attempt, site=project["site"], source=args.source, operation=args.operation,
                    status=args.status, at=args.at or dt.datetime.now(dt.timezone.utc).isoformat(),
                    reason=args.reason, next_cursor=args.next_cursor, usable=args.usable,
                    sha256={name: digest(buf) for name, buf in content.items()})
    temp = Path(tempfile.mkdtemp(prefix=".pending-", dir=root / "raw"))
    try:
        for name, buf in content.items():
            (temp / name).write_bytes(buf)
        (temp / "manifest.json").write_text(packed(manifest), encoding="utf-8")
        temp.rename(directory)
    finally:
        if temp.exists():
            shutil.rmtree(temp)
    register(db, manifest)
    return manifest


def locate(locator, raw, payload=None):
    if locator == "raw":
        return
    if locator.startswith("line:"):
        n = int(locator[5:])
        check(0 < n <= len(raw.splitlines()), "line locator out of range")
    elif locator.startswith("text:"):
        s = locator[5:]
        check(s and s.encode("utf-8") in raw, "text locator missing in response")
    elif locator.startswith(("/", "payload:/")):
        if locator.startswith("payload:"):
            value = payload
            locator = locator[len("payload:"):]
        else:
            value = json.loads(raw)
        for token in locator[1:].split("/"):
            token = token.replace("~1", "/").replace("~0", "~")
            value = value[int(token)] if isinstance(value, list) and token.isdecimal() else value[token]
    else:
        raise ValueError("locator must be raw, /json/pointer, line:N or text:excerpt")


def validate_record(kind, key, data):
    check(isinstance(data, dict), "data must be an object")
    for field in KINDS[kind]:
        check(field in data and data[field] is not None and data[field] != "", f"{kind}.{field} is required")
    if kind == "product":
        check(key == key.upper(), "use uppercase child ASIN as product key")
        if data.get("launched"):
            dt.date.fromisoformat(data["launched"])
        check(data["decision"] in ("include", "exclude", "pending"), "invalid product.decision")
    elif kind == "event":
        dt.date.fromisoformat(data["date"])
    elif kind == "observation":
        check(data["object_type"] in ("product", "parent", "keyword", "scene"), "invalid object_type")
        value = data.get("value")
        check((value is None and bool(data.get("missing"))) or
              (type(value) in (int, float) and math.isfinite(value) and not data.get("missing")),
              "observation needs a finite number or a missing reason")
        if data["period_kind"] == "month":
            check(re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", data["period"]), "invalid natural month")
    elif kind == "position":
        check(type(data["rank"]) is int and data["rank"] > 0, "rank must be a positive integer")
        check(data["placement"] in ("organic", "ad", "unknown"), "invalid placement")
    elif kind == "coverage":
        check(data["status"] in ("complete", "partial", "empty", "failed", "not_requested", "unknown"), "invalid coverage")
    elif kind == "comparison":
        q = data["queries"]
        check(isinstance(q, list) and q and len(q) == len(set(q)), "comparison needs distinct queries")
    elif kind == "sampling":
        for name in ("order","D","U","N","core"):
            check(type(data[name]) is int and data[name]>=0, f"invalid sampling.{name}")
        check(max(data["U"],data["N"])<=data["D"], "invalid batch denominator")
        check(all(type(v) in (int,float) and 0<=v<=1 for v in data.get("shares",{}).values()), "shares must be fractions")
    elif kind == "decision":
        check(data["status"] in ("continue", "pending", "limited", "closed"), "invalid stop status")


def import_rows(root, db, doc, fingerprint):
    if db.execute("SELECT 1 FROM imports WHERE digest=?", (fingerprint,)).fetchone():
        return
    attempt = doc["attempt"]
    metadata = db.execute("SELECT manifest FROM attempts WHERE id=?", (attempt,)).fetchone()
    check(metadata, f"uncaptured attempt: {attempt}")
    manifest = json.loads(metadata[0])
    verify(root, manifest)
    check(manifest["status"] in ("ok", "partial", "empty"), "source returned failure; keep the failed receipt only")
    raw = (root / "raw" / attempt / "response").read_bytes()
    records = doc["records"]
    check(isinstance(records, list), "records must be an array")
    if "review_note" in doc:
        note = doc["review_note"]
        check(isinstance(note, str) and note.strip(), "review_note must explain the review outcome")
    raw_payload = None
    if any(row["locator"].startswith("payload:") for row in records):
        from market_sources import unpack
        raw_payload = unpack(raw)
    for row in records:
        kind, key, data, locator = (row[x] for x in ("kind", "key", "data", "locator"))
        check(kind in KINDS and isinstance(key, str) and key.strip(), "invalid kind or key")
        revision = row.get("revision", doc["revision"])
        check(type(revision) is int and revision >= 1, "revision must be a positive integer")
        validate_record(kind, key, data)
        locate(locator, raw, raw_payload)
        payload = packed(data)
        existing = db.execute(f'SELECT attempt,locator,data FROM "{kind}" WHERE key=? AND revision=?',
                              (key, revision)).fetchone()
        if existing:
            check(list(existing) == [attempt, locator, payload],
                  f"conflicting {kind}/{key} v{revision}; retain prior record and increment revision")
        else:
            db.execute(f'INSERT INTO "{kind}" VALUES (?,?,?,?,?)', (key, revision, attempt, locator, payload))
    db.execute("INSERT INTO imports VALUES (?,?)", (fingerprint, attempt))


def replay(root, db, project):
    for path in sorted((root / "raw").glob("*/manifest.json")):
        if path.parent.name.startswith("."):
            continue
        manifest = load(path)
        check(manifest["id"] == path.parent.name and project["site"] == manifest["site"], "archive site/ID mismatch")
        register(db, manifest)
    for path in sorted((root / "reviewed").glob("*.json")):
        if not db.execute("SELECT 1 FROM imports WHERE digest=?", (path.stem,)).fetchone():
            content = path.read_bytes()
            check(digest(content) == path.stem, "reviewed archive was modified")
            import_rows(root, db, json.loads(content), path.stem)


def current(db, kind):
    return {key: dict(json.loads(payload), _attempt=attempt, _locator=locator, _revision=rev)
            for key, rev, attempt, locator, payload in db.execute(f'SELECT * FROM "{kind}_current" ORDER BY key')}


def export(root, name, fields, rows):
    with (root / name).open("w", encoding="utf-8-sig", newline="") as f:
        out = csv.writer(f)
        out.writerow(fields)
        out.writerows(rows)


def month_range(start, end):
    m = start
    while m <= end:
        yield m
        year, month = map(int, m.split("-"))
        m = f"{year + (month == 12):04d}-{month % 12 + 1:02d}"


def fixed_seasons(root, options, measures, core, origins, currency):
    """Compare the same children in just the requested months, separately for each series."""
    comparisons = options.get("season_comparisons", [])
    check(isinstance(comparisons, list), "market.season_comparisons must be a list")
    totals, details, notes = [], [], []
    names = set()
    for comparison in comparisons:
        check(isinstance(comparison, dict), "expected season comparison object")
        name, months = comparison.get("name"), comparison.get("months")
        check(isinstance(name, str) and name.strip() and name not in names, "missing or duplicate season name")
        names.add(name)
        check(isinstance(months, list) and len(months) >= 2 and
              all(isinstance(m, str) and re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", m) for m in months),
              "season comparison needs at least two YYYY-MM months")
        check(months == sorted(set(months)), "season comparison months must be distinct and chronological")
        check(options.get("month_start", months[0]) <= months[0] and months[-1] <= options.get("month_end", months[-1]),
              "season comparison outside configured market period")
        notes.append(f"**{name}**　比较 {'、'.join(months)}。每次只数这些月份都能查到销量和销售额的同一批款。")
        if not measures:
            notes.append("目前没有可用的商品月度销量和销售额。")
        for (source, method), cells in sorted(measures.items()):
            available = {month: {child for child in core
                                 if cells.get((month, child, "units")) is not None
                                 and cells.get((month, child, "revenue")) is not None} for month in months}
            common = sorted(set.intersection(*available.values()))
            first_units = first_revenue = None
            sentences = []
            for month in months:
                for child in common:
                    key = (source, method, month, child)
                    details.append([name, source, method, month, child, core[child].get("parent"),
                                    core[child].get("sale_unit"), cells[month, child, "units"],
                                    cells[month, child, "revenue"], currency,
                                    *origins[(*key, "units")], *origins[(*key, "revenue")]])
                units = sum(cells[month, child, "units"] for child in common) if common else None
                revenue = revenue_total(cells[month, child, "revenue"] for child in common) if common else None
                if month == months[0]:
                    first_units, first_revenue = units, revenue
                units_change = units / first_units - 1 if first_units and month != months[0] else None
                revenue_change = revenue / first_revenue - 1 if first_revenue and month != months[0] else None
                totals.append([name, source, method, month, months[0], len(core), len(available[month]),
                               len(common), units, revenue, currency, units_change, revenue_change])
                if common:
                    sentence = f"{month} 卖出 {units:,} 份，销售额 {revenue:,.2f} {currency}"
                    if units_change is not None:
                        if units_change == 0:
                            sentence += f"，销量与 {months[0]} 持平"
                        else:
                            direction = "多" if units_change > 0 else "少"
                            sentence += f"，比 {months[0]} {direction}卖了 {abs(units_change):.1%}"
                    sentences.append(sentence)
            if common:
                notes.append(f"{source}（{method}）有 {len(common)} 款能这样比较。{'。'.join(sentences)}。")
            else:
                notes.append(f"{source}（{method}）没有一款在所选月份都查到这两个数，这次无法计算销量或销售额的变化。")
    export(root, "指定月份同款对照.csv",
           ["name","source","method","month","base_month","core","paired_in_month","common_children",
            "units","revenue","currency","units_change_vs_base","revenue_change_vs_base"], totals)
    export(root, "指定月份同款明细.csv",
           ["name","source","method","month","child","parent","sale_unit","units","revenue","currency",
            "units_attempt","units_locator","revenue_attempt","revenue_locator"], details)
    return notes


def market_months(root, tables, metadata, project):
    products = tables["product"]
    core = {k: p for k, p in products.items() if p["decision"] == "include"}
    options = project.get("market", {})
    currency = project["currency"]
    observations = tables["observation"]
    measures = defaultdict(dict)
    origins = {}
    for key, row in observations.items():
        if (row["object_type"] != "product" or row["object"] not in core or row["period_kind"] != "month"
            or row["metric"] not in ("units", "revenue")):
            continue
        if row["metric"] == "units" and row["unit"] != "sale_unit":
            continue
        if row["metric"] == "revenue" and (row["unit"] != currency or row.get("currency") != currency):
            continue
        series = (metadata[row["_attempt"]]["source"], row["method"])
        cell = (row["period"], row["object"], row["metric"])
        check(cell not in measures[series], f"ambiguous series {series} {cell}: use one stable revision key")
        measures[series][cell] = row.get("value")
        origins[series + cell] = (row["_attempt"], row["_locator"])
    monthly, size_band, ages, same_season, event_periods, paired_detail = [], [], [], [], [], []
    edges = options.get("price_edges", [])
    check(isinstance(edges, list) and all(type(n) in (int, float) and math.isfinite(n) for n in edges)
          and sorted(set(edges)) == edges, "market.price_edges must be sorted distinct numbers")
    for (source, method), cells in sorted(measures.items()):
        seen = sorted({k[0] for k in cells})
        start = options.get("month_start", seen[0])
        end = options.get("month_end", seen[-1])
        for bound in (start, end):
            check(isinstance(bound, str) and re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", bound), "bad month bound")
        check(start <= end, "month_start after month_end")
        months = list(month_range(start, end))
        fixed = {k for k in core if all(cells.get((m, k, metric)) is not None
                                        for m in months for metric in ("units", "revenue"))}
        for m in months:
            qty = {k: cells[m, k, "units"] for k in core if cells.get((m, k, "units")) is not None}
            gmv = {k: cells[m, k, "revenue"] for k in core if cells.get((m, k, "revenue")) is not None}
            paired = sorted(qty.keys() & gmv.keys())
            units = sum(qty[k] for k in paired) if paired else None
            revenue = revenue_total(gmv[k] for k in paired) if paired else None
            average = round(revenue / units, 4) if units is not None and units > 0 else None
            prefix = [source, method, m]
            row = prefix + [len(core), len(qty), len(gmv), len(paired), units, revenue, average, len(fixed),
                            sum(qty[k] for k in fixed) if fixed else None,
                            revenue_total(gmv[k] for k in fixed) if fixed else None]
            monthly.append(row)
            same_season.append([m[5:], m[:4]] + row)
            groups = defaultdict(list)
            cohorts = defaultdict(list)
            for k in core:
                p = core[k]
                if k in qty and k in gmv:
                    price = gmv[k] / qty[k] if qty[k] > 0 else None
                    band = "未设置" if not edges else "无可算均价"
                    if price is not None and edges:
                        left = next((x for x in reversed(edges) if price >= x), None)
                        right = next((x for x in edges if price < x), None)
                        band = f"[{left if left is not None else '-∞'}, {right if right is not None else '+∞'})"
                    group = (p.get("structure"), p.get("brand"), p.get("sale_unit"), band)
                    groups[group].append(k)
                    paired_detail.append(prefix + [k, p.get("parent"), p.get("sale_unit"), qty[k], gmv[k], price])
                launch_date = p.get("launched")
                if launch_date:
                    date = dt.date.fromisoformat(launch_date)
                    year, month = map(int, m.split("-"))
                    age = (year - date.year) * 12 + month - date.month
                    if age >= 0:
                        cohorts[launch_date[:7], age].append(k)
            for group, keys in groups.items():
                size_band.append(prefix + list(group) + [len(keys),len({core[k]["parent"] for k in keys if core[k].get("parent")}),
                                                         sum(qty[k] for k in keys), revenue_total(gmv[k] for k in keys)])
            for (launched, age), keys in cohorts.items():
                have = [k for k in keys if k in qty and k in gmv]
                ages.append(prefix + [launched, age, len(keys), len(have),
                                      sum(qty[k] for k in have) if have else None,
                                      revenue_total(gmv[k] for k in have) if have else None])
            for event in tables["event"].values():
                event_date = dt.date.fromisoformat(event["date"])
                year, month = map(int, m.split("-"))
                distance = (year - event_date.year) * 12 + month - event_date.month
                event_periods.append(prefix + [event["region"], event["event"], event["date"], distance,
                                                len(paired), units, revenue, event["_attempt"], event["_locator"]])
    fields = ["source","method","month","core","units_known","revenue_known","paired","units","revenue",
              "weighted_price","common_children","common_units","common_revenue"]
    export(root, "逐月共同样本.csv", fields, monthly)
    export(root, "可比子款月.csv", ["source","method","month","child","parent","sale_unit","units","revenue","price"], paired_detail)
    export(root, "同期季节.csv", ["month_of_year","year"]+fields, sorted(same_season))
    export(root, "事件窗口.csv", ["source","method","month","region","event","date","months_relative","paired","units","revenue","attempt","locator"], event_periods)
    export(root, "结构品牌价格带.csv", ["source","method","month","structure","brand","sale_unit","band","children","known_parents","units","revenue"], size_band)
    export(root, "新品同月龄.csv", ["source","method","month","launch_month","age","eligible","paired","units","revenue"], ages)
    return monthly, fixed_seasons(root, options, measures, core, origins, currency)


def positions_and_comparisons(root, tables, project):
    positions = tables["position"]
    products = tables["product"]
    rows, group_rows, lines = [], [], ["# 同一任务的替代专题", ""]
    batch_rows = defaultdict(list)
    actual_placement = set()
    for key, r in positions.items():
        rank_key = (r["_attempt"], r.get("page", 1), r["rank"])
        check(rank_key not in actual_placement, f"duplicate raw result position {rank_key}")
        actual_placement.add(rank_key)
        child = r.get("product")
        if r["placement"] == "organic" and not r.get("comparison"):
            batch_rows[str(r["batch"])].append(child)
        rows.append([r["_attempt"],r["_locator"],r.get("comparison"),r["batch"],r["query"],r.get("page",1),
                     r["rank"],r["placement"],child,products.get(child,{}).get("parent")])
    export(root, "搜索逐位.csv", ["attempt","locator","comparison","batch","query","page","rank","placement","child","parent"], rows)
    seen = set()
    batch_totals = []
    for batch, members in sorted(batch_rows.items(), key=lambda x: (0,int(x[0])) if x[0].isdecimal() else (1,x[0])):
        all_keys = {m for m in members if m}
        new = all_keys - seen
        core = {k for k in new if products.get(k,{}).get("decision")=="include"}
        batch_totals.append([batch,len(members),len(all_keys),len(new),len(core),len(core)/len(all_keys) if all_keys else None])
        seen.update(all_keys)
    export(root, "逐批发现.csv", ["batch","organic_positions","unique_candidates","first_seen","first_seen_now_included","ratio"], batch_totals)
    for key, comp in tables["comparison"].items():
        ordered = comp["queries"]
        lines += [f"## {comp['task']}", "", f"预登记 {key}。查询词 {'、'.join(ordered)}。", ""]
        selected = [r for r in positions.values() if r.get("comparison")==key and r["placement"]=="organic"]
        check(all(r["query"] in ordered for r in selected), f"unregistered query in comparison {key}")
        conditions = {packed(r.get("frame", {})) for r in selected}
        frames = [json.loads(frame) for frame in conditions]
        symmetric = (len(frames)==1 and all(frames[0].get(k) for k in FRAME_FIELDS)
                     and frames[0].get("site")==project["site"] and {r["query"] for r in selected}==set(ordered))
        if symmetric:
            depth = frames[0]["depth"]
            symmetric = (type(depth) is int and depth>0 and
                         all({r.get("page",1) for r in selected if r["query"]==q}==set(range(1,depth+1))
                             for q in ordered))
        lines += ["同条件取样核对通过。" if symmetric else "采样条件或入口覆盖待补，当前只展示各词的可见记录。",""]
        partitions = [(q,[r for r in selected if r["query"]==q]) for q in ordered]
        if symmetric:
            partitions.append(("全部预登记词",selected))
        for query, seq in partitions:
            unique = defaultdict(set)
            for r in seq:
                child = r.get("product")
                if child:
                    unique[child].add((r.get("eligible","pending"),r.get("group","待判")))
            check(all(len(v)==1 for v in unique.values()), f"conflicting task classification in {key}")
            eligible = {k:next(iter(v))[1] for k,v in unique.items() if next(iter(v))[0]=="include"}
            counts = Counter(eligible.values())
            lines += [f"- {query} 有 {len(seq)} 个自然位置、{len(unique)} 个可辨子款、{len(eligible)} 个本任务纳入款。"
                      + ("结构分布为 " + "、".join(f"{g} {n}" for g,n in sorted(counts.items())) + "。" if counts else "")]
            for group, count in sorted(counts.items()) or [("待判",0)]:
                group_rows.append([key, query, symmetric, len(seq),len(unique),len(eligible),group,count])
        lines += ["",str(comp.get("conclusion","待研究员根据可见样本审校。")),
                  "交易用途与满意度分别核对订单归属与同条件买家亲历。",""]
    if not tables["comparison"]:
        lines += ["待研究员预登记共同购买任务、查询词与取样条件。",""]
    export(root, "对照分母.csv", ["comparison","query","matched_frame","organic_positions","unique_children","eligible","group","count"], group_rows)
    (root / "替代专题.md").write_text("\n".join(lines), encoding="utf-8")
    return batch_totals


def sampling_result(snapshots, thresholds):
    settings = dict(candidates=30, newly_decided=10, discovery=.05, coverage=.9, known=30,
                    scale_step=.03, scale_two=.05, share_step=.02, share_two=.03)
    check(not (set(thresholds)-settings.keys()), "unknown sampling threshold")
    settings.update(thresholds)
    if len(snapshots) < 4:
        return "待补证", ["至少需要两轮起步和两轮可比扩样"]
    base, mid, last = snapshots[-3:]
    metric_names = {"price": "价格", "launch": "上架日期", "units": "销量", "revenue": "销售额"}
    issues, gaps = [], []
    if not (base["scope"]==mid["scope"]==last["scope"]):
        gaps.append("定义或时间窗口变化，需要可比基线")
    if mid["probe"]==last["probe"]:
        issues.append("两轮查的是同一入口")
    def changes(first, second, scale, share):
        for key in ("units","revenue"):
            old,new = first.get(key),second.get(key)
            if not old or new is None:
                gaps.append(f"两轮的{metric_names[key]}缺少可比较的数据，或前一轮为零，算不出变化比例")
            elif abs(new-old)/old > scale:
                issues.append(f"两轮的{metric_names[key]}变化超过本案设定的范围")
        left,right = first.get("shares",{}),second.get("shares",{})
        if not left or set(left)!=set(right):
            gaps.append("价格带与新品结构比例缺乏共同定义")
        elif any(abs(left[k]-right[k])>share for k in left):
            issues.append("结构比例发生显著变化")
    for previous, row in ((base,mid),(mid,last)):
        if (row["D"] < settings["candidates"] or row["U"] < settings["newly_decided"] or
            not row["D"] or row["N"]/row["D"] > settings["discovery"]):
            issues.append("扩样工作量或新增比例未达预登记参数")
        core = row["core"]
        known = row.get("known",{})
        for key in ("price","launch","units","revenue"):
            n=known.get(key)
            if not core or n is None or n/core < settings["coverage"] or (key in ("price","launch") and n < settings["known"]):
                gaps.append(f"查到{metric_names[key]}的款数还没有达到本案的要求")
        if row.get("high_impact") or row.get("entries_checked") is not True or row.get("subgroups_checked") is not True:
            gaps.append("仍有可能改变结论的资料、搜索途径或商品类型需要核实")
        changes(previous,row,settings["scale_step"],settings["share_step"])
    changes(base,last,settings["scale_two"],settings["share_two"])
    if not gaps and not issues:
        return "正常停手", ["连续两轮通过当前项目的数量、覆盖和结构条件"]
    status = "有限估算" if last.get("end_reason") in ("source_exhausted","budget_exhausted","key_data_unavailable") else ("待补证" if gaps else "继续扩样")
    return status, sorted(set(gaps+issues))


def reverse_keyword_coverage(root, tables, core, metadata):
    """Distinguish a successful empty result from an unobserved set."""
    links = defaultdict(lambda: defaultdict(set))
    for row in tables["product_keyword"].values():
        if row["role"] == "reverse_keyword":
            window = row.get("period"), row.get("scope")
            links[window][row["product"]].add(row["keyword"])

    reviews = defaultdict(lambda: defaultdict(set))
    for row in tables["coverage"].values():
        child = row["product"]
        if row["operation"] != "reverse_keyword" or child not in core:
            continue
        window = row.get("period"), row.get("scope")
        terms = links[window][child]
        states = reviews[window][child]
        source_status = metadata[row["_attempt"]]["status"]
        available, returned = row.get("available"), row.get("returned")
        if source_status not in ("ok", "empty", "partial"):
            continue
        if row["status"] == "complete" and terms and source_status != "empty":
            if returned is None or (type(returned) is int and returned > 0):
                states.add("nonempty")
        elif row["status"] in ("complete", "empty") and source_status in ("ok", "empty"):
            # "empty" alone can be an unavailable page. Both counts must be explicit.
            if all(type(n) is int and n == 0 for n in (available, returned)):
                states.add("conflict" if terms else "zero")

    rows, summary = [], []
    for (period, scope), by_child in reviews.items():
        window = (period, scope)
        nonempty = {c for c, states in by_child.items() if states == {"nonempty"}}
        zero = {c for c, states in by_child.items() if states == {"zero"}}
        full = len(nonempty) + len(zero)
        unknown = len(by_child) - full
        summary.append(f"- {period or '时间待确认'}，{scope or '查询范围待确认'}。"
                       f"有 {full} 款查完了这个范围内的搜索词，其中 {len(nonempty)} 款查到词，"
                       f"{len(zero)} 款由数据来源确认没有词。另有 {unknown} 款留有查询记录，结果还没核清。")
        hits = Counter(term for child in nonempty for term in links[window][child])
        for term in tables["keyword"]:
            count = hits[term]
            rows.append([period,scope,term,count,full,count/full if full else None,len(nonempty),
                         count/len(nonempty) if nonempty else None,len(zero),unknown])
    export(root, "精确词覆盖.csv",
           ["period","scope","query","covered_core","complete_core","coverage","nonempty_core",
            "coverage_nonempty","confirmed_empty_core","unresolved_core"], rows)
    return summary


def describe_monthly_sales(root, core_count, monthly):
    if not core_count:
        return ["还没有商品被选入本次销量比较。"]
    intro = [f"本次比较 {core_count} 款商品。同一商品的不同颜色或尺寸各有自己的商品编号时，每个版本算一款。"]
    if not monthly:
        return intro + ["目前没有可用于这项比较的月销量和销售额，无法估算这些商品卖了多少。"]
    intro.append("一款商品在一个月里卖了多少、卖了多少钱，只要同一个来源按同一种方法给出这两个数，就记一条。同一款连续两个月都有数据，就记两条。数据里明确写着零也算，查不到的留空。")
    children = defaultdict(set)
    with (root / "可比子款月.csv").open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            children[row["source"], row["method"]].add(row["child"])
    series = defaultdict(list)
    for row in monthly:
        series[row[0], row[1]].append(row)
    if len(series) > 1:
        intro.append("下面按数据来源和统计方法分别列出。同一款可能被多次记录，各组的数字不能直接相加。")
    for (source, method), rows in series.items():
        start, end = rows[0][2], rows[-1][2]
        start_label = f"{start[:4]} 年 {int(start[5:])} 月"
        end_label = f"{end[:4]} 年 {int(end[5:])} 月"
        period = start_label if start == end else f"{start_label}到 {end_label}"
        products = len(children[source, method])
        total = sum(row[6] for row in rows)
        if total:
            summary = (f"{period}，这 {core_count} 款里有 {products} 款至少能查到一个月的两项数据，"
                       f"共 {total} 条月销售记录。")
        else:
            summary = f"{period}，这 {core_count} 款没有一款能在同一个月查到两项数据，共 0 条月销售记录。"
        if start != end and total:
            fixed = rows[0][10]
            summary += f"其中 {fixed} 款每个月都有这两个数。" if fixed else "没有一款每个月都有这两个数。"
        intro.append(f"{summary}数据来自{source}（{method}）。")
    if any(len(rows) > 1 for rows in series.values()):
        intro.append("比较两个月的销量，要看两个月都查得到的同一批商品。如果两个月查到的商品不同，直接比较各月合计，就分不清是销量变了，还是统计的商品变了。")
    return intro


def render_reports(root, source_root, project, db):
    tables = {k: current(db,k) for k in KINDS}
    metadata = {x[0]: json.loads(x[1]) for x in db.execute("SELECT id,manifest FROM attempts ORDER BY id")}
    for m in metadata.values():
        verify(source_root, m)
    dispositions = {}
    imports = dict(db.execute("SELECT digest, attempt FROM imports"))
    for path in sorted((source_root / "reviewed").glob("*.json")):
        data = path.read_bytes()
        check(digest(data) == path.stem, "reviewed archive fingerprint mismatch")
        if path.stem in imports:
            doc = json.loads(data)
            if not doc["records"] and doc.get("review_note"):
                dispositions.setdefault(imports[path.stem], []).append(path.name)
    adopted = {r["_attempt"] for rows in tables.values() for r in rows.values()}
    reviewed = {r[0] for k in KINDS for r in db.execute(f'SELECT DISTINCT attempt FROM "{k}"')}
    usable = {i for i,m in metadata.items() if m.get("usable")=="yes" or
              (m.get("usable") not in ("yes","no") and i in reviewed and m["status"] in ("ok","partial"))}
    pending_review = [i for i, m in metadata.items() if i in usable and m["status"] in ("ok", "partial")
                      and i not in reviewed and i not in dispositions]
    export(root, "调用索引.csv", ["id","source","operation","at","status","returned","usable","adopted","next_cursor","reason","request","response",
                                   "reviewed_records","review_notes"],
           ([i,m["source"],m["operation"],m["at"],m["status"],"response" in m["sha256"],i in usable,i in adopted,
             m["next_cursor"],m["reason"],f"raw/{i}/request.json",f"raw/{i}/response" if "response" in m["sha256"] else "",
             i in reviewed, " ".join(f"reviewed/{name}" for name in dispositions.get(i, []))] for i,m in metadata.items()))
    products = tables["product"]
    core = {k for k,v in products.items() if v["decision"]=="include"}
    export(root,"证据索引.csv",["kind","key","revision","attempt","locator","raw"],
           ([kind,key,row["_revision"],row["_attempt"],row["_locator"],f"raw/{row['_attempt']}/response"]
            for kind,rows in tables.items() for key,row in rows.items()))
    dangling = []
    rel = {"product_keyword": ("product","keyword"),"product_scene":("product","scene"),"keyword_scene":("keyword","scene")}
    link_rows = []
    for kind,(left,right) in rel.items():
        for key,r in tables[kind].items():
            for field in (left,right):
                if r[field] not in tables[field]:
                    dangling.append((kind,key,field,r[field]))
            link_rows.append([kind,r[left],r[right],r["role"],r.get("period"),r.get("quote"),r["_attempt"],r["_locator"]])
    for key,r in tables["observation"].items():
        typ=r["object_type"]
        if typ!="parent" and r["object"] not in tables[typ]:
            dangling.append(("observation",key,typ,r["object"]))
    for key,r in tables["coverage"].items():
        if r["product"] not in products:
            dangling.append(("coverage",key,"product",r["product"]))
    export(root,"待核关系.csv",["kind","key","missing_kind","missing_key"],dangling)
    export(root,"商品词场景双向.csv",["relation","left","right","role","period","quote","attempt","locator"],link_rows)
    hist_fields = ["object_type","object","metric","period_kind","period","method","value","unit","currency","missing","_attempt","_locator",
                   "period_end","time_scope","source_field"]
    records = sorted(tables["observation"].values(), key=lambda r:(r["object_type"],r["object"],r["metric"],r["period"]))
    export(root,"历史观测.csv",hist_fields,([r.get(k) for k in hist_fields] for r in records))
    export(root,"逐词历史.csv",hist_fields,([r.get(k) for k in hist_fields] for r in records if r["object_type"]=="keyword"))
    export(root,"反查覆盖.csv",["child","operation","period","status","scope","attempt","locator","returned","available"],
           ([r["product"],r["operation"],r.get("period"),r["status"],r.get("scope"),r["_attempt"],r["_locator"],
             r.get("returned"),r.get("available")] for r in tables["coverage"].values()))
    monthly, season_notes = market_months(root, tables, metadata, project)
    batch = positions_and_comparisons(root, tables, project)
    counts={k:len(tables[k]) for k in KINDS}
    by_decision = defaultdict(list)
    for d in tables["decision"].values():
        by_decision[d["topic"]].append(d)
    parents={p["parent"] for p in products.values() if p.get("parent")}
    rev_totals={k:db.execute(f'SELECT count(*) FROM "{k}"').fetchone()[0] for k in KINDS}
    lines = [f"# {project['direction']}市场报告", "", f"站点 {project['site']}，金额以 {project['currency']} 计。", "",
             "## 从现有记录能看出多少销量？", "",
             "\n\n".join(describe_monthly_sales(root, len(core), monthly)), "",
             "[每款商品每个月的销售记录](可比子款月.csv) · [每个月查到多少款](逐月共同样本.csv)", ""]
    if season_notes:
        lines += [
            "## 同一批商品在这几个销售月份表现如何？", "", *season_notes, "",
            "这里一份指一个零售包装，两件装卖出一包也算一份。以上只代表查得到的这些款，若同一编号曾改款或换包装，还要核实当时卖的是什么。",
            "[逐月汇总和相对首月的变化](指定月份同款对照.csv) · [逐款数字与来源位置](指定月份同款明细.csv)", ""]
    lines += ["## 这次查了哪些资料", "", "|对象|当前数|含历史版本的行数|","|---|---:|---:|"]
    labels={"product":"商品","keyword":"精确词","scene":"使用场景","observation":"历史观测"}
    lines.extend(f"|{label}|{counts[k]}|{rev_totals[k]}|" for k,label in labels.items())
    lines += ["",f"核心子款 {len(core)} 个；全库已知独立父体 {len(parents)} 个，未知父体的子款 {sum(not p.get('parent') for p in products.values())} 个。",
              f"共 {len(metadata)} 次实际尝试，现行记录引用 {len(adopted)} 次。未解析的对象关系 {len(dangling)} 项。",
              "","|来源|尝试|有响应原件|已证有业务可用数据|现行采用|失败或被拒|空返回|部分返回|",
              "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for src in sorted({m["source"] for m in metadata.values()}):
        ms=[m for m in metadata.values() if m["source"]==src]
        nums=[len(ms),sum("response" in m["sha256"] for m in ms),sum(m["id"] in usable for m in ms),
              sum(m["id"] in adopted for m in ms),sum(m["status"] in ("failed","blocked") for m in ms),
              sum(m["status"]=="empty" for m in ms),sum(m["status"]=="partial" for m in ms)]
        lines.append("|"+"|".join(map(str,[src]+nums))+"|")
    if pending_review:
        lines.extend(["", f"有 {len(pending_review)} 次已标明可用的取数尚待审校或说明取舍。以下是调用数，待核对象须按本题条件逐个判断。",
                      *(f"- [{i}](raw/{i}/response)　{metadata[i]['source']} · {metadata[i]['operation']}" for i in pending_review)])
    lines += ["","## 每个月查到多少款、卖了多少","",
              "|来源及方法|月份|销量有值款数|销售额有值款数|两项有值款数／纳入款数|配对款销量|配对款销售额|配对款实现均价|每月均有两项的款数|",
              "|---|---|---:|---:|---:|---:|---:|---:|---:|"]
    for r in monthly:
        values = [r[0]+" "+r[1],r[2],r[4],r[5],f"{r[6]} / {r[3]}",r[7],r[8],r[9],r[10]]
        lines.append("|"+"|".join("缺" if x is None else str(x) for x in values)+"|")
    if not monthly:
        lines += ["","暂无可列出的月度数据。"]
    lines += ["","[可比子款月](可比子款月.csv) · [逐月共同样本](逐月共同样本.csv) · [同期季节](同期季节.csv) · [当地事件窗口](事件窗口.csv) · [结构品牌价格带](结构品牌价格带.csv) · [新品同月龄](新品同月龄.csv)",
              "","## 哪些问题还值得继续查？",""]
    snapshots=sorted(tables["sampling"].values(),key=lambda x:x["order"])
    state,reasons=sampling_result(snapshots,project.get("market",{}).get("thresholds",{}))
    lines += [f"按本案事先约定的抽样标准，当前判断为“{state}”。{'。'.join(reasons)}。主课题共查了 {len(batch)} 批自然搜索结果。",""]
    topic_names = dict(structure="商品有哪些类型", keywords="买家会搜哪些词", sales="这些商品卖了多少",
                       scene_purchase="买家买来用在哪里", willingness_to_pay="买家愿意花多少钱")
    status_names = {"continue": "还要继续查", "pending": "还缺证据", "limited": "只能粗略判断", "closed": "这项调查先告一段落"}
    for topic in list(CHECK_TOPICS)+sorted(set(by_decision)-set(CHECK_TOPICS)):
        label = topic_names.get(topic, topic)
        reviews=by_decision.get(topic,[])
        if not reviews:
            lines.append(f"- {label}？这一项还没有研究结论。")
        for r in reviews:
            status = status_names.get(r["status"], r["status"])
            lines.append(f"- {label}？{status}。本次查到的范围为 {r['denominator']}。{r['reason']}。还缺 {r['gap']}。下一步可查 {r['next']}。[查看研究记录](raw/{r['_attempt']}/response)")
    lines += ["","## 关键词、商品与场景",""]
    cov=Counter(r["status"] for r in tables["coverage"].values())
    lines.extend(f"- 反查 {state} 有 {number} 个子款与窗口的覆盖记录。"
                 for state,number in sorted(cov.items()))
    roles=Counter((r["role"] for r in tables["product_scene"].values()))
    lines.extend(f"- {role} 有 {number} 条商品与场景的证据关系。" for role,number in sorted(roles.items()))
    lines.extend(reverse_keyword_coverage(root, tables, core, metadata))
    lines += ["","[同窗精确词覆盖](精确词覆盖.csv) · [逐批发现](逐批发现.csv) · [替代专题](替代专题.md) · [反查覆盖](反查覆盖.csv) · [逐词历史](逐词历史.csv) · [商品、词与场景双向关系](商品词场景双向.csv) · [调用索引](调用索引.csv) · [逐条证据](证据索引.csv)"]
    (root/"市场报告.md").write_text("\n".join(lines)+"\n",encoding="utf-8")
    summary=dict(counts=counts, revisions=rev_totals, attempts=len(metadata), core_children=len(core),
                 known_parents=len(parents), unresolved_links=len(dangling), sampling=state,
                 pending_review_attempts=pending_review)
    write_atomic(root/"市场核验.json", (packed(summary)+"\n").encode())
    return summary


def report(root, project, db):
    # Finish all calculations before publishing new outputs to a shared case directory.
    with tempfile.TemporaryDirectory(prefix=".report-", dir=root) as scratch:
        stage = Path(scratch)
        result = render_reports(stage, root, project, db)
        pending = root / ".report-pending"
        write_atomic(pending, b"Regenerate report to finish publishing.\n")
        for path in sorted(stage.iterdir()):
            os.replace(path, root / path.name)
        pending.unlink()
    return result


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    modes=parser.add_subparsers(dest="mode",required=True)
    for name in ("init","capture","parse","import","report"):
        cmd=modes.add_parser(name)
        cmd.add_argument("--project",type=Path,required=True)
        if name=="capture":
            for opt in ("attempt","source","operation","request"):
                cmd.add_argument("--"+opt,required=True)
            cmd.add_argument("--status",choices=STATUSES,required=True)
            cmd.add_argument("--usable",choices=("yes","no","unknown"),default="unknown")
            for opt in ("raw","reason","next-cursor","at"):
                cmd.add_argument("--"+opt)
        if name=="import":
            cmd.add_argument("--input",type=Path,required=True)
        if name=="parse":
            cmd.add_argument("--attempt", required=True)
            cmd.add_argument("--output", type=Path, required=True, help="new review draft inside the case and outside its market archive")
    args=parser.parse_args(argv)
    project=load(args.project/"project.json")
    for key in ("site","direction","currency"):
        check(isinstance(project.get(key),str) and project[key], "project.json requires "+key)
    root=args.project/"market"
    for name in ("raw","reviewed"):
        (root/name).mkdir(parents=True, exist_ok=True)
    with (root/".market.lock").open("a") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        db=sqlite3.connect(root/"market.sqlite")
        try:
            with db:
                schema(db)
                replay(root,db,project)
                if args.mode=="capture":
                    result=capture(root,project,db,args)
                elif args.mode=="parse":
                    from market_sources import parse_attempt, unpack
                    check(SAFE_ID.fullmatch(args.attempt), "invalid attempt ID")
                    directory = root / "raw" / args.attempt
                    manifest = load(directory / "manifest.json")
                    verify(root, manifest)
                    check(manifest["status"] in ("ok","partial","empty"), "failed attempt has no usable response")
                    output = args.output.resolve()
                    check(output.is_relative_to(args.project.resolve()), "put the draft inside this project")
                    check(not output.is_relative_to(root.resolve()), "put the draft outside market/ to preserve the archive")
                    doc = parse_attempt(project, manifest, load(directory / "request.json"),
                                        unpack((directory / "response").read_bytes()), db, root/"reviewed")
                    with output.open("x", encoding="utf-8") as dest:
                        json.dump(doc, dest, ensure_ascii=False, indent=2, allow_nan=False)
                        dest.write("\n")
                    result = dict(attempt=args.attempt, records=len(doc["records"]), output=str(output))
                    if doc.get("note"):
                        result["note"] = doc["note"]
                elif args.mode=="import":
                    doc=load(args.input)
                    data=(packed(doc)+"\n").encode()
                    fingerprint=digest(data)
                    import_rows(root,db,doc,fingerprint)
                    if not (root/"reviewed"/(fingerprint+".json")).exists():
                        write_atomic(root/"reviewed"/(fingerprint+".json"),data)
                    result=dict(attempt=doc["attempt"],records=len(doc["records"]),archive=fingerprint)
                elif args.mode=="report":
                    result=report(root,project,db)
                else:
                    result=dict(database=str(root/"market.sqlite"))
        finally:
            db.close()
    print(packed(result))


if __name__=="__main__":
    try:
        main()
    except (ValueError, KeyError, TypeError, IndexError, OSError, sqlite3.Error) as exc:
        sys.exit(f"market: {exc}")
