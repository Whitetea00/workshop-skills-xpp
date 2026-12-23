"""Assemble a first-review pack from the existing case and reviewed candidates."""
import argparse
import filecmp
from html import escape
from pathlib import Path
import sys
import tempfile
from urllib.parse import quote

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "workshop-product-development-xpp/scripts"))
from case import OUTPUTS, QUESTIONS, STAGES, getrefs, inspect, link, read, source_target, write
from stage_readiness import gaps
from reviewed_candidates import handoff_lines, resolve_candidates
from review_summary import candidate_summary, collect_economics, comparison_link, funding_lines
import screen


def render(root, out, missing):
    cfg=read(root/"project.json")
    b,src,cs,receipts=inspect(root)
    reviewed = resolve_candidates(root, cs)
    economics = collect_economics(root, cfg["currency"])
    summaries = {key: candidate_summary(c, reviewed, economics) for key, c in cs.items()}
    out.mkdir(parents=True, exist_ok=True)
    report_links=[link(label,source_target(root,path)) for label,path in OUTPUTS.items() if (root/path).is_file()]
    rows=["# 候选画像与最强反例\n"]
    for key,c in cs.items():
        summary = summaries[key]
        rows.append(f'<a id="{summary["anchor"]}"></a>\n\n## {key}　{c["name"]}\n')
        rows.append(f"- {summary['identity']}　{summary['scope']}")
        for field,label in {"buyer":"购买人","user":"使用人","task":"使用任务","unit":"一套里有什么","features":"保留的特征","tradeoff":"舍弃项","price":"价格范围","comparable":"我们拿哪些商品来比较","cash":"首批进货和再补一批各要多少钱","support":"看好它的理由","counter":"最值得担心的是什么","gap":"仍缺什么","next_check":"下一次验证","change":"什么结果会改变选择"}.items():
            if reviewed is not None and field in ("support", "counter"):
                continue
            rows.append(f"- {label}　{c.get(field) or '待核'}")
        if reviewed is not None:
            rows.extend(["", "### 买家与营销取舍", ""])
            for field, label in (("beneficiary", "受益人"), ("buy_trigger", "购买触发"), ("alternative", "替代或放弃"), ("marketing_proof", "购前证明（项目假设）")):
                rows.append(f"- {label}　{c.get(field) or '待核'}")
            rows.extend(["", "### 当前审定与下一项验证", "", *handoff_lines(reviewed[key])])
        for field, label in (("comparison_scope", "可比口径"), ("usage_test", "用效对照"),
                             ("choice_test", "带价选择")):
            if c.get(field):
                rows.append(f"- {label}　{c[field]}")
        rows.extend(["", "### 自营与竞品测算", "", "- " + summary["gross"],
                     *("- " + line for line in funding_lines(summary))])
        rows.append("\n支持原件　"+getrefs(c.get("evidence",[]),src)+"\n\n反例或限制原件　"+getrefs(c.get("counter_evidence",[]),src)+"\n")
    write(out/"候选对照.md","\n".join(rows)+"\n")
    write(out / "机会初筛.md", screen.content(root))
    qrows=["# 立项十问与团队能力\n"]
    for n,title in enumerate(QUESTIONS,1):
        qrows.append(f"## {n}. {title}\n")
        for r in [x for x in b["questions"] if x["number"]==n]:
            if r.get("candidate") and r["candidate"] not in cs: raise ValueError(f"题目引用未知候选 {r['candidate']}")
            qrows.append(f"- {r.get('phase','待分派')} · {r.get('candidate','共同')}　{r['answer']}　{getrefs(r.get('evidence',[]),src)}")
        if not any(x["number"]==n for x in b["questions"]): qrows.append("待备答或说明影响与补证途径。")
        qrows.append("")
    write(out/"十问.md","\n".join(qrows))
    write(out/"证据索引.md","# 可复核证据与研究产物\n\n"+"\n\n".join(f"- {link(item['id']+'　'+item['label'],src[item['id']])}　{item.get('locator','')}　{item.get('limit','')}" for item in b["evidence"])+"\n\n"+"\n\n".join(report_links)+"\n")
    review_status = f"目前还有 {len(missing)} 项待补，详见文末。" if missing else "本次重建时，各阶段输入和生成材料已核对。"
    write(out/"逐阶段验收.md","# 逐阶段验收\n\n"+review_status+"\n\n"+"\n\n".join(f"## {s}\n\n登记状态　{receipts[s]['status']}　{receipts[s].get('finding','')}　{getrefs(receipts[s].get('evidence',[]),src)}" if s in receipts else f"## {s}\n\n未执行" for s in STAGES)+"\n\n## 待交事项\n\n"+"\n".join("- "+g for g in missing)+"\n")
    for name in ("主持稿","成员独立判断页","会后验证单"):
        path=out/(name+".md")
        if not path.exists(): write(path,(HERE.parent/"assets"/(name+".md")).read_text())
    cards=[]
    source_names = {item["id"]: item.get("label") or item["id"] for item in b["evidence"]}
    short=["# 首次立项评审｜"+cfg["direction"]+"\n",f"{cfg['site']} · {cfg['currency']} · 观察截止 {cfg['cutoff']}\n","会议要解决的问题　"+(b.get("decision") or "下一笔验证资源投给哪一个候选，验证什么？")+"\n", "本轮决定下一笔验证及资源上限。首批投入由团队结合样品、带价选择和经营复算另议。\n"]
    position = b.get("review_position")
    if position and reviewed is not None and any(r["gaps"] for r in reviewed.values()):
        position = "候选引用的研究有待重核，原会前建议需重新判断。"
    if position:
        short.append("研究方的会前建议　"+position+"\n")
    for ident,c in cs.items():
        facts = summaries[ident]
        refs = []
        if facts["counter_wiki"]:
            refs.append(facts["counter_wiki"])
        elif reviewed is None:
            refs.extend((key + " · " + source_names[key], src[key]) for key in c.get("counter_evidence", []))
        brief_lines = (facts["identity"], facts["offering"], facts["buyer"], facts["price"], facts["scope"],
                       facts["gross"], "主要依据　" + facts["basis"],
                       "最强反例　" + facts["counter"], "下一项验证及改判　" + facts["check"])
        funding = funding_lines(facts)
        short.extend([f"### {c['name']}\n", *("- " + line for line in brief_lines),
                      *("- 自营情景　" + line for line in funding),
                      " · ".join([*(link(label, target) for label, target in refs), comparison_link(facts)]), ""])
        links = " ".join(f'<a href="{escape(target, quote=True)}">{escape(label)}</a>' for label, target in refs)
        cards.append(f"<section><h2>{escape(c['name'])}</h2>"
                     + "".join(f"<p>{escape(line)}</p>" for line in brief_lines)
                     + "".join(f"<p>自营情景　{escape(line)}</p>" for line in funding)
                     + f'<p>{links} <a href="候选对照.md#{facts["anchor"]}">本候选的完整对照</a></p></section>')
    if not cs:
        short.append("候选尚待核定。查阅初筛与缺口后再比较。\n")
    elif len(cs) == 1:
        short.append("参照选择　沿用当前做法或暂缓投入。\n")
    short.extend(["## 会议材料\n"," · ".join(link(k,k+".md") for k in ("机会初筛","候选对照","十问","证据索引","逐阶段验收","主持稿","成员独立判断页","会后验证单")),""," · ".join(report_links)])
    write(out/"首次评审.md","\n".join(short)+"\n")
    nav_links = [(k, quote(k + ".md")) for k in ("首次评审", "候选对照", "证据索引", "逐阶段验收")]
    nav_links.extend((label, source_target(root, OUTPUTS[label])) for label in ("竞品逐款月", "两套测算", "现金事件")
                     if (root / OUTPUTS[label]).is_file())
    nav=' · '.join(f'<a href="{href}">{label}</a>' for label, href in nav_links)
    printable='<!doctype html><html lang="zh-CN"><meta charset="utf-8"><style>@page{size:A4;margin:16mm}body{max-width:185mm;font:11pt/1.55 sans-serif;color:#182929;margin:auto}h1{font-size:20pt}h2{font-size:14pt}section{border-top:1px solid #798d8a;break-inside:avoid}a{color:#125950}@media print{nav{display:none}}</style>'
    baseline = "<p>参照选择　沿用当前做法或暂缓投入。</p>" if len(cs) == 1 else ""
    write(out/"一页决策摘要.html",printable+"<h1>"+escape(cfg["direction"])+" · 首次评审</h1><p>"+escape(cfg["site"]+" · "+cfg["currency"]+" · 观察截止 "+cfg["cutoff"])+"</p><p>"+escape(b.get("decision") or "下一笔验证资源投给谁，验证什么？")+"</p><p>首批投入由团队结合样品、带价选择和经营复算另议。</p>"+("<p><b>研究方的会前建议　</b>"+escape(position)+"</p>" if position else "")+("".join(cards) or "<p>候选尚待核定。</p>")+baseline+"<nav>"+nav+"</nav></html>")
    return missing


def meeting(root, missing=None):
    if missing is None:
        brief, _, candidates, receipts = inspect(root)
        missing = gaps(root, brief, candidates, receipts)
    render(root, root / "review", missing)
    return missing


def check(root, missing):
    problems = []
    filled = {"主持稿.md", "成员独立判断页.md", "会后验证单.md"}
    with tempfile.TemporaryDirectory() as tmp:
        expected = Path(tmp)
        render(root, expected, missing)
        for path in sorted(expected.iterdir()):
            actual = root / "review" / path.name
            if not actual.is_file():
                problems.append(f"缺少首评材料 {path.name}")
            elif path.name not in filled and not filecmp.cmp(path, actual, shallow=False):
                problems.append(f"{path.name} 与最新评审输入不一致，请重新生成首评材料。")
    return problems


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, required=True)
    args = parser.parse_args()
    try:
        pending = meeting(args.project.expanduser().resolve())
        print(f"首评包已生成，待补 {len(pending)} 项。")
        for item in pending:
            print("-", item)
    except (OSError, ValueError, KeyError) as error:
        sys.exit(str(error))
