"""Collect shared first-review facts for the Markdown, web and printed covers."""
import hashlib
import json
from pathlib import Path
import sys
from urllib.parse import quote

SUITE = Path(__file__).resolve().parents[2]
for skill in ("workshop-product-concepts-xpp", "workshop-product-economics-xpp", "workshop-product-development-xpp"):
    sys.path.insert(0, str(SUITE / skill / "scripts"))

from case import link
from economics import review_facts
from reviewed_candidates import cover_note


def collect_economics(root, currency):
    try:
        return review_facts(root, currency)
    except (KeyError, OSError, TypeError, ValueError):
        return {}


def candidate_summary(candidate, reviewed, economics):
    ident = candidate["id"]
    content = json.dumps(candidate, ensure_ascii=False, sort_keys=True).encode("utf-8")
    revision = candidate.get("revision") or hashlib.sha256(content).hexdigest()[:12]
    scenario_facts = economics.get(ident, {})
    estimate = candidate.get("cash") if ident not in economics else None
    funding_gap = f"候选资金记录待对账　{estimate}" if estimate else "首批与下一整批资金待核"
    if reviewed is None:
        basis = candidate.get("support") or "主要支持待核"
        counter = candidate.get("counter") or "最强反例待核"
        counter_wiki = None
    else:
        result = reviewed[ident]
        basis = cover_note(result)
        counter = "从候选对照查相关审定与原件"
        counter_wiki = None
        if result["rows"] and not result["gaps"]:
            _, entry = result["rows"][0]
            counter = entry["counterexample"]
            counter_wiki = (f"{entry['id']} · 审定及反例原件",
                            "../维基百科/index.html#" + quote(entry["id"], safe=""))
    test = candidate.get("next_check") or "下一项待证"
    change = candidate.get("change") or "正反结果如何改变选择待核"
    return {
        "identity": f"{ident} · 版本 {revision}",
        "offering": f"{candidate.get('task') or '购买任务待核'} · {candidate.get('unit') or '销售单位待核'}",
        "buyer": " · ".join(f"{label} {candidate.get(key) or '待核'}" for key, label in
                           (("buyer", "购买者"), ("user", "使用者"), ("beneficiary", "受益者"))),
        "price": f"价格 {candidate.get('price') or '待核'} · 替代 {candidate.get('alternative') or '待核'}",
        "scope": scenario_facts.get("scope", "可比父体与有效／计划款月待核"),
        "gross": scenario_facts.get("gross", "竞品毛利区间待核"),
        "basis": basis,
        "counter": counter,
        "counter_wiki": counter_wiki,
        "check": f"{test}　{change}",
        "funding": scenario_facts.get("funding", []),
        "funding_gap": funding_gap,
        "anchor": "candidate-" + hashlib.sha256(ident.encode("utf-8")).hexdigest()[:12],
    }


def comparison_link(facts):
    return link("本候选的完整对照", "候选对照.md#" + facts["anchor"])


def funding_lines(facts):
    return [" · ".join(row[key] for key in ("name", "profit", "batches", "low_point"))
            for row in facts["funding"]] or ["自营首年利润待核 · " + facts["funding_gap"]]
