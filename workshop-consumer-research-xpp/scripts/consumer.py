#!/usr/bin/env python3
"""从项目内已审材料生成消费者报告和访谈回执。"""
import argparse
from datetime import date
from functools import lru_cache
import hashlib
import importlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from urllib.parse import quote, urlsplit


REVIEW_STATUSES = ("有独立证据支持", "附条件采用", "证据冲突", "待实测")
FULL_REQUIREMENTS = {"min_new_sessions": 8, "min_valid_per_session": 5}
COVERAGE_STAGES = {
    "explore": ("开放探索", 2),
    "contrast": ("对照选择与解释", 1),
    "expand": ("再发散找解法", 1),
    "challenge": ("用反例检验", 1),
}


@lru_cache(maxsize=1)
def shopping_tools():
    skills = Path(__file__).resolve().parents[2]
    scripts = skills / "workshop-shopping-assistant-xpp" / "scripts"
    if not all((scripts / name).is_file() for name in ("state.py", "validate_report.py")):
        raise ValueError("项目登记了购物助手对话，请并列安装 workshop-shopping-assistant-xpp。")
    sys.path.insert(0, str(skills))
    try:
        return importlib.import_module("workshop-shopping-assistant-xpp.scripts.validate_report")
    finally:
        sys.path.remove(str(skills))


def recorder():
    return shopping_tools().state


def review_tools():
    skills = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(skills))
    try:
        return importlib.import_module("workshop-research-review-xpp.scripts.adjudication")
    finally:
        sys.path.remove(str(skills))


def require(condition, message):
    if not condition:
        raise ValueError(message)


def required_text(row, key):
    val = row.get(key)
    require(isinstance(val, str) and val.strip(), "缺少文本字段 " + key)
    return val


