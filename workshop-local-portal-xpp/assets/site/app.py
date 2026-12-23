from pathlib import Path
from contextlib import closing
from functools import lru_cache
from urllib.parse import urlencode, quote
import json
import re
import sqlite3

import markdown
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from jinja2 import Environment, FileSystemLoader, select_autoescape

ROOT = Path(__file__).resolve().parent
CASES = ROOT / "data/workshop_case/cases"
app = FastAPI(title="Workshop 研究项目馆")
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
env = Environment(loader=FileSystemLoader(ROOT / "templates"), autoescape=select_autoescape())
env.globals.update(urlencode=urlencode)
GROUPS = {"market":"市场研究","consumer":"消费者研究","candidates":"候选方案","economics":"经营测算","review":"首评材料","evidence":"证据原件","operations":"经营记录"}
TABLES = {"product":"商品","keyword":"关键词","scene":"使用场景","observation":"历史观测","sampling":"采样记录","product_keyword":"商品与关键词","product_scene":"商品与场景","keyword_scene":"关键词与场景","position":"搜索位置","coverage":"采样覆盖","decision":"研究判断","comparison":"方案对照","event":"市场事件"}
LABELS = dict(title="商品标题",decision="筛选判断",reason="依据",normalized="关键词",task="任务",buyer="购买者",user="使用者",place="场所",period="时期",metric="指标",value="数值",object="观测对象",product="ASIN",keyword="关键词",scene="场景",role="关系",structure="产品结构",source="来源",method="方法",provider="来源",price="价格")
env.globals.update(groups=GROUPS, tables=TABLES, labels=LABELS)
FORMATS = {".md",".pdf",".html",".docx",".xlsx"}
ROUND_PROGRESS = "market/round-progress.json"
def render(template, **ctx):
    return HTMLResponse(env.get_template(template+".html").render(**ctx))

@lru_cache(maxsize=1)
def catalog():
    result = {}
    index_file = CASES.parent / "README.md"
    index = index_file.read_text() if index_file.is_file() else ""
    for folder in sorted(CASES.glob("*/*")):
        if not any((folder / name).is_file() for name in ("README.md","project.json")): continue
        key = folder.relative_to(CASES).as_posix()
        row = next((line.strip("| ").split(" | ") for line in index.splitlines() if f"(cases/{key}/README.md)" in line), [])
        docs = []
        for f in sorted(folder.rglob("*")):
            if f.suffix.lower() not in FORMATS or not f.is_file(): continue
            rel = f.relative_to(folder)
            if rel.parts[0] in ("维基百科","miaoda-wiki-site") or f.name=="品类百科.html": continue
            group = GROUPS.get(rel.parts[0], "项目资料")
            docs.append(dict(path=str(rel),name=f.stem if f.stem!="README" else (rel.parent.name or "项目说明")+" · 说明",group=group,fmt=f.suffix[1:].upper()))
        main = re.search(r'\(cases/[^/]+/[^/]+/(.+)\)', row[5]) if len(row)>5 else None
        metadata = json.loads((folder/"project.json").read_text()) if (folder/"project.json").is_file() else {}
        result[key] = dict(path=folder,base="/projects/"+key,site=folder.parent.name.upper(),name=row[1] if len(row)>1 else metadata.get("direction",folder.name),
            summary=row[2] if len(row)>2 else "",date=row[3] if len(row)>3 else metadata.get("cutoff",""),docs=docs,main=main.group(1) if main else ("README.md" if (folder/"README.md").is_file() else "project.json"),
            review=any(d["group"] in ("候选方案","经营测算","首评材料") for d in docs),
            db=(folder/"market/market.sqlite").is_file(),wiki=(folder/"维基百科/index.html").is_file(),
            rounds=(folder/ROUND_PROGRESS).is_file())
    return dict(sorted(result.items(),key=lambda item:item[1]["date"],reverse=True))

def project(site, slug):
    p = catalog().get(site+"/"+slug)
    if not p: raise HTTPException(404,"项目不存在")
    return p

