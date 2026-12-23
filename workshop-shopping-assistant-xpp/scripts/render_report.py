#!/usr/bin/env python3
"""由审核后的独立研究记录生成十五章报告；不联网、不比较原始问答。"""
import argparse
import html
import os
from pathlib import Path
import sys
import tempfile

import state
from validate_report import CLAIM_AUDIT_HEADERS, report_rule_version

SUBMISSION_LABELS = {"not-attempted": "尚未尝试发送", "unconfirmed": "提交未确认，可能已经发送", "confirmed": "已确认提交"}
DECISION_LABELS = {"adopt": "采纳", "qualify": "附条件使用", "exclude": "排除"}
BLOCK_LABELS = {"finding": "对话信息", "inference": "我们的判断", "test": "建议验证", "gap": "尚不清楚"}


def quote(text):
    return "\n".join("> " + html.escape(line, quote=False) if line else ">" for line in text.split("\n"))


def inline(text):
    value = html.escape(str(text), quote=False).replace("\r", " ").replace("\n", " ")
    return value.replace("\\", "\\\\").replace("|", "\\|")


def table(headers, rows):
    result = ["| " + " | ".join(headers) + " |", "| " + " | ".join("---" for _ in headers) + " |"]
    result.extend("| " + " | ".join(row) + " |" for row in rows)
    return "\n".join(result)


def blocks(s, entries):
    """正文保留判断、简短引用与条件，完整主张集中在审查记录。"""
    claims = state.usable_claims(s)
    result = []
    for item in entries:
        # 标签单独成段，避免破坏正文开头的表格、列表或小标题。
        result.extend(["**{}**".format(BLOCK_LABELS[item["kind"]]), item["text"]])
        if item["kind"] == "gap":
            result.append("原因与影响：" + inline(item["reason"]))
        else:
            references, conditions = [], []
            for cid in item["claim_ids"]:
                claim = claims[cid]
                reference = "[{}] [{}]".format(cid, claim["source"])
                if reference not in references:
                    references.append(reference)
                if claim["decision"] == "qualify":
                    for condition in claim["conditions"]:
                        if condition not in conditions:
                            conditions.append(condition)
            result.append("依据：" + "；".join(references))
            if conditions:
                result.append("使用条件：\n\n" + "\n".join("- " + inline(c) for c in conditions))
    return "\n\n".join(result)


def listing_section(s):
    original, listing = s["listing_input"], s["analysis"]["listing"]
    language = state.SITES[s["site"]]["english"]
    parts = ["### 运营优化建议", "#### 原始标题", "[用户输入]", quote(original["title"]), "#### 标题评审", blocks(s, listing["title_review"]), "#### 原始五点"]
    for number, text in enumerate(original["bullets"], 1):
        parts.extend(["##### 原始五点 {} [用户输入]".format(number), quote(text)])
    parts.append("#### 五点评审")
    for number, entry in enumerate(listing["bullet_reviews"], 1):
        parts.extend(["##### 第 {} 点评审".format(number), blocks(s, entry)])
    parts.extend(["#### 中文改写文案", "##### 中文标题", quote(listing["zh_title"])])
    for number, text in enumerate(listing["zh_bullets"], 1):
        parts.extend(["##### 中文五点 {}".format(number), quote(text)])
    parts.extend(["#### {}改写文案".format(language), "##### 英文标题", quote(listing["en_title"])])
    for number, text in enumerate(listing["en_bullets"], 1):
        parts.extend(["##### 英文五点 {}".format(number), quote(text)])
    for heading, key in [("广告建议", "ads"), ("图片建议", "images"), ("产品改进建议", "improvements"), ("待补充信息／证明", "pending_proof")]:
        parts.extend(["#### " + heading, blocks(s, listing[key])])
    return "\n\n".join(parts)


