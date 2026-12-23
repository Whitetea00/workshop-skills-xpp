"""Generate competitor product-month and own-business ledgers from case evidence."""
import argparse
import calendar
import csv
import hashlib
import json
import math
import sys
import tempfile
from bisect import bisect_right
from collections import defaultdict, deque
from datetime import date, timedelta
from pathlib import Path


class Gap(ValueError):
    """An input is not known; suppress the dependent result."""


class StorageBasisGap(Gap):
    """A legacy rate cannot be matched to the stock it was originally priced for."""


def value(obj, key):
    if obj.get(key) is None or obj.get(key) == "":
        raise Gap(key)
    return obj[key]


def number(obj, key, *, integer=False, top=None, minimum=0):
    n = value(obj, key)
    if isinstance(n, bool) or not isinstance(n, (float, int)) or not math.isfinite(n):
        raise ValueError(f"{key} must be finite")
    if n < minimum or (top is not None and n > top) or (integer and int(n) != n):
        raise ValueError(f"{key} outside supported range")
    return int(n) if integer else n


def bounds(obj, key):
    pair = value(obj, key)
    if isinstance(pair, (int, float)):
        pair = [pair, pair]
    if not isinstance(pair, list) or len(pair) != 2:
        raise ValueError(f"{key} expects a number or [low, high]")
    a, b = [number({"endpoint": x}, "endpoint") for x in pair]
    if b < a:
        raise ValueError(f"{key} inverted range")
    return a, b


def add_month(day, offset):
    year, m = divmod(day.year * 12 + day.month - 1 + offset, 12)
    return date(year, m + 1, min(day.day, calendar.monthrange(year, m + 1)[1]))


def procurement(p, quantity):
    """All factory and quote costs normalized to report currency per retail pack."""
    bands, notes = [], []
    factory = p.get("factory") or {}
    if factory.get("components") and factory.get("evidence"):
        try:
            costs = [bounds(item, "cost") for item in factory["components"]]
            g0, g1 = bounds(factory, "factory_margin")
            if g1 >= 1:
                raise ValueError("factory_margin must be below 1")
            if all(item.get("evidence") for item in factory["components"]):
                bands.append((sum(x[0] for x in costs)/(1-g0), sum(x[1] for x in costs)/(1-g1)))
                notes.append("工厂线 " + str(factory["evidence"]))
        except Gap as e:
            notes.append(f"工厂线缺 {e}")
    quotes = []
    for q in p.get("quotes", []):
        if q.get("comparable") is not True or not q.get("evidence"):
            continue
        try:
            moq = number(q, "min_units", integer=True, minimum=1)
            if quantity < moq or (q.get("max_units") is not None and quantity > number(q, "max_units", integer=True)):
                continue
            quotes.append(bounds(q, "unit_price"))
            notes.append("同规格量阶报价 " + str(q["evidence"]))
        except Gap as e:
            notes.append(f"报价缺 {e}")
    if quotes:
        bands.append((min(x[0] for x in quotes), max(x[1] for x in quotes)))
    if not bands:
        raise Gap("同批量采购估价")
    if len(bands) == 2:
        disjoint = max(x[0] for x in bands) > min(x[1] for x in bands)
        notes.append("两线分歧，采用联合压力上下界" if disjoint else "双线路径，采用两线外端")
    else:
        notes.append("单线条件估算")
    return min(x[0] for x in bands), max(x[1] for x in bands), "；".join(notes)


COMP = "profile child parent month pack evidence status units revenue net_sales realized_price purchase_low purchase_high profit_low profit_high margin_low margin_high procurement_basis".split()
OWN = "profile scenario period start end status opening receipts demand sold missed removed closing net_sales clearance_net inventory_cost commission fba storage ads return_loss startup fixed gross_profit profit cumulative_profit cash_end closing_value inbound_units committed_batch_payments".split()
CASH = "profile scenario date period kind batch delta cash evidence".split()


def comparable_volume(obs):
    if obs.get("basis") != "child_calendar_month_refunds_excluded":
        raise Gap("子款自然月退款前配对口径")
    units = number(obs, "units", integer=True)
    revenue = number(obs, "revenue")
    if not units and revenue:
        raise ValueError("nonzero revenue but zero units")
    return units, revenue


def competitor(profile, obs):
    row = {k: obs.get(k) for k in ("child","parent","month","evidence","units","revenue")}
    row.update(profile=profile["id"], pack=profile.get("pack"))
    date.fromisoformat(str(value(obs, "month")) + "-01")
    value(obs, "child")
    try:
        for obj, key in [(profile, "pack"), (obs, "evidence"), (obs, "fee_evidence")]:
            value(obj, key)
        units, revenue = comparable_volume(obs)
        tax = number(obs, "included_tax_rate")
        net = revenue / (1 + tax)
        row["net_sales"] = net
        if not units:
            row.update(status="明确零销售", profit_low=0, profit_high=0)
            return row
        row["realized_price"] = revenue / units
        low, high, basis = procurement(profile, number(obs, "comparable_order_units", integer=True, minimum=1))
        row.update(purchase_low=low, purchase_high=high, procurement_basis=basis)
        # Values normalized using that month's fee base, tier and pack.
        fees = [bounds(obs, k) for k in ("commission_per_unit","fba_per_unit","freight_per_unit","storage_per_unit","other_per_unit")]
        row["profit_low"] = net - units*(high + sum(x[1] for x in fees))
        row["profit_high"] = net - units*(low + sum(x[0] for x in fees))
        if net:
            row.update(margin_low=row["profit_low"]/net, margin_high=row["profit_high"]/net)
        row["status"] = "条件估算"
    except Gap as e:
        row["status"] = f"资料不足：{e}"
    return row


