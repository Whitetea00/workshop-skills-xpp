"""Start or resume a Product Workshop case, rebuild its artifacts and verify the handoff."""
import argparse
from collections import Counter
from datetime import date
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import tempfile

from case import OUTPUTS, QUESTIONS, RULES, STAGES, SUITE, initial, inspect, read, source_target
from stage_readiness import gaps
from market_rounds import Study, day, has_study, natural_month, site as market_site, term_key
import screen

sys.path.insert(0, str(SUITE / "workshop-first-review-xpp/scripts"))
import review

HERE = Path(__file__).resolve().parent
STEPS = (
    ("workshop-consumer-research-xpp", "consumer.py", ()),
    ("workshop-wiki-xpp", "wiki.py", ()),
    ("workshop-product-concepts-xpp", "concepts.py", ()),
    ("workshop-product-economics-xpp", "economics.py", ()),
)
HANDOFF_STAGES = ("validation", "launch", "operations")
MARKET_FIELDS = ("category_id", "category", "site", "start_month", "end_month")


def market_settings(path):
    config = read(path)
    required = (*MARKET_FIELDS, "definition", "month", "seed_keywords")
    if not isinstance(config, dict) or any(key not in config for key in required):
        raise ValueError("市场开案配置需要 " + "、".join(required) + "。")
    if any(not isinstance(config[key], str) or not config[key].strip() for key in (*MARKET_FIELDS, "month")):
        raise ValueError("品类编号、名称、站点和月份须提供非空文本。")
    config["site"] = market_site(config["site"])
    for key in ("start_month", "end_month", "month"):
        config[key] = natural_month(config[key])
    if not config["start_month"] <= config["month"] <= config["end_month"]:
        raise ValueError("首轮月份须位于市场调研范围内。")
    definition = config["definition"]
    if (not isinstance(definition, dict) or type(definition.get("from_round")) is not int
            or definition["from_round"] != 1):
        raise ValueError("开案配置的第一版定义从第 1 轮生效。")
    if (not definition.get("version") or not isinstance(definition.get("definition"), str)
            or not definition["definition"].strip()):
        raise ValueError("品类定义需要版本和定义正文。")
    day(definition["defined_on"])
    if not isinstance(definition.get("examples", []), (str, list)):
        raise ValueError("容易混淆的例子可写成文本或列表。")
    if not isinstance(config["seed_keywords"], list) or not config["seed_keywords"]:
        raise ValueError("开案配置至少提供一个种子词。")
    for entry in config["seed_keywords"]:
        term_key(entry.get("keyword") if isinstance(entry, dict) else entry)
        if isinstance(entry, dict) and entry.get("chinese") is not None and not isinstance(entry["chinese"], str):
            raise ValueError("种子词的中文释义须为文本。")
    return config


def setup_market(root, config):
    with Study(root) as study:
        study.configure({key: config[key] for key in MARKET_FIELDS})
        study.definition(config["definition"])
        study.open_round(1, config["month"], config["seed_keywords"])
        study.publish()


def market_state(root, round_no=None, *, jobs=False, verify=False):
    if not has_study(root):
        raise ValueError("本案尚无逐轮市场调研数据。可用 init --market-config 登记。")
    with Study(root, read_only=not jobs) as study:
        if verify:
            return study.verify()
        if jobs:
            recovery = study.recover()
            study.publish()
            return {"status": study.status(round_no), "jobs": study.jobs(round_no), "recovery": recovery}
        return {"status": study.status(round_no)}


def build_market(root):
    if has_study(root):
        with Study(root) as study:
            study.publish()
        # The four-table business report requires its own source-backed inputs.
        if not any((root / "market/reviewed").glob("*.json")) and not any((root / "market/raw").glob("*/manifest.json")):
            return 0
    return run(root, "workshop-market-research-xpp", "market.py", ("report",))


def run(root, member, script, commands=()):
    return subprocess.run([sys.executable, str(SUITE / member / "scripts" / script),
                           *commands, "--project", str(root)]).returncode


def init(root, args):
    config = market_settings(args.market_config) if args.market_config else None
    root.mkdir(parents=True, exist_ok=True)
    path = root / "project.json"
    requested = {k: getattr(args, k) for k in ("site", "direction", "currency", "reference", "cutoff")}
    original = read(path) if path.is_file() else None
    if config:
        if requested["site"] and market_site(requested["site"]) != config["site"]:
            raise ValueError("项目站点与逐轮市场配置的站点不一致。")
        if original and market_site(original["site"]) != config["site"]:
            raise ValueError("已有项目与逐轮市场配置的站点不一致。")
        requested["site"] = original["site"] if original else config["site"]
        if not original:
            requested["direction"] = requested["direction"] or config["category"]
            requested["currency"] = requested["currency"] or {"UK": "GBP", "US": "USD"}[config["site"]]
    if original is not None:
        for key, value in requested.items():
            if value and value != original.get(key):
                raise ValueError(f"已有项目的 {key} 与传入值不同，请核对目录与口径。")
    else:
        if not all(requested[k] for k in ("site", "direction", "currency")):
            raise ValueError("新项目须提供 --site、--direction、--currency。")
        requested["cutoff"] = requested["cutoff"] or date.today().isoformat()
        initial(path, {"schema": 1, "research_workflow": "editorial-v1", **requested})
    template = read(HERE.parent / "assets/brief.json")
    template["opportunity"] = [dict(rule=r, status="待证", evidence=[], counter="", gap="") for r in RULES]
    template["definition"]["unit"] = args.unit or ""
    template["decision"] = args.decision or ""
    template["window"] = args.window or ""
    initial(root / "brief.json", template)
    for folder in ("market", "consumer", "economics", "review", "evidence", "candidates"):
        (root / folder).mkdir(exist_ok=True)
    status = run(root, "workshop-market-research-xpp", "market.py", ("init",))
    if not status and config:
        setup_market(root, config)
    print(path)
    return status


