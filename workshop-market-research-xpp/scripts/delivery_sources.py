"""Project one source field per approved child, retaining every direct search hit."""
import argparse
from collections import defaultdict
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3


def month_text(value):
    if value and re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", value):
        return f"{value[:4]}年{int(value[5:])}月"
    return "目标年月待核"


def missed(scopes):
    """Never count scheduled or incomplete batches as full rechecks."""
    complete = [(n, month) for n, month, done in scopes if done and month]
    if not complete:
        return "复查范围待核"
    months = {m for _, m in complete}
    if len(months) == 1 and [n for n, _ in complete] == list(range(1, len(complete)+1)):
        count = {1: "一", 2: "两"}.get(len(complete), str(len(complete)))
        return f"{month_text(complete[0][1])}{count}轮未命中"
    return "、".join(f"{month_text(m)}第{n}轮" for n, m in complete) + "未命中"


def summarize(hits, original, scopes):
    if not hits:
        return original + " · " + missed(scopes) if original else "来源待核"
    # A later organic observation cannot displace an earlier ad-only hit.
    first = min(hits, key=lambda h: (h["round"], h["rank"] is None, h["rank"],
                                     h["word_key"], h["rank_date"] or "", h["row_no"]))
    n = first["round"]
    title = original or "Workshop"
    tool = first.get("tool") or "工具待核"
    month = month_text(first["month"])
    word = first["keyword"] or "命中词待核"
    rank = f"自然位{first['rank']}" if first["rank"] else "自然位未记录"
    prefix = f"{title} · {tool} · {month} · 第{n}轮"
    action = "复查命中" if original else " · " + first["origin"]
    return f"{prefix}{action} {word} · {rank}"


def project(db, legacy, tools=None):
    """Read the Workshop monthly-search ledger. No writes or external calls."""
    db.row_factory = sqlite3.Row
    site = db.execute("SELECT site FROM round_study").fetchone()["site"]
    originals = {}
    for row in legacy:
        asin = row["asin"]
        if row["site"] != site or asin in originals or not row["original"].strip():
            raise ValueError("legacy rows require matching site, unique child and verified original source")
        originals[asin] = row["original"]
    approved = {r["asin"] for r in db.execute("""
        SELECT j.asin FROM round_judgment j JOIN round_product p USING(site,asin)
        WHERE j.site=? AND j.round=p.first_round AND j.label='include'
          AND j.revision=(SELECT max(revision) FROM round_judgment
                          WHERE site=j.site AND asin=j.asin AND round=j.round)
    """, (site,))}
    batches = defaultdict(list)
    calls = {}
    for row in db.execute("""
        SELECT w.round,w.word_key,w.hits,w.sample,b.month,c.id,c.request,c.state,c.raw_hash,c.queried_on
        FROM round_word w JOIN round_batch b USING(round)
        LEFT JOIN round_search s USING(round,word_key)
        LEFT JOIN round_call c ON c.id=s.call_id AND c.operation='search'
        ORDER BY w.round,w.word_key
    """):
        n, key = row["round"], row["word_key"]
        saved = row["state"] == "saved" and bool(row["raw_hash"])
        if not saved:
            batches[n].append(None)
            continue
        request = json.loads(row["request"])
        month = row["month"]
        if request.get("start_month") != month or request.get("end_month") != month:
            month = None
        word = request.get("keyword")
        if request.get("country") != site or not word or " ".join(word.split()).casefold() != key:
            raise ValueError("search request does not match recorded site or keyword")
        batches[n].append(month)
        origin = "反查扩词" if row["hits"] and row["sample"] else "起始词" if n == 1 else "词源待核"
        # Native round_search stores only Xiyou monthly searches. Imported adapters supply a per-call map.
        tool = "西柚" if tools is None else tools.get(row["id"])
        calls[n, key] = dict(month=month, keyword=word, origin=origin, tool=tool, call_id=row["id"],
                             raw_hash=row["raw_hash"], queried_on=row["queried_on"])
    scopes = [(n, months[0], all(months) and len(set(months)) == 1)
              for n, months in batches.items() if any(months)]
    hits = defaultdict(list)
    for row in db.execute("""
        SELECT h.asin,h.round,h.word_key,h.row_no,r.rank,r.rank_date FROM round_hit h
        LEFT JOIN round_rank r USING(round,word_key,row_no) WHERE h.site=?
        ORDER BY h.round,h.word_key,h.row_no,r.rank_no
    """, (site,)):
        evidence = calls[row["round"], row["word_key"]]
        hits[row["asin"]].append({**row, **evidence})
    return [{"site": site, "asin": asin, "approved": asin in approved,
             "original": originals.get(asin), "asin_source": summarize(hits[asin], originals.get(asin), scopes),
             "details": hits[asin]} for asin in sorted(approved | originals.keys())]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--legacy", type=Path, help="JSON list of site, asin and original")
    parser.add_argument("--tools", type=Path, help="Verified JSON mapping from search call IDs to tool names")
    args = parser.parse_args()
    db = (args.project / "market/market.sqlite").resolve()
    legacy = json.loads(args.legacy.read_text(encoding="utf-8")) if args.legacy else []
    tools = json.loads(args.tools.read_text(encoding="utf-8")) if args.tools else None
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as connection:
        connection.execute("BEGIN")
        print(json.dumps(project(connection, legacy, tools), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