@app.get("/")
def home(q:str="",site:str=""):
    projects=list(catalog().values())
    visible=[p for p in projects if site in ("",p["site"]) and q.casefold() in (p["name"]+p["summary"]).casefold()]
    return render("home", projects=projects,visible=visible,q=q,site=site)

@app.get("/admin")
def admin():
    return render("admin",projects=catalog().values())

@app.post("/admin/refresh")
def refresh():
    catalog.cache_clear()
    return RedirectResponse("/admin",303)

@app.get("/projects/{site}/{slug}/")
def overview(site:str,slug:str):
    return render("overview",p=project(site,slug),tab="概览")


def round_view(progress, round_number, source, aba_word):
    rounds = progress["rounds"]
    current = next((row for row in rounds if row["round"] == round_number), None)
    if round_number is None and rounds:
        current = max(rounds, key=lambda row: row["round"])
    if round_number is not None and current is None:
        raise HTTPException(404, "轮次不存在")

    def this_round(name):
        return [row for row in progress.get(name, []) if current and row["round"] == current["round"]]

    searches = this_round("searches")
    words = [row["keyword"] for row in searches]
    source = source if source in words else (words[0] if words else "")
    samples = this_round("samples")
    aba_words = sorted({row["keyword"] for row in progress["aba"]}, key=str.casefold)
    aba_word = aba_word if aba_word in aba_words else (aba_words[0] if aba_words else "")
    history = [dict(row) for row in progress["aba"] if row["keyword"] == aba_word]
    history.sort(key=lambda row: row["week_start"])
    # Scaling only affects bar height. The table displays the stored weekly observations.
    peak = max((row["volume"] for row in history if row["volume"] is not None), default=0)
    for row in history:
        row["bar_height"] = 100 * row["volume"] / peak if row["volume"] is not None and peak else 0
    source_groups = this_round("source_groups")
    return dict(
        rounds=rounds, current=current, words=words, source=source,
        search=next((row for row in searches if row["keyword"] == source), None),
        rankings=[row for row in this_round("rankings") if row["keyword"] == source],
        samples=[row for row in samples if row["source_keyword"] == source],
        source_group=next((row for row in source_groups if row["source_keyword"] == source), None),
        candidates=[row for row in this_round("candidates") if row["source_keyword"] == source],
        reverse_details=[row for row in this_round("reverse_details") if row["source_keyword"] == source],
        aba_words=aba_words, aba_word=aba_word, aba_history=history,
        unfinished=current.get("reverse_missing", []) if current else [],
        aba_batches=progress.get("aba_batches", []),
    )


@app.get("/projects/{site}/{slug}/market-rounds")
def market_rounds(
    site: str, slug: str, source: str = "", aba_word: str = "",
    round_number: int = Query(None, alias="round", ge=1),
):
    p = project(site,slug)
    if not p["rounds"]:
        raise HTTPException(404, "本项目没有逐轮市场研究成果")
    progress = json.loads((p["path"] / ROUND_PROGRESS).read_text(encoding="utf-8"))
    return render("market_rounds", p=p, tab="市场调研轮次",
                  **round_view(progress, round_number, source, aba_word))


@app.get("/projects/{site}/{slug}/wiki")
def wiki(site:str,slug:str):
    p=project(site,slug)
    if not p["wiki"]: raise HTTPException(404)
    return render("wiki",p=p,tab="品类 Wiki")

@app.get("/projects/{site}/{slug}/reports")
def reports(site:str,slug:str,q:str="",group:str=""):
    p=project(site,slug)
    docs=[d for d in p["docs"] if group in ("",d["group"]) and q.casefold() in d["path"].casefold()]
    return render("reports",p=p,tab="调研报告",docs=docs,q=q,group=group)

@app.get("/projects/{site}/{slug}/review")
def review(site:str,slug:str):
    p=project(site,slug)
    return render("reports",p=p,tab="候选与首评",docs=[d for d in p["docs"] if d["group"] in ("候选方案","经营测算","首评材料")],q="",group="")

