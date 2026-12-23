#!/usr/bin/env python3
"""检查报告结构和登记字段；不校验、解码或比对 AI 回答内容。"""

import argparse
import html
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

if __package__:
    from . import state
else:
    import state


ATX = re.compile(r"^[ \t]*(#{1,6})(?:[ \t]+(.*)|$)")
LIST_ATX = re.compile(r"^[ \t]*(?:[-+*]|\d+[.)])[ \t]+(#{1,2})(?:[ \t]+(.*)|$)")
FENCE = re.compile(r"^[ \t]*(`{3,}|~{3,})(.*)$")
REF = re.compile(r"\[R(\d+)\]")
CLAIM_AUDIT_HEADERS = ["主张", "来源", "主题", "原主张", "处理", "理由", "采用表述", "使用条件", "后续更正"]
CLAIM_DECISION_LABELS = {"adopt": "采纳", "qualify": "附条件使用", "exclude": "排除"}


def report_rule_version():
    """报告显示当前包版本；记录协议版本继续由 state 固定，避免混淆。"""
    return state.package_version()


def visible_lines(text):
    """提供正文结构视图；引用与围栏内文字不作为报告标题或分析。"""
    result = []
    fence_char = None
    fence_size = 0
    for index, line in enumerate(text.splitlines()):
        if line.lstrip().startswith(">"):
            continue
        match = FENCE.match(line)
        if fence_char is not None:
            if (match and match.group(1)[0] == fence_char
                    and len(match.group(1)) >= fence_size and not match.group(2).strip()):
                fence_char = None
            continue
        if match:
            fence_char = match.group(1)[0]
            fence_size = len(match.group(1))
            continue
        result.append((index, line))
    return result


def structural_headings(text):
    headings = []
    errors = []
    previous = None
    for index, line in visible_lines(text):
        match = ATX.match(line)
        if match:
            headings.append((index, len(match.group(1)), (match.group(2) or "").strip()))
        elif LIST_ATX.match(line):
            errors.append("第 {} 行在列表内产生了额外一级或二级标题。".format(index + 1))
        elif re.match(r"^[ \t]*(?:=+|-+)[ \t]*$", line) and previous:
            prev_index, prev_line = previous
            if prev_index == index - 1 and prev_line.strip() and not ATX.match(prev_line):
                errors.append("第 {} 行产生了 Setext 标题；请只使用指定的 # 标题。".format(index + 1))
        if re.search(r"<\s*h[12](?:\s|>)", line, flags=re.I):
            errors.append("第 {} 行包含额外 HTML 一级或二级标题。".format(index + 1))
        previous = (index, line)
    return headings, errors


def visible_text(text):
    return "\n".join(line for _, line in visible_lines(text))


def heading_blocks(text, level):
    lines = text.splitlines()
    headings, _ = structural_headings(text)
    result = []
    for position, (line_no, current_level, title) in enumerate(headings):
        if current_level != level:
            continue
        end = len(lines)
        for later_line, later_level, _ in headings[position + 1:]:
            if later_level <= level:
                end = later_line
                break
        result.append((title, "\n".join(lines[line_no + 1:end])))
    return result


def single_value(text, label, errors):
    values = re.findall(r"^- " + re.escape(label) + r"：([^\n]*)$", visible_text(text), flags=re.M)
    if len(values) != 1:
        errors.append("“{}”须出现一次，实际为 {} 次。".format(label, len(values)))
        return None
    return values[0].strip()


def field_display(text):
    value = html.escape(str(text), quote=False).replace("\r", " ").replace("\n", " ")
    return value.replace("\\", "\\\\").replace("|", "\\|")


def table_fields(line):
    value = line.strip()
    if not (value.startswith("|") and value.endswith("|")):
        return None
    fields = []
    field = ""
    backslashes = 0
    for char in value[1:-1]:
        if char == "|" and backslashes % 2 == 0:
            fields.append(field.strip())
            field = ""
        else:
            field += char
        backslashes = backslashes + 1 if char == "\\" else 0
    fields.append(field.strip())
    return fields


def table_rows(text):
    rows = []
    for _, line in visible_lines(text):
        fields = table_fields(line)
        if fields is None:
            continue
        if all(re.fullmatch(r":?-{3,}:?", cell) for cell in fields):
            continue
        rows.append(fields)
    return rows


