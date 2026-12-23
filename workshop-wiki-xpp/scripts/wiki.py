#!/usr/bin/env python3
"""Render the reviewed consumer evidence as a portable local encyclopedia."""
import argparse
from collections import defaultdict
import hashlib
import html
import importlib.util
import json
import os
from pathlib import Path
import re
from string import Template
import tempfile
from urllib.parse import quote

HERE = Path(__file__).resolve().parents[1]
ASSETS = HERE / "assets"
STATUSES = {"complete": "已完成", "partial": "部分完成", "pending": "待开始"}
DECISIONS = {"adopt": "可采用", "qualify": "有使用条件", "exclude": "已排除"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def peer(skill, script):
    path = HERE.parent / skill / "scripts" / (script + ".py")
    require(path.is_file(), f"请安装同一版 Workshop 套件所需的 {skill}")
    spec = importlib.util.spec_from_file_location(script, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def text_field(row, key):
    value = row.get(key)
    require(isinstance(value, str) and value.strip(), f"缺少文字字段 {key}")
    return value


def esc(value):
    return html.escape(str(value), quote=True)


def anchor(key, label):
    return f'<a href="#{esc(key)}">{esc(label)}</a>'


def local_link(path, label):
    return f'<a href="../{quote(path, safe="/")}">{esc(label)}</a>'


def project_file(root, name):
    require(isinstance(name, str) and name and not Path(name).is_absolute(), "需要项目内的相对路径")
    path = (root / name).resolve()
    require(root in path.parents and path.is_file(), f"项目原件不存在或在项目以外　{name}")
    return path


def layout(config, entries):
    first = next(iter(entries))
    groups = config.get("groups", [{"id": "questions", "label": "使用与选购", "entries": list(entries)}])
    group_ids, members = set(), []
    for group in groups:
        key = text_field(group, "id")
        require(re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", key) and key != "all" and key not in group_ids, "分类编号重复或无效")
        group_ids.add(key)
        text_field(group, "label")
        require(isinstance(group.get("entries"), list) and group["entries"], "分类需要列出有效问题")
        members.extend(group["entries"])
    require(len(members) == len(set(members)) and set(members) == set(entries), "分类必须恰好包含所有已审问题各一次")
    start = config.get("start", {"id": first, "label": entries[first]["question"]})
    require(start["id"] in entries, "首页阅读入口缺少对应问题")
    text_field(start, "label")
    return groups, start


def evidence_links(item):
    links = [local_link(item["file"], "查看留存原件")]
    if item.get("verification", {}).get("url"):
        links.append(f'<a href="{esc(item["verification"]["url"])}">查看来源网页</a>')
    return " · ".join(links)


def citation_group(label, keys, references, independent):
    items = []
    for ref in dict.fromkeys(keys):
        link = anchor(*references[ref])
        item = independent.get(ref)
        if item and item.get("verification"):
            link += " · " + evidence_links(item)
        items.append("<li>" + link + "</li>")
    if not items:
        return ""
    return f'<p><strong>{esc(label)}</strong></p><ul>' + "".join(items) + "</ul>"


def entry_visual(row):
    visual = row.get("visual")
    if visual is None:
        return ""
    require(isinstance(visual, dict), f'{row["id"]} 的配图说明须为对象')
    if visual.get("type") == "steps":
        items = visual.get("items")
        require(isinstance(items, list) and len(items) >= 2 and all(isinstance(i, dict) for i in items),
                f'{row["id"]} 的操作图需要至少两个步骤')
        steps = "".join(f'<li><b>{esc(text_field(i, "label"))}</b><span>{esc(text_field(i, "detail"))}</span></li>'
                        for i in items)
        return '<ol class="workflow" aria-label="操作顺序">' + steps + '</ol>'
    require(visual.get("type") == "comparison", f'{row["id"]} 的图表类型无效')
    headings, cases = visual.get("headings"), visual.get("rows")
    require(isinstance(headings, list) and len(headings) >= 2 and isinstance(cases, list) and cases,
            f'{row["id"]} 的对照表缺少表头或数据行')
    require(all(isinstance(value, str) and value.strip() for value in headings), "表头需要文字")
    header = "".join(f'<th scope="col">{esc(value)}</th>' for value in headings)
    body = []
    for case in cases:
        require(isinstance(case, list) and len(case) == len(headings)
                and all(isinstance(value, str) and value.strip() for value in case), "对照表行与表头不匹配")
        cells = "".join(f'<td>{esc(value)}</td>' for value in case[1:])
        body.append(f'<tr><th scope="row">{esc(case[0])}</th>{cells}</tr>')
    return ('<div class="table-scroll" role="region" aria-label="方案对照" tabindex="0"><table>'
            f'<thead><tr>{header}</tr></thead><tbody>' + "".join(body) + '</tbody></table></div>')


def review_note(row):
    notes = []
    for revision in row.get("review_history", []):
        if revision["review_version"] != row["review_version"]:
            notes.append(f'<li><time>{esc(revision["at"])}</time> · {esc(revision["review_state"])}'
                         f'<p>{esc(revision["reason"])}</p></li>')
    history = '<h4>此前的审定意见</h4><ol>' + "".join(notes) + '</ol>' if notes else ''
    return ('<details class="refs revision"><summary>为什么这样审定</summary>'
            f'<p>{esc(row["reason"])}</p><small>{esc(row["id"])} · 本题版本 '
            f'<code class="review-version">{esc(row["review_version"])}</code></small>'
            + history + '</details>')


def article(key, row, group, entries, references, independent, rounds, first):
    title, lead, status = row["question"], row["answer"], row.get("status")
    keywords = " ".join([key, title, *row.get("aliases", []), lead, row["conditions"],
                         row["counterexample"], row["next_check"], status or "", row.get("decision", ""),
                         row.get("section", ""), row.get("reason", ""), row.get("review_state", "")])
    ref_ids = list(dict.fromkeys(row.get("sources", []) + row.get("counter_sources", [])))
    keywords = " ".join([keywords, *(f"{ref} {references[ref][1]}" for ref in ref_ids)])
    parts = [f'<details class="q" id="{esc(key)}" data-group="{esc(group)}" data-search="{esc(keywords)}"'
             + (" open" if key == first else "") + f'><summary>{esc(title)}</summary><div class="qbody">',
             f'<p class="lead">{esc(lead)}</p>']
    if row.get("review_state"):
        parts.append(f'<div class="verdict"><b>{esc(row["review_state"])}</b> {esc(row["claim_kind"])}</div>')
        uses = "、".join(row["allowed_uses"]).replace("待验证", "设计验证")
        parts.append(f'<p><strong>允许用途</strong>　{esc(uses)}</p>')
        parts.append(f'<p><strong>影响哪个决定</strong>　{esc(row["decision"])}</p>')
        parts.append(entry_visual(row))
    elif status:
        parts.append(f'<p><strong>审校结果</strong>　{esc(status)}</p>')
    parts.extend([f'<p><strong>适用条件</strong>　{esc(row["conditions"])}</p>',
                  f'<p><strong>最强反例</strong>　{esc(row["counterexample"])}</p>',
                  f'<div class="check"><b>待验证事项</b>{esc(row["next_check"])}</div>'])
    citations = (citation_group("判断依据", row.get("sources", []), references, independent)
                 + citation_group("反例的出处", row.get("counter_sources", []), references, independent)
                 + citation_group("补证对应的双语问答", rounds, references, independent))
    if citations:
        opened = ' open' if status == "证据冲突" else ''
        parts.append(f'<details class="refs"{opened}><summary>查看这条回答的依据</summary>{citations}</details>')
    if row.get("review_state"):
        parts.append(review_note(row))
    related = " ".join(anchor(k, entries[k]["question"]) for k in row.get("related", []))
    if related:
        parts.append('<p class="related">接着读　' + related + '</p>')
    return "".join(parts) + "</div></details>"


def backlinks(keys, entries, evidence_id=None):
    links = []
    for key in sorted(set(keys)):
        entry = entries[key]
        link = anchor(key, entry["question"])
        if evidence_id:
            roles = [label for field, label in (("sources", "判断依据"), ("counter_sources", "反例出处"))
                     if evidence_id in entry.get(field, [])]
            link += "（" + "、".join(roles) + "）"
        links.append(link)
    return '<p class="backrefs"><strong>用到这份材料的问题</strong>　' + " · ".join(links) + '</p>' if links else ""


def evidence_card(item, citing, entries, references):
    key = item["id"]
    parts = [f'<details class="evidence sourceitem" id="src-{esc(key)}"><summary><span class="sourcetype">'
             f'{esc(item["kind"])}</span> {esc(item["title"])}</summary><div class="sourcebody"><p>{esc(item["text"])}</p>']
    if item.get("quote"):
        parts.append(f'<blockquote>{esc(item["quote"])}</blockquote>')
    if item.get("verification"):
        verification = item["verification"]
        parts.extend([f'<p><strong>适用范围</strong>　{esc(verification["scope"])}</p>',
                      f'<p>站点　{esc(verification["site"])} · 查阅日期　{esc(verification["accessed_on"])}</p>'])
        rounds = " · ".join(anchor(*references[r]) for r in verification["rounds"])
        if rounds:
            parts.append('<p><strong>补证对应的双语问答</strong>　' + rounds + '</p>')
    parts.extend([f'<p class="locator">在原件里找　{esc(item["locator"])}</p>',
                  '<p>' + evidence_links(item) + '</p>',
                  backlinks(citing[key], entries, key), '</div></details>'])
    return "".join(parts)


def bilingual(label, lang, question, answer, original_id=None):
    if not question and not answer:
        return ""
    cls = "bilingual original" if original_id else "bilingual"
    opened = f' id="{esc(original_id)}"' if original_id else " open"
    return (f'<details class="{cls}"{opened}><summary>{label}</summary><div lang="{esc(lang)}">'
            f'<p><strong>提问</strong></p><p class="raw">{esc(question or "")}</p>'
            f'<p><strong>购物助手回答</strong></p><p class="raw">{esc(answer or "")}</p></div></details>')


def session_card(session, record, citing, entries):
    sid = session["id"]
    claims = defaultdict(list)
    for claim in record["claims"]:
        claims[claim["source"]].append(claim)
    topic = re.sub(rf'^{re.escape(sid)}\s*', "", record["topic"])
    origin = "历史场" if session["origin"] == "history" else "本案场"
    links = [local_link(session["record"], "原始对话记录")]
    if session.get("report"):
        links.insert(0, local_link(session["report"], "本场完整报告"))
    parts = [f'<details class="session sourceitem" id="session-{esc(sid)}"><summary>{esc(topic)} '
             f'<small>· {len(record["rounds"])} 轮</small></summary><div class="sourcebody">',
             f'<p>{esc(sid)} · {origin} · {STATUSES[session["status"]]}</p>', "<p>" + " · ".join(links) + "</p>"]
    for index, rnd in enumerate(record["rounds"], 1):
        rid = rnd["id"]
        key = f"{sid}-{rid}"
        tr = record.get("translations", {}).get(rid, {})
        title = tr.get("question_zh") or rnd["question_raw"]
        parts.append(f'<details class="round sourceitem" id="round-{esc(key)}"><summary>第 {index} 轮 · '
                     f'{esc(title.splitlines()[0])}</summary><div class="sourcebody">')
        if rnd["status"] != "valid":
            parts.append(f'<p>未计入有效问答。{esc(rnd.get("reason") or "本轮尚未完成。")}</p>')
        parts.append(bilingual("中文译文", "zh-CN", tr.get("question_zh"), tr.get("answer_zh")))
        english = record.get("question_language") in ("en", "en-US", "en-GB", "English", "英语", "英文")
        parts.append(bilingual("英文原话" if english else "对话原话", "en" if english else "und",
                               rnd.get("question_raw"), rnd.get("answer_raw"), "original-" + key))
        refs = set(citing[key])
        for claim in claims[rid]:
            cid = sid + "-" + claim["id"]
            refs.update(citing[cid])
            extra = [claim.get("qualified_text"), *claim.get("conditions", [])] if claim["decision"] == "qualify" else []
            details = "<br>".join(esc(s) for s in dict.fromkeys([claim["reason"], *extra]) if s)
            parts.append(f'<p class="claim" id="claim-{esc(cid)}"><strong>{DECISIONS[claim["decision"]]}</strong>'
                         f'　{esc(claim["claim"])}<br>{details}<br>' + anchor("original-" + key, "查看对应原问原答") + "</p>")
        parts.extend([backlinks(refs, entries), "</div></details>"])
    return "".join(parts) + "</div></details>"


def published_chat_card(key, item, references, citing, entries):
    target, label = references[key]
    parts = [f'<details class="session sourceitem" id="{esc(target)}"><summary>{esc(label)}</summary><div class="sourcebody">']
    if "question_raw" in item:
        parts.extend([bilingual("中文译文", "zh-CN", item.get("question_zh"), item.get("answer_zh")),
                      bilingual("对话原话", "und", item["question_raw"], item["answer_raw"], "original-" + key)])
    else:
        parts.append(f'<p>{esc(item.get("qualified_text") or item["title"])}</p><p>{esc(item["reason"])}</p>')
        if item.get("related") in references:
            parts.append(anchor(*references[item["related"]]))
    parts.extend([f'<p class="locator">{esc(item["locator"])}</p>', local_link(item["file"], "打开对话原件"),
                  backlinks(citing[key], entries), "</div></details>"])
    return "".join(parts)


def illustration(root, config, independent):
    picture = config.get("image")
    if not picture:
        return "", {}
    source = picture["source"]
    require(source in independent, "首页实图须指向一条独立来源")
    path = project_file(root, picture["file"])
    data = path.read_bytes()
    suffix = path.suffix.lower()
    signatures = {".png": b"\x89PNG\r\n\x1a\n", ".jpg": b"\xff\xd8\xff", ".jpeg": b"\xff\xd8\xff",
                  ".gif": b"GIF8", ".webp": b"RIFF"}
    require(suffix in signatures and data.startswith(signatures[suffix]), f"实图格式与扩展名不符　{path.name}")
    require(suffix not in (".jpg", ".jpeg") or data.rstrip().endswith(b"\xff\xd9"), f"JPEG 文件不完整　{path.name}")
    require(suffix != ".webp" or data[8:12] == b"WEBP", f"WebP 文件不完整　{path.name}")
    alt = text_field(picture, "alt")
    dest = Path("图片") / path.name
    caption = esc(text_field(picture, "caption")) + " · " + anchor("src-" + source, picture.get("source_label", "查看图片依据"))
    figure = (f'<figure><img src="{quote(dest.as_posix(), safe="/")}" width="370" height="370" alt="{esc(alt)}">'
              f'<figcaption>{caption}</figcaption></figure>')
    return figure, {Path("维基百科") / dest: data}


def stamp(root, paths):
    digest = hashlib.sha256()
    for name in sorted(set(paths)):
        original = project_file(root, name)
        digest.update(name.encode("utf-8") + b"\0" + hashlib.sha256(original.read_bytes()).digest())
    return digest.hexdigest()


def legacy_page(entries, references):
    # Old research reports used the bare evidence / round / claim ID as their fragment.
    aliases = {key: key for key in entries}
    aliases.update({key: target for key, (target, _) in references.items()})
    targets = json.dumps(aliases, ensure_ascii=True).replace("<", "\\u003c")
    links = "".join(f'<li id="{esc(old)}"><a href="../维基百科/index.html#{esc(new)}">{esc(old)}</a></li>'
                    for old, new in aliases.items())
    return f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>品类百科</title>
<meta name="generator" content="workshop-wiki">
<a href="../维基百科/index.html">打开品类百科</a><script>
const aliases = {targets};
const key = decodeURIComponent(location.hash.slice(1));
location.replace("../维基百科/index.html" + (key ? "#" + encodeURIComponent(Object.hasOwn(aliases, key) ? aliases[key] : key) : ""));
</script><noscript><ul>{links}</ul></noscript></html>
'''


SECTIONS = (
    ("overview", "品类全貌"),
    ("choice", "消费者选择"),
    ("use", "产品使用"),
    ("opportunity", "机会与验证"),
)


def published_layout(entries):
    groups = []
    for category, label in SECTIONS:
        keys = [key for key, row in entries.items() if row["section"] == label]
        if keys:
            groups.append({"id": category, "label": label, "entries": keys})
    return groups


def edition_metadata(project, edition):
    site = {"US": "美国站", "UK": "英国站"}.get(project.get("site"), "")
    return " · ".join(x for x in (site, "审定版 " + edition["version"][:12]) if x)


def empty_edition(project, edition):
    title = project.get("direction") or "品类问答"
    cause = "本批问题待补证或复核后发布。" if edition["withheld"] else "主编提交研究材料后，由独立复核审定第一批问题。"
    css = (ASSETS / "wiki.css").read_text(encoding="utf-8")
    page = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{esc(title)}｜消费者百科</title><style>{css}</style></head>
<body><header><div class="wrap top">消费者百科</div></header><main class="wrap">
<div class="hero no-image"><div><p class="cap">{esc(edition_metadata(project, edition))}</p><h1>{esc(title)}</h1>
<p class="intro">暂无可发布的审定条目</p><p>{cause}</p></div></div></main></body></html>"""
    return {Path("维基百科/index.html"): page.encode(), Path("consumer/品类百科.html"): legacy_page({}, {}).encode()}, {
        "questions": 0, "independent": 0, "opened_sessions": 0, "valid_rounds": 0}


def make_book(root):
    project = read(root / "project.json") if (root / "project.json").is_file() else {}
    edition = None
    if project.get("research_workflow") == "editorial-v1" or (root / "consumer/adjudication.json").exists():
        edition = peer("workshop-research-review-xpp", "adjudication").load_edition(root)
        require(edition is not None, "本案已启用独立复核，请核对审定材料")
    config_file = root / "consumer" / "wiki.json"
    if edition is not None:
        entries = {row["id"]: row for row in edition["entries"]}
        if not entries:
            return empty_edition(project, edition)
        config = {"groups": published_layout(entries), "caption": edition_metadata(project, edition)}
        first = config["groups"][0]["entries"][0]
        config.update(start={"id": first, "label": entries[first]["question"]}, intro=entries[first]["answer"])
        raw = {"site": project.get("site"), "evidence": edition["evidence"]}
        receipts = []
        paths = []
    else:
        raw, receipts, _, entries = peer("workshop-consumer-research-xpp", "consumer").load_case(root, check_archived_quotes=True)
        require(entries, "消费者输入缺少已审问题条目")
        config = read(config_file) if config_file.is_file() else {}
        paths = ["consumer/research.json"]
        if config_file.is_file():
            paths.append("consumer/wiki.json")
    title = config.get("title") or project.get("direction") or "品类问答"
    groups, start = layout(config, entries)
    first = start["id"]
    independent = {x["id"]: x for x in raw.get("evidence", [])}
    references = {k: ("src-" + k, v["kind"] + " · " + v["title"]) for k, v in independent.items()}
    paths.extend(x["file"] for x in independent.values())
    if project:
        paths.append("project.json")
    sessions = []
    for session in raw.get("sessions", []):
        path = project_file(root, session["record"])
        record = read(path)
        paths.append(session["record"])
        if session.get("report"):
            paths.append(session["report"])
        sid = session["id"]
        sessions.append((session, record))
        for rnd in record["rounds"]:
            key = f'{sid}-{rnd["id"]}'
            references[key] = ("round-" + key, f'购物助手 · {sid} {rnd["id"]}')
        for claim in record["claims"]:
            key = f'{sid}-{claim["id"]}'
            references[key] = ("claim-" + key, "购物助手 · " + claim["claim"])
    chat_sources = {}
    if edition is not None:
        chat_sources = {k: item for k, item in edition["sources"].items() if k not in independent}
        for key, item in chat_sources.items():
            prefix = "round-" if "question_raw" in item else "claim-"
            references[key] = (prefix + key, "购物助手 · " + key)
            paths.append(item["file"])

    citing = defaultdict(set)
    rounds_by_entry = {}
    for k, row in entries.items():
        rounds = []
        for ref in dict.fromkeys(row.get("sources", []) + row.get("counter_sources", [])):
            citing[ref].add(k)
            if ref in chat_sources and chat_sources[ref].get("related"):
                rounds.append(chat_sources[ref]["related"])
            if ref in independent and independent[ref].get("verification"):
                rounds.extend(independent[ref]["verification"]["rounds"])
        rounds_by_entry[k] = list(dict.fromkeys(rounds))
        for rid in rounds_by_entry[k]:
            citing[rid].add(k)

    all_ids = (["top", "questions", "search", "result", "empty", "reset", "sources", *entries]
               + [target for target, _ in references.values()] + ["session-" + s["id"] for s, _ in sessions]
               + ["original-" + s["id"] + "-" + r["id"] for s, rec in sessions for r in rec["rounds"]
                  if r.get("question_raw") or r.get("answer_raw")])
    all_ids.extend("original-" + key for key, item in chat_sources.items() if "question_raw" in item)
    require(len(set(all_ids)) == len(all_ids), "问题或来源编号与页面锚点重名")
    filters, sections = [], []
    for key, label, size in [("all", "全部问题", len(entries)), *[(g["id"], g["label"], len(g["entries"])) for g in groups]]:
        pressed = "true" if key == "all" else "false"
        filters.append(f'<button type="button" data-filter="{esc(key)}" aria-pressed="{pressed}">{esc(label)} <span>{size}</span></button>')
    for group in groups:
        cards = "".join(article(k, entries[k], group["id"], entries, references, independent,
                                rounds_by_entry[k], first) for k in group["entries"])
        sections.append(f'<section class="section" data-section="{esc(group["id"])}"><h2>{esc(group["label"])}</h2>{cards}</section>')

    facts = []
    for row in config.get("facts", []):
        require(row["source"] in independent, "首页规格须指向一条独立来源")
        facts.append("<div><dt>" + esc(text_field(row, "label")) + "</dt><dd>"
                     + anchor("src-" + row["source"], text_field(row, "value")) + "</dd></div>")
    figure, outputs = illustration(root, config, independent)
    if figure:
        paths.append(config["image"]["file"])

    sources = []
    if independent:
        source_cards = "".join(evidence_card(item, citing, entries, references) for item in independent.values())
        sources.append('<section class="sourcegroup"><h3>独立资料</h3>' + source_cards + '</section>')
    if sessions:
        session_cards = "".join(session_card(s, rec, citing, entries) for s, rec in sessions)
        sources.append('<section class="sourcegroup"><h3>购物助手的逐轮问答</h3><p>展开一场对话可以核对原话、中文译文和采用条件。</p>'
                       + session_cards + '</section>')
    if chat_sources:
        cards = "".join(published_chat_card(key, item, references, citing, entries)
                        for key, item in chat_sources.items())
        sources.append('<section class="sourcegroup"><h3>引用到的购物问答</h3>' + cards + '</section>')
    opened = sum(bool(row["baseline"]) for row in receipts)
    valid = sum(row["valid"] for row in receipts)
    counts = (f"{opened} 场有起点记录的购物助手对话，{valid} 轮有效问答。"
              if sessions else "本案没有购物助手访谈。")
    counts += f"已登记 {len(independent)} 条证据记录。"
    if edition is not None:
        turns = {key for key, item in chat_sources.items() if "question_raw" in item}
        opened, valid = len({key.rsplit("-R", 1)[0] for key in turns}), len(turns)
        counts = f"本版判断引用了 {len(independent)} 条资料记录和 {valid} 轮购物问答。"

    group_class = "sourcegrid" if len(sources) > 1 else "sourcegrid single"
    caption = config.get("caption", {"US": "美国站", "UK": "英国站"}.get(raw.get("site"), raw.get("site", "")))
    page = Template((ASSETS / "page.html").read_text(encoding="utf-8")).substitute(
        digest=stamp(root, paths), title=esc(title), css=(ASSETS / "wiki.css").read_text(encoding="utf-8"),
        js=(ASSETS / "wiki.js").read_text(encoding="utf-8"), start_id=esc(start["id"]), start_label=esc(start["label"]),
        intro=esc(config.get("intro", entries[first]["question"])), image_class="" if figure else " no-image", figure=figure,
        caption=f'<p class="cap">{esc(caption)}</p>' if caption else "",
        facts='<dl class="facts">' + "".join(facts) + "</dl>" if facts else "",
        placeholder=esc(config.get("placeholder", "输入问题或同义词")), filters="".join(filters), sections="".join(sections),
        sources=f'<div class="{group_class}">' + "".join(sources) + "</div>", counts=esc(counts), count=len(entries))
    outputs[Path("维基百科/index.html")] = page.encode("utf-8")
    outputs[Path("consumer/品类百科.html")] = legacy_page(entries, references).encode("utf-8")
    return outputs, {"questions": len(entries), "independent": len(independent), "opened_sessions": opened, "valid_rounds": valid}


def run(root, check):
    root = root.resolve()
    outputs, counts = make_book(root)
    stale = []
    for rel, data in outputs.items():
        path = (root / rel).resolve()
        require(root in path.parents, f"输出不在项目内　{rel}")
        if path.is_file() and path.read_bytes() == data:
            continue
        stale.append(str(rel))
        if not check:
            path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
                tmp = Path(stream.name)
            try:
                tmp.write_bytes(data)
                os.replace(tmp, path)
            finally:
                tmp.unlink(missing_ok=True)
    require(not check or not stale, "百科缺失或需要按当前输入重新生成　" + "、".join(stale))
    return counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--check", action="store_true", help="只读比对输入原件、资源和现有输出")
    args = parser.parse_args()
    try:
        print(json.dumps(run(args.project, args.check), ensure_ascii=False))
    except (ValueError, TypeError, KeyError, OSError) as exc:
        parser.exit(1, f"百科输入与产物校验失败　{exc}\n")
