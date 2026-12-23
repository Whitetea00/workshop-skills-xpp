"""Check the inputs and tables that support a full first-review handoff."""
import csv
import filecmp
import json
import shutil
import subprocess
import sys
import sqlite3
import tempfile
from contextlib import closing
from itertools import zip_longest
from pathlib import Path

from case import OUTPUTS, QUESTIONS, STAGES, SUITE

for member in ("workshop-market-research-xpp", "workshop-consumer-research-xpp", "workshop-product-economics-xpp", "workshop-product-concepts-xpp"):
    sys.path.insert(0, str(SUITE / member / "scripts"))

from reviewed_candidates import resolve_candidates
import consumer
import editor
import economics
import market
from market_rounds import Study, has_study


def compare_output(actual, expected):
    return actual.is_file() and filecmp.cmp(actual, expected, shallow=False)


def market_gaps(root, brief):
    folder = root / "market"
    database = folder / "market.sqlite"
    receipt = folder / "市场核验.json"
    problems = []
    round_study = has_study(root)
    if round_study:
        with Study(root, read_only=True) as study:
            integrity = study.verify()
        problems.extend(f"逐轮市场原件或数据库待核：{error}" for error in integrity["errors"])
    if not database.is_file() or not receipt.is_file():
        missing = ("整案首评需要有原件和审校的市场四表与市场核验.json。"
                   if round_study else "需要市场数据库与市场核验.json。")
        return problems + [missing]
    project = market.load(root / "project.json")
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db, closing(sqlite3.connect(":memory:")) as rebuilt:
        market.schema(rebuilt)
        market.replay(folder, rebuilt, project)
        attempts = dict(rebuilt.execute("SELECT id, manifest FROM attempts"))
        if not attempts or attempts != dict(db.execute("SELECT id, manifest FROM attempts")):
            return problems + ["market/raw 的采集原件与当前数据库登记的调用不一致或为空。"]
        imports = dict(rebuilt.execute("SELECT digest, attempt FROM imports"))
        if not imports or imports != dict(db.execute("SELECT digest, attempt FROM imports")):
            return problems + ["market/reviewed 中用来重建四表的审校记录有缺失或变动。"]
        for kind in market.KINDS:
            rows = f'SELECT * FROM "{kind}" ORDER BY key, revision'
            if any(left != right for left, right in zip_longest(db.execute(rows), rebuilt.execute(rows))):
                problems.append(f"数据库中的 {kind} 记录与市场审校原件重建的内容不一致。")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            result = market.render_reports(out, folder, project, rebuilt)
            for expected in sorted(out.iterdir()):
                if (expected.name in ("指定月份同款对照.csv", "指定月份同款明细.csv")
                        and not (folder / expected.name).exists() and not project.get("market", {}).get("season_comparisons")):
                    continue
                if not compare_output(folder / expected.name, expected):
                    problems.append(f"{expected.name} 与当前原件、数据库和研究设置不一致，请重新生成市场报告。")
    if result["unresolved_links"]:
        problems.append(f"市场表中有 {result['unresolved_links']} 个关联找不到对应的商品、词或场景。")
    if result["pending_review_attempts"]:
        ids = "、".join(result["pending_review_attempts"])
        problems.append(f"可用市场原件待审：{ids}。请审校入库，或留存整批不采用的理由。")
    tables = {"product":"商品", "keyword":"关键词", "scene":"使用场景", "observation":"历史观测"}
    if not any(result["counts"][key] for key in tables):
        problems.append("四张市场表都没有业务记录。")
    declared = brief.get("market_table_gaps", {})
    if not isinstance(declared, dict):
        return problems + ["market_table_gaps 需要按缺数的表名分别写明原因和出处。"]
    sources = {item["id"] for item in brief.get("evidence", [])}
    for key, label in tables.items():
        if result["counts"][key]:
            continue
        note = declared.get(key, {})
        if not isinstance(note, dict):
            problems.append(f"{label}表的缺数说明需要填写 reason 和 evidence。")
            continue
        refs = note.get("evidence", [])
        if not (isinstance(note.get("reason"), str) and note["reason"].strip()
                and isinstance(refs, list) and refs and all(ref in sources for ref in refs)):
            problems.append(f"{label}表没有记录，须说明缺数原因并提供已登记的依据。")
    return problems