def validate_claim_audit(s, text, errors):
    audits = [body for title, body in heading_blocks(text, 3) if title == "主张审查与取舍"]
    if len(audits) != 1:
        errors.append("第九章须有且仅有一个“### 主张审查与取舍”。")
        return
    audit = audits[0]
    rows = table_rows(audit)
    if not rows or rows[0] != CLAIM_AUDIT_HEADERS:
        errors.append("第九章主张审查表须按规定顺序使用九列表头：" + "、".join(CLAIM_AUDIT_HEADERS) + "。")
        return
    lines = visible_lines(audit)
    header_index = next(index for index, (_, line) in enumerate(lines)
                        if table_fields(line) == CLAIM_AUDIT_HEADERS)
    separator = table_fields(lines[header_index + 1][1]) if header_index + 1 < len(lines) else None
    if (separator is None or len(separator) != len(CLAIM_AUDIT_HEADERS)
            or not all(re.fullmatch(r":?-{3,}:?", cell) for cell in separator)):
        errors.append("第九章主张审查表须在表头后紧接有效的九列 Markdown 分隔行。")
    claims = s["claims"]
    table_lines = [line_no for line_no, line in lines if table_fields(line) is not None]
    start = lines[header_index][0]
    if table_lines != list(range(start, start + len(claims) + 2)):
        errors.append("第九章主张审查表的表头、分隔行和全部主张行须构成一个连续表格。")
    if len(rows) - 1 != len(claims):
        errors.append("第九章主张审查表须完整列出所有登记主张，每条恰好一行。")
    if [cells[0] for cells in rows[1:]] != [claim["id"] for claim in claims]:
        errors.append("第九章主张审查表的主张编号及顺序须与登记一致，不得遗漏、重复或新增。")
    for number, (cells, claim) in enumerate(zip(rows[1:], claims), 1):
        label = "第九章主张审查表第 {} 行".format(number)
        if len(cells) != len(CLAIM_AUDIT_HEADERS):
            errors.append(label + "须有 9 个字段。")
            continue
        expected_fields = {
            0: claim["id"], 1: "[{}]".format(claim["source"]), 2: field_display(claim["topic"]),
            4: CLAIM_DECISION_LABELS[claim["decision"]],
            8: "[{}]".format(claim["corrected_by"]) if claim.get("corrected_by") else "无",
        }
        for index, expected in expected_fields.items():
            if cells[index] != expected:
                errors.append(label + "的“{}”须与登记一致。".format(CLAIM_AUDIT_HEADERS[index]))
        # 只检查审查表的结构与登记约束，不逐字核对主张、理由、采用表述等内容。
        for index in (3, 5, 6, 7):
            if not cells[index]:
                errors.append(label + "的“{}”不能为空。".format(CLAIM_AUDIT_HEADERS[index]))
        conditions = claim.get("conditions", [])
        if conditions:
            if any(field_display(condition) not in cells[7] for condition in conditions):
                errors.append(label + "的“使用条件”须包含全部登记条件。")
        elif cells[7] != "无":
            errors.append(label + "没有登记使用条件时须写“无”。")
        if claim["decision"] == "exclude" and cells[6] != "不进入结论":
            errors.append(label + "为排除项，“采用表述”须写“不进入结论”。")


def validate_products(s, text, errors):
    items = state.products(s)
    site = state.SITES[s["site"]]
    if not items:
        registered = any(r["products"] for r in s["rounds"])
        expected = "本次提及的产品信息均未采纳，故本节为 N/A。" if registered else "{} 未提及可识别的具体产品，故本节为 N/A。".format(s["ai_name"])
        if expected not in visible_text(text):
            errors.append("没有登记产品时，第十二章须显示规定的 N/A 说明。")
        if table_rows(text) or re.search(r"https?://", visible_text(text)):
            errors.append("没有登记产品时，第十二章不得新增产品表或链接。")
        return
    rows = table_rows(text)
    header = ["产品名称/品牌型号", "ASIN", s["ai_name"] + " 提及信息", "来源轮次",
              site["site_name"] + " 链接"]
    if not rows or rows[0] != header:
        errors.append("第十二章的产品表头或站点名称不正确。")
        return
    if len(rows) - 1 != len(items):
        errors.append("产品表记录数量须与有效轮次登记的产品数相同。")
        return
    for number, (cells, item) in enumerate(zip(rows[1:], items), 1):
        if len(cells) != 5:
            errors.append("产品表第 {} 行须有 5 个字段。".format(number))
            continue
        asin = item.get("asin")
        expected_url = "https://{}/dp/{}".format(site["domain"], asin) if asin else None
        # 仅核对结构化产品登记字段，不检查任何 question_raw 或 answer_raw。
        if cells[0] != field_display(item["name"]) or not cells[2]:
            errors.append("产品表第 {} 行的名称须对应登记产品，提及信息不得为空。".format(number))
        if cells[1] != (asin or "未提及"):
            errors.append("产品表第 {} 行的 ASIN 不符合登记值或“未提及”规则。".format(number))
        if cells[3] != "[{}]".format(item["source"]):
            errors.append("产品表第 {} 行的来源轮次与登记不符。".format(number))
        if asin:
            link = re.fullmatch(r"\[[^\]]+\]\((https://[^)]+)\)", cells[4])
            if not link or link.group(1) != expected_url:
                errors.append("产品表第 {} 行必须使用该站点登记 ASIN 的标准链接。".format(number))
        elif cells[4] != "N/A":
            errors.append("产品表第 {} 行没有 ASIN，链接必须为 N/A。".format(number))


