"""Render the meeting cover on one A4 page. Requires reportlab."""
import argparse
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "workshop-product-concepts-xpp/scripts"))
from review_summary import candidate_summary, collect_economics
from reviewed_candidates import resolve_candidates

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfgen.canvas import Canvas


def lines(text, width, limit):
    text=" ".join(str(text).split())
    out,buf=[], ""
    for ch in text:
        if buf and pdfmetrics.stringWidth(buf+ch,"STSong-Light",11)>width:
            out.append(buf)
            buf=""
        buf+=ch
    if buf:
        out.append(buf)
    if len(out)>limit:
        return out[:limit-1]+[out[limit-1][:-2]+"…"]
    return out


def render(project):
    cfg=json.loads((project/"project.json").read_text())
    brief=json.loads((project/"brief.json").read_text())
    reviewed = resolve_candidates(project.resolve(), {c["id"]: c for c in brief["candidates"]})
    economics = collect_economics(project, cfg["currency"])
    target=project/"review"/"一页决策摘要.pdf"
    target.parent.mkdir(exist_ok=True)
    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    canvas=Canvas(str(target),pagesize=A4,invariant=True)
    width,height=A4
    margin=43
    cursor=height-54
    def label(value,size=11,color="#1B3233"):
        nonlocal cursor
        canvas.setFont("STSong-Light",size)
        canvas.setFillColor(HexColor(color))
        canvas.drawString(margin,cursor,value)
        cursor-=size*1.43
    def para(text,count):
        for line in lines(text,width-2*margin,count):
            label(line)
    label("第一次立项评审",21)
    para(cfg["direction"] + "　" + cfg["site"] + "　" + cfg["currency"] + "　观察截止 " + cfg["cutoff"], 2)
    para(brief.get("decision") or "下一笔验证资源投给哪个候选，需要换回什么证据？",2)
    para("首批投入由团队结合样品、带价选择和经营复算另议。", 1)
    if brief.get("review_position"):
        if reviewed is not None and any(r["gaps"] for r in reviewed.values()):
            para("候选依据待重新审阅。", 2)
        else:
            para("会前建议　"+brief["review_position"],2)
    names = {row["id"]: row.get("label") or row["id"] for row in brief["evidence"]}
    candidates=brief["candidates"]
    if not candidates:
        label("候选待核定。",12)
    for candidate in candidates[:2]:
        facts = candidate_summary(candidate, reviewed, economics)
        cursor-=6
        canvas.setStrokeColor(HexColor("#A7BDB7"))
        canvas.line(margin,cursor,width-margin,cursor)
        cursor-=19
        label(candidate["name"][:36],15)
        para(facts["identity"] + "　" + facts["offering"], 2)
        para(facts["buyer"], 1)
        para(facts["price"], 1)
        para(facts["scope"], 1)
        para(facts["gross"], 2)
        para("主要依据　" + facts["basis"], 1)
        para("最强反例　" + facts["counter"], 1)
        if facts["counter_wiki"]:
            para("查证　品类百科 " + facts["counter_wiki"][0], 1)
        elif reviewed is None and candidate.get("counter_evidence"):
            para("查证　" + "、".join(key + " " + names.get(key,key) for key in candidate["counter_evidence"]), 1)
        para("下一项验证及改判　" + facts["check"], 2)
        if facts["funding"]:
            budget = facts["funding"][0]
            para(f"自营情景 {budget['name'][:20]}　{budget['profit']}", 2)
            para(budget["batches"], 3)
            para(budget["low_point"], 2)
        else:
            para("自营首年利润待核 · " + facts["funding_gap"], 2)
    if len(candidates) == 1:
        para("参照选择　沿用当前做法或暂缓投入。", 1)
    if len(candidates)>2:
        label(f"另有 {len(candidates)-2} 个候选，见《一页决策摘要.html》和《候选对照》。",10)
    canvas.setFont("STSong-Light",10)
    canvas.setFillColor(HexColor("#375651"))
    canvas.drawString(margin,44,"查证　反例见《证据索引》或同版品类百科，款月及余额见《两套测算》及其底表。")
    canvas.showPage()
    canvas.save()
    return target


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project",required=True,type=Path)
    print(render(parser.parse_args().project))