def series(s, key, *, integer=False):
    values = value(s, key)
    if not isinstance(values, list):
        values = [values] * 12
    if len(values) != 12:
        raise ValueError(f"{key} requires 12 months")
    return [number({key: x}, key, integer=integer) for x in values]


class StorageLots:
    """Track arrival dates for storage billing. Cost of goods still uses the moving average."""

    def __init__(self, policy):
        self.lots = deque()
        # Legacy average rates do not give a tariff. For those cases we can still
        # compare daily units and arrival dates for a proposed change in stocking.
        if policy is None:
            return
        if not isinstance(policy, dict):
            raise ValueError("storage_policy must be an object")
        value(policy, "evidence")
        self.volume = number(policy, "volume_per_unit")
        if self.volume <= 0:
            raise ValueError("volume_per_unit must be positive")
        self.monthly = series(policy, "calendar_rate_per_volume")
        tiers = value(policy, "age_tiers")
        if not isinstance(tiers, list) or not tiers:
            raise Gap("storage_policy.age_tiers 需要从到仓第 0 天起的库龄费率")
        self.days = []
        self.rates = []
        for tier in tiers:
            if not isinstance(tier, dict):
                raise ValueError("each age tier must be an object")
            threshold = number(tier, "from_days", integer=True)
            if (not self.days and threshold != 0) or (self.days and threshold <= self.days[-1]):
                raise ValueError("age_tiers must start at day 0 and increase strictly")
            self.days.append(threshold)
            surcharge = number(tier, "surcharge_per_volume")
            minimum = number(tier, "minimum_total_per_unit") if "minimum_total_per_unit" in tier else 0
            self.rates.append((surcharge, minimum))

    def receive(self, day, size):
        if self.lots and self.lots[-1][0] == day:
            self.lots[-1][1] += size
        else:
            self.lots.append([day, size])

    def remove(self, quantity):
        while quantity:
            lot = self.lots[0]
            used = min(lot[1], quantity)
            lot[1] -= used
            quantity -= used
            if not lot[1]:
                self.lots.popleft()

    def daily_fee(self, day):
        base = self.monthly[day.month - 1]
        month_days = calendar.monthrange(day.year, day.month)[1]
        total = 0
        for received, size in self.lots:
            index = bisect_right(self.days, (day - received).days) - 1
            surcharge, minimum = self.rates[index]
            monthly_per_unit = max((base + surcharge) * self.volume, minimum)
            total += monthly_per_unit * size
        return total / month_days


