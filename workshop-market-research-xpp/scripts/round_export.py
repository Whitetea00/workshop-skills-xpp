"""Export the published SQLite market research projection as an Excel workbook."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
import shutil
import subprocess

LABELS = {"include": "采纳", "exclude": "排除", "pending": "待核"}
CAPTURE = {"ok": "已采集", "retry": "待补采", "uncollected": "未采集", "anomaly": "采集异常"}
STATES = {"not_sent": "未发送", "unsent": "未发送", "unverified": "历史发送情况未核实", "sent": "已发送，结果待核", "submitted": "已发送，结果待核",
          "saved": "已保存", "retryable": "已核实可重试"}


def coverage(hits, sample):
    return f"{hits}/{sample}" if sample else None


def date_only(value):
    # The source observation can be a UTC timestamp. The workbook shows its day.
    return value[:10] if value else None


def paragraphs(value):
    return "\n".join(value) if isinstance(value, list) else value


def sheet(title, headers, widths, rows, formats=None):
    return {"title": title, "headers": headers, "widths": widths, "rows": list(rows),
            "formats": formats or {}}


def product_summaries(progress):
    observed = defaultdict(list)
    for row in progress["rankings"]:
        day = date_only(row.get("rank_date"))
        rank = row.get("rank")
        observed[row["site"], row["asin"]].append(
            f"{row['keyword']}｜{day or '日期缺值'}｜{rank if rank is not None else '自然位缺值'}"
        )
    traffic = defaultdict(list)
    seen = set()
    for row in progress["reverse_details"]:
        key = row["site"], row["asin"], row["month"], row["keyword"].casefold()
        if key in seen:
            continue
        seen.add(key)
        traffic[key[:2]].append(row)
    for rows in traffic.values():
        rows.sort(key=lambda r: (r["month"], r["traffic"] is None, -(r["traffic"] or 0), r["keyword"]))
    for row in progress["products"]:
        key = row["site"], row["asin"]
        rankings = observed[key]
        flow = [f"{r['keyword']}｜{r['month']}｜{r['traffic'] if r['traffic'] is not None else '流量缺值'}"
                for r in traffic[key]]
        bullets = row.get("bullets") or []
        yield [
            row["first_round"], row["site"], row["asin"], paragraphs(rankings) if rankings else None,
            row.get("price"), row.get("currency"), row.get("stars"), row.get("ratings"),
            row.get("url"), row.get("image_url"), row.get("title"), row.get("highlight"),
            paragraphs(bullets) if bullets else None, LABELS.get(row.get("label"), row.get("label")),
            row.get("reason"), CAPTURE.get(row.get("capture_status"), row.get("capture_status")),
            date_only(row.get("captured_on")), len(bullets) if row.get("captured_on") else None,
            paragraphs(flow) if flow else None, date_only(row.get("price_queried_on")), row.get("version"),
            row.get("capture_reason"), row.get("author"), row.get("revision"),
        ]


def aba_rows(rows):
    for row in rows:
        top = row.get("top") or []
        metrics = row.get("raw") or {}
        cpc = metrics.get("cpc") or {}
        period = metrics.get("marketMetricsPeriod") or {}
        leaders = []
        for index in range(3):
            values = top[index] if index < len(top) else {}
            leaders.extend([values.get("asin"), values.get("clickShare"), values.get("conversionShare")])
        present = row.get("volume") is not None, row.get("rank") is not None
        status = "有值" if all(present) else "部分缺值" if any(present) else "缺值"
        yield [
            row["site"], row["keyword"], row["week_start"], row["week_end"], status,
            row.get("volume"), row.get("rank"), *leaders, metrics.get("competitiveDifficulty"),
            metrics.get("organicRotationRate"), cpc.get("min"), cpc.get("value"), cpc.get("max"),
            period.get("startDate"), period.get("endDate"),
        ]


def notes(progress):
    yield ["数据底座", "市场调研 SQLite", "market/market.sqlite"]
    yield ["价格口径", "查询返回价", "保留原币种及实际查询日"]
    yield ["反查口径", "原始商品词与按来源展开", "同款可入选多个来源词。明细按来源词逐组展示"]
    for row in progress.get("rounds", []):
        name = f"第 {row['round']} 轮"
        yield [name, "原始商品词", row.get("reverse_raw_rows")]
        yield [name, "按来源展开明细", row.get("reverse_expanded_rows")]
        yield [name, "反查计划子款", row.get("reverse_planned")]
        yield [name, "反查完成子款", row.get("reverse_completed")]
        if row.get("reason"):
            yield [name, "用户收尾说明", row["reason"]]
    for batch in progress.get("aba_batches", []):
        period = f"{batch['start_week']} 至 {batch['end_week']}"
        yield ["ABA 批次", "报告周范围", period]
        yield ["ABA 批次", "实际查询日", date_only(batch.get("queried_on"))]
        yield ["ABA 批次", "实际扣点", batch.get("points")]
    if not progress["history"]:
        yield ["历史销量", "子款月度历史", "当前案例暂无已入库的子款月度原件"]


def sheets(progress):
    category_by_version = {d["version"]: d["category_id"] for d in progress["definitions"]}
    yield sheet(
        "品类定义", ["编号", "品类名称", "一句话定义", "容易混淆的例子", "定义生成日期", "版本", "起始轮次", "结束轮次"],
        [12, 16, 44, 60, 22, 13, 13, 13],
        ([r["category_id"], r["category"], r["definition"], paragraphs(r["examples"]), r["defined_on"],
          r["version"], r["from_round"], r["to_round"]] for r in progress["definitions"]),
        {"A": "@", "E": "date"},
    )
    yield sheet(
        "搜索轮次", ["轮次", "品类编号", "定义版本", "站点", "关键词", "查询日期", "目标月份", "请求数", "返回数",
                 "自然位ASIN数", "来源匹配总数", "本次查询扣点", "当前进度"],
        [9, 14, 14, 10, 32, 17, 15, 12, 12, 20, 20, 19, 31],
        ([r["round"], category_by_version.get(r["version"]), r["version"], r["site"], r["keyword"],
          date_only(r.get("queried_on")), r["month"], r.get("limit", 50), r.get("returned"), r.get("ranked"),
          r.get("total"), r.get("points"), STATES.get(r["state"], r["state"])] for r in progress["searches"]),
        {"B": "@", "F": "date"},
    )
    yield sheet(
        "商品", ["轮次", "站点", "ASIN", "关键词排名（词｜日期｜自然位）", "查询返回价", "币种", "星级", "评分数", "商品链接",
              "主图链接", "网页实采标题", "网页实采标题亮点", "网页五点原文", "筛选结论", "判断理由", "网页采集状态",
              "采集日期", "页面要点条数", "反查流量词（按自然流量）", "返回价查询日", "判断定义版本", "采集异常原因",
              "判断来源", "判断修订"],
        [9, 9, 18, 55, 16, 10, 10, 12, 44, 38, 58, 65, 100, 18, 53, 18, 17, 17, 110, 19, 19, 45, 23, 15],
        product_summaries(progress), {"C": "@", "E": "0.00", "Q": "date", "T": "date"},
    )
    yield sheet(
        "关键词", ["轮次", "站点", "关键词", "中文释义", "采纳款覆盖（命中数/样本数）", "是否已查询"],
        [7, 7, 27, 21, 18, 12],
        ([r["round"], r["site"], r["keyword"], r.get("chinese"), coverage(r.get("hits"), r.get("sample")),
          "是" if r["queried"] else "否"] for r in progress["keywords"]),
    )
    yield sheet(
        "关键词排名记录", ["轮次", "站点", "ASIN", "关键词", "排名记录日期（UTC）", "自然排名", "流量统计月", "实际查询日"],
        [9, 10, 18, 32, 25, 15, 15, 17],
        ([r["round"], r["site"], r["asin"], r["keyword"], date_only(r.get("rank_date")),
          r.get("rank"), r["month"], date_only(r.get("queried_on"))] for r in progress["rankings"]),
        {"C": "@", "E": "date", "H": "date"},
    )
    yield sheet(
        "反查候选词", ["来源轮次", "来源搜索词", "反查候选关键词", "中文释义", "采纳款覆盖（命中数/实收样本数）",
                 "计划反查款数", "实收样本数", "分母状态", "筛选结果"],
        [12, 26, 34, 26, 24, 19, 16, 16, 19],
        ([r["round"], r["source_keyword"], r["keyword"], r.get("chinese"), coverage(r.get("hits"), r.get("sample")),
          r.get("planned"), r.get("sample"),
          "留空" if not r["sample"] else "临时" if r["sample"] < r["planned"] else "完整",
          "历轮已搜" if r["already_searched"] else "覆盖达标" if r["qualified"] else "覆盖不足"]
         for r in progress["candidates"]),
    )
    yield sheet(
        "反查明细", ["来源轮次", "来源搜索词", "来源搜索词下自然位", "采纳子ASIN", "反查关键词", "中文释义", "自然流量",
                "反查关键词下自然位", "排名日期（UTC）", "统计月", "反查日期", "广告流量", "总流量", "自然流量占比"],
        [12, 26, 22, 16, 34, 26, 14, 22, 20, 13, 16, 14, 14, 17],
        ([r["round"], r["source_keyword"], r["source_rank"], r["asin"], r["keyword"], r.get("chinese"),
          r.get("traffic"), r.get("rank"), date_only(r.get("rank_date")), r["month"], date_only(r.get("queried_on")),
          r.get("traffic_advertising"), r.get("traffic_total"), r.get("share")] for r in progress["reverse_details"]),
        {"D": "@", "I": "date", "K": "date", "N": "0.00%"},
    )
    yield sheet(
        "关键词ABA数据", ["站点", "查询词", "周日", "周六", "搜索指标状态", "周搜索量", "ABA 排名",
                    "Top1 ASIN", "Top1 点击份额", "Top1 购买份额", "Top2 ASIN", "Top2 点击份额", "Top2 购买份额",
                    "Top3 ASIN", "Top3 点击份额", "Top3 购买份额", "竞争难度", "自然位轮换率（原值）", "CPC 最低",
                    "CPC 值", "CPC 最高", "市场指标期起", "市场指标期止"],
        [17, 34, *([17] * 21)], aba_rows(progress["aba"]),
        {**dict.fromkeys(["C", "D", "V", "W"], "date"), **dict.fromkeys(["H", "K", "N"], "@"),
         **dict.fromkeys(["I", "J", "L", "M", "O", "P"], "0.00%"),
         "R": "0.######", **dict.fromkeys(["S", "T", "U"], "0.00")},
    )
    if progress["history"]:
        yield sheet(
            "子款月度历史", ["站点", "子 ASIN", "月份", "币种", "预计销量", "预计销售额", "估算月均价"],
            [10, 20, 16, 11, 16, 18, 18],
            ([r["site"], r["asin"], r["month"], r.get("currency"), r.get("units"),
              r.get("revenue"), r.get("average_price")] for r in progress["history"]),
            {"B": "@", "F": "0.00", "G": "0.00"},
        )
    yield sheet("底稿说明", ["范围", "项目", "记录"], [25, 31, 85], notes(progress))


def runtime():
    return Path.home() / ".cache/codex-runtimes/codex-primary-runtime/dependencies/node"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--node")
    parser.add_argument("--artifact-module")
    parser.add_argument("--render-dir", type=Path)
    args = parser.parse_args(argv)
    market = args.project.resolve() / "market"
    projection = market / "round-progress.json"
    if not projection.is_file():
        parser.error("案例缺少 market/round-progress.json，请先从 SQLite 发布市场调研快照")
    output = (args.output or market / "市场调研.xlsx").resolve()
    if output.suffix.lower() != ".xlsx":
        parser.error("--output 需要 .xlsx 后缀")
    bundle = runtime()
    node = args.node or (str(bundle / "bin/node") if (bundle / "bin/node").is_file() else shutil.which("node"))
    if not node:
        parser.error("缺少 Node.js。使用 Codex 工作区依赖中的 Node.js 或传入 --node")
    default_module = bundle / "node_modules/@oai/artifact-tool/dist/artifact_tool.mjs"
    module = args.artifact_module or (default_module.as_uri() if default_module.is_file() else "@oai/artifact-tool")
    command = [node, str(Path(__file__).with_name("round_export.mjs")), str(output), module]
    if args.render_dir:
        command.append(str(args.render_dir.resolve()))
    progress = json.loads(projection.read_text(encoding="utf-8"))
    subprocess.run(command, input=json.dumps(list(sheets(progress)), ensure_ascii=False).encode("utf-8"), check=True)


if __name__ == "__main__":
    main()
