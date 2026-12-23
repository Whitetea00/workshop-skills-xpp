"""Read the same adjudicated claim revisions used by the Wiki and the meeting pack."""
from pathlib import Path
import sys
from urllib.parse import quote

SUITE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(SUITE / "workshop-research-review-xpp/scripts"))
from adjudication import load_edition


def resolve_candidates(root, candidates):
    edition = load_edition(root)
    if edition is None:
        return None
    entries = {entry["id"]: entry for entry in edition["entries"]}
    results = {}
    for key, candidate in candidates.items():
        rows, gaps, seen = [], [], set()
        refs = candidate.get("review_refs") or []
        if not isinstance(refs, list) or not refs:
            gaps.append("尚未关联与本候选有关的审定条目。")
            refs = []
        for ref in refs:
            if not isinstance(ref, dict):
                gaps.append("审定引用需要题号、题目版本及用途。")
                continue
            qid = ref.get("id")
            use = ref.get("use")
            if not isinstance(qid, str) or not isinstance(use, str) or use not in ("使用效果", "产品事实", "购买选择", "待验证"):
                gaps.append("审定引用的题号或用途无效。")
                continue
            if (qid, use) in seen:
                gaps.append(f"{qid} 的同一用途重复登记。")
                continue
            seen.add((qid, use))
            entry = entries.get(qid)
            if entry is None:
                reason = edition["withheld"].get(qid, "没有可用审定")
                gaps.append(f"{qid} 当前{reason}，请核对对应设计、营销及成本假设。")
            elif ref.get("review_version") != entry["review_version"]:
                gaps.append(f"{qid} 审定版本已改变，请重读结论并重新确认候选。")
            elif use not in entry["allowed_uses"]:
                gaps.append(f"{qid} 不能作为「{use}」依据，可登记为待验证或补交对应证据。")
            else:
                rows.append((use, entry))
        results[key] = {"rows": rows, "gaps": gaps}
    return results


def handoff_lines(result):
    rows = []
    for use, entry in result["rows"]:
        qid = entry["id"]
        href = "../维基百科/index.html#" + quote(qid, safe="")
        rows.extend([f"- [{qid}　{entry['question']}]({href})　{entry['review_state']} · {use} · 题目版本 {entry['review_version'][:12]}",
                     f"  {entry['answer']}　适用条件　{entry['conditions']}",
                     f"  反例或限制　{entry['counterexample']}　下一步　{entry['next_check']}"])
    rows.extend("- 待重核　" + gap for gap in result["gaps"])
    return rows


def cover_note(result):
    if result["gaps"]:
        return "候选需重新核对　" + " ".join(result["gaps"])
    if not result["rows"]:
        return "尚无可用的审定依据。"
    use, entry = result["rows"][0]
    return f"{entry['id']} · {entry['review_state']} · {use}　{entry['answer']}　适用条件　{entry['conditions']}"
