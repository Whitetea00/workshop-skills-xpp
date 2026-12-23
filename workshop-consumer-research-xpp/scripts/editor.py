"""持久化逐题研究检查点，支持多题并行、可重试写入和中断恢复。"""
import argparse
from contextlib import nullcontext
import fcntl
import json
from datetime import datetime, timezone
from pathlib import Path
import re
import sys

import consumer
from consumer import review_tools


STAGES = ("explore", "deepen", "review", "rework", "field_test", "watch")
TEXT = ("question", "decision", "judgment", "alternative", "next", "owner")
PATCH_FIELDS = set(TEXT) | {"stage", "sources", "channels", "reopen_when"}
ROUTES = {"rufus", "web", "editor", "review", "market", "sample", "economics", "feedback"}


def identity(row, key):
    value = consumer.required_text(row, key)
    consumer.require(re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", value), "编号格式无效 " + key)
    return value


def snapshot(log):
    latest = {}
    seen = set()
    for row in log:
        event = row["event"]
        eid, qid = identity(event, "event_id"), identity(event, "question_id")
        consumer.require(eid not in seen, "工作台含重复事件 " + eid)
        previous = latest.get(qid, {})
        version = event.get("expected_revision")
        consumer.require(type(version) is int and version == previous.get("revision", 0),
                         qid + " 修订已前进，请重新阅读当前判断")
        patch = event.get("changes")
        consumer.require(isinstance(patch, dict) and patch and set(patch) <= PATCH_FIELDS,
                         "changes 包含空或未知字段")
        state = {**previous, **patch}
        for key in TEXT:
            consumer.required_text(state, key)
        consumer.required_text(event, "reason")
        consumer.require(state.get("stage") in STAGES, "未知研究阶段")
        channels = consumer.string_list(state, "channels")
        consumer.require(channels and len(channels) == len(set(channels)) and set(channels) <= ROUTES,
                         "channels 需要当前派题渠道")
        sources = consumer.string_list(state, "sources")
        consumer.require(len(set(sources)) == len(sources), "来源编号重复")
        if state["stage"] in ("field_test", "watch"):
            consumer.required_text(state, "reopen_when")
        if "reframe" in event:
            reframe = event["reframe"]
            consumer.require(isinstance(reframe, dict) and set(reframe) == {"kind", "affected", "test"},
                             "reframe 须填写 kind、affected 和 test")
            consumer.require(reframe["kind"] in ("revise", "stop"), "reframe.kind 须为 revise 或 stop")
            consumer.require(consumer.string_list(reframe, "affected"), "reframe.affected 须列明受影响的决定")
            consumer.required_text(reframe, "test")
            consumer.require(reframe["kind"] != "stop" or state["stage"] == "watch",
                             "停止方向时须进入 watch 并登记重启条件")
            state.update(reframe=reframe, reframe_event=eid)
        latest[qid] = {**state, "revision": version + 1, "last_reason": event["reason"]}
        seen.add(eid)
    return latest


def read_log(root):
    path = root / "consumer/workbench.json"
    if not path.exists():
        return []
    data = consumer.read(path)
    consumer.require(data.get("schema") == 1 and isinstance(data.get("history"), list), "未识别的工作台")
    return data["history"]


def record(root, event):
    consumer.require(isinstance(event, dict), "检查点须为对象")
    folder = (root / "consumer").resolve()
    consumer.require(folder.parent == root and root.is_dir(), "消费者目录须位于项目内")
    folder.mkdir(exist_ok=True)
    with (folder / ".workbench.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        history = read_log(root)
        for row in history:
            prior = row["event"]
            if prior["event_id"] == event.get("event_id"):
                consumer.require(prior == event, "同一事件编号已有不同内容")
                return snapshot(history)[prior["question_id"]]
        if set(event) - {"reframe"} != {"event_id", "question_id", "expected_revision", "reason", "changes"}:
            raise ValueError("检查 event_id、question_id、expected_revision、reason、changes 和可选 reframe")
        history.append({"at": datetime.now(timezone.utc).isoformat(), "event": event})
        states = snapshot(history)
        qid = event["question_id"]
        updated = states[qid]
        unmarked_title_change = ("question" in event["changes"] and "reframe" not in event
                                 and event["expected_revision"] > 0
                                 and snapshot(history[:-1])[qid]["question"] != updated["question"])
        adjudication = (review_tools() if (unmarked_title_change or "reframe" in event)
                        and consumer.editorial_mode(root) else None)
        if updated.get("sources") or updated["stage"] == "review":
            data, _ = review_tools().Case(root).inputs(qid)
            data["entries"] = [dict(draft, related=[]) for draft in data["entries"]]
            _, _, sources, entries = consumer.load_case(root, check_archived_quotes=True, research_input=data)
            for source in updated.get("sources", []):
                consumer.require(source in sources and sources[source]["usable"],
                                 qid + " 引用了缺失或已排除的原件 " + source)
            if updated["stage"] == "review":
                consumer.require(qid in entries, "提审前先归档同编号的主编草稿 " + qid)
        # 与签发串行，使复核只在一次完整的改题之前或之后读取工作台。
        with adjudication.locked(root) if adjudication else nullcontext():
            if adjudication and unmarked_title_change:
                edition = adjudication.load_edition(root)
                consumer.require(edition is None or all(row["id"] != qid for row in edition["entries"]),
                                 qid + " 已有现行审定，改题须登记 reframe")
            consumer.atomic_write(folder / "workbench.json", json.dumps(
                {"schema": 1, "history": history}, ensure_ascii=False, indent=2) + "\n")
        return updated


def status(root):
    summary = {"questions": snapshot(read_log(root)), "withheld": {}, "returns": {}}
    if consumer.editorial_mode(root):
        adjudication = review_tools()
        edition = adjudication.load_edition(root)
        if edition is not None:
            summary.update(adjudication.edition_status(edition))
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("status", "record"))
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--input", type=Path)
    args = parser.parse_args()
    root = args.project.resolve()
    try:
        consumer.require((root / "project.json").is_file(), "未找到项目 project.json")
        if args.command == "record":
            consumer.require(args.input is not None, "record 需要 --input")
            result = record(root, consumer.read(args.input))
        else:
            result = status(root)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (OSError, ValueError, TypeError, KeyError, ImportError) as error:
        parser.exit(1, str(error) + "\n")


if __name__ == "__main__":
    main()