@app.get("/projects/{site}/{slug}/files/{path:path}")
def document(site:str,slug:str,path:str):
    p=project(site,slug)
    f=(p["path"]/path).resolve()
    if p["path"] not in f.parents or not f.is_file(): raise HTTPException(404,"资料不存在")
    if f.suffix.lower()==".md":
        body=markdown.markdown(f.read_text(),extensions=["extra","sane_lists","toc"])
        return render("article",p=p,tab="调研报告",body=body,name=f.stem)
    return FileResponse(f,media_type="application/json" if f.name=="response" else None)

def database(p):
    if not p["db"]: raise HTTPException(404,"本项目没有市场数据库")
    c=sqlite3.connect((p["path"]/"market/market.sqlite").as_uri()+"?mode=ro",uri=True)
    c.row_factory=sqlite3.Row
    return closing(c)

def ident(name):
    return '"' + name.replace('"', '""') + '"'

def schema(c):
    objects = {r[0] for r in c.execute(
        "SELECT name FROM sqlite_schema WHERE type IN ('view','table') AND name NOT GLOB 'sqlite_*'"
    )}
    result = {}
    for name in sorted(objects):
        if name + "_current" in objects:
            continue
        label = name[:-8] if name.endswith("_current") else name
        result[label] = name
    return result

def resolve(c, table):
    objects = schema(c)
    if not table:
        table = "product" if "product" in objects else next(iter(objects),"")
    if table not in objects:
        raise HTTPException(404,"数据表不存在")
    return table,ident(objects[table]),{k:TABLES.get(k,k) for k in sorted(objects,key=lambda x:list(TABLES).index(x) if x in TABLES else len(TABLES))}

# Column order follows how each research table is read.
MARKET_FIELDS = {
    "product": "key title brand structure pack_count catalog_price catalogue_observed_price decision reason launched",
    "keyword": "normalized scope disposition",
    "scene": "key task buyer user place constraints",
    "observation": "period object object_type metric value unit currency method missing time_scope",
    "sampling": "key scope order core N U D note end_reason",
    "product_keyword": "product keyword period role placement source_rank",
    "product_scene": "product scene period role quote",
    "keyword_scene": "keyword scene period role quote",
    "position": "query page rank placement product batch",
    "coverage": "product period operation status available returned scope",
    "decision": "topic status reason denominator gap next",
    "comparison": "task conclusion queries",
    "event": "date event region scope",
}
LABELS.update(key="记录编号", brand="品牌", pack_count="包装数量", catalog_price="目录价",
    catalogue_observed_price="目录观测价", launched="上架时间", scope="范围", disposition="处理意见",
    constraints="约束", object_type="对象类型", unit="单位", currency="币种", missing="缺失说明",
    time_scope="时间口径", order="批次顺序", core="核心样本", note="备注", end_reason="结束原因",
    placement="展示位置", source_rank="来源排名", quote="证据摘录", query="搜索词", page="页码",
    rank="排名", batch="批次", operation="操作", status="状态", available="可用数", returned="返回数",
    topic="议题", denominator="样本范围", gap="证据缺口", next="下一步", conclusion="结论",
    queries="检索词", date="日期", event="事件", region="地区", attempt="来源批次")