def dialogue_summary(s):
    parts = ["下面按轮次列出本报告采用的信息。回答已完整取得，不代表其中每句话都已证实；不采用的内容及理由保留在后面的审查记录中。"]
    usable = state.usable_claims(s)
    for r in s["rounds"]:
        if r["status"] == "valid":
            selected = [claim for claim in usable.values() if claim["source"] == r["id"]]
            parts.append("### {} 回答要点 [{}]".format(r["id"], r["id"]))
            if not selected:
                parts.append("本轮没有可用于报告结论的信息。")
            for claim in selected:
                detail = "- [{}] {}".format(claim["id"], inline(state.claim_text(claim)))
                if claim["decision"] == "qualify":
                    detail += "\n  使用条件：" + "；".join(inline(x) for x in claim["conditions"])
                parts.append(detail)
    parts.append("### 主张审查与取舍")
    rows = []
    for claim in s["claims"]:
        rows.append([
            claim["id"], "[{}]".format(claim["source"]), inline(claim["topic"]),
            inline(claim["claim"]), DECISION_LABELS[claim["decision"]], inline(claim["reason"]),
            inline(state.claim_text(claim)) if claim["decision"] != "exclude" else "不进入结论",
            "；".join(inline(x) for x in claim.get("conditions", [])) or "无",
            "[{}]".format(claim["corrected_by"]) if claim.get("corrected_by") else "无",
        ])
    parts.append(table(CLAIM_AUDIT_HEADERS, rows))
    return "\n\n".join(parts)


def products_section(s):
    items = state.products(s)
    if not items:
        if any(r["products"] for r in s["rounds"]):
            return "本次提及的产品信息均未采纳，故本节为 N/A。"
        return "{} 未提及可识别的具体产品，故本节为 N/A。".format(s["ai_name"])
    site, claims, rows = state.SITES[s["site"]], state.usable_claims(s), []
    for item in items:
        asin = item.get("asin")
        url = "https://{}/dp/{}".format(site["domain"], asin) if asin else None
        information = []
        for cid in item["claim_ids"]:
            claim = claims[cid]
            value = "[{}] {}".format(cid, state.claim_text(claim))
            if claim["decision"] == "qualify":
                value += "；使用条件：" + "；".join(claim["conditions"])
            information.append(inline(value))
        rows.append([inline(item["name"]), asin or "未提及", "；".join(information), "[{}]".format(item["source"]), "[商品链接]({})".format(url) if url else "N/A"])
    return table(["产品名称/品牌型号", "ASIN", s["ai_name"] + " 提及信息", "来源轮次", site["site_name"] + " 链接"], rows) + "\n\n商品链接仅由本次有效正文登记的显式 ASIN 构造；未外部核验产品身份、规格、价格或可售性。产品信息只展示采纳或附条件使用的主张。"


def statistics_section(s):
    totals = state.counts(s)
    parts = ["- 研究尝试总轮次：{}\n- 有效对话次数：{}\n- 选用轮次：{}\n- 未选用轮次：{}".format(totals["attempts"], totals["valid_count"], "、".join(totals["selected_rounds"]) or "无", "、".join(x["id"] for x in totals["excluded_rounds"]) or "无")]
    if totals["excluded_rounds"]:
        parts.append(table(["轮次", "状态", "未选用原因"], [[r["id"], r["status"], inline(r["reason"])] for r in totals["excluded_rounds"]]))
    parts.append("- 结束原因：" + inline(s["assessment"]["stop_reason"]))
    for r in s["rounds"]:
        if state.effective_submission(s, r) == "unconfirmed":
            parts.append("{} 提交未确认，可能已经发送；已停止采集，未重复提交，未计入有效对话。此前有效轮次满足全部成稿门槛，按末轮获取失败例外成稿。".format(r["id"]))
        elif r["submission_status"] == "unconfirmed":
            parts.append("{} 原提交未确认，后续已在同会话确认提交及结束；原失败状态保留，未重发，未追溯计入有效对话。".format(r["id"]))
        elif r["submission_status"] == "not-attempted":
            parts.append("{} 未发送：{}；保留已编号尝试，未计入有效对话。".format(r["id"], inline(r["reason"])))
    parts.append("有效数按原始轮次状态计算；恢复事件和译文均不增加有效数或市场证据。")
    return "\n\n".join(parts)


