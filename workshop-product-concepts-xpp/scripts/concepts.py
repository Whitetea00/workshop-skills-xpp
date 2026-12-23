"""Render candidate profiles from brief.json without running other research stages."""
import argparse
from pathlib import Path
import sys

SUITE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(SUITE / "workshop-product-development-xpp/scripts"))
from case import evidence, getrefs, read, unique, write
from reviewed_candidates import handoff_lines, resolve_candidates


FIELDS = (
    ("buyer", "谁购买"), ("user", "谁使用"), ("task", "在哪个场景做什么"),
    ("unit", "一个销售包里的件数与配件"), ("features", "规格与保留特征"),
    ("tradeoff", "舍弃什么"), ("price", "价格及其口径"), ("comparable", "可比子款、父体与可算月份"),
    ("cash", "首批和再补一批要垫多少钱"), ("support", "支持这个候选的判断"),
    ("counter", "最强反例"), ("gap", "还缺哪些原件"), ("next_check", "优先验证什么"),
    ("change", "什么结果会改变选择"),
)
BUYER_FIELDS = (
    ("beneficiary", "谁从中受益"), ("buy_trigger", "什么促成购买"),
    ("alternative", "还会选什么或为何放弃"), ("marketing_proof", "购前怎样证明价值，待验证的表达"),
)
VALIDATION_FIELDS = (
    ("comparison_scope", "可比条件与纳排依据"), ("usage_test", "同条件使用验证"),
    ("choice_test", "明示价格与替代的选择验证"),
)


def content(root):
    brief = read(root / "brief.json")
    candidates = unique(brief["candidates"], "候选")
    reviewed = resolve_candidates(root, candidates)
    refs = evidence(root, brief, root / "candidates", require_file=False)
    lines = ["# 候选画像", "", "项目销售单位　" + (brief.get("definition", {}).get("unit") or "待核")]
    if not candidates:
        lines.extend(["", "候选待定。先核实目标买家、使用场景、销售包装和一个足以改变选择的反例。"])
    for key, candidate in candidates.items():
        lines.extend(["", f"## {key}　{candidate['name']}", ""])
        if candidate.get("revision"):
            lines.append(f"- 候选版本　{candidate['revision']}")
        for field, label in FIELDS:
            lines.append(f"- {label}　{candidate.get(field) or '待核'}")
        for field, label in BUYER_FIELDS:
            if reviewed is not None or candidate.get(field):
                lines.append(f"- {label}　{candidate.get(field) or '待核'}")
        for field, label in VALIDATION_FIELDS:
            if candidate.get(field):
                lines.append(f"- {label}　{candidate[field]}")
        if reviewed is not None:
            lines.extend(["", "### 本候选引用的独立审定", "", *handoff_lines(reviewed[key])])
        lines.extend(["", "支持依据　" + getrefs(candidate.get("evidence", []), refs),
                      "", "反例依据　" + getrefs(candidate.get("counter_evidence", []), refs)])
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    root = args.project.expanduser().resolve()
    target = root / "candidates/候选画像.md"
    expected = content(root)
    if args.check:
        if not target.is_file() or target.read_text(encoding="utf-8") != expected:
            sys.exit("候选画像与当前 brief.json 不一致，请用候选成员重新生成。")
    else:
        write(target, expected)
        print(target)


if __name__ == "__main__":
    try:
        main()
    except (KeyError, OSError, ValueError) as error:
        sys.exit(str(error))