def validate_statistics(s, text, errors):
    totals = state.counts(s)
    for label, key in [("研究尝试总轮次", "attempts"), ("有效对话次数", "valid_count")]:
        value = single_value(text, label, errors)
        if value is not None and value != str(totals[key]):
            errors.append("第十三章的{}与记录计算值不符。".format(label))
    selected = "、".join(totals["selected_rounds"]) or "无"
    excluded = totals["excluded_rounds"]
    if single_value(text, "选用轮次", errors) != selected:
        errors.append("选用集合须恰好包含全部有效轮次并按原顺序排列。")
    excluded_ids = "、".join(item["id"] for item in excluded) or "无"
    if single_value(text, "未选用轮次", errors) != excluded_ids:
        errors.append("未选用集合须列出全部非有效轮次，没有时写“无”。")
    rows = table_rows(text)
    if excluded:
        if not rows or rows[0] != ["轮次", "状态", "未选用原因"] or len(rows) != len(excluded) + 1:
            errors.append("未选用轮次表的表头或数量不正确。")
        else:
            for cells, item in zip(rows[1:], excluded):
                if (len(cells) != 3 or cells[0] != item["id"] or cells[1] != item["status"]
                        or not cells[2]):
                    errors.append("未选用轮次须对应登记的编号、状态并提供具体原因。")
    elif rows:
        errors.append("全部轮次有效时，不应生成未选用轮次表。")
    if not single_value(text, "结束原因", errors):
        errors.append("第十三章必须说明实际停止原因。")
    content = visible_text(text)
    if any(state.effective_submission(s, item) == "unconfirmed" for item in s["rounds"]):
        for phrase in ["提交未确认", "可能已经发送", "已停止采集", "未重复提交", "未计入有效对话"]:
            if phrase not in content:
                errors.append("末轮提交未确认时，第十三章缺少披露：{}。".format(phrase))
    if any(item["submission_status"] == "not-attempted" for item in s["rounds"]) and "未发送" not in content:
        errors.append("存在未发送尝试时，第十三章须明确披露“未发送”。")


def has_content(text):
    return bool(re.sub(r"^[ \t]*>[ \t]?", "", text, flags=re.M).strip())


def validate_listing(s, text, errors):
    groups = heading_blocks(text, 4)
    english = state.SITES[s["site"]]["english"]
    expected = ["原始标题", "标题评审", "原始五点", "五点评审", "中文改写文案",
                english + "改写文案", "广告建议", "图片建议", "产品改进建议", "待补充信息／证明"]
    if [name for name, _ in groups] != expected:
        errors.append("Listing 第十一章须按顺序完整提供原文、评审、双语成稿、广告、图片、产品改进及待补证明。")
        return
    data = dict(groups)
    for name, body in groups:
        if not has_content(body):
            errors.append("Listing 必需项“{}”不能为空。".format(name))
    sets = [
        ("原始五点", ["原始五点 {} [用户输入]".format(number) for number in range(1, 6)]),
        ("五点评审", ["第 {} 点评审".format(number) for number in range(1, 6)]),
        ("中文改写文案", ["中文标题"] + ["中文五点 {}".format(number) for number in range(1, 6)]),
        (english + "改写文案", ["英文标题"] + ["英文五点 {}".format(number) for number in range(1, 6)]),
    ]
    for name, required in sets:
        entries = heading_blocks(data[name], 5)
        if [heading for heading, _ in entries] != required:
            errors.append("“{}”的五项集合或标题不完整、数量错误或顺序错误。".format(name))
        for heading, body in entries:
            if not has_content(body):
                errors.append("“{}”须提供完整内容。".format(heading))
    if "[用户输入]" not in visible_text(data["原始标题"]):
        errors.append("原始标题须标注 [用户输入]。")
    h3 = [name for name, _ in heading_blocks(text, 3)]
    if h3 != ["运营优化建议"]:
        errors.append("Listing 第十一章必须以“### 运营优化建议”组织内容。")