def gaps_section(s):
    a = s["assessment"]
    parts = ["### 主要证据缺口", "\n".join("- " + inline(x) for x in a["evidence_gaps"]) or "未列出其他明确证据缺口。"]
    if a["missing"]:
        parts.append(table(["未覆盖主题", "实际追问轮次", "原因", "影响"], [[inline(g["topic"]), "、".join(g["followup_rounds"]), inline(g["reason"]), inline(g["impact"])] for g in a["missing"]]))
    parts.extend(["### {} 未提及".format(s["ai_name"]), "\n".join("- " + inline(x) for x in a["ai_not_mentioned"]) or "无", "### 对结论的影响", a["impact"]])
    last = s["rounds"][-1]
    if last["status"] != "valid":
        parts.append("末轮采集情况：{}，{}；原因：{}。".format(last["id"], last["status"], inline(last["reason"])))
        if state.effective_submission(s, last) == "unconfirmed":
            parts.append("提交未确认，可能已经发送；已停止采集，未重复提交，未计入有效对话。本报告范围与结论仅依据此前有效轮次。")
        else:
            label = "末轮未发送" if last["submission_status"] == "not-attempted" else "末轮后续确认提交" if last["submission_status"] == "unconfirmed" else "末轮已确认提交"
            parts.append(label + "，未计入有效对话；本报告范围与结论仅依据此前有效轮次。")
    return "\n\n".join(parts)


def transcript_section(s):
    result = []
    for r in s["rounds"]:
        tr = s["translations"][r["id"]]
        parts = ["### {}｜{}".format(r["id"], r["status"])]
        fields = [("实际时间", r["time"]), ("提交状态", SUBMISSION_LABELS[r["submission_status"]]), ("提交依据", r["submission_evidence"] or "未取得可靠提交依据"), ("问答归属依据", r["attribution_evidence"] or "未取得可靠归属依据"), ("正文边界依据", r["body_boundary_evidence"] or "未取得可靠正文边界依据"), ("回答完整与结束依据", r["completion_evidence"] or "未取得可靠结束依据"), ("提问目的", r["purpose"]), ("追问主题", "、".join(r["asked_topics"])), ("覆盖主题", "、".join(r["coverage"]) or "无")]
        first_browser = s["browser"]["type"]
        if r["submission_status"] != "not-attempted":
            fields.append(("发送浏览器", r.get("submission_browser", first_browser)))
        if r["answer_raw"]:
            fields.append(("正文采集浏览器", r.get("answer_browser", first_browser)))
        parts.append("\n".join("- {}：{}".format(k, inline(v)) for k, v in fields))
        question_label = "**问题原文（已确认提交）**" if r["submission_status"] == "confirmed" else "**拟发送的问题原文（未发送）**" if r["submission_status"] == "not-attempted" else "**拟发送／提交未确认的问题原文**"
        parts.extend([question_label, quote(r["question_raw"]), "**问题中文译文（辅助阅读）**", quote(tr["question_zh"]), "**{} 回答原文**".format(s["ai_name"])])
        parts.append(quote(r["answer_raw"]) if r["answer_raw"] else "未能可靠读取本轮 {} 正文；未进行复原或推测。".format(s["ai_name"]))
        parts.extend(["**回答中文译文（辅助阅读）**", quote(tr["answer_zh"]) if tr["answer_zh"] is not None else "无可翻译的回答原文；未编写答案译文。"])
        if r["status"] != "valid" and r["answer_raw"]:
            parts.append("本轮回答未计入有效证据；译文仅覆盖实际取得的部分或非有效正文。")
        if tr.get("note"):
            parts.append("翻译说明：" + inline(tr["note"]))
        for event in s["resolutions"]:
            if event["round_id"] == r["id"]:
                parts.append("后续恢复记录（不改原失败、不重发、不追溯计有效）：{}；同会话依据：{}；提交依据：{}；结束依据：{}。".format(inline(event["time"]), inline(event["continuity_evidence"]), inline(event["submission_evidence"]), inline(event["completion_evidence"])))
        parts.extend(["本轮小结：" + inline(r["summary"]), "下一步目的或结束原因：" + inline(r["next_purpose"])])
        if r["status"] != "valid":
            parts.append("未选用原因（{}）：{}".format(r["status"], inline(r["reason"])))
        result.append("\n\n".join(parts))
    return "译文由执行者生成，仅辅助阅读，不构成新增市场证据；原始问答独立保留。\n\n" + "\n\n---\n\n".join(result)


