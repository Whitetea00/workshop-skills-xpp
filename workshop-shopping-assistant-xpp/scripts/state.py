#!/usr/bin/env python3
"""独立的购物 AI 定性研究记录；不联网，不比对问答正文。"""
import argparse
import copy
from datetime import datetime
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unicodedata
from urllib.parse import urlsplit

SKILL_NAME = "workshop-shopping-assistant-xpp"
ORIGINAL_NAME = SKILL_NAME.removesuffix("-xpp")
PREVIOUS_NAME = "codex-amazon-rufus-research"
SKILL_VERSION = "1.0"
SCHEMA_VERSION = 1
DEFAULT_MIN_VALID_ROUNDS = 4
MAX_ATTEMPTS = 10
SITES = {
    "UK": {"ai_name": "Rufus", "site_name": "Amazon UK", "site_label": "英国站（Amazon UK）", "site_url": "https://www.amazon.co.uk/ref=nav_logo", "domain": "www.amazon.co.uk", "english": "英国英语", "language": "en-GB"},
    "US": {"ai_name": "Alexa for Shopping", "site_name": "Amazon US", "site_label": "美国站（Amazon US）", "site_url": "https://www.amazon.com/ref=nav_logo", "domain": "www.amazon.com", "english": "美国英语", "language": "en-US"},
}
SITE_PROMPT = "请先明确本次调研站点：英国站（Amazon UK）或美国站（Amazon US）。"
DEFAULT_TOPICS = {
    "research": ["需求与场景", "产品特点与取舍", "替代方案", "不适用条件"],
    "listing": ["购买需求与疑问", "产品事实与卖点匹配", "文案缺口与表达优先级", "误解风险与不适用条件"],
}
STATUSES = ("valid", "low-information", "refused", "empty", "incomplete", "duplicate", "ambiguous", "acquisition-failure")
SUBMISSIONS = ("not-attempted", "unconfirmed", "confirmed")
BROWSERS = ("iab", "chrome")
PHASES = ("active", "paused", "ready", "completed")
SECTION_KEYS = ["summary", "profile", "needs", "pain_points", "scenes", "features", "prices", "competitors", "dialogue_summary", "actions", "recommendations", "products", "statistics", "gaps", "transcript"]
ANALYSIS_KEYS = ["summary", "profile", "needs", "pain_points", "scenes", "features", "prices", "competitors", "actions"]
OBSERVABLE = {"answer_raw", "submission_status", "submission_evidence", "attribution_evidence", "body_boundary_evidence", "completion_evidence", "summary", "coverage", "next_purpose", "reason", "products"}


def now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def package_version():
    entrypoint = Path(__file__).resolve().parents[1] / "SKILL.md"
    match = re.search(r'^  version:\s*"([^"\n]+)"\s*$', entrypoint.read_text(encoding="utf-8"), re.M)
    require(match, "SKILL.md 缺少可读取的 metadata.version。")
    return match.group(1)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def text_value(value):
    return isinstance(value, str) and bool(value.strip())


def string_list(value, nonempty=False):
    return isinstance(value, list) and all(text_value(x) for x in value) and (bool(value) or not nonempty)


def timestamp(value):
    require(text_value(value), "时间必须为带时区的 ISO 日期时间。")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("时间必须为带时区的 ISO 日期时间。")
    require(parsed.tzinfo is not None, "时间必须包含时区。")


def safe_topic(value):
    value = "".join("-" if c in '/\\:*?\"<>|' or unicodedata.category(c) == "Cc" else c for c in value)
    value = re.sub(r"\s+", " ", value)
    return re.sub(r"-+", "-", value).strip(" .-")[:60].strip(" .-") or "调研主题"


def report_filename(s):
    return "关于{}的{}对话分析报告.md".format(safe_topic(s["topic"]), s["ai_name"])


def headings(site, ai=None):
    ai = ai or SITES[site]["ai_name"]
    return ["一、报告摘要", "二、用户画像", "三、核心需求", "四、主要痛点", "五、使用场景", "六、本次提及的产品类型与特点", "七、AI 提及的价格示例", "八、本次提及产品的比较", "九、对话摘要（关键 {} 回答要点）".format(ai), "十、可执行行动项", "十一、额外建议", "十二、{} 提及的产品信息".format(ai), "十三、对话情况", "十四、未分析到的内容", "十五、完整对话记录与中文翻译（附录）"]


