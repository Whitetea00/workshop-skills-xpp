"""Render the opportunity assessment from the current brief."""
from case import evidence, getrefs, read, write


def content(root):
    b = read(root / "brief.json")
    src = evidence(root, b, require_file=False)
    definition=b.get("definition",{})
    screening=["# 立题与机会初筛\n",f"范围　{definition.get('include') or '待定'}",f"排除　{definition.get('exclude') or '待定'}",f"待核　{definition.get('pending') or '待定'}",f"销售单位　{definition.get('unit') or '待核'}",f"范围出处　{getrefs(definition.get('references', []),src)}",f"流程验证依据　{b.get('workflow_authorization') or '待登记'}"]
    for r in b["opportunity"]:
        screening.append(f"## {r['rule']} · {r['status']}")
        for field, label in (("date", "判断日期"), ("sample", "样本与口径"), ("overlap", "与其他规则共用的来源")):
            if r.get(field):
                screening.append(f"{label}　{r[field]}")
        screening.extend([getrefs(r.get("evidence", []), src), f"反例　{r.get('counter') or '待核'}", f"缺口及去向　{r.get('gap') or '待核'}"])
    return "\n\n".join(screening)+"\n"


def build(root):
    path = root / "review/机会初筛.md"
    write(path, content(root))
    return path