def ids(rows):
    require(isinstance(rows, list), "编号记录须为数组")
    result = {}
    for row in rows:
        require(isinstance(row, dict), "每项编号记录须为对象")
        key = required_text(row, "id")
        require(re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", key) and key not in result, "编号不合法或重复 " + key)
        result[key] = row
    return result


def local_file(project, reference):
    require(isinstance(reference, str) and reference and not Path(reference).is_absolute(), "原件须为项目相对路径")
    path = (project / reference).resolve()
    require(project in path.parents and path.is_file(), "原件不存在或不在项目中 " + reference)
    return path


def string_list(row, key):
    items = row.get(key, [])
    require(isinstance(items, list) and all(isinstance(x, str) and x.strip() for x in items), key + " 须为字符串数组")
    return items


def check_verification(key, details, round_ids, sources):
    require(isinstance(details, dict), key + " 的 verification 须为对象")
    require("url" in details, key + " 须登记来源链接，归档原网址未知时填 null")
    if details["url"] is not None:
        url = required_text(details, "url")
        parsed = urlsplit(url)
        try:
            port = parsed.port
        except ValueError:
            raise ValueError(key + " 的来源链接端口无效") from None
        require(parsed.scheme in ("https", "http") and parsed.hostname and parsed.username is None
                and port != 0 and not re.search(r'[\s<>\\\x00-\x1f\x7f]', url),
                key + " 需要可公开查阅的 HTTP(S) 来源链接")
    accessed = required_text(details, "accessed_on")
    try:
        day = date.fromisoformat(accessed)
    except ValueError:
        day = None
    require(day and day.isoformat() == accessed, key + " 的 accessed_on 需要 YYYY-MM-DD 查阅日期")
    for field in ("site", "scope"):
        required_text(details, field)
    require("rounds" in details, key + " 须列出对应的访谈轮次，无访谈缘由时填空数组")
    for rid in string_list(details, "rounds"):
        require(rid in round_ids and sources[rid]["usable"], key + " 引用了无效的访谈轮次 " + rid)
        rnd = sources[rid]
        require(all(isinstance(rnd.get(field), str) and rnd[field].strip()
                    for field in ("question_raw", "answer_raw", "question_zh", "answer_zh")),
                key + " 对应访谈轮次缺少双语原问答 " + rid)


def source_location(root, item):
    return local_file(root, item["file"]), item["locator"].strip()


def check_quote(row, path):
    excerpt = required_text(row, "quote")
    contents = path.read_text(encoding="utf-8")
    require(excerpt in contents or json.dumps(excerpt, ensure_ascii=False)[1:-1] in contents
            or json.dumps(excerpt)[1:-1] in contents, "摘录未在原件对上　" + row["id"])


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def editorial_mode(root):
    meta = root / "project.json"
    return ((root / "consumer/adjudication.json").exists()
            or (meta.is_file() and read(meta).get("research_workflow") == "editorial-v1"))


def atomic_write(path, value):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf-8", delete=False) as f:
        name = f.name
        try:
            f.write(value)
        except BaseException:
            Path(name).unlink(missing_ok=True)
            raise
    try:
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def uncited_verifications(root, independent, candidates):
    if not candidates or not (root / "consumer/adjudication.json").is_file():
        return candidates
    pending = {}
    for key in candidates:
        item = independent[key]
        path = local_file(root, item["file"])
        pending[key] = {"file": item["file"], "locator": item["locator"],
                        "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    for record in review_tools().log(root):
        if record["approved"] is not None:
            for key, signed in record["approved"]["provenance"].items():
                if pending.get(key) == signed:
                    del pending[key]
    return set(pending)


def load_case(root, *, check_archived_quotes=False, research_input=None):
    root = root.resolve()
    require(root.is_dir(), "项目目录不存在")
    input_path = root / "consumer" / "research.json"
    raw = research_input
    if raw is None:
        raw = read(input_path) if input_path.exists() else {}
    require(isinstance(raw, dict), "consumer/research.json 的最外层需要是一个对象")
    metadata = root / "project.json"
    project_site = read(metadata)["site"] if metadata.is_file() else None
    site = raw.get("site", project_site)
    require(site == project_site or not project_site, "研究站点与项目定义不符")
    sessions = ids(raw.get("sessions", []))
    independent = ids(raw.get("evidence", []))
    entries = ids(raw.get("entries", []))
    sources, receipts, seen_paths, seen_baselines = {}, [], set(), set()
    state = recorder() if sessions else None
    for key, row in sessions.items():
        origin, status = row["origin"], row["status"]
        require(origin in ("new", "history") and status in ("complete", "partial", "pending"), "场次状态无效 " + key)
        path = local_file(root, row["record"])
        record = read(path)
        issues = state.validate_session(record)
        require(not issues, key + " 原始会话校验失败 " + "，".join(issues))
        require(site and record["site"] == site and record["mode"] == "research", key + " 站点或模式与本案不符")
        browser = record["browser"]
        baseline = browser.get("session_baseline")
        require(path not in seen_paths and (not baseline or baseline not in seen_baselines), key + " 重复登记原件或会话基线")
        seen_paths.add(path)
        if baseline:
            seen_baselines.add(baseline)
        require(baseline or status == "pending", key + " 尚无原始会话边界")
        if status == "pending":
            require(not record["rounds"], key + " 已有尝试，请按实况登记为部分完成或完成")
        if status == "complete":
            errors = state.readiness(record, require_analysis=True)
            require(record["phase"] == "completed" and not errors, key + " 缺少合格的终态会话及报告 " + "，".join(errors))
            report = local_file(root, row["report"]).read_text(encoding="utf-8")
            issues = shopping_tools().validate_report(record, report)
            require(not issues, key + " 单场报告与原始记录不符 " + "，".join(issues))
        previous = row.get("replaces")
        if previous:
            require(previous in sessions and previous != key and sessions[previous]["status"] == "partial"
                    and origin == "new" and sessions[previous]["origin"] == "new", key + " 替代场须指向本案原部分完成场")
        links = []
        for n, rnd in enumerate(record["rounds"]):
            rid = key + "-" + rnd["id"]
            require(rid not in sources, "轮次编号冲突 " + rid)
            tr = record["translations"].get(rnd["id"], {})
            facts = [("原问", rnd["question_raw"]), ("原答", rnd["answer_raw"]), ("中译问", tr.get("question_zh")),
                     ("中译答", tr.get("answer_zh")), ("未选用原因", rnd.get("reason"))]
            sources[rid] = dict(id=rid, title=key + " " + rnd["id"] + " " + record["topic"], kind="购物助手回合",
                                file=row["record"], locator=f"rounds[{n}] · {rnd['id']}", text="\n".join(label+"　"+v for label,v in facts if v),
                                question_raw=rnd["question_raw"], answer_raw=rnd["answer_raw"],
                                question_zh=tr.get("question_zh"), answer_zh=tr.get("answer_zh"),
                                reason=rnd.get("reason"), status=rnd["status"] or "进行中", usable=rnd["status"]=="valid", origin=origin)
            links.append(rid)
        for n, claim in enumerate(record["claims"]):
            cid = key + "-" + claim["id"]
            require(cid not in sources, "主张编号冲突 " + cid)
            text = "；".join(x for x in [claim["claim"], claim.get("qualified_text"), claim["reason"], *claim.get("conditions", [])] if x)
            sources[cid] = dict(id=cid, title=claim["claim"], kind="单场主张", file=row["record"], locator=f"claims[{n}] · {claim['id']}",
                                text=text, decision=claim["decision"], reason=claim["reason"],
                                conditions=claim.get("conditions", []), qualified_text=claim.get("qualified_text"),
                                status=claim["decision"], usable=claim["decision"]!="exclude", origin=origin, related=key+"-"+claim["source"])
        counts = state.counts(record)
        devices = sorted({browser.get("type")} | {x["to"] for x in record.get("browser_switches", [])}) if baseline else []
        receipts.append(dict(id=key, origin=origin, status=status, topic=record["topic"], baseline=baseline, replaces=previous,
                             attempts=counts["attempts"], valid=counts["valid_count"], browsers=devices, switches=len(record.get("browser_switches", [])),
                             record=row["record"], report=row.get("report"), rounds=links,
                             **{name: browser[name] for name in ("entry_url", "entry_context") if name in browser},
                             **{name: record[name] for name in ("skill_version", "recorder_version") if name in record}))
    round_ids = {rid for receipt in receipts for rid in receipt["rounds"]}
    verifications = {key for key, row in independent.items() if "verification" in row}
    for key, row in independent.items():
        require(key not in sources, "独立来源编号与会话来源冲突 " + key)
        for field in ("kind", "title", "file", "locator", "text"):
            required_text(row, field)
        path = local_file(root, row["file"])
        if key in verifications:
            check_verification(key, row["verification"], round_ids, sources)
        if row.get("quote") and (key in verifications or check_archived_quotes):
            check_quote(row, path)
        sources[key] = {**row, "usable": True, "status":"已登记", "origin":"本案独立来源"}
    cited = set()
    for key, row in entries.items():
        require(key not in sources, "条目与来源编号冲突 " + key)
        for field in ("question", "answer", "conditions", "counterexample", "next_check"):
            required_text(row, field)
        string_list(row, "aliases")
        main, counter = string_list(row, "sources"), string_list(row, "counter_sources")
        status = row.get("status")
        require(status is None or status == "待核" or status in REVIEW_STATUSES, key + " 的审校状态无效")
        require(main or status in ("待核", "待实测"), key + " 采纳的判断需要明确的引用")
        require(all(x in sources and sources[x]["usable"] for x in main+counter), key + " 引用了缺失、无效或排除的来源")
        refs = set(main + counter)
        if refs & verifications:
            require(status in REVIEW_STATUSES, key + " 引用了补证，请登记本题的审校状态")
        if status == "有独立证据支持":
            require(any(ref in independent for ref in main), key + " 缺少支持该判断的独立来源")
        if status == "证据冲突":
            support = {source_location(root, sources[ref]) for ref in main}
            against = {source_location(root, sources[ref]) for ref in counter}
            require(support and against and support.isdisjoint(against) and any(ref in independent for ref in refs),
                    key + " 的证据冲突须分别引用不同的正反出处，至少一方有独立来源")
        cited.update(refs)
        require(all(x in entries and x != key for x in string_list(row, "related")), key + " 关联条目不存在")
    uncited = verifications - cited
    if research_input is None:
        uncited = uncited_verifications(root, independent, uncited)
    require(not uncited, "补证缺少对应审校问题 " + "、".join(sorted(uncited)))
    for item in raw.get("plan", []):
        for field in ("id", "batch", "purpose", "start_page", "followup_reason", "counter_test", "decision"):
            required_text(item, field)
    ids(raw.get("plan", []))
    for item in raw.get("batch_reviews", []):
        for field in ("batch", "changed", "basis", "gap", "next"):
            required_text(item, field)
        for key in string_list(item, "entries"):
            require(key in entries and entries[key].get("status") in REVIEW_STATUSES,
                    item["batch"] + " 的补证问题不存在或缺少审校状态 " + key)
    return raw, receipts, sources, entries


def totals(receipts):
    data = {}
    for origin in ("new", "history"):
        group = [s for s in receipts if s["origin"] == origin]
        counts = {key: sum(s["status"] == key for s in group) for key in ("complete", "partial", "pending")}
        counts["opened"] = sum(bool(s["baseline"]) for s in group)
        counts["attempts"] = sum(s["attempts"] for s in group)
        counts["valid"] = sum(s["valid"] for s in group)
        counts["valid_in_complete"] = sum(s["valid"] for s in group if s["status"] == "complete")
        data[origin] = counts
    return data


def local_link(root, path):
    return quote(os.path.relpath(local_file(root, path), root / "consumer"))


def interview_requirements(raw):
    mode = raw.get("coverage_mode")
    require(mode in (None, "full"), "未知访谈覆盖模式")
    requirements = raw.get("requirements")
    if requirements is not None:
        for field in FULL_REQUIREMENTS:
            require(isinstance(requirements, dict) and type(requirements.get(field)) is int
                    and requirements[field] > 0, "本案访谈要求须指定正整数 " + field)
    if mode != "full":
        return requirements
    result = dict(requirements or {})
    for field, minimum in FULL_REQUIREMENTS.items():
        result[field] = max(result.get(field, minimum), minimum)
    require(result["min_valid_per_session"] <= 10, "每场有效问答要求不得超过购物助手十次尝试上限")
    return result


def configure_full_coverage(project):
    root = Path(project).resolve()
    require((root / "project.json").is_file(), "先在 Workshop 建立项目 project.json")
    folder = (root / "consumer").resolve()
    require(folder.parent == root, "消费者目录须位于项目内")
    path = folder / "research.json"
    raw = read(local_file(root, "consumer/research.json")) if path.exists() else {}
    require(isinstance(raw, dict), "consumer/research.json 的最外层需要是一个对象")
    full = {**raw, "coverage_mode": "full"}
    targets = interview_requirements(full)
    brief = root / "brief.json"
    if brief.is_file():
        agreed = interview_requirements({"coverage_mode": "full",
                                         "requirements": read(brief).get("consumer_requirements")})
        for field in FULL_REQUIREMENTS:
            targets[field] = max(targets[field], agreed[field])
    full["requirements"] = targets
    if full != raw:
        folder.mkdir(exist_ok=True)
        atomic_write(path, json.dumps(full, ensure_ascii=False, indent=2) + "\n")
    return targets


def coverage_receipt(plan, eligible):
    by_stage = {key: [] for key in COVERAGE_STAGES}
    planned = {}
    for item in ids(plan).values():
        stage = item.get("coverage_stage")
        if stage is not None:
            require(isinstance(stage, str) and stage in COVERAGE_STAGES,
                    item["id"] + " 的访谈覆盖阶段无效")
            planned[item["id"]] = stage
    missing = []
    for sid in eligible:
        if sid in planned:
            by_stage[planned[sid]].append(sid)
        else:
            missing.append(sid)
    return {
        "stages": {key: {"label": label, "minimum": minimum, "sessions": by_stage[key]}
                   for key, (label, minimum) in COVERAGE_STAGES.items()},
        "unclassified_sessions": missing,
    }


def session_receipt(raw, receipts):
    counts = totals(receipts)
    requirements = interview_requirements(raw)
    targets = {}
    if requirements is not None:
        eligible = [r["id"] for r in receipts if r["origin"] == "new" and r["status"] == "complete"
                    and r["valid"] >= requirements["min_valid_per_session"]]
        full = raw.get("coverage_mode") == "full"
        coverage = None
        if full:
            coverage = coverage_receipt(raw.get("plan", []), eligible)
            missing = set(coverage["unclassified_sessions"])
            eligible = [sid for sid in eligible if sid not in missing]
            coverage["met"] = all(len(stage["sessions"]) >= stage["minimum"]
                                  for stage in coverage["stages"].values())
        targets = {**requirements, "eligible_sessions": eligible,
                   "met": len(eligible) >= requirements["min_new_sessions"] and (coverage is None or coverage["met"])}
        if coverage is not None:
            targets["coverage"] = coverage
    return {"counts": counts, "requirements": targets, "sessions": receipts}


def build(project):
    root = Path(project).resolve()
    return render(root, root / "consumer", *load_case(root))


def render(root, target, raw, receipts, sources, entries):
    receipt = session_receipt(raw, receipts)
    counts, targets = receipt["counts"], receipt["requirements"]
    draft = editorial_mode(root)
    report = ["# 消费者需求报告", ""]
    if draft:
        report.extend(["本页为研究主编草稿。条目所列审校结果来自研究成员，独立复核发布的范围请看品类百科。", ""])
    if any(row["valid"] for row in receipts):
        report.extend(["文中的购物问答来自 Amazon 购物助手。每个问题下列出了判断依据，可以分别查看助手的说法、买家经历或现场原件。", ""])
    elif entries:
        report.extend(["本案收录了 " + str(len(raw.get("evidence", []))) + " 条证据记录和 "
                       + str(len(entries)) + " 个已整理的问题。未登记购物助手有效问答。", ""])
    if not entries:
        report.extend(["本案还没有整理好的研究条目。请在 consumer/research.json 登记已审问题及原件。", ""])
    for key, row in entries.items():
        report.extend(["## " + row["question"], "", row["answer"], ""])
        if row.get("status") == "待核":
            report.extend(["本题待核。", ""])
        elif row.get("status") in REVIEW_STATUSES:
            report.extend(["审校结果　" + row["status"], ""])
        for field, label in (("conditions", "在什么情况下适用"), ("counterexample", "要留意的例外"),
                             ("next_check", "接下来怎么查")):
            report.extend([label + "　" + row[field], ""])
        for field, heading in (("sources", "判断依据"), ("counter_sources", "反例的出处")):
            refs = row.get(field, [])
            if refs:
                report.extend(["**" + heading + "**", ""])
            for ref in refs:
                item = sources[ref]
                kind = "购物助手" if item["kind"] in ("单场主张", "购物助手回合") else item["kind"]
                summary = item.get("qualified_text") or item["title"]
                link = local_link(root, item["file"])
                location = item["locator"]
                if item.get("related"):
                    location += "，对应 " + item["related"]
                report.append(f"- {kind} · {summary}　[原件 {ref}]({link})（{location}）")
                details = item.get("verification")
                if details:
                    original_page = f"[在线出处](<{details['url']}>)" if details["url"] else "原网页地址未留存"
                    report.append(f"  {original_page} · 查阅于 {details['accessed_on']} · "
                                  f"{details['site']} · {details['scope']}")
                    for rid in details["rounds"]:
                        target_link = local_link(root, sources[rid]["file"]) if draft else f"../维基百科/index.html#round-{rid}"
                        report.append(f"  · [双语问答 {rid}]({target_link})")
            if refs:
                report.append("")
        if draft:
            report.extend(["研究问题编号 " + key, ""])
        else:
            report.extend([f"[查看百科条目 {key}](../维基百科/index.html#{quote(key, safe='')})", ""])
    report.extend(["", "## 和购物助手聊了多少场", "",
                   "场数按项目登记的对话起点统计。重新生成本报告时读取已有记录，计数仍归到最初采集该场的项目。", "",
                   "| 对话来源 | 能查到对话起点的场数 | 已完成 | 部分完成 | 待开始 | 尝试提问次数 | 有效问答轮数 | 其中来自已完成对话的轮数 |",
                   "|---|---:|---:|---:|---:|---:|---:|---:|"])
    origins = {"new": "本次研究", "history": "以往研究"}
    for origin, label in origins.items():
        c = counts[origin]
        report.append(f"| {label} | {c['opened']} | {c['complete']} | {c['partial']} | {c['pending']} | "
                      f"{c['attempts']} | {c['valid']} | {c['valid_in_complete']} |")
    if targets:
        report.extend(["", f"本次研究至少要新做 {targets['min_new_sessions']} 场独立对话，每场至少 "
                       f"{targets['min_valid_per_session']} 轮有效问答。目前有 {len(targets['eligible_sessions'])} 场已完成并达到每场的轮数要求。"])
    if raw.get("coverage_mode") == "full":
        coverage = targets["coverage"]
        report.extend(["", "### 完整消费者研究的访谈覆盖", "",
                       "| 已完成场次的研究目的 | 最少场数 | 达标场次 |",
                       "|---|---:|---|"])
        for stage in coverage["stages"].values():
            report.append(f"| {stage['label']} | {stage['minimum']} | {'、'.join(stage['sessions']) or '待补'} |")
        if coverage["unclassified_sessions"]:
            report.extend(["", "完成但还未登记研究目的的场次　" + "、".join(coverage["unclassified_sessions"])])
        report.extend(["", "访谈覆盖校验　" + ("已达到" if targets["met"] else "仍待补"),
                       "研究结论还要核对实际选择、相反经历和可回查的原件。"])
    if receipts:
        report.extend(["", "### 各场对话的原始记录", ""])
    statuses = {"complete": "已完成", "partial": "部分完成", "pending": "待开始"}
    for row in receipts:
        rid = row["id"]
        report.append(f"- {rid}　{row['topic']}（{origins[row['origin']]}，{statuses[row['status']]}）。"
                      f"尝试提问 {row['attempts']} 次，有 {row['valid']} 轮有效问答。"
                      f"浏览器 {', '.join(row['browsers']) or '待开始'}，切换 {row['switches']} 次。[原记录]({local_link(root,row['record'])})"
                      + (f" · [单场报告]({local_link(root,row['report'])})" if row["report"] else "")
                      + (f"。替代原场 {row['replaces']}" if row["replaces"] else ""))
    if raw.get("plan"):
        report.extend(["", "## 对话计划", ""])
    for plan in raw.get("plan", []):
        report.extend([f"**{plan['id']} · {plan['batch']}**　{plan['purpose']}","",
                       f"入场　{plan['start_page']}。追问理由　{plan['followup_reason']}。拟核反例　{plan['counter_test']}。可能改变的选择　{plan['decision']}。",""])
    if raw.get("batch_reviews"):
        report.extend(["", "## 分批审校", ""])
    for batch in raw.get("batch_reviews", []):
        report.extend(["### "+batch["batch"]+"审校","","判断变化　"+batch["changed"],"","原件定位　"+batch["basis"],"",
                       "证据缺口　"+batch["gap"],"","下一批调整　"+batch["next"],""])
        for key in batch.get("entries", []):
            entry = entries[key]
            label = entry["question"] if draft else f"[{entry['question']}](../维基百科/index.html#{key})"
            report.append(f"- {label}　{entry['status']}")
        if batch.get("entries"):
            report.append("")
    if entries:
        footer = "经独立复核的题目请查阅[品类百科](../维基百科/index.html)。" if draft else "交付百科后，上面的条目链接可打开对应问题。"
        report.extend(["", footer, ""])
    target.mkdir(exist_ok=True)
    atomic_write(target/"消费者需求报告.md","\n".join(report)+"\n")
    atomic_write(target/"访谈回执.json",json.dumps(receipt,ensure_ascii=False,indent=2)+"\n")
    return counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--full-coverage", action="store_true", help="登记完整消费者研究的访谈要求")
    args = parser.parse_args()
    try:
        if args.full_coverage:
            result = configure_full_coverage(args.project)
        else:
            result = build(args.project)
        print(json.dumps(result, ensure_ascii=False))
    except (OSError, ValueError, TypeError, KeyError) as error:
        parser.exit(1, "消费者阶段输入有误　"+str(error)+"\n")
