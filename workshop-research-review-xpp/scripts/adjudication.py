"""Seal an independent, question-level decision and expose its current edition."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
from pathlib import Path
import sys

SUITE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(SUITE / "workshop-consumer-research-xpp/scripts"))
import consumer
import editor

MARKER = "editorial-v1"
JOURNAL = "consumer/adjudication.json"
PUBLISH = {"adopt": "可采用", "qualify": "限条件采用", "disputed": "并列解释", "open": "待验证"}
STATUSES = {"adopt": "有独立证据支持", "qualify": "附条件采用", "disputed": "证据冲突", "open": "待实测"}
SECTIONS = ("品类全貌", "消费者选择", "产品使用", "机会与验证")
KINDS = ("产品事实", "购买选择", "使用效果")


def digest(value):
    data = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def enabled(root):
    meta = root / "project.json"
    return (root / JOURNAL).is_file() or (meta.is_file() and consumer.read(meta).get("research_workflow") == MARKER)


def log(root):
    root = Path(root).resolve()
    path = root / JOURNAL
    if not path.exists():
        return []
    data = consumer.read(consumer.local_file(root, JOURNAL))
    consumer.require(isinstance(data, dict) and data.get("schema") == 1
                     and isinstance(data.get("decisions"), list), "审定日志格式无效")
    records = data["decisions"]
    latest = {}
    for rec in records:
        item = rec["ticket"]
        key = item["id"]
        consumer.require(item["previous"] == latest.get(key, "") and
                         rec["review_version"] == digest([item, rec["at"], rec["approved"]]), "审定记录链损坏 " + key)
        latest[key] = rec["review_version"]
    return records


@contextmanager
def locked(root):
    folder = (root / "consumer").resolve()
    consumer.require(folder.parent == root and root.is_dir(), "项目或消费者目录无效")
    folder.mkdir(exist_ok=True)
    with (folder / ".adjudication.lock").open("a", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def save(root, records):
    consumer.atomic_write(root / JOURNAL, json.dumps({"schema": 1, "decisions": records},
                          ensure_ascii=False, indent=2) + "\n")


class Case:
    """Read the current inputs once; source bytes may be shared by several questions."""

    def __init__(self, root):
        root = Path(root).resolve()
        self.root = root
        meta = root / "project.json"
        self.project = consumer.read(meta) if meta.exists() else {}
        path = root / "consumer/research.json"
        self.raw = consumer.read(consumer.local_file(root, "consumer/research.json")) if path.exists() else {}
        self.entries = consumer.ids(self.raw.get("entries", []))
        self.evidence = consumer.ids(self.raw.get("evidence", []))
        self.sessions = consumer.ids(self.raw.get("sessions", []))
        self.hashes = {}
        workbench = editor.read_log(root)
        self.reframes = {}
        if any("reframe" in row["event"] for row in workbench):
            self.reframes = {key: state for key, state in editor.snapshot(workbench).items()
                             if state.get("reframe_event")}

    def scope_error(self, key):
        state = self.reframes.get(key)
        if state:
            if state["reframe"]["kind"] == "stop":
                return "已停查，重启须先登记改题"
            if self.entries.get(key, {}).get("question") != state["question"]:
                return "草稿与改题后的当前问题不一致"

    def require_publication_ready(self, key):
        error = self.scope_error(key)
        consumer.require(not error, f"{key} {error}")
        state = self.reframes.get(key)
        consumer.require(not state or state["stage"] == "review", key + " 改题后须由主编重新提审")

    def fingerprint(self, name):
        if name not in self.hashes:
            try:
                path = consumer.local_file(self.root, name)
                self.hashes[name] = hashlib.sha256(path.read_bytes()).hexdigest()
            except (ValueError, OSError):
                self.hashes[name] = None
        return self.hashes[name]

    def inputs(self, key):
        draft = self.entries.get(key)
        refs = set()
        if draft is not None:
            refs.update(consumer.string_list(draft, "sources"))
            refs.update(consumer.string_list(draft, "counter_sources"))
        evidence = [item for eid, item in self.evidence.items() if eid in refs]
        for item in evidence:
            refs.update(item.get("verification", {}).get("rounds", []))
        session_keys = {ref.rpartition("-")[0] for ref in refs if ref not in self.evidence}
        session_keys.intersection_update(self.sessions)
        pending = list(session_keys)
        while pending:
            old = self.sessions[pending.pop()].get("replaces")
            if old in self.sessions and old not in session_keys:
                session_keys.add(old)
                pending.append(old)
        sessions = [self.sessions[sid] for sid in sorted(session_keys)]
        files = {row["file"] for row in evidence}
        for row in sessions:
            files.add(row["record"])
            if row.get("report"):
                files.add(row["report"])
        subset = {"site": self.raw.get("site", self.project.get("site")),
                  "evidence": evidence, "sessions": sessions, "entries": [draft] if draft else []}
        basis = [self.project.get("direction"), self.project.get("site"), subset,
                 {name: self.fingerprint(name) for name in files}]
        # A scope change invalidates only this question. Ordinary checkpoints and
        # cases without a scope change retain the original fingerprint.
        if key in self.reframes:
            state = self.reframes[key]
            basis.append({"event": state["reframe_event"], "change": state["reframe"]})
        return subset, digest(basis)

    def adjudicated(self, ticket, subset):
        draft = dict(subset["entries"][0])
        kind = ticket.get("claim_kind", "产品事实")
        outcome = ticket["outcome"]
        refs = set(draft.get("sources", []) + draft.get("counter_sources", []))
        independent = {row["id"]: row for row in subset["evidence"]}
        origins = ticket.get("origins")
        consumer.require(isinstance(origins, dict) and set(origins) == refs
                         and all(isinstance(v, str) and v.strip() for v in origins.values()),
                         "逐项填写来源家族 origins，引用须与草稿一致")
        locations = {}
        for row in independent.values():
            key = row["id"]
            origin = row.get("origin_id")
            consumer.require(not origin or origin == origins[key], "来源家族与留档不符 " + key)
            loc = consumer.source_location(self.root, row)
            consumer.require(loc not in locations or locations[loc] == origins[key], "同一原件不得拆成独立家族 " + key)
            locations[loc] = origins[key]
        support = set(draft.get("sources", []))
        against = set(draft.get("counter_sources", []))
        direct = support.intersection(independent)
        if outcome in ("adopt", "qualify"):
            consumer.require(direct, "采用的结论需要独立于助手的支持原件")
        if outcome == "disputed":
            left = {origins[x] for x in support}
            right = {origins[x] for x in against}
            consumer.require(left - right and right - left, "正反材料同源，记录内部歧义或改为待验证")
        # Preserve source material but validate each question in isolation. Cross-links
        # are filtered against the published edition after all decisions are known.
        draft["status"] = STATUSES[outcome]
        material = {**subset, "entries": [{**draft, "related": []}]}
        _, _, sources, _ = consumer.load_case(self.root, check_archived_quotes=True, research_input=material)
        wanted = refs.copy()
        for item in independent.values():
            wanted.update(item.get("verification", {}).get("rounds", []))
        for rid in list(wanted):
            if sources[rid].get("related"):
                wanted.add(sources[rid]["related"])
        draft.update(review_state=PUBLISH[outcome], decision=ticket["impact"], reason=ticket["reason"],
                     section=ticket["section"], claim_kind=kind,
                     origin_count=len({origins[ref] for ref in refs.intersection(independent)}))
        return draft, {key: sources[key] for key in sorted(wanted)}


def latest_by_question(records):
    return {rec["ticket"]["id"]: rec for rec in records}


def prepare(root, key, outcome=""):
    root = Path(root).resolve()
    consumer.require(enabled(root), "旧案例请先运行 init，再逐题复核")
    consumer.require(outcome in {"", *PUBLISH, "return", "withdraw"}, "未知审定动作")
    case = Case(root)
    latest = latest_by_question(log(root)).get(key)
    subset, pin = case.inputs(key)
    consumer.require(subset["entries"] or latest, "找不到研究题 " + key)
    if outcome not in ("return", "withdraw"):
        case.require_publication_ready(key)
    draft = case.entries.get(key, {})
    refs = draft.get("sources", []) + draft.get("counter_sources", [])
    return {"id": key, "previous": latest["review_version"] if latest else "", "basis": pin,
            "editor": "", "reviewer": "", "outcome": outcome, "reason": "", "impact": "",
            "section": "", "claim_kind": "产品事实",
            "origins": {rid: case.evidence.get(rid, {}).get("origin_id", "") for rid in dict.fromkeys(refs)}}


def apply(root, ticket):
    root = Path(root).resolve()
    key = consumer.required_text(ticket, "id")
    outcome = consumer.required_text(ticket, "outcome")
    consumer.require(outcome in {*PUBLISH, "return", "withdraw"}, "未知审定动作")
    for field in ("editor", "reviewer", "reason", "impact"):
        consumer.required_text(ticket, field)
    consumer.require(ticket["editor"].strip().casefold() != ticket["reviewer"].strip().casefold(),
                     "主编与复核须为独立身份")
    if outcome in PUBLISH:
        consumer.require(ticket.get("section") in SECTIONS and ticket.get("claim_kind", "产品事实") in KINDS,
                         "请按约定填写 Wiki 栏目及判断类型")
    if outcome == "return":
        task = ticket.get("return_task")
        consumer.require(isinstance(task, dict), "退回时请填写 return_task")
        for field in ("claim", "disagreement", "test", "route"):
            consumer.required_text(task, field)
    with locked(root):
        consumer.require(enabled(root), "旧案例须显式启用复核")
        records = log(root)
        current = latest_by_question(records).get(key)
        case = Case(root)
        subset, pin = case.inputs(key)
        consumer.require(ticket.get("basis") == pin, "提审后草稿或原件变化，请重新 prepare")
        if current and current["ticket"] == ticket:
            return current
        previous = current["review_version"] if current else ""
        consumer.require(ticket.get("previous") == previous, "已有新审定，重新读取本题后复核")
        consumer.require(subset["entries"] or (current and outcome == "withdraw"), "没有可审草稿")
        approved = None
        if outcome in PUBLISH:
            case.require_publication_ready(key)
            entry, cited = case.adjudicated(ticket, subset)
            locations = {ref: {"file": src["file"], "locator": src["locator"],
                               "sha256": case.fingerprint(src["file"])} for ref, src in cited.items()}
            approved = {"entry": entry, "provenance": locations}
        at = datetime.now(timezone.utc).isoformat()
        rec = {"at": at, "ticket": ticket, "approved": approved, "review_version": digest([ticket, at, approved])}
        save(root, records + [rec])
        return rec


def load_edition(root):
    root = Path(root).resolve()
    if not enabled(root):
        return None
    case = Case(root)
    records = log(root)
    latest = latest_by_question(records)
    history = {}
    for rec in records:
        ticket = rec["ticket"]
        if ticket["outcome"] in PUBLISH:
            history.setdefault(ticket["id"], []).append({
                "review_version": rec["review_version"], "review_state": PUBLISH[ticket["outcome"]],
                "reason": ticket["reason"], "at": rec["at"]})
    published, sources, withheld, returns = {}, {}, {}, {}
    for key in sorted(set(latest) | set(case.entries)):
        rec = latest.get(key)
        if not rec:
            withheld[key] = "尚未独立复核"
            continue
        ticket = rec["ticket"]
        outcome = ticket["outcome"]
        if outcome in ("return", "withdraw"):
            withheld[key] = "退回补证" if outcome == "return" else "已撤回"
            if outcome == "return":
                returns[key] = dict(ticket["return_task"])
            continue
        scope_error = case.scope_error(key)
        if scope_error:
            withheld[key] = scope_error
            continue
        try:
            subset, pin = case.inputs(key)
        except (KeyError, ValueError, TypeError, OSError):
            withheld[key] = "本题输入不完整，须重新复核"
            continue
        if pin != ticket["basis"] or not subset["entries"]:
            withheld[key] = "草稿或原件变化，须重新复核"
            continue
        row, cited = case.adjudicated(ticket, subset)
        consumer.require(row == rec["approved"]["entry"], "资料与签发正文不一致 " + key)
        row["review_version"] = rec["review_version"]
        row["review_history"] = history[key]
        row["allowed_uses"] = [row["claim_kind"], "待验证"] if outcome in ("adopt", "qualify") else ["待验证"]
        published[key] = row
        sources.update(cited)
    for row in published.values():
        row["related"] = [key for key in row.get("related", []) if key in published]
    evidence = [item for key, item in case.evidence.items() if key in sources]
    return {"version": digest([row["review_version"] for row in published.values()]),
            "entries": list(published.values()), "evidence": evidence, "sources": sources,
            "withheld": withheld, "returns": returns}


def edition_status(edition):
    return {"version": edition["version"],
            "published": [{key: row[key] for key in
                           ("id", "review_version", "review_state", "claim_kind", "allowed_uses", "reason")}
                          for row in edition["entries"]],
            "withheld": edition["withheld"], "returns": edition["returns"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("init", "prepare", "apply", "status", "history"))
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--id")
    parser.add_argument("--input", type=Path)
    parser.add_argument("--outcome", choices=(*PUBLISH, "return", "withdraw"), default="")
    args = parser.parse_args()
    root = args.project.resolve()
    if args.command == "init":
        with locked(root):
            if not (root / JOURNAL).exists():
                save(root, [])
            else:
                log(root)
        result = {"research_workflow": MARKER}
    elif args.command == "prepare":
        if not args.id:
            parser.error("prepare 需要 --id")
        result = prepare(root, args.id, args.outcome)
    elif args.command == "apply":
        if not args.input:
            parser.error("apply 需要 --input")
        result = apply(root, consumer.read(args.input))
    elif args.command == "history":
        if not args.id:
            parser.error("history 需要 --id")
        result = [rec for rec in log(root) if rec["ticket"]["id"] == args.id]
    else:
        edition = load_edition(root)
        result = edition_status(edition) if edition is not None else {"research_workflow": "legacy"}
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError) as error:
        sys.exit("复核材料有误　" + str(error))