def render(s):
    errors = state.readiness(s, require_analysis=True)
    if errors:
        raise ValueError("记录尚不能成稿：\n- " + "\n- ".join(errors))
    totals, site = state.counts(s), state.SITES[s["site"]]
    values = [("技能标识", state.SKILL_NAME), ("报告规则版本", report_rule_version()), ("记录协议版本", s["skill_version"]), ("调研日期", s["date"]), ("时区", s["timezone"]), ("站点", site["site_label"]), ("站点网址", site["site_url"]), ("AI 名称", s["ai_name"]), ("输入模式", "选品调研" if s["mode"] == "research" else "Listing 优化"), ("研究尝试总轮次", totals["attempts"]), ("有效对话次数", totals["valid_count"]), ("提问语言", s["question_language"])]
    if "recorder_version" in s:
        values.append(("采集工具版本", s["recorder_version"]))
    if "entry_url" in s["browser"]:
        values.extend([("实际入场网址", s["browser"]["entry_url"]), ("入场页面语境", s["browser"]["entry_context"])])
    if "min_valid_rounds" in s:
        values.append(("本场最低有效轮数", state.min_valid_rounds(s)))
    parts = ["# " + state.report_filename(s)[:-3], "\n".join("- {}：{}".format(k, inline(v)) for k, v in values), "来源说明：本报告仅基于所选站点的本次单一 {} 会话，属于定性来源，未作外部核验。用户资料只界定对象和表达边界；推断与行动仍需验证。附录译文仅辅助阅读，不构成新增证据。".format(s["ai_name"]), "### 本次调研初始条件", "原始主题 [用户输入]：", quote(s["topic"]), "业务目标 [用户输入]：", quote(s["goal"]), "用户关注方向 [用户输入]：", quote(s["focus"])]
    parts.append("首个浏览器 " + inline(s["browser"]["type"]))
    for event in s.get("browser_switches", []):
        parts.append("浏览器切换 {} → {}，{}。{}。连续性依据为 {}。".format(
            inline(event["from"]), inline(event["to"]), inline(event["time"]),
            inline(event["reason"]), inline(event["continuity_evidence"])))
    if s["product_facts"]:
        parts.extend(["用户产品资料 [用户输入]：", "\n\n".join(quote(x) for x in s["product_facts"])])
    generated = {"dialogue_summary": dialogue_summary, "products": products_section, "statistics": statistics_section, "gaps": gaps_section, "transcript": transcript_section}
    for key, heading in zip(state.SECTION_KEYS, state.headings(s["site"], s["ai_name"])):
        if key in generated:
            content = generated[key](s)
        elif key == "recommendations":
            content = "### 选品建议\n\n" + blocks(s, s["analysis"]["sourcing"]) if s["mode"] == "research" else listing_section(s)
        else:
            content = blocks(s, s["analysis"]["sections"][key])
        if key == "prices":
            content = "本节仅记录本次 {} 提及的价格示例；未提及时如实列为缺口。真实市场价格分布为证据不足 / N/A。\n\n".format(s["ai_name"]) + content
        parts.extend(["## " + heading, content])
    result = "\n\n".join(parts) + "\n"
    from validate_report import validate_report
    errors = validate_report(s, result)
    if errors:
        raise ValueError("报告结构检查未通过：\n- " + "\n- ".join(errors))
    return result


def write_report(path, text, overwrite=False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="", dir=str(path.parent), prefix=".report-", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        if overwrite:
            os.replace(str(temporary), str(path))
        else:
            os.link(str(temporary), str(path))
    except FileExistsError:
        raise ValueError("报告已存在，未覆盖；确需重新生成时使用 --overwrite。")
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--session", required=True)
    parser.add_argument("--output-dir")
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args(argv)
    try:
        session_path = Path(args.session).expanduser().resolve()
        s = state.load(session_path)
        result = render(s)
        default = session_path.parent.parent if session_path.parent.name == ".state" else session_path.parent
        directory = Path(args.output_dir).expanduser().resolve() if args.output_dir else default
        destination = directory / state.report_filename(s)
        write_report(destination, result, args.overwrite)
        s["phase"] = "completed"
        state.save(session_path, s)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        print("生成失败：{}".format(exc), file=sys.stderr)
        return 1
    print("报告已生成：{}".format(destination))
    return 0


if __name__ == "__main__":
    sys.exit(main())