def validate_transcript(s, text, errors):
    blocks = heading_blocks(text, 3)
    expected = ["{}｜{}".format(item["id"], item["status"]) for item in s["rounds"]]
    if [name for name, _ in blocks] != expected:
        errors.append("完整日志须按编号顺序保留全部研究尝试及实际状态。")
        return
    for (_, body), item in zip(blocks, s["rounds"]):
        content = visible_text(body)
        for label in ["实际时间", "提交状态", "提交依据", "问答归属依据", "正文边界依据",
                      "回答完整与结束依据", "提问目的", "追问主题", "覆盖主题"]:
            if not single_value(body, label, errors):
                errors.append("{} 日志缺少{}。".format(item["id"], label))
        if item["submission_status"] == "confirmed":
            question_label = "**问题原文（已确认提交）**"
        elif item["submission_status"] == "not-attempted":
            question_label = "**拟发送的问题原文（未发送）**"
        else:
            question_label = "**拟发送／提交未确认的问题原文**"
        answer_label = "**{} 回答原文**".format(s["ai_name"])
        question_zh_label = "**问题中文译文（辅助阅读）**"
        answer_zh_label = "**回答中文译文（辅助阅读）**"
        labels = [question_label, question_zh_label, answer_label, answer_zh_label]
        for label in labels:
            if content.splitlines().count(label) != 1:
                errors.append("{} 日志的身份标签缺失或重复：{}。".format(item["id"], label.strip("*")))
        body_lines = body.splitlines()
        if all(label in body_lines for label in labels):
            positions = [body_lines.index(label) for label in labels]
            if positions != sorted(positions):
                errors.append("{} 须按问题原文、问题译文、回答原文、回答译文的顺序展示。".format(item["id"]))
            else:
                regions = [body_lines[start + 1:end] for start, end in zip(positions, positions[1:] + [len(body_lines)])]
                quoted = [any(line.startswith(">") and line[1:].strip() for line in region) for region in regions]
                for index in (0, 1):
                    if not quoted[index]:
                        errors.append("{} 的{}须有非空引用块。".format(item["id"], labels[index].strip("*")))
                has_answer = s["translations"][item["id"]]["answer_zh"] is not None
                if has_answer:
                    for index in (2, 3):
                        if not quoted[index]:
                            errors.append("{} 的{}须有非空引用块。".format(item["id"], labels[index].strip("*")))
                else:
                    markers = ["未能可靠读取本轮 {} 正文；未进行复原或推测。".format(s["ai_name"]), "无可翻译的回答原文；未编写答案译文。"]
                    for index, marker in zip((2, 3), markers):
                        if quoted[index] or marker not in regions[index]:
                            errors.append("{} 没有回答时须使用对应缺失说明，不能出现回答或译文引用块。".format(item["id"]))
        for label in ["本轮小结：", "下一步目的或结束原因："]:
            if not any(line.startswith(label) and line[len(label):].strip() for line in content.splitlines()):
                errors.append("{} 日志缺少{}。".format(item["id"], label.rstrip("：")))
        if item["status"] != "valid" and "未选用原因（{}）：".format(item["status"]) not in content:
            errors.append("{} 的非有效日志须标注未选用原因。".format(item["id"]))
    separator_lines = [index for index, line in visible_lines(text) if line.strip() == "---"]
    if len(separator_lines) != max(0, len(s["rounds"]) - 1):
        errors.append("日志只应在相邻轮次之间使用 ---，最后一轮之后不加分隔线。")
    lines = text.splitlines()
    for index in separator_lines:
        if (index == 0 or index + 1 >= len(lines) or lines[index - 1].strip() or lines[index + 1].strip()):
            errors.append("日志分隔线前后必须留空行。")
    # 有意只检查身份、轮次与布局，不读取 session 中的问题/回答进行内容比较。