def load(path):
    with open(path, encoding="utf-8") as stream:
        value = json.load(stream)
    require(isinstance(value, dict), "JSON 载荷必须是对象。")
    return value


def save(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix="." + path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def counts(s):
    selected = [r["id"] for r in s["rounds"] if r["status"] == "valid"]
    excluded = [{"id": r["id"], "status": r["status"], "reason": r.get("reason") or "尚未结束"} for r in s["rounds"] if r["status"] != "valid"]
    return {"attempts": len(s["rounds"]), "valid_count": len(selected), "selected_rounds": selected, "excluded_rounds": excluded}


def min_valid_rounds(s):
    return s.get("min_valid_rounds", DEFAULT_MIN_VALID_ROUNDS)


def effective_submission(s, r):
    if any(event["round_id"] == r["id"] for event in s["resolutions"]):
        return "confirmed"
    return r["submission_status"]


def claim_map(s):
    return {claim["id"]: claim for claim in s["claims"]}


def usable_claims(s):
    return {cid: claim for cid, claim in claim_map(s).items() if claim["decision"] in ("adopt", "qualify")}


def claim_text(claim):
    return claim["qualified_text"] if claim["decision"] == "qualify" else claim["claim"]


def products(s):
    """只呈现存在可用信息主张的登记产品；原始产品登记不变。"""
    usable = usable_claims(s)
    result = []
    for r in s["rounds"]:
        if r["status"] != "valid":
            continue
        mappings = {x["product_index"]: x["claim_ids"] for x in s["product_claims"].get(r["id"], [])}
        for index, product in enumerate(r["products"]):
            ids = [cid for cid in mappings.get(index, []) if cid in usable]
            if ids:
                result.append(dict(product, source=r["id"], claim_ids=ids))
    return result


def active_browser(s):
    history = s.get("browser_switches", [])
    return history[-1]["to"] if history else s["browser"].get("type")


def validate_browsers(s):
    browser = s["browser"]
    baseline = browser.get("session_baseline")
    previous = browser.get("type")
    if s["rounds"] or previous:
        require(previous in BROWSERS, "请记录内置浏览器 iab 或 chrome。")
        require(text_value(baseline) and text_value(browser.get("continuity_evidence")), "请记录会话基线及连续性依据。")
    entry_fields = ("entry_url", "entry_context")
    if (s["rounds"] and "recorder_version" in s) or any(key in browser for key in entry_fields):
        require(all(text_value(browser.get(key)) for key in entry_fields), "请记录实际入场网址和页面语境。")
        url = urlsplit(browser["entry_url"])
        domain = SITES[s["site"]]["domain"]
        require(url.scheme == "https" and url.hostname in (domain, domain.removeprefix("www."))
                and url.username is None and url.password is None, "实际入场网址须属于本次 Amazon 站点。")
    for event in s.get("browser_switches", []):
        require(event["from"] == previous and event["to"] in BROWSERS and event["to"] != previous, "浏览器切换前后不匹配。")
        require(event["session_baseline"] == baseline, "恢复不能切换会话。")
        require(all(text_value(event.get(k)) for k in ("reason", "continuity_evidence", "last_checkpoint")), "切换须记录原因、原轮次检查点及已观察到的连续性。")
        timestamp(event["time"])
        previous = event["to"]


def switch_browser(s, payload):
    _validate(s)
    require(s["phase"] != "completed" and active_browser(s) in BROWSERS, "请先登记有效的起始浏览器。")
    required = {"to", "session_baseline", "reason", "last_checkpoint", "continuity_evidence"}
    require(isinstance(payload, dict) and required <= payload.keys() <= required | {"time"}, "切换字段不全或包含未知字段。")
    candidate = copy.deepcopy(s)
    event = dict(payload, time=payload.get("time", now()))
    event["from"] = active_browser(s)
    candidate.setdefault("browser_switches", []).append(event)
    _validate(candidate)
    s.update(candidate)


def _validate(s):
    require(isinstance(s, dict), "记录必须是 JSON 对象。")
    require(s.get("skill_name") in (SKILL_NAME, ORIGINAL_NAME, PREVIOUS_NAME) and s.get("skill_version") == SKILL_VERSION
            and type(s.get("schema_version")) is int and s["schema_version"] == SCHEMA_VERSION,
            "记录不属于 Workshop 支持的购物助手记录协议 v1.0。")
    if "recorder_version" in s:
        version = s["recorder_version"]
        require(isinstance(version, str) and re.fullmatch(r"\d+\.\d+\.\d+", version), "采集工具版本格式无效。")
    require(s.get("site") in SITES, SITE_PROMPT)
    cfg = SITES[s["site"]]
    require(s.get("site_url") == cfg["site_url"] and text_value(s.get("ai_name")) and safe_topic(s["ai_name"]) == s["ai_name"], "请核实站点、网址及实际 AI 名称。")
    for key in ("date", "timezone", "topic", "user_input", "goal", "focus", "question_language"):
        require(text_value(s.get(key)), "研究字段缺失：" + key)
    require(s.get("mode") in DEFAULT_TOPICS, "模式必须为 research 或 listing。")
    require(s.get("phase") in PHASES, "研究阶段无效。")
    minimum = min_valid_rounds(s)
    require(type(minimum) is int and DEFAULT_MIN_VALID_ROUNDS <= minimum <= MAX_ATTEMPTS,
            "min_valid_rounds 必须为 {}–{} 的整数。".format(DEFAULT_MIN_VALID_ROUNDS, MAX_ATTEMPTS))
    topics = s.get("required_topics")
    require(string_list(topics, True) and len(topics) == len(set(topics)), "required_topics 必须为非空、不重复的主题数组。")
    require(string_list(s.get("core_topics"), True) and set(s["core_topics"]).issubset(topics), "core_topics 必须为 required_topics 的非空子集。")
    require(string_list(s.get("product_facts")), "product_facts 必须是字符串数组。")
    if s["mode"] == "listing":
        original = s.get("listing_input")
        require(isinstance(original, dict) and text_value(original.get("title")), "Listing 需要原始标题及完整五点。")
        require(string_list(original.get("bullets")) and len(original["bullets"]) == 5, "原始 Listing 必须恰有五条完整 Bullet。")
    for key in ("browser", "assessment", "analysis", "translations", "product_claims"):
        require(isinstance(s.get(key), dict), key + " 必须是对象。")
    require(isinstance(s.get("resolutions"), list), "resolutions 必须是数组。")
    rounds = s.get("rounds")
    require(isinstance(rounds, list) and len(rounds) <= MAX_ATTEMPTS, "最多允许 {} 次研究尝试。".format(MAX_ATTEMPTS))
    validate_browsers(s)
    by_id = {r.get("id"): r for r in rounds if isinstance(r, dict)}
    resolved = set()
    for event in s["resolutions"]:
        require(isinstance(event, dict), "恢复事件必须是对象。")
        rid = event.get("round_id")
        require(rid in by_id and rid not in resolved, "恢复事件必须对应唯一的既有轮次。")
        original = by_id[rid]
        require(original.get("status") in ("acquisition-failure", "ambiguous") and original.get("submission_status") == "unconfirmed", "恢复事件只能解除已结束失败轮次的提交未决。")
        timestamp(event.get("time"))
        require(event.get("session_baseline") == s["browser"].get("session_baseline"), "恢复不能切换会话。")
        for key in ("submission_evidence", "completion_evidence", "continuity_evidence"):
            require(text_value(event.get(key)), "恢复缺少实际依据：" + key)
        resolved.add(rid)
    for index, r in enumerate(rounds, 1):
        require(isinstance(r, dict) and r.get("id") == "R%d" % index, "研究编号必须从 R1 连续排列。")
        rid = r["id"]
        timestamp(r.get("time"))
        for key in ("prepared_browser", "submission_browser", "answer_browser"):
            if key in r:
                require(r[key] in BROWSERS, rid + " 浏览器类型无效。")
        for key in ("question_raw", "purpose"):
            require(text_value(r.get(key)), rid + " 缺少 " + key)
        require(string_list(r.get("asked_topics"), True) and set(r["asked_topics"]).issubset(topics), rid + " asked_topics 必须对应已登记主题。")
        require(isinstance(r.get("answer_raw"), str), rid + " answer_raw 必须是字符串。")
        require(r.get("submission_status") in SUBMISSIONS, rid + " 提交状态无效。")
        status = r.get("status")
        require(status is None or status in STATUSES, rid + " 最终状态无效。")
        require(status is not None or index == len(rounds), "进行中轮次只能位于最后。")
        require(effective_submission(s, r) != "unconfirmed" or index == len(rounds), "提交未决后不能新增轮次。")
        require(string_list(r.get("coverage")) and set(r["coverage"]).issubset(topics), rid + " coverage 必须对应已登记主题。")
        for key in ("submission_evidence", "attribution_evidence", "body_boundary_evidence", "completion_evidence", "summary", "next_purpose", "reason"):
            require(isinstance(r.get(key), str), rid + " 缺少字符串字段：" + key)
        require(isinstance(r.get("observations"), list) and isinstance(r.get("products"), list), rid + " 缺少观察或产品数组。")
        if status is None:
            require(not r["products"], "有效轮次结束时才能登记产品。")
            continue
        require(text_value(r["summary"]) and text_value(r["next_purpose"]), rid + " 需要小结及下一步目的或结束原因。")
        if status == "valid":
            require(r["submission_status"] == "confirmed", rid + " 提交未确认，不能计为有效。")
            require(text_value(r["answer_raw"]) and r["coverage"], rid + " 有效回答需要非空正文和实质覆盖。")
            for key in ("submission_evidence", "attribution_evidence", "body_boundary_evidence", "completion_evidence"):
                require(text_value(r[key]), rid + " 缺少实际依据：" + key)
        else:
            require(text_value(r["reason"]) and not r["products"], rid + " 非有效轮次需要具体原因且不得登记产品。")
            if status not in ("ambiguous", "acquisition-failure"):
                require(r["submission_status"] == "confirmed", rid + " 未确认提交不能算作 AI 回答结果。")
            if r["submission_status"] == "not-attempted":
                require(status == "acquisition-failure", "未尝试发送只能记录获取失败。")
        if status == "empty":
            require(not r["answer_raw"], "存在部分正文时不能记录空白回答。")
        for p in r["products"]:
            require(isinstance(p, dict) and text_value(p.get("name")) and text_value(p.get("info")), "产品需要正文实际名称与信息。")
            asin = p.get("asin")
            require(asin is None or isinstance(asin, str) and re.fullmatch(r"[A-Z0-9]{10}", asin), "ASIN 必须为十位大写字母数字或 null。")
            require(asin is None or text_value(p.get("asin_evidence")), "有 ASIN 时必须记录正文关联依据。")
    require(isinstance(s.get("claims"), list), "claims 必须为数组。")
    ids = set()
    for claim in s["claims"]:
        require(isinstance(claim, dict) and isinstance(claim.get("id"), str) and re.fullmatch(r"C[1-9][0-9]*", claim["id"]), "主张需要稳定的 C1 格式编号。")
        require(claim["id"] not in ids, "主张编号不能重复。")
        ids.add(claim["id"])
        source = by_id.get(claim.get("source"))
        require(source is not None and source["status"] == "valid", "主张只能引用有效轮次。")
        require(claim.get("topic") in source["coverage"], "主张主题必须属于来源有效轮次的覆盖主题。")
        require(claim.get("decision") in ("adopt", "qualify", "exclude"), "主张决定必须为 adopt、qualify 或 exclude。")
        require(text_value(claim.get("claim")) and text_value(claim.get("reason")), "主张及取舍理由不能为空。")
        require(string_list(claim.get("conditions", [])), "主张 conditions 必须为字符串数组。")
        if claim["decision"] == "qualify":
            require(text_value(claim.get("qualified_text")) and string_list(claim.get("conditions"), True), "附条件主张必须有 qualified_text 和非空 conditions。")
        if claim.get("corrected_by"):
            require(claim["corrected_by"] in by_id and by_id[claim["corrected_by"]]["status"] == "valid", "更正依据必须为有效轮次。")
    for rid, translation in s["translations"].items():
        require(rid in by_id and by_id[rid]["status"] is not None, "译文只能关联已结束的原轮次。")
        require(isinstance(translation, dict) and set(translation).issubset({"question_zh", "answer_zh", "note"}), "译文只能写 question_zh、answer_zh、note 衍生字段。")
        require("answer_zh" in translation, "译文必须明确提供 answer_zh；没有原答时填写 null。")
        require(text_value(translation.get("question_zh")), rid + " 需要问题中文译文。")
        if by_id[rid]["answer_raw"]:
            require(text_value(translation.get("answer_zh")), rid + " 已得回答需要中文译文（非有效回答也适用）。")
        else:
            require(translation.get("answer_zh") is None, rid + " 没有原回答，不得编写答案译文。")
        require(isinstance(translation.get("note", ""), str), "译文 note 必须是字符串。")
    claims = claim_map(s)
    for rid, entries in s["product_claims"].items():
        require(rid in by_id and by_id[rid]["status"] == "valid" and isinstance(entries, list), "产品主张映射必须对应有效轮次。")
        seen = set()
        for entry in entries:
            require(isinstance(entry, dict), "产品主张映射必须是对象。")
            number = entry.get("product_index")
            require(isinstance(number, int) and not isinstance(number, bool) and 0 <= number < len(by_id[rid]["products"]) and number not in seen, "product_index 必须唯一且指向原产品（从 0 开始）。")
            seen.add(number)
            refs = entry.get("claim_ids")
            require(string_list(refs, True) and all(cid in claims and claims[cid]["source"] == rid for cid in refs), "产品主张须引用同一有效轮次的已审查主张。")


def validate_session(s):
    try:
        _validate(s)
        return []
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        return [str(exc)]


def check_blocks(value, label, usable, errors):
    if not isinstance(value, list) or not value:
        errors.append(label + " 必须是非空的结构化分析块数组。")
        return
    for block in value:
        if not isinstance(block, dict) or not text_value(block.get("text")):
            errors.append(label + " 的每个分析块必须有 text。")
            continue
        kind, refs = block.get("kind"), block.get("claim_ids")
        if kind not in ("finding", "inference", "test", "gap") or not string_list(refs):
            errors.append(label + " 分析块 kind/claim_ids 无效。")
        elif kind == "gap":
            if refs or not text_value(block.get("reason")):
                errors.append(label + " 缺口块须有 reason 且 claim_ids 为空。")
        elif not refs or not set(refs).issubset(usable):
            errors.append(label + " 关键分析必须关联可用主张；不能引用排除或不存在的主张。")


def readiness(s, require_analysis=False):
    errors = validate_session(s)
    if errors:
        return errors
    totals, assessment = counts(s), s["assessment"]
    by_id, usable = {r["id"]: r for r in s["rounds"]}, usable_claims(s)
    minimum = min_valid_rounds(s)
    meets_minimum = totals["valid_count"] >= minimum
    if not meets_minimum:
        errors.append("至少需要 {} 轮有效研究回答。".format(minimum))
    if any(r["status"] is None for r in s["rounds"]):
        errors.append("尚有进行中轮次，不能成稿。")
    if s["phase"] not in ("ready", "completed"):
        errors.append("研究须审查后设为 ready；暂停不等于完成。")
    if assessment.get("claim_review_complete") is not True:
        errors.append("主张审查尚未完成。")
    if assessment.get("scope_substantially_covered") is not True:
        errors.append("核心研究范围尚未实质处理。")
    if not text_value(assessment.get("stop_reason")):
        errors.append("必须说明实际停止原因。")
    coverage, missing = assessment.get("coverage"), assessment.get("missing")
    if not isinstance(coverage, dict) or not isinstance(missing, list):
        return errors + ["assessment.coverage/missing 结构错误。"]
    if not set(coverage).issubset(s["required_topics"]):
        errors.append("汇总覆盖包含未登记主题。")
    qualified_gaps = set()
    for gap in missing:
        if not isinstance(gap, dict) or gap.get("topic") not in s["required_topics"]:
            errors.append("缺口必须对应已登记主题。")
            continue
        refs, topic = gap.get("followup_rounds"), gap["topic"]
        valid_followup = string_list(refs, True) and all(rid in by_id and by_id[rid]["status"] is not None and effective_submission(s, by_id[rid]) == "confirmed" and topic in by_id[rid]["asked_topics"] for rid in refs)
        if valid_followup and text_value(gap.get("reason")) and text_value(gap.get("impact")):
            qualified_gaps.add(topic)
        else:
            errors.append("缺口须有实际追问该主题且已确认结束的轮次，以及原因和影响。")
    covered = set()
    for topic in s["required_topics"]:
        refs = coverage.get(topic, [])
        if refs:
            if not string_list(refs, True) or not all(cid in usable and usable[cid]["topic"] == topic for cid in refs):
                errors.append("主题覆盖必须引用该主题的可用主张：" + topic)
            else:
                covered.add(topic)
        elif topic not in qualified_gaps:
            errors.append("主题缺少可用主张或合理追问后的缺口：" + topic)
    for topic in s["core_topics"]:
        if topic not in covered:
            errors.append("核心主题没有可用主张：" + topic + "。达到最低轮数或登记缺口都不能代替核心证据。")
    for key in ("evidence_gaps", "ai_not_mentioned"):
        if not string_list(assessment.get(key)):
            errors.append("必须提供缺口数组：" + key)
    if not text_value(assessment.get("impact")):
        errors.append("必须说明证据缺口对结论的影响。")
    for r in s["rounds"]:
        if effective_submission(s, r) == "unconfirmed":
            exception = r is s["rounds"][-1] and r["status"] == "acquisition-failure" and assessment.get("no_resubmit") is True and meets_minimum
            if not exception:
                errors.append("提交未决只能在满足全部成稿门槛的末轮获取失败、未重发例外下保留。")
        if r["id"] not in s["translations"]:
            errors.append(r["id"] + " 缺少独立的中文翻译记录。")
        if r["products"]:
            mapped = {item["product_index"] for item in s["product_claims"].get(r["id"], [])}
            if mapped != set(range(len(r["products"]))):
                errors.append(r["id"] + " 每个登记产品必须完成主张映射及取舍。")
    if require_analysis:
        analysis, sections = s["analysis"], s["analysis"].get("sections")
        if not isinstance(sections, dict):
            return errors + ["analysis.sections 必须是对象。"]
        for key in ANALYSIS_KEYS:
            check_blocks(sections.get(key), "sections." + key, usable, errors)
        summary = sections.get("summary", [])
        actions = sections.get("actions", [])
        if not isinstance(summary, list) or not any(isinstance(b, dict) and b.get("kind") in ("finding", "inference") for b in summary):
            errors.append("摘要至少需要一项有主张依据的发现或推断。")
        if not isinstance(actions, list) or not any(isinstance(b, dict) and b.get("kind") == "test" for b in actions):
            errors.append("行动项至少需要一项有主张依据的待验证试验。")
        if s["mode"] == "research":
            check_blocks(analysis.get("sourcing"), "analysis.sourcing", usable, errors)
        else:
            listing = analysis.get("listing")
            if not isinstance(listing, dict):
                return errors + ["analysis.listing 必须是对象。"]
            for key in ("title_review", "ads", "images", "improvements", "pending_proof"):
                check_blocks(listing.get(key), "listing." + key, usable, errors)
            reviews = listing.get("bullet_reviews")
            if not isinstance(reviews, list) or len(reviews) != 5:
                errors.append("Listing 必须恰有五项五点评审。")
            else:
                for index, blocks in enumerate(reviews, 1):
                    check_blocks(blocks, "bullet_reviews.%d" % index, usable, errors)
            for key in ("zh_title", "en_title"):
                if not text_value(listing.get(key)):
                    errors.append("Listing 缺少完整成稿：" + key)
            for key in ("zh_bullets", "en_bullets"):
                if not string_list(listing.get(key)) or len(listing[key]) != 5:
                    errors.append("Listing 必须恰好有五项：" + key)
            if listing.get("copy_review_complete") is not True:
                errors.append("Listing 成稿须完成人工产品事实与表达审查。")
    return list(dict.fromkeys(errors))


def init_session(payload):
    require(isinstance(payload, dict), "初始化载荷必须是对象。")
    site, mode = payload.get("site"), payload.get("mode")
    require(site in SITES, SITE_PROMPT)
    require(mode in DEFAULT_TOPICS, "模式必须为 research 或 listing。")
    allowed = {"site", "mode", "topic", "user_input", "goal", "focus", "product_facts", "listing_input", "date", "timezone", "question_language", "required_topics", "core_topics", "browser", "ai_name", "min_valid_rounds"}
    require(set(payload).issubset(allowed), "初始化包含未知字段。")
    cfg = SITES[site]
    topics = copy.deepcopy(payload.get("required_topics", DEFAULT_TOPICS[mode]))
    s = {"skill_name": SKILL_NAME, "skill_version": SKILL_VERSION, "schema_version": SCHEMA_VERSION, "date": now()[:10], "timezone": str(datetime.now().astimezone().tzinfo), "site": site, "site_url": cfg["site_url"], "ai_name": cfg["ai_name"], "mode": mode, "topic": payload.get("topic"), "user_input": payload.get("user_input"), "goal": payload.get("goal"), "focus": "未单独指定", "question_language": cfg["language"], "product_facts": [], "listing_input": None, "required_topics": topics, "core_topics": topics[:2], "phase": "active", "browser": {}, "rounds": [], "claims": [], "assessment": {}, "analysis": {}, "translations": {}, "product_claims": {}, "resolutions": []}
    s["recorder_version"] = package_version()
    s.update(copy.deepcopy(payload))
    _validate(s)
    return s


def prepare_round(s, payload):
    _validate(s)
    require(s["phase"] == "active", "先恢复为 active；暂停或正式结束时不能新增问题。")
    require(len(s["rounds"]) < MAX_ATTEMPTS, "已经达到 {} 次研究尝试上限。".format(MAX_ATTEMPTS))
    require(not any(r["status"] is None or effective_submission(s, r) == "unconfirmed" for r in s["rounds"]), "先只读核对末轮；进行中或提交未确认时禁止新增问题。")
    require(isinstance(payload, dict) and set(payload).issubset({"question_raw", "purpose", "asked_topics", "time"}), "问题载荷只接受 question_raw、purpose、asked_topics、time。")
    r = {"id": "R%d" % (len(s["rounds"]) + 1), "time": payload.get("time", now()), "question_raw": payload.get("question_raw"), "purpose": payload.get("purpose"), "asked_topics": copy.deepcopy(payload.get("asked_topics")), "answer_raw": "", "submission_status": "not-attempted", "submission_evidence": "", "attribution_evidence": "", "body_boundary_evidence": "", "completion_evidence": "", "status": None, "summary": "", "coverage": [], "next_purpose": "", "reason": "", "products": [], "observations": []}
    candidate = copy.deepcopy(s)
    if active_browser(s):
        r["prepared_browser"] = active_browser(s)
    candidate["rounds"].append(r)
    candidate["assessment"]["claim_review_complete"] = False
    _validate(candidate)
    s.clear()
    s.update(candidate)
    return s["rounds"][-1]


def _record(s, rid, payload, final):
    _validate(s)
    require(s["phase"] != "completed", "正式报告已完成，不能修改研究记录。")
    require(isinstance(payload, dict) and set(payload).issubset(OBSERVABLE | ({"status"} if final else set())), "轮次更新包含未知字段。")
    candidate = copy.deepcopy(s)
    matches = [r for r in candidate["rounds"] if r["id"] == rid]
    require(matches, "轮次不存在：" + rid)
    r = matches[0]
    require(r["status"] is None, "已结束轮次不可覆盖；恢复请追加 resolution，译文请 annotate。")
    old, new = r["submission_status"], payload.get("submission_status", r["submission_status"])
    permitted = {"not-attempted": {"not-attempted", "unconfirmed"}, "unconfirmed": {"unconfirmed", "confirmed"}, "confirmed": {"confirmed"}}
    require(new in permitted[old], "提交状态不可跳过发送前检查点或回退。")
    if final:
        require(payload.get("status") in STATUSES, "结束轮次必须指定最终状态。")
    r.update(copy.deepcopy(payload))
    device = active_browser(candidate)
    if old == "not-attempted" and new == "unconfirmed":
        r["submission_browser"] = device
    if payload.get("answer_raw"):
        r["answer_browser"] = device
    for p in r["products"]:
        if isinstance(p, dict) and isinstance(p.get("asin"), str):
            p["asin"] = p["asin"].upper()
    r["observations"].append({"time": now(), "browser": device, "action": "finalize" if final else "observe", "fields": copy.deepcopy(payload)})
    if final and new == "unconfirmed":
        candidate["phase"] = "paused"
    _validate(candidate)
    s.clear()
    s.update(candidate)


def observe_round(s, rid, payload):
    _record(s, rid, payload, False)


def finalize_round(s, rid, payload):
    _record(s, rid, payload, True)


def annotate_round(s, rid, payload):
    _validate(s)
    require(s["phase"] != "completed", "正式报告已完成，不能修改译文。")
    candidate = copy.deepcopy(s)
    candidate["translations"][rid] = copy.deepcopy(payload)
    _validate(candidate)
    s.clear()
    s.update(candidate)


def resolve_round(s, rid, payload):
    _validate(s)
    require(s["phase"] != "completed", "正式报告已完成；恢复事件不得修改完成记录。")
    keys = {"time", "session_baseline", "submission_evidence", "completion_evidence", "continuity_evidence"}
    require(isinstance(payload, dict) and set(payload).issubset(keys), "恢复只接受时间、同会话、提交及结束依据；不得添加原文或更改状态。")
    candidate = copy.deepcopy(s)
    candidate["resolutions"].append(dict(copy.deepcopy(payload), round_id=rid, time=payload.get("time", now()), browser=active_browser(s)))
    _validate(candidate)
    s.clear()
    s.update(candidate)


def update_review(s, payload):
    _validate(s)
    allowed = {"claims", "assessment", "analysis", "browser", "product_claims", "phase"}
    require(isinstance(payload, dict) and set(payload).issubset(allowed), "审查只接受 claims、assessment、analysis、browser、product_claims、phase。")
    require(s["phase"] != "completed", "正式报告已完成，不能重开或改写研究。")
    require(payload.get("phase") != "completed", "completed 只能在正式报告成功写入后设置。")
    if (s["rounds"] or s.get("browser_switches")) and "browser" in payload:
        require(payload["browser"].get("session_baseline") == s["browser"].get("session_baseline"), "已有研究后不能替换会话基线。")
        require(payload["browser"] == s["browser"], "已有研究后请通过 switch-browser 追加切换记录。")
    if "claims" in payload:
        previous = claim_map(s)
        current = {c.get("id"): c for c in payload["claims"] if isinstance(c, dict)}
        require(set(previous).issubset(current), "已有主张 ID 不得删除；改为 exclude 保留审查轨迹。")
        for cid, old in previous.items():
            new = current[cid]
            require(all(new.get(k) == old.get(k) for k in ("source", "topic", "claim")), "已有主张 ID 的来源、主题和主张不可换绑。")
    candidate = copy.deepcopy(s)
    candidate.update(copy.deepcopy(payload))
    _validate(candidate)
    s.clear()
    s.update(candidate)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("init")
    p.add_argument("--input", required=True)
    p.add_argument("--out")
    for name in ("prepare", "observe", "finalize", "review", "annotate", "resolve", "switch-browser"):
        p = sub.add_parser(name)
        p.add_argument("--session", required=True)
        p.add_argument("--input", required=True)
        if name in ("observe", "finalize", "annotate", "resolve"):
            p.add_argument("--round", required=True)
    p = sub.add_parser("check")
    p.add_argument("--session", required=True)
    p.add_argument("--analysis", action="store_true")
    p = sub.add_parser("summary")
    p.add_argument("--session", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "init":
            s = init_session(load(args.input))
            stamp = datetime.now().astimezone().strftime("%Y%m%d-%H%M%S-%f")
            out = Path(args.out).expanduser() if args.out else Path.cwd() / "output" / SKILL_NAME / (stamp + "-" + safe_topic(s["topic"])) / ".state" / "session.json"
            require(not out.exists(), "检查点已存在，不能覆盖。")
            save(out, s)
            print(str(out.resolve()))
            return 0
        s = load(args.session)
        _validate(s)
        if args.command == "check":
            errors = readiness(s, args.analysis)
            print(json.dumps({"ready": not errors, "errors": errors, "phase": s["phase"], "min_valid_rounds": min_valid_rounds(s), **counts(s)}, ensure_ascii=False, indent=2))
            return 1 if errors else 0
        if args.command == "summary":
            print(json.dumps({"phase": s["phase"], "min_valid_rounds": min_valid_rounds(s),
                              "unresolved_rounds": [r["id"] for r in s["rounds"] if effective_submission(s, r) == "unconfirmed"],
                              "browser": active_browser(s), "entry_url": s["browser"].get("entry_url"),
                              "entry_context": s["browser"].get("entry_context"), "record_protocol": s["skill_version"],
                              "recorder_version": s.get("recorder_version"), **counts(s)}, ensure_ascii=False, indent=2))
            return 0
        payload = load(args.input)
        if args.command == "prepare":
            rid = prepare_round(s, payload)["id"]
            result = {"round": rid, "message": "准备完成；提交前先保存 unconfirmed。"}
        elif args.command == "review":
            update_review(s, payload)
            result = counts(s)
        elif args.command == "switch-browser":
            switch_browser(s, payload)
            result = {"browser": active_browser(s), **counts(s)}
        else:
            {"observe": observe_round, "finalize": finalize_round, "annotate": annotate_round, "resolve": resolve_round}[args.command](s, args.round, payload)
            result = counts(s)
        save(args.session, s)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        print("错误：" + str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