def simulate(profile, s, *, historical_storage=None):
    label = dict(profile=profile["id"], scenario=s["name"])
    evidence = str(value(s, "evidence"))
    start = date.fromisoformat(value(s, "window_start"))
    boundaries = [add_month(start, i) for i in range(13)]
    stop = boundaries[-1]
    first = date.fromisoformat(value(s, "first_available"))
    last_order = date.fromisoformat(value(s, "last_order_date"))
    lead = number(s, "lead_days", integer=True, minimum=1)
    transit = number(s, "transit_days", integer=True, top=lead)
    lag = number(s, "payout_days", integer=True)
    deposit = number(s, "deposit_fraction", top=1)
    first_batch = number(s,"first_batch",integer=True,minimum=1)
    batch = number(s,"reorder_batch",integer=True,minimum=1)
    moq = number(s, "moq", integer=True, minimum=1)
    pack = number(s, "order_multiple", integer=True, minimum=1)
    if any(n < moq or n % pack for n in (first_batch, batch)):
        raise ValueError("first/reorder batches violate MOQ or order_multiple")
    costs = {}
    for size in (first_batch, batch):
        if s.get("purchase_unit") is not None:
            costs[size] = number(s, "purchase_unit")
        else:
            lo, hi, _ = procurement(profile, size)
            endpoint = value(s, "purchase_endpoint")
            costs[size] = {"low":lo,"mid":(lo+hi)/2,"high":hi}[endpoint]
    freight = number(s, "freight_per_unit")
    startup = number(s, "startup")
    fixed = series(s, "fixed")
    fba = number(s, "fba_per_unit")
    commission = series(s, "commission_per_unit")
    returns = number(s, "refund_fraction", top=1)
    return_fee = number(s, "return_loss_per_shipped")
    ads = series(s, "ad_per_unit")
    policy = s.get("storage_policy", profile.get("storage_policy"))
    if policy is not None and s.get("storage_per_unit_month") is not None:
        raise ValueError("use storage_policy or storage_per_unit_month, not both")
    basis = s.get("storage_rate_basis")
    if basis is not None and (policy is not None or basis not in ("budget_month", "age_adjusted")):
        raise ValueError("storage_rate_basis applies only to storage_per_unit_month: budget_month or age_adjusted")
    storage = series(s, "storage_per_unit_month") if policy is None else None
    legacy = may_include_age_prices(s)
    lots = StorageLots(policy) if policy is not None or legacy else None
    if legacy:
        # Bind folded rates to the actual stock exposed to each day's charge, across all lots.
        fields = [profile["id"], profile.get("pack"), start.isoformat(), [float(n) for n in storage]]
        fingerprint = hashlib.sha256(json.dumps(fields, ensure_ascii=False).encode("utf-8"))
        stock_was_held = False
    prices = series(s, "net_price")
    demands = series(s, "demand", integer=True)
    disposal = s.get("disposal") or {}
    disposal_month = number(disposal, "month", integer=True, minimum=1, top=12) if disposal else None
    if disposal:
        fraction = number(disposal, "fraction", top=1)
        recovery = number(disposal, "net_recovery_per_unit")
        removal_fee = number(disposal, "fee_per_unit")
    plan = {}
    for i in range(12):
        days = (boundaries[i+1]-boundaries[i]).days
        for j in range(days):
            plan[boundaries[i]+timedelta(days=j)] = (demands[i]*(j+1)//days - demands[i]*j//days)
    rows = []
    for i in range(13):
        r = {k:0 for k in OWN if k not in ("profile","scenario","start","end","period","status")}
        rows.append({**r, **label, "period":f"M{i}", "status":"条件情景",
                     "start":boundaries[i-1] if i else None, "end":boundaries[i]-timedelta(days=1)})
    events = []
    def event(day, kind, amount, lot=""):
        if amount:
            events.append({**label, "date":day, "kind":kind, "batch":lot, "delta":amount, "evidence":evidence})
    orders = []
    arrivals = defaultdict(list)
    def order(day, size):
        n = len(orders) + 1
        arrive = day + timedelta(days=lead)
        unit = costs[size]
        event(day, "采购订金", -size*unit*deposit, n)
        event(arrive-timedelta(days=transit), "采购尾款", -size*unit*(1-deposit), n)
        event(arrive, "头程到仓", -size*freight, n)
        arrivals[arrive].append((size, unit + freight))
        orders.append((day, arrive, size, unit))
    first_order = first - timedelta(days=lead)
    order(first_order, first_batch)
    dates = s.get("reorder_dates")
    if dates is not None:
        if not isinstance(dates, list):
            raise ValueError("reorder_dates must be a list of ISO order dates")
        scheduled = [date.fromisoformat(day) for day in dates]
        if len(set(scheduled)) != len(scheduled):
            raise ValueError("each scheduled reorder date must be unique")
        for day in sorted(scheduled):
            if day < first_order or day > last_order or day >= stop:
                raise ValueError("scheduled reorder date is outside the ordering window")
            order(day, batch)
    event(min(start-timedelta(days=1), orders[0][0]), "启动费用", -startup)
    rows[0]["startup"] = startup
    stock = inventory_value = inbound = 0
    for _, arrival, size, unit_cost in orders:
        if arrival < start:
            stock += size
            inventory_value += size * (unit_cost + freight)
            if lots is not None:
                lots.receive(arrival, size)
        else:
            inbound += size
    rows[0].update(receipts=stock, closing=stock, closing_value=inventory_value)
    future_demand = {}
    remaining_demand = 0
    for scheduled_day, quantity in reversed(list(plan.items())):
        remaining_demand += quantity
        future_demand[scheduled_day] = remaining_demand
    i = 1
    day = start
    while day < stop:
        while day >= boundaries[i]:
            i += 1
        index = i-1
        r = rows[i]
        if day == boundaries[index]:
            r["opening"] = stock
        for size, cost in arrivals.get(day, []):
            stock += size
            inbound -= size
            inventory_value += size*cost
            r["receipts"] += size
            if lots is not None:
                lots.receive(day, size)
        demand = plan[day]
        sold = min(demand, stock)
        unit_value = inventory_value/stock if stock else 0
        sold_cost = unit_value*sold
        stock -= sold
        inventory_value -= sold_cost
        earned = sold*prices[index]*(1-returns)
        platform = sold*(commission[index]+fba)
        ad = sold*ads[index]
        loss = sold*return_fee
        event(day+timedelta(days=lag), "预计平台净到账", earned-platform-ad-loss)
        r["demand"] += demand
        r["sold"] += sold
        r["missed"] += demand-sold
        r["inventory_cost"] += sold_cost
        r["net_sales"] += earned
        r["commission"] += sold*commission[index]
        r["fba"] += sold*fba
        r["ads"] += ad
        r["return_loss"] += loss
        if lots is not None:
            lots.remove(sold)
        if legacy and stock:
            stock_was_held = True
            dated_lots = [(received.isoformat(), size) for received, size in lots.lots]
            fingerprint.update(json.dumps([day.isoformat(), dated_lots]).encode("utf-8"))
        if policy is None:
            r["storage"] += stock * storage[index]/(boundaries[i]-boundaries[index]).days
        else:
            r["storage"] += lots.daily_fee(day)
        if day == boundaries[i] - timedelta(days=1):
            if i == disposal_month:
                removed = math.floor(stock*fraction)
                r["removed"] = removed
                r["clearance_net"] = removed*(recovery-removal_fee)
                r["inventory_cost"] += removed*unit_value
                stock -= removed
                inventory_value -= removed*unit_value
                if lots is not None:
                    lots.remove(removed)
                event(day+timedelta(days=lag), "季末处置净收付", r["clearance_net"])
            r["fixed"] = fixed[index]
            event(day,"经营开支及仓储",-fixed[index]-r["storage"])
            r["closing"] = stock
            r["closing_value"] = inventory_value
        # A planned lot covers projected demand through arrival plus one day.
        arrival_demand = future_demand.get(day + timedelta(days=lead), 0)
        if dates is None and first <= day <= last_order and arrival_demand > 0:
            end = min(day + timedelta(days=lead+1), stop-timedelta(days=1))
            forecast = sum(plan[day+timedelta(days=d)] for d in range(1, (end-day).days+1))
            while stock+inbound < forecast:
                order(day, batch)
                inbound += batch
        day += timedelta(days=1)
    if legacy and historical_storage is not None:
        historical_storage["sha256"] = fingerprint.hexdigest()
    elif legacy and stock_was_held:
        basis_ref = s.get("storage_rate_reference")
        if not isinstance(basis_ref, dict) or not basis_ref.get("evidence") or not basis_ref.get("sha256"):
            raise StorageBasisGap("旧仓储单价可能含库龄费，缺少原预算的在库记录依据。请核对原输入，或补充按月份与库龄计费的规则")
        if basis_ref["sha256"] != fingerprint.hexdigest():
            raise StorageBasisGap("当前预算期、仓储单价或每天在仓的批次与旧费率依据不符。请补充按月份与库龄计费的规则，才能重算")
    cumulative = 0
    for r in rows:
        r["gross_profit"] = r["net_sales"] + r["clearance_net"] - sum(r[k] for k in ("inventory_cost","commission","fba","storage"))
        r["profit"] = r["gross_profit"]-sum(r[k] for k in ("ads","return_loss","startup","fixed"))
        cumulative += r["profit"]
        r["cumulative_profit"] = cumulative
    balance = 0
    for e in sorted(events,key=lambda e:(e["date"], e["delta"]>=0)):
        balance += e["delta"]
        e["cash"] = balance
        e["period"] = next((f"M{i}" for i,b in enumerate(boundaries) if e["date"]<b),"期后")
    events.sort(key=lambda e:(e["date"],e["delta"]>=0))
    for r in rows:
        r["cash_end"] = sum(e["delta"] for e in events if e["date"] <= r["end"])
        ordered = {idx for idx, (order_day, _, _, _) in enumerate(orders, 1) if order_day <= r["end"]}
        r["inbound_units"] = sum(size for idx, (_, arrival, size, _) in enumerate(orders, 1)
                                 if idx in ordered and arrival > r["end"])
        r["committed_batch_payments"] = sum(-e["delta"] for e in events
                                            if e["batch"] in ordered and e["date"] > r["end"])
    return rows, events, orders


def amt(n, currency=""):
    if n is None:
        return "资料不足"
    return f"{n:,.2f} {currency}".rstrip()


def early(profile):
    """Early cash check accepts independently evidenced dated receipts and outlays."""
    data = profile.get("early")
    if not data:
        return ["首批与下一整批粗算待补日期、付款、回款及原件。"]
    events = data.get("events") or []
    try:
        if not events:
            raise Gap("现金事件")
        for e in events:
            date.fromisoformat(value(e, "date"))
            number(e, "delta", minimum=-math.inf)
            value(e, "evidence")
            value(e, "batch")
        ordered = sorted(events, key=lambda e:(e["date"], e["delta"]>=0))
        lines = ["| 日期 | 批次/事件 | 净变动 | 累计余额 | 原件 |", "|---|---|---:|---:|---|"]
        balance = trough = 0
        for e in ordered:
            balance += e["delta"]
            trough = min(balance,trough)
            lines.append(f"| {e['date']} | {e['batch']} | {amt(e['delta'])} | {amt(balance)} | {e['evidence']} |")
        lines.append(f"只算表里这几笔收付款，最多要垫 {amt(-trough)}。")
        lines.append(data.get("coverage") or "首批和补货还有哪些收付款要算，仍需确认。")
        return lines
    except Gap as e:
        return [f"首批资金草算资料不足：{e}。"]


def funding_checkpoint(events, orders):
    """Scheduled outlays by batch and their effect on simulated cash."""
    checkpoints = []
    for batch, order in enumerate(orders[:2], 1):
        outlays = [e for e in events if e["batch"] == batch and e["delta"] < 0]
        low = min(outlays, key=lambda e: e["cash"], default=None)
        checkpoints.append((order, sum(-e["delta"] for e in outlays), low))
    trough = min((e for e in events if e["period"] != "期后" and e["cash"] < 0),
                 key=lambda e: e["cash"], default=None)
    return checkpoints, trough


def review_facts(project, currency):
    path = project / "economics/input.json"
    if not path.is_file():
        return {}
    profiles = json.loads(path.read_text(encoding="utf-8"))["profiles"]
    _, changed = pack_handoff(project, profiles)
    if changed:
        return {}
    facts = {}
    for profile in profiles:
        observations = profile.get("competitors", [])
        pairs = {(row.get("child"), row.get("month")) for row in observations}
        if len(pairs) != len(observations):
            continue
        parents = {row["parent"] for row in observations if row.get("parent")}
        unknown_parents = {row["child"] for row in observations if not row.get("parent")}
        paired = 0
        margins = []
        for row in observations:
            try:
                value(row, "evidence")
                value(row, "child")
                date.fromisoformat(str(value(row, "month")) + "-01")
                comparable_volume(row)
            except ValueError:
                continue
            paired += 1
            try:
                margin = competitor(profile, row)
            except ValueError:
                continue
            if margin.get("profit_low") is not None:
                margins.append(margin)
        gross = "竞品毛利区间待核"
        if margins:
            low = sum(row["profit_low"] for row in margins)
            high = sum(row["profit_high"] for row in margins)
            gross = f"竞品商品毛利 {amt(low, currency)} 至 {amt(high, currency)}（{len(margins)} 款月）"
        funding = []
        for scenario in profile.get("scenarios", []):
            try:
                rows, events, orders = simulate(profile, scenario)
            except (ValueError, KeyError):
                continue
            checkpoints, trough = funding_checkpoint(events, orders)
            first = checkpoints[0]
            batches = f"首批 {first[0][2]} 套支出 {amt(first[1], currency)}"
            if len(checkpoints) > 1:
                next_order, payment, low = checkpoints[1]
                batches += f"，下一整批 {next_order[2]} 套支出 {amt(payment, currency)}"
                if low:
                    batches += f"，{low['date']} 付款后余额 {amt(low['cash'], currency)}"
            else:
                batches += "，本情景无下一批计划"
            low_point = "全期现金余额无负值"
            if trough:
                low_point = f"资金低点 {trough['date']} {amt(trough['cash'], currency)}"
            funding.append({"name": scenario["name"], "profit": "自营首年利润 " + amt(rows[-1]["cumulative_profit"], currency),
                            "batches": batches, "low_point": low_point})
        scope = "可比父体与有效／计划款月待核"
        if observations:
            scope = (f"独立父体 {len(parents)}，父体未确认的子款 {len(unknown_parents)}，"
                     f"量额有效／计划款月 {paired}／{len(pairs)}")
        facts[profile["id"]] = {"scope": scope, "gross": gross, "funding": funding}
    return facts


def summaries(s, rows, events, orders, currency=""):
    operating = rows[-1]["cumulative_profit"]
    active = [e for e in events if e["period"] != "期后"]
    negative_from = None
    payback_index = None
    spans = []
    for idx, event in enumerate(active):
        if event["cash"] < -1e-7 and negative_from is None:
            negative_from = event["date"]
        if event["cash"] >= -1e-7 and negative_from is not None:
            spans.append((negative_from, event["date"]))
            if payback_index is None:
                payback_index = idx
            negative_from = None
    if negative_from is not None:
        spans.append((negative_from, rows[-1]["end"]))
    payback = active[payback_index]["date"] if payback_index is not None else None
    after_payback = active[payback_index+1:] if payback_index is not None else []
    trough = min(active,key=lambda e:e["cash"]) if active else None
    peak = max(0, -trough["cash"]) if trough else 0
    profit_month = next((month for month, row in enumerate(rows[1:], 1) if row["cumulative_profit"] >= 0), None)
    later_negative = any(e["cash"] < -1e-7 for e in after_payback)
    sold = sum(r["sold"] for r in rows)
    removed = sum(r["removed"] for r in rows)
    missed = sum(r["missed"] for r in rows)
    expensed = sold + removed
    assigned_cost = sum(r["inventory_cost"] for r in rows) - expensed * s["freight_per_unit"]
    ads = sum(r["ads"] for r in rows)
    target = s.get("profit_target")
    first_order, first_sale, first_size, first_cost = orders[0]
    lines = [f"按这套预算，第一批进 {first_size} 套，每套采购价 {amt(first_cost, currency)}。"
             f"假设 {first_order} 下单，{first_sale} 开始卖，整份预算安排了 {len(orders)} 批货。"]
    stock_note = f"首年预计卖出 {sold} 套。"
    if missed:
        stock_note += f"如果有货，按预计需求还能多卖 {missed} 套。"
    elif sold:
        stock_note += "按预计需求，没有因为缺货少卖。"
    if removed:
        disposal = s["disposal"]
        stock_note += f"另有 {removed} 套在第 {disposal['month']} 个月按计划从仓库移走。"
        if disposal["net_recovery_per_unit"]:
            stock_note += f"处理这批货预计每套收回 {amt(disposal['net_recovery_per_unit'], currency)}，移除费另算。"
        else:
            stock_note += "预算里，这批货没有回收款。"
    stock_note += (f"到 {rows[-1]['end']}，仓库里还剩 {rows[-1]['closing']} 套可以卖，"
                   f"期末可售库存成本 {amt(rows[-1]['closing_value'], currency)}，"
                   f"已下单未转可售 {rows[-1]['inbound_units']} 套。")
    if operating < 0:
        profit_note = f"扣完各项成本和费用，首年预计亏 {amt(-operating, currency)}。"
    elif operating > 0:
        profit_note = f"扣完各项成本和费用，首年预计赚 {amt(operating, currency)}。"
    else:
        profit_note = "首年预计刚好不赚不亏。"
    if profit_month is None:
        profit_note += "这 12 个月里，每个月底算总账都是亏的。"
    else:
        profit_note += f"逐月算总账，到第 {profit_month} 个月底第一次不亏。"
    lines.extend([stock_note, profit_note])

    if peak:
        funding = f"按预计收付款日期算，{trough['date']} 需要垫的钱最多，为 {amt(peak, currency)}。"
        if payback:
            funding += f"到 {payback}，收回的钱第一次补足了此前的支出。"
            if later_negative:
                funding += "后来还有支出，仍需要再垫钱。"
        else:
            funding += "到首年结束，收回的钱仍未补足此前的支出。"
    else:
        funding = "按预计收付款日期算，首年没有需要额外垫钱的时候。"
    cash_end = rows[-1]["cash_end"]
    if cash_end < 0:
        funding += f"期末累计付出去的钱比收回的多 {amt(-cash_end, currency)}。"
    elif cash_end > 0:
        funding += f"期末累计收回的钱比付出去的多 {amt(cash_end, currency)}。"
    else:
        funding += "期末累计收款和付款相等。"
    postperiod = [e["delta"] for e in events if e["period"] == "期后"]
    post_receipts = sum(x for x in postperiod if x > 0)
    post_payments = -sum(x for x in postperiod if x < 0)
    lines.extend([funding, f"期后预计收款 {amt(post_receipts, currency)}，预计付款 {amt(post_payments, currency)}。"
                  f"其中截至期末已下单的批次尚待支付 {amt(rows[-1]['committed_batch_payments'], currency)}。"])
    if target is not None:
        number(s,"profit_target",minimum=-math.inf)
        ceiling = (operating+assigned_cost-target)/expensed if expensed else None
        ad_ceiling = operating + ads - target
        target_note = f"首年利润目标为 {amt(target, currency)}。按同样的销量和批量，每次只调整一项费用。"
        if ceiling is None:
            target_note += "这一年没有售出或处置的货，无法按每套倒算采购价。"
        elif ceiling < 0:
            target_note += f"即使供应商免费供货，按每套平均算，离目标仍差 {amt(-ceiling, currency)}。"
        else:
            target_note += f"只调采购价，平均每套最多可花 {amt(ceiling, currency)}。"
        if ad_ceiling < 0:
            target_note += f"只调广告费，即使全年不花广告费，离目标仍差 {amt(-ad_ceiling, currency)}。"
        else:
            target_note += f"只调广告费，全年最多可花 {amt(ad_ceiling, currency)}。"
        lines.append(target_note)
    else:
        lines.append("团队还没给出利润目标，暂时算不出采购价和广告费最多能花多少。")
    if len(orders)>1:
        second = orders[1]
        e2 = [e for e in events if e["batch"] == 2 and e["delta"] < 0]
        details = "、".join(f"{e['kind']} {e['date']} 支出 {amt(-e['delta'])}，付款前后现金 {amt(e['cash']-e['delta'])} → {amt(e['cash'])}" for e in e2)
        lines.append(f"下一整批 {second[2]} 套，下单 {second[0]}，可售 {second[1]}。{details}")
    else:
        lines.append("按这个销量和补货计划，首年只需下首单。")
    if spans:
        longest = max(spans,key=lambda span:(span[1]-span[0]).days)
        lines.append(f"垫钱时间最长的一段从 {longest[0]} 到 {longest[1]}，相隔 {(longest[1]-longest[0]).days} 天。")
    if payback is not None:
        next_payment = next((e for e in after_payback if e["batch"] and e["batch"] > 1 and e["delta"] < 0), None)
        if next_payment:
            e = next_payment
            lines.append(f"收回此前垫付的钱以后，下一笔补货付款是在 {e['date']} 支付第 {e['batch']} 批的{e['kind']}。付款前余额为 {amt(e['cash']-e['delta'], currency)}，付后为 {amt(e['cash'], currency)}。")
        else:
            lines.append("收回此前垫付的钱以后，首年内没有后续批次要付款。")
    cash_limit = s.get("cash_limit")
    if cash_limit is not None:
        number(s,"cash_limit")
    lines.append(f"团队能拿出多少钱周转？{amt(cash_limit, currency)}。能垫多久？{s.get('capital_horizon') or '还需团队确认'}。")
    return lines


def may_include_age_prices(scenario):
    basis = scenario.get("storage_rate_basis")
    if basis is not None:
        return basis == "age_adjusted"
    prices = scenario.get("storage_per_unit_month")
    return isinstance(prices, list) and len(set(prices)) > 1


def sensitivity(profile, scenario, *, trial_gaps=None):
    """A finite, declared grid captures nonmonotone steps at MOQ and replenishment."""
    alternatives = scenario.get("alternatives") or []
    if not alternatives:
        return []
    result = ["| 反算试点 | 实售 | 首批 | 批数 | 可售日 | 年利润 | 峰值资金需求 | 尾货 | 全年仓储费 | 利润/资金约束 |",
              "|---|---:|---:|---:|---|---:|---:|---:|---:|---|"]
    allowed = {"name","first_batch","reorder_batch","first_available","demand","purchase_unit","net_price","ad_per_unit","reorder_dates"}
    for alternative in alternatives:
        if set(alternative)-allowed:
            raise ValueError("unsupported sensitivity field")
        s = {**scenario,**alternative}
        try:
            rows, events, orders = simulate(profile,s)
            peak = max([0]+[-e["cash"] for e in events if e["period"]!="期后"])
            profit = rows[-1]["cumulative_profit"]
            if s.get("profit_target") is None or s.get("cash_limit") is None:
                feasible = "团队约束待补"
            else:
                feasible = "均满足" if profit>=s["profit_target"] and peak<=s["cash_limit"] else "超出条件"
            total_storage = sum(r["storage"] for r in rows)
            result.append(f"| {s['name']} | {sum(r['sold'] for r in rows)} | {s['first_batch']} | {len(orders)} | {s['first_available']} | {amt(profit)} | {amt(peak)} | {rows[-1]['closing']} | {amt(total_storage)} | {feasible} |")
        except Gap as e:
            if trial_gaps is not None:
                trial_gaps.append(dict(kind="trial",profile=profile["id"], scenario=scenario["name"], trial=s["name"], reason=str(e)))
            result.append(f"| {s['name']} | | | | {s['first_available']} | | | | | 资料不足。{e} |")
    return result


def write_csv(path, fields, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({k:str(round(v,8)) if isinstance(v,float) else v for k,v in row.items()})


PACK_RECEIPT = "销售包交接.json"


def pack_handoff(project, profiles, reviewed=()):
    """Use stable IDs across legacy free-text pack descriptions; record revisions after unit review."""
    brief_path = project / "brief.json"
    if not brief_path.is_file():
        if reviewed:
            raise ValueError("核对销售包需要 brief.json 中对应的候选。")
        return None, []
    brief = json.loads(brief_path.read_text(encoding="utf-8"))
    units = {c["id"]: c.get("unit") for c in brief["candidates"]}
    path = project / "economics" / PACK_RECEIPT
    previous = json.loads(path.read_text(encoding="utf-8"))["candidates"] if path.is_file() else {}
    current, changed = {}, []
    for profile in profiles:
        key = profile["id"]
        if key not in units:
            continue
        basis = json.dumps([units[key], profile.get("pack")], ensure_ascii=False).encode("utf-8")
        current[key] = hashlib.sha256(basis).hexdigest()
        if key in previous and current[key] != previous[key] and key not in reviewed:
            changed.append(f"候选 {key} 的销售包口径改变，请核对可比子款、套数和经营成本，然后用 --reviewed-pack {key} 登记。")
    unknown = set(reviewed) - current.keys()
    if unknown:
        raise ValueError(f"找不到要核对的候选销售包 {sorted(unknown)}")
    return {"schema": 1, "candidates": current}, changed


def generate(project, *, trial_gaps=None, reviewed=()):
    info = json.loads((project / "project.json").read_text())
    currency_code = value(info, "currency")
    currency = {"USD": "美元", "GBP": "英镑", "EUR": "欧元", "CNY": "元人民币"}.get(currency_code, currency_code)
    dest = project/"economics"
    dest.mkdir(exist_ok=True)
    path = dest/"input.json"
    if not path.exists():
        template = Path(__file__).resolve().parents[1]/"assets"/"economics-input.json"
        with path.open("x",encoding="utf-8") as out:
            out.write(template.read_text())
    data = json.loads(path.read_text())
    handoff, changed = pack_handoff(project, data["profiles"], reviewed)
    if changed:
        raise ValueError("　".join(changed))
    comp, own, cash = [],[],[]
    lines = [f"# {value(info,'direction')}｜两套测算", "",
             f"站点 {value(info,'site')}，金额均按 {currency_code} 计算。测算条件和资料出处见[本案输入](input.json)。",
             "","[竞品每款每月的毛利](竞品月毛利.csv) · [自营首年月账](自营首年.csv) · [逐笔收付款](自营现金事件.csv)",""]
    if not data["profiles"]:
        lines.append("资料不足。尚未录入候选画像、可比子款或自营预算。")
    pids = set()
    for profile in data["profiles"]:
        pid = value(profile,"id")
        if pid in pids:
            raise ValueError(f"duplicate profile {pid}")
        pids.add(pid)
        lines.extend([f"## {pid} · {profile.get('pack') or '销售包待核'}", "",
                      str(profile.get("decision") or "候选取舍待补"),"",
                      f"什么情况会改变这个判断？{profile.get('counterevidence') or '还需核实。'}", "",
                      "### 首批进货和再补一批，要准备多少钱？", "", *early(profile), ""])
        obs_rows = [competitor(profile,obs) for obs in profile.get("competitors",[])]
        keys = [(r["child"],r["month"]) for r in obs_rows]
        if len(keys) != len(set(keys)):
            raise ValueError(f"duplicate child-month in {pid}")
        comp.extend(obs_rows)
        paired = [r for r in obs_rows if r.get("profit_low") is not None]
        parents = {r["parent"] for r in obs_rows if r.get("parent")}
        unassigned = {r["child"] for r in obs_rows if not r.get("parent")}
        lines += ["### 竞品的商品毛利","",
                  f"我们查了 {len(set(k[0] for k in keys))} 个具体款式。每款每个月单算一条，本次登记了 {len(keys)} 条，其中 {len(paired)} 条有足够资料估算毛利。"
                  f"按亚马逊的父 ASIN 分组，已确认 {len(parents)} 组，另有 {len(unassigned)} 个款式还需查清属于哪组。竞品毛利没有扣除广告和退货费用。"]
        revenue = sum(r["net_sales"] for r in paired)
        if revenue:
            g0,g1 = (sum(r[k] for r in paired) for k in ("profit_low","profit_high"))
            lines.append(f"把能算的这 {len(paired)} 条合在一起，扣税后的销售收入为 {amt(revenue, currency)}，估算商品毛利为 {amt(g0, currency)} 至 {amt(g1, currency)}。用总毛利除以这部分销售收入，毛利率为 {g0/revenue:.1%} 至 {g1/revenue:.1%}。")
        seen = set()
        if not profile.get("scenarios"):
            lines.extend(["","自营情景资料不足。"])
        for s in profile.get("scenarios",[]):
            name = value(s,"name")
            if name in seen:
                raise ValueError(f"duplicate scenario {name}")
            seen.add(name)
            lines.extend(["",f"### 自营 · {name}",""])
            try:
                rows, events, orders = simulate(profile,s)
                lines.extend(summaries(s,rows,events,orders,currency))
                policy = s.get("storage_policy", profile.get("storage_policy"))
                if policy is not None:
                    lines.append(f"仓储从每批货到仓可售的当天分别起算，先到的先出库。每天按实际月份、库龄和在库数量计费，首年共 {amt(sum(r['storage'] for r in rows), currency)}。依据　{policy['evidence']}")
                elif may_include_age_prices(s):
                    if isinstance(s.get("storage_rate_reference"),dict):
                        lines.append(f"本情景沿用已核原预算的仓储单价，费用依据　{s['storage_rate_reference'].get('evidence','待核')}。")
                elif s.get("storage_rate_basis") == "budget_month":
                    lines.append("本情景的每套仓储价按预算月份确定。每个试点使用相同月份的单价，再按实际剩货和在仓天数重算。")
                lines.append(f"测算依据　{s['evidence']}")
                lines.extend(["",*sensitivity(profile, s, trial_gaps=trial_gaps)])
                own.extend(rows)
                cash.extend(events)
            except Gap as e:
                lines.append(f"资料不足：{e}，此情景暂不能完整估算。")
                if s.get("evidence"):
                    lines.append(f"测算依据　{s['evidence']}")
                if isinstance(e, StorageBasisGap):
                    if trial_gaps is not None:
                        trial_gaps.append(dict(kind="base",profile=pid,scenario=name,reason=str(e)))
                    lines.extend(["",*sensitivity(profile,s,trial_gaps=trial_gaps)])
                own.extend(dict(profile=pid,scenario=name,period=f"M{i}",status=f"资料不足：{e}") for i in range(13))
    with tempfile.TemporaryDirectory(dir=dest) as tmp:
        stage = Path(tmp)
        write_csv(stage/"竞品月毛利.csv",COMP,comp)
        write_csv(stage/"自营首年.csv",OWN,own)
        write_csv(stage/"自营现金事件.csv",CASH,cash)
        (stage/"两套测算.md").write_text("\n\n".join(lines).replace("\n\n|","\n|")+"\n",encoding="utf-8")
        if handoff is not None:
            (stage / PACK_RECEIPT).write_text(json.dumps(handoff, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        for output in stage.iterdir():
            output.replace(dest/output.name)
    return len(comp), len(own), len(cash)


def historical_storage_replay(project):
    data = json.loads((project / "economics/input.json").read_text(encoding="utf-8"))
    output = []
    for profile in data["profiles"]:
        for scenario in profile.get("scenarios", []):
            if not may_include_age_prices(scenario):
                continue
            result = dict(profile=profile["id"], scenario=scenario["name"])
            try:
                rows, events, _ = simulate(profile, scenario, historical_storage=result)
                result.update(storage=sum(r["storage"] for r in rows), profit=rows[-1]["cumulative_profit"],
                              peak_funding=max([0]+[-e["cash"] for e in events if e["period"]!="期后"]))
            except Gap as exc:
                result["gap"] = str(exc)
            output.append(result)
    return {"usage":"仅供历史对账。用产生旧费率的原始预算提取依据；当前文件身份未经程序确认。", "scenarios": output}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project",required=True,type=Path)
    parser.add_argument("--historical-storage", action="store_true",
                        help="仅打印旧费率的历史算法与在库指纹，不改文件、不用于验收")
    parser.add_argument("--reviewed-pack", action="append", default=[], metavar="ID",
                        help="核过变更后的可比销售单位、包数和相关成本后更新该候选交接记录")
    args = parser.parse_args()
    if args.reviewed_pack and args.historical_storage:
        parser.error("历史回算不更新销售包交接记录")
    try:
        if args.historical_storage:
            print(json.dumps(historical_storage_replay(args.project.resolve()),ensure_ascii=False,indent=2))
            return
        comp, own, cash = generate(args.project.resolve(), reviewed=args.reviewed_pack)
    except (ValueError,KeyError,OSError,TypeError) as exc:
        parser.exit(1,f"经济输入或输出错误：{exc}\n")
    print(f"竞品 {comp} 款月，自营 {own} 行，现金 {cash} 笔。")


if __name__ == "__main__":
    main()