@app.get("/projects/{site}/{slug}/market")
def market(site:str,slug:str,table:str="",q:str="",decision:str="",order:str="asc",sort:str="",page:int=Query(1,ge=1),fullscreen:bool=False):
    p=project(site,slug)
    with database(p) as c:
        if not schema(c):
            return render("empty_market",p=p,tab="市场数据库")
        table,view,menu = resolve(c,table)
        physical = [r[1] for r in c.execute("PRAGMA table_info("+view+")")]
        if not {"key","data","attempt"}.issubset(physical):
            return flat_table(c,p,table,view,menu,physical,q,order,sort,page,fullscreen)
        args = []
        where = " WHERE 1=1"
        if q:
            where += " AND (instr(lower(key),lower(?))>0 OR instr(lower(data),lower(?))>0)"
            args.extend([q,q])
        if decision and table=="product":
            where += " AND json_extract(data,'$.decision')=?"
            args.append(decision)
        total=c.execute("SELECT count(*) FROM "+view+where,args).fetchone()[0]
        pages=max(1,(total+24)//25)
        page=min(page,pages)
        direction="DESC" if order=="desc" else "ASC"
        # Only expose optional columns when this project's copy contains the field.
        fields = MARKET_FIELDS.get(table,"key").split()
        present = {r[0] for r in c.execute(
            "SELECT DISTINCT j.key FROM "+view+" AS v, json_each(v.data) AS j"
        )}
        columns = [f for f in fields if f=="key" or f in present] + ["attempt"]
        columns += sorted(present.difference(columns))
        extra = [f for f in physical if f not in ("key","data","attempt") and f not in columns]
        columns += extra
        if sort not in columns:
            sort = columns[0]
        params = []
        if sort in physical and sort not in present:
            expr = ident(sort)
        else:
            expr = "(SELECT value FROM json_each(v.data) WHERE key=? LIMIT 1)"
            params.append(sort)
        rows=c.execute(
            "SELECT v.*, "+expr+" AS _portal_sort FROM "+view+" AS v "+where+
            " ORDER BY (_portal_sort IS NULL), _portal_sort "+direction+", v.key LIMIT 25 OFFSET ?",
            [*params,*args,(page-1)*25]).fetchall()
        choices=[r[0] for r in c.execute("SELECT DISTINCT json_extract(data,'$.decision') FROM "+view+" ORDER BY 1") if r[0]] if table=="product" else []
    items=[(r["key"],dict(json.loads(r["data"]), **{f:r[f] for f in extra}),r["attempt"]) for r in rows]
    return render("market",p=p,tab="市场数据库",table=table,q=q,decision=decision,choices=choices,order=order,page=page,pages=pages,total=total,items=items,columns=columns,sort=sort,fullscreen=fullscreen,tables=menu)

def flat_table(c,p,table,view,menu,columns,q,order,sort,page,fullscreen):
    sort = sort if sort in columns else columns[0]
    params = []
    where = ""
    if q:
        where = " WHERE " + " OR ".join("instr(lower(CAST("+ident(f)+" AS TEXT)),lower(?))>0" for f in columns)
        params = [q]*len(columns)
    total = c.execute("SELECT count(*) FROM "+view+where,params).fetchone()[0]
    pages = max(1,(total+24)//25)
    page = min(page,pages)
    direction = "DESC" if order=="desc" else "ASC"
    ordering = ident(sort)+" "+direction+", "+", ".join(map(ident,columns))
    rows = c.execute("SELECT * FROM "+view+where+" ORDER BY "+ordering+" LIMIT 25 OFFSET ?",
                     [*params,(page-1)*25]).fetchall()
    return render("market",p=p,tab="市场数据库",table=table,tables=menu,q=q,decision="",choices=[],
                  order=order,page=page,pages=pages,total=total,columns=columns,sort=sort,
                  fullscreen=fullscreen,flat=True,items=[("",dict(r),"") for r in rows])

@app.get("/projects/{site}/{slug}/record")
def record(site:str,slug:str,table:str,key:str):
    p=project(site,slug)
    with database(p) as c:
        table,view,menu = resolve(c,table)
        if not {"key","data"}.issubset(r[1] for r in c.execute("PRAGMA table_info("+view+")")):
            raise HTTPException(404,"该表请使用表格阅读")
        row=c.execute("SELECT * FROM "+view+" WHERE key=?",(key,)).fetchone()
        if not row: raise HTTPException(404,"记录不存在")
        related={}
        if table in ("product","keyword","scene"):
            for target,field in [("observation","object"),("product_keyword",table),("product_scene",table),("keyword_scene",table)]:
                if target!="observation" and table not in target.split("_"): continue
                if target not in menu: continue
                _,relation,_ = resolve(c,target)
                if not {"key","data"}.issubset(r[1] for r in c.execute("PRAGMA table_info("+relation+")")): continue
                records=c.execute("SELECT key,data FROM "+relation+" WHERE json_extract(data,?)=? ORDER BY key",("$."+field,key)).fetchall()
                if records: related[target]=[(r["key"],json.loads(r["data"])) for r in records]
    return render("record",p=p,tab="市场数据库",table=table,row=row,key=key,data=json.loads(row["data"]),related=related,tables=menu)
