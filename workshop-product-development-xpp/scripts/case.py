"""Shared case format, evidence IDs, and checks used by Workshop members."""
import json
import os
import tempfile
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

SUITE = Path(__file__).resolve().parents[2]
STAGES = ("立题与初筛", "采集与四表", "市场与替代", "消费者与百科", "画像与早期资金", "两套测算", "首次评审")
RULES = ("新品持续有销量且本方可获利", "买家难题与团队可验证的解法", "场景需求增长且供给跟进慢", "可比成交支持改进溢价与增量利润", "成熟市场中的可验证成本优势")
QUESTIONS = ("买家到底在买什么", "做对一次能持续获益，还是每单重新争取", "竞争者为何抢不走", "细分里哪些位置能赚钱，我们可占哪个", "利润靠量还是靠价，哪项会变", "价格如何形成", "赚钱时是否还要投钱、谁垫资", "我们与头部是什么关系", "成本曲线如何变化", "优势是否互相加强", "团队做不做得了")
STATUS = ("本次实跑", "历史复用", "条件估算", "资料不足", "待认证", "未执行")
OUTPUTS = {"市场报告":"market/市场报告.md","同任务替代专题":"market/替代专题.md","消费者研究":"consumer/消费者需求报告.md","品类百科":"维基百科/index.html","候选画像":"candidates/候选画像.md","两套测算":"economics/两套测算.md","竞品逐款月":"economics/竞品月毛利.csv","自营首年":"economics/自营首年.csv","现金事件":"economics/自营现金事件.csv","四表数据库":"market/market.sqlite"}

def read(path):
    return json.loads(path.read_text(encoding="utf-8"))

def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf-8", delete=False) as out:
        out.write(data)
    os.replace(out.name, path)

def initial(path, data):
    try:
        with path.open("x", encoding="utf-8") as out:
            json.dump(data, out, ensure_ascii=False, indent=2)
            out.write("\n")
    except FileExistsError:
        pass

def source_target(root, value, relative_to=None, require_file=True):
    parts = urlsplit(value)
    if parts.scheme in ("https", "http") and parts.netloc:
        return value
    if parts.scheme or parts.netloc or not parts.path:
        raise ValueError(f"需本案原件或完整来源 URL：{value}")
    original = (root / unquote(parts.path)).resolve()
    if not original.is_relative_to(root) or (require_file and not original.is_file()):
        raise ValueError(f"原件路径无效：{value}")
    return quote(os.path.relpath(original,relative_to or root/"review"), safe="/")+("#"+quote(parts.fragment) if parts.fragment else "")

def link(label, value):
    return f"[{label}](<{value}>)"

def unique(items, label):
    indexed = {}
    for item in items:
        key = item.get("id")
        if not key or key in indexed:
            raise ValueError(f"{label}的编号缺失或重复：{key}")
        indexed[key] = item
    return indexed

def evidence(root, brief, relative_to=None, require_file=True):
    items = unique(brief["evidence"], "证据")
    return {k:source_target(root,item["path"], relative_to, require_file) for k,item in items.items()}

def getrefs(ids, sources):
    unknown = set(ids) - set(sources)
    if unknown:
        raise ValueError(f"引用了未知证据：{sorted(unknown)}")
    return " · ".join(link(i,sources[i]) for i in ids) or "待取证"

def inspect(root):
    brief=read(root/"brief.json")
    refs=evidence(root,brief)
    candidates=unique(brief["candidates"], "候选")
    for c in candidates.values():
        getrefs(c.get("evidence",[])+c.get("counter_evidence",[]),refs)
    receipts={}
    for r in brief.get("receipts",[]):
        stage = r["stage"]
        if stage not in STAGES or r["status"] not in STATUS:
            raise ValueError("阶段或回执状态无效")
        if stage in receipts:
            raise ValueError(f"当前回执重复：{stage}")
        getrefs(r.get("evidence",[]), refs)
        receipts[stage]=r
    return brief,refs,candidates,receipts
