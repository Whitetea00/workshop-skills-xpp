"""核对研究员交给主编的互联网原件、原始出处与每条主张的适用边界。"""
import argparse
import importlib
import json
from pathlib import Path
import sys


SUITE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(SUITE))
consumer = importlib.import_module("workshop-consumer-research-xpp.scripts.consumer")


def check_packet(root, packet):
    qid = consumer.required_text(packet, "question_id")
    channel = packet.get("channel")
    consumer.require(channel in ("web", "rufus"), "channel 应为 web 或 rufus")
    queries = packet.get("queries")
    consumer.require(isinstance(queries, list) and queries, "缺实际查找记录")
    for attempt in queries:
        for key in ("query", "purpose", "outcome"):
            consumer.required_text(attempt, key)
        if "source_channel" in attempt:
            consumer.required_text(attempt, "source_channel")
    raw_evidence = packet.get("evidence")
    evidence = consumer.ids(raw_evidence)
    claims = consumer.ids(packet.get("claims"))
    consumer.require(claims, "缺逐项判断；无结果也应写明具体缺口")

    index_path = root / "consumer/research.json"
    index = consumer.read(index_path) if index_path.is_file() else {}
    round_ids = set()
    assistant_claims = set()
    for row in evidence.values():
        check = row.get("verification")
        consumer.require(isinstance(check, dict), "证据需要 verification")
        round_ids.update(consumer.string_list(check, "rounds"))
    for claim in claims.values():
        if channel == "rufus":
            assistant_claims.add(consumer.required_text(claim, "assistant_claim"))
    session_sources = {}
    if round_ids or assistant_claims:
        # Only validate sessions referenced in the packet, and any replaced original.
        session_ids = {ref.rsplit("-", 1)[0] for ref in round_ids | assistant_claims}
        sessions = consumer.ids(index.get("sessions", []))
        consumer.require(session_ids <= sessions.keys(), "先登记所引用的购物助手场次")
        pending = list(session_ids)
        while pending:
            previous = sessions[pending.pop()].get("replaces")
            if previous and previous not in session_ids:
                consumer.require(previous in sessions, "缺被替代的场次")
                pending.append(previous)
                session_ids.add(previous)
        excerpt = {"site": index.get("site") or consumer.read(root / "project.json")["site"],
                   "sessions": [row for sid, row in sessions.items() if sid in session_ids]}
        _, _, session_sources, _ = consumer.load_case(root, research_input=excerpt)
    available_rounds = {sid for sid, row in session_sources.items() if row["kind"] == "购物助手回合"}
    for ref in assistant_claims:
        consumer.require(ref in session_sources and session_sources[ref]["kind"] == "单场主张",
                         "缺已登记的助手原始主张 " + ref)

    locations = {}
    for key, row in evidence.items():
        for field in ("kind", "title", "text", "locator", "origin_id", "origin_basis"):
            consumer.required_text(row, field)
        path, locator = consumer.source_location(root, row)
        consumer.check_verification(key, row["verification"], available_rounds, session_sources)
        if row.get("quote") is not None:
            consumer.check_quote(row, path)
        points = [("local", str(path), locator)]
        if row["verification"]["url"]:
            points.append(("web", row["verification"]["url"], locator))
        for point in points:
            old = locations.setdefault(point, row["origin_id"])
            consumer.require(old == row["origin_id"], key + " 同一原件位置登记了两个 origin_id")
    cited = set()
    result = {}
    for key, claim in claims.items():
        for field in ("statement", "scope", "crosscheck", "next_check"):
            consumer.required_text(claim, field)
        main = consumer.string_list(claim, "sources")
        counter = consumer.string_list(claim, "counter_sources")
        cited.update(main + counter)
        consumer.require(set(main + counter) <= evidence.keys(), key + " 引用了未归档的证据")
        support = {evidence[sid]["origin_id"] for sid in main}
        opposing = {evidence[sid]["origin_id"] for sid in counter}
        verdict = claim.get("verdict")
        consumer.require(verdict in ("supported", "qualified", "disputed", "open"), "未知研究员审校状态")
        if verdict in ("supported", "qualified"):
            consumer.require(support, key + " 采纳主张需关联到原件")
        if verdict == "disputed":
            consumer.require(support and opposing and support.isdisjoint(opposing),
                             key + " 独立来源分歧需要可区分的正反原件；同一原件内部矛盾可登记 open")
        if channel == "rufus":
            ai = session_sources[claim["assistant_claim"]]
            if verdict in ("supported", "qualified"):
                consumer.require(ai["usable"], key + " 不能重新采纳已排除的助手主张")
            for ref in main + counter:
                consumer.require(ai["related"] in evidence[ref]["verification"]["rounds"],
                                 ref + " 应登记引发此核对的实际轮次")
        result[key] = {"verdict": verdict, "support_origins": sorted(support),
                       "counter_origins": sorted(opposing)}
    consumer.require(cited == evidence.keys(), "本包有未归属的证据")
    return {"question_id": qid, "channel": channel, "claims": result}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--packet", required=True, type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(check_packet(args.project.resolve(), consumer.read(args.packet)),
                         ensure_ascii=False, indent=2))
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.exit(1, str(exc) + "\n")


if __name__ == "__main__":
    main()