def validate_claim_references(s, entries, text, label, errors):
    """只核对结构化引用集合，不比较分析文字、译文或原始问答。"""
    expected = {cid for block in entries for cid in block["claim_ids"]}
    content = visible_text(text)
    found = {"C" + number for number in re.findall(r"\[C([1-9][0-9]*)\]", content)}
    if found != expected:
        errors.append(label + " 的主张引用缺失或包含未关联、已排除的主张。")
    claims = state.usable_claims(s)
    expected_sources = {claims[cid]["source"] for cid in expected}
    sources = {"R" + number for number in REF.findall(content)}
    if not expected_sources.issubset(sources):
        errors.append(label + " 缺少已关联主张的来源轮次引用。")


def validate_report(s, text):
    errors = state.readiness(s, require_analysis=True)
    if errors:
        return ["记录尚不能成稿：" + error for error in errors]
    if not isinstance(text, str) or not text.strip():
        return ["报告内容为空或不是文本。"]
    headings, structural_errors = structural_headings(text)
    errors.extend(structural_errors)
    h1 = [title for _, level, title in headings if level == 1]
    if h1 != [state.report_filename(s)[:-3]]:
        errors.append("报告必须只有一个与规定文件名对应的一级标题。")
    elif not headings or headings[0][1] != 1:
        errors.append("规定的一级标题必须位于所有章节之前。")
    h2 = [title for _, level, title in headings if level == 2]
    if h2 != state.headings(s["site"], s["ai_name"]):
        errors.append("报告必须恰好包含所选站点的 15 个固定二级标题，并保持规定顺序。")
        return errors
    sections = {key: body for key, (_, body) in zip(state.SECTION_KEYS, heading_blocks(text, 2))}
    first_h2 = next(index for index, level, _ in headings if level == 2)
    preface = "\n".join(text.splitlines()[:first_h2])
    site = state.SITES[s["site"]]
    totals = state.counts(s)
    author = single_value(preface, "技能标识", errors)
    original = author == s["skill_name"] == state.ORIGINAL_NAME
    historical = author == state.PREVIOUS_NAME and s["skill_name"] == state.PREVIOUS_NAME
    declared_version = single_value(preface, "报告规则版本", errors)
    version = report_rule_version()
    if historical:
        if declared_version in ("1.2.1", "1.3.0"):
            version = declared_version
        else:
            errors.append("未核验该历史报告规则版本。可在项目副本中根据原始记录重建报告。")
    elif "recorder_version" not in s and (declared_version == "1.2.0" or
                                          ("min_valid_rounds" not in s and declared_version in ("1.0.0", "1.1.0"))):
        version = declared_version
    expected_preface = {
        "调研日期": field_display(s["date"]), "时区": field_display(s["timezone"]),
        "技能标识": author if historical or original else state.SKILL_NAME,
        "报告规则版本": version, "记录协议版本": s["skill_version"],
        "站点": site["site_label"], "站点网址": site["site_url"], "AI 名称": s["ai_name"],
        "输入模式": "选品调研" if s["mode"] == "research" else "Listing 优化",
        "研究尝试总轮次": str(totals["attempts"]), "有效对话次数": str(totals["valid_count"]),
    }
    if "min_valid_rounds" in s:
        expected_preface["本场最低有效轮数"] = str(state.min_valid_rounds(s))
    if "recorder_version" in s:
        expected_preface["采集工具版本"] = s["recorder_version"]
    if "entry_url" in s["browser"]:
        expected_preface["实际入场网址"] = field_display(s["browser"]["entry_url"])
        expected_preface["入场页面语境"] = field_display(s["browser"]["entry_context"])
    for label, expected_value in expected_preface.items():
        if single_value(preface, label, errors) != expected_value:
            errors.append("报告开头的{}不符合本次记录。".format(label))
    prefix = visible_text(preface)
    for label in ["来源说明：", "本次单一 " + s["ai_name"] + " 会话", "定性来源", "未作外部核验",
                  "原始主题 [用户输入]：", "用户关注方向 [用户输入]："]:
        if label not in prefix:
            errors.append("报告开头缺少必需说明：{}。".format(label))
    valid_ids = set(totals["selected_rounds"])
    for key in state.SECTION_KEYS[:-1]:
        content = visible_text(sections[key])
        for number in REF.findall(content):
            if "R" + number not in valid_ids:
                errors.append("分析章节引用了非有效或不存在的轮次 [R{}]。".format(number))
    for key in state.ANALYSIS_KEYS:
        validate_claim_references(s, s["analysis"]["sections"][key], sections[key], key, errors)
    if s["mode"] == "research":
        validate_claim_references(s, s["analysis"]["sourcing"], sections["recommendations"], "选品建议", errors)
    else:
        listing_sections = dict(heading_blocks(sections["recommendations"], 4))
        listing = s["analysis"]["listing"]
        for heading, key in [("标题评审", "title_review"), ("广告建议", "ads"), ("图片建议", "images"), ("产品改进建议", "improvements"), ("待补充信息／证明", "pending_proof")]:
            validate_claim_references(s, listing[key], listing_sections.get(heading, ""), heading, errors)
        all_reviews = [block for review in listing["bullet_reviews"] for block in review]
        validate_claim_references(s, all_reviews, listing_sections.get("五点评审", ""), "五点评审", errors)
    product_entries = [{"claim_ids": item["claim_ids"]} for item in state.products(s)]
    validate_claim_references(s, product_entries, sections["products"], "产品信息", errors)
    if "本次 {} 提及的价格示例".format(s["ai_name"]) not in visible_text(sections["prices"]):
        errors.append("价格章须限定为本次 AI 提及的价格示例。")
    if "证据不足 / N/A" not in visible_text(sections["prices"]):
        errors.append("价格章须说明真实市场价格分布为证据不足 / N/A。")
    for key in state.SECTION_KEYS:
        if not has_content(sections[key]):
            errors.append("章节“{}”不能为空。".format(key))
    registered_urls = {"https://{}/dp/{}".format(site["domain"], item["asin"])
                       for item in state.products(s) if item.get("asin")}
    for key in state.SECTION_KEYS[:-1]:
        content = visible_text(sections[key])
        targets = set(re.findall(r"https?://[^\s<>\[\]()]+", content))
        targets.update(re.findall(r"\[[^\]]*\]\(([^\s)]+)\)", content))
        for url in targets:
            parsed = urlsplit(url)
            host = (parsed.hostname or "").lower()
            is_amazon = re.search(r"(?:^|\.)amazon\.", host)
            relative_product = not host and re.search(r"^/(?:dp|gp/product)/", parsed.path)
            if (is_amazon or relative_product) and url not in registered_urls:
                errors.append("分析中的 Amazon 链接必须来自本次登记产品且使用所选站点标准链接：{}".format(url))
    validate_products(s, sections["products"], errors)
    validate_statistics(s, sections["statistics"], errors)
    validate_claim_audit(s, sections["dialogue_summary"], errors)
    gaps = [name for name, _ in heading_blocks(sections["gaps"], 3)]
    if gaps != ["主要证据缺口", s["ai_name"] + " 未提及", "对结论的影响"]:
        errors.append("第十四章须分别列出主要证据缺口、AI 未提及及对结论的影响。")
    last = s["rounds"][-1]
    if last["status"] != "valid":
        gap_text = visible_text(sections["gaps"])
        required = ["末轮采集情况：{}，{}；原因：".format(last["id"], last["status"]),
                    "未计入有效对话", "本报告范围与结论仅依据此前有效轮次"]
        if state.effective_submission(s, last) == "unconfirmed":
            required.extend(["提交未确认", "可能已经发送", "已停止采集", "未重复提交"])
        elif last["submission_status"] == "not-attempted":
            required.append("末轮未发送")
        else:
            required.append("末轮后续确认提交" if last["submission_status"] == "unconfirmed" else "末轮已确认提交")
        if any(phrase not in gap_text for phrase in required):
            errors.append("第十四章须披露末轮非有效状态、提交情况及其对结论的影响。")
    if s["mode"] == "listing":
        validate_listing(s, sections["recommendations"], errors)
    elif "选品建议" not in [name for name, _ in heading_blocks(sections["recommendations"], 3)]:
        errors.append("选品模式第十一章缺少“### 选品建议”。")
    validate_transcript(s, sections["transcript"], errors)
    return list(dict.fromkeys(errors))


def main(argv=None):
    parser = argparse.ArgumentParser(description="检查报告结构、计数、引用、产品字段及 Listing 必需项。")
    parser.add_argument("--session", required=True, help="内部 session.json 路径")
    parser.add_argument("--report", required=True, help="待检查的 Markdown 报告路径")
    args = parser.parse_args(argv)
    try:
        session = state.load(Path(args.session).expanduser())
        with Path(args.report).expanduser().open("r", encoding="utf-8", newline="") as stream:
            report = stream.read()
        errors = validate_report(session, report)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print("检查失败：{}".format(exc), file=sys.stderr)
        return 1
    if errors:
        print("报告检查未通过：\n- " + "\n- ".join(errors), file=sys.stderr)
        return 1
    print("报告结构、计数、引用、产品字段及模式必需项检查通过。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