def consumer_gaps(root, agreed_requirements):
    if not (root / "consumer/research.json").is_file():
        return ["缺少 consumer/research.json，旧报告和旧场次不能代替当前输入。"]
    raw, sessions, sources, entries = consumer.load_case(root)
    if not any(entry.get("sources") or entry.get("counter_sources") for entry in entries.values()):
        return ["consumer/research.json 中还没有能追到原件的研究条目。"]
    expected = consumer.session_receipt(raw, sessions)
    receipt = root / "consumer/访谈回执.json"
    if not receipt.is_file() or expected != consumer.read(receipt):
        return ["当前会话原件、研究要求与访谈回执不一致，请重新生成消费者报告。"]
    if expected["requirements"] and not expected["requirements"]["met"]:
        return ["本案约定的独立购物助手场次或有效轮数尚未达到。"]
    if agreed_requirements is not None:
        agreed = consumer.session_receipt({"requirements": agreed_requirements}, sessions)
        if not agreed["requirements"]["met"]:
            return ["当前会话没有达到 brief.json 中约定的独立场数或有效轮数。"]
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp)
        consumer.render(root, out, raw, sessions, sources, entries)
        return [f"{name} 与当前条目、来源或原始问答不一致，请重新生成消费者报告。"
                for name in ("消费者需求报告.md",)
                if not compare_output(root / "consumer" / name, out / name)]


def economics_gaps(root, candidates):
    folder = root / "economics"
    source = folder / "input.json"
    if not source.is_file():
        return ["缺少 economics/input.json，请恢复候选的经营假设。"]
    data = json.loads(source.read_text(encoding="utf-8"))
    profiles = data.get("profiles") if isinstance(data, dict) else None
    if not profiles:
        return ["economics/input.json 尚未登记任何候选的测算。"]
    missing = set(candidates) - {p["id"] for p in profiles}
    problems = [f"经营输入缺少评审候选 {name}。" for name in sorted(missing)]
    handoff, changed = economics.pack_handoff(root, profiles)
    problems.extend(changed)
    receipt = folder / economics.PACK_RECEIPT
    if handoff is not None and not changed and (not receipt.is_file() or json.loads(receipt.read_text(encoding="utf-8")) != handoff):
        problems.append("缺少当前候选的销售包交接记录，请用 Workshop 经营成员生成。")
    for profile in profiles:
        if not any(row.get("evidence") for row in profile.get("competitors", [])):
            problems.append(f"候选 {profile['id']} 尚未登记有来源的竞品月份。")
        if not profile.get("scenarios"):
            problems.append(f"候选 {profile['id']} 尚未登记自营情景。")
    if problems:
        return problems
    # Replay the calculator. Alternative dates and their results appear only in the report.
    with tempfile.TemporaryDirectory() as tmp:
        check_project = Path(tmp)
        (check_project / "economics").mkdir()
        shutil.copyfile(root / "project.json", check_project / "project.json")
        shutil.copyfile(source, check_project / "economics/input.json")
        trial_gaps = []
        economics.generate(check_project, trial_gaps=trial_gaps)
        base_gaps = set()
        for g in trial_gaps:
            if g["kind"] == "base":
                base_gaps.add((g["profile"], g["scenario"]))
                problems.append(f"候选 {g['profile']} 的主情景“{g['scenario']}”还缺仓储费依据（{g['reason']}）。")
            else:
                problems.append(f"候选 {g['profile']} 的自营情景“{g['scenario']}”有一项试点没有结果：{g['trial']}（{g['reason']}）。")
        for name in ("竞品月毛利.csv", "自营首年.csv", "自营现金事件.csv", "两套测算.md"):
            actual = folder / name
            expected = check_project / "economics" / name
            if not compare_output(actual, expected):
                problems.append(f"{name} 与当前经营输入重算的结果不一致。")
        with (check_project / "economics/自营首年.csv").open(encoding="utf-8-sig", newline="") as f:
            gaps = {(row["profile"], row["scenario"], row["status"]) for row in csv.DictReader(f)
                    if row["status"].startswith("资料不足")}
        problems.extend(f"候选 {profile} 的自营情景“{scenario}”还不能测算（{reason}）。"
                        for profile, scenario, reason in sorted(gaps) if (profile, scenario) not in base_gaps)
    return problems