def verify_links(root):
    files = sorted((root / "review").glob("*.md")) + sorted((root / "review").glob("*.html"))
    for name in (*OUTPUTS.values(), "consumer/品类百科.html"):
        file = root / name
        if file.suffix in (".md", ".html") and file.is_file():
            files.append(file)
    if not files:
        return 1
    return subprocess.run([sys.executable, str(HERE / "check_links.py"), *map(str, files)]).returncode


def handoff(root, stage, record):
    if not (root / "project.json").is_file():
        raise ValueError("先定位已有案例或运行 init。")
    if not stage or not record or not re.fullmatch(r"[A-Z0-9][A-Z0-9_-]{0,63}", record):
        raise ValueError("handoff 需要 --stage 和 --record。编号使用 1–64 个大写英文字母、数字、连字符或下划线，并以字母或数字开头。")
    target = root / "lifecycle" / stage / f"{record}.md"
    if not target.resolve().is_relative_to(root):
        raise ValueError("交接底稿位置须在本案目录内。")
    if target.is_file():
        return target
    template = (HERE.parent / "assets" / "handoff" / f"{stage}.md").read_text(encoding="utf-8")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as folder:
        draft = Path(folder) / target.name
        draft.write_text(f"记录编号　{record}\n\n{template}", encoding="utf-8")
        try:
            os.link(draft, target)
        except FileExistsError:
            if not target.is_file():
                raise
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("init", "screen", "status", "build", "meeting", "verify", "wiki", "editor-status", "handoff",
                                          "market-resume", "market-verify"))
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--stage", choices=HANDOFF_STAGES)
    parser.add_argument("--record")
    parser.add_argument("--market-config", type=Path, help="开案时登记逐轮市场配置 JSON")
    parser.add_argument("--round", type=int, help="market-resume 查看指定轮次")
    for key in ("site", "direction", "currency", "reference", "cutoff", "unit", "window", "decision"):
        parser.add_argument("--" + key)
    args = parser.parse_args()
    root = args.project.expanduser().resolve()
    if args.market_config and args.command != "init":
        parser.error("--market-config 只用于 init")
    if args.round is not None and (args.command != "market-resume" or args.round < 1):
        parser.error("--round 只用于 market-resume，需要正整数")
    if args.command == "init":
        return init(root, args)
    if args.command in ("market-resume", "market-verify"):
        verify = args.command == "market-verify"
        result = market_state(root, args.round, jobs=not verify, verify=verify)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return int(verify and not result["ok"])
    if args.command == "handoff":
        print(handoff(root, args.stage, args.record))
        return 0
    if args.command == "editor-status":
        return run(root, "workshop-consumer-research-xpp", "editor.py", ("status",))
    if args.command == "wiki":
        return run(root, "workshop-wiki-xpp", "wiki.py")
    if args.command == "screen":
        print(screen.build(root))
        return 0
    failed = []
    if args.command == "build":
        screen.build(root)
        if build_market(root):
            failed.append("workshop-market-research-xpp 重建失败，请检查市场输入。")
        for member, script, commands in STEPS:
            if run(root, member, script, commands):
                failed.append(f"{member} 重建失败，请检查该阶段输入。")
    brief, _, candidates, receipts = inspect(root)
    pending = gaps(root, brief, candidates, receipts)
    if args.command in ("meeting", "build"):
        review.meeting(root, pending + failed)
    elif args.command in ("verify", "status"):
        pending += review.check(root, pending)
    link_error = args.command == "verify" and verify_links(root)
    result = {"project": str(root), "stage_status": dict(Counter(r["status"] for r in receipts.values())),
              "candidates": len(candidates)}
    if has_study(root):
        try:
            result["market_rounds"] = market_state(root)["status"]
        except (KeyError, TypeError, ValueError, OSError, sqlite3.Error) as error:
            pending.append(f"逐轮市场状态无法读取：{error}")
    result["pending"] = pending + failed
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(bool(failed or (args.command == "verify" and (pending or link_error))))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as error:
        sys.exit(str(error))