def stage_gaps(root, candidates, brief):
    issues = []
    for stage, check, args in (("市场", market_gaps, (root, brief)), ("消费者", consumer_gaps, (root, brief.get("consumer_requirements"))),
                               ("经营", economics_gaps, (root, candidates))):
        try:
            issues.extend(f"{stage}：{message}" for message in check(*args))
        except (KeyError, TypeError, ValueError, OSError, sqlite3.Error) as exc:
            issues.append(f"{stage}输入或产物无法复核：{exc}")
    return issues


def gaps(root,brief,cs,receipts):
    result=[]
    for field in ("include","exclude","pending","unit"):
        if not brief.get("definition",{}).get(field): result.append(f"研究定义待填 {field}")
    if not brief.get("workflow_authorization"): result.append("流程验证授权待登记")
    if not cs: result.append("尚无可比较候选或有依据的全体排除记录")
    for rule in brief["opportunity"]:
        if not rule.get("evidence") and not rule.get("gap"): result.append(f"初筛缺证据或缺口：{rule['rule']}")
    for c in cs.values():
        for field in ("buyer","user","task","unit","features","tradeoff","price","comparable","counter","next_check","change","evidence","counter_evidence"):
            if not c.get(field): result.append(f"{c['id']} 画像待补 {field}")
    try:
        reviewed = resolve_candidates(root, cs)
        if reviewed is not None:
            topics = editor.snapshot(editor.read_log(root))
            for key, result_for_candidate in reviewed.items():
                result.extend(f"{key}：{issue}" for issue in result_for_candidate["gaps"])
                for _, entry in result_for_candidate["rows"]:
                    if entry["id"] not in topics:
                        result.append(f"{key} 引用的 {entry['id']} 缺主编工作记录，请接续该题并登记下一步。")
                for field in ("beneficiary", "buy_trigger", "alternative", "marketing_proof"):
                    if not cs[key].get(field):
                        result.append(f"{key} 目标买家或营销假设待补 {field}")
    except (ValueError, TypeError, KeyError, OSError) as exc:
        result.append(f"独立审定未通过核验：{exc}")
    for stage in STAGES:
        r=receipts.get(stage)
        if not r or r["status"] in ("未执行","待认证") or not r.get("evidence"):
            result.append(f"{stage} 缺可复核的阶段回执")
    result.extend(stage_gaps(root, cs, brief))
    for member, script, label in (
        ("workshop-wiki-xpp", "wiki.py", "维基百科/index.html"),
        ("workshop-product-concepts-xpp", "concepts.py", "candidates/候选画像.md")
    ):
        check = subprocess.run([sys.executable, str(SUITE / member / "scripts" / script),
                                "--project", str(root), "--check"], capture_output=True, text=True)
        if check.returncode:
            detail = (check.stderr.strip() or check.stdout.strip() or "缺少当前产物")
            result.append(f"{label} 待核对。{detail}")
    for label,path in OUTPUTS.items():
        if not (root/path).is_file(): result.append(f"待生成{label}")
    for q in range(1,len(QUESTIONS)+1):
        if not any(r.get("number")==q for r in brief["questions"]): result.append(f"第 {q} 问待备答")
    return result
