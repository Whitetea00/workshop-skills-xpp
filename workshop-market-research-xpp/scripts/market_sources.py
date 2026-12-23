"""Turn archived Amazon-provider responses into reviewable market import records."""
import datetime as dt
import json
import math
import re


def require(condition, message):
    if not condition:
        raise ValueError(message)


def unpack(raw):
    """Decode the direct, structuredContent/result and JSON-in-MCP-text formats."""
    value = json.loads(raw)
    if isinstance(value, dict):
        require(not value.get("isError"), "MCP reported an error")
        if value.get("structuredContent") is not None:
            value = value["structuredContent"]
            if isinstance(value, dict) and set(value) == {"result"}:
                value = value["result"]
        elif "content" in value:
            blocks = value["content"]
            require(isinstance(blocks, list) and len(blocks) == 1 and blocks[0].get("type") == "text",
                    "expected one MCP text response")
            value = blocks[0]["text"]
    for _ in range(2):
        if not isinstance(value, str):
            break
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            # SellerSprite v1 prepends a migration notice before its JSON object.
            i = value.find('{"code"')
            require(i > 0 and "服务迁移提醒" in value[:i], "unrecognized provider response text")
            value = json.loads(value[i:])
    require(isinstance(value, dict) and not value.get("error"), "expected a successful JSON object")
    require(value.get("code", "OK") == "OK" and value.get("status", 200) == 200,
            "provider returned an error or an unsupported status")
    require(not isinstance(value.get("data"), dict) or not value["data"].get("error"), "provider returned a data error")
    return value


def key(*parts):
    return json.dumps(parts, ensure_ascii=False, separators=(",", ":"))


def number(value):
    if isinstance(value, str):
        value = json.loads(value.strip())
    require(type(value) in (int, float) and math.isfinite(value), "invalid observed number")
    return value


def month(value):
    match = re.fullmatch(r"(\d{4})[-年]?(\d{2})月?", str(value))
    require(match and 1 <= int(match[2]) <= 12, f"invalid month: {value}")
    return "-".join(match.groups())


def asin(value):
    require(isinstance(value, str) and re.fullmatch("[A-Z0-9]{10}", value), f"invalid ASIN: {value}")
    return value


def listed(value):
    require(isinstance(value, list), "expected a provider result list")
    return value


def site_code(site):
    return {"GB": "UK"}.get(str(site).upper(), str(site).upper())


SITE_CURRENCY = {"US": "USD", "UK": "GBP", "DE": "EUR", "FR": "EUR", "IT": "EUR",
                 "ES": "EUR", "CA": "CAD", "AU": "AUD", "JP": "JPY", "MX": "MXN", "IN": "INR"}
DOMAIN_SITE = {"amazon.com": "US", "amazon.co.uk": "UK", "amazon.co.jp": "JP", "amazon.com.au": "AU",
               "amazon.de": "DE", "amazon.fr": "FR", "amazon.it": "IT", "amazon.es": "ES", "amazon.ca": "CA",
               "amazon.com.mx": "MX", "amazon.in": "IN"}


class Draft:
    def __init__(self, project, manifest, db):
        self.attempt = manifest["id"]
        self.source = manifest["source"]
        self.status = manifest["status"]
        self.op = manifest["operation"]
        self.day = dt.datetime.fromisoformat(manifest["at"].replace("Z", "+00:00")).date().isoformat()
        self.site = site_code(project["site"])
        self.db = db
        self.rows = {}

    def check_site(self, site):
        require(site_code(site) == self.site, f"source site {site} disagrees with project {self.site}")

    def check_echo(self, row, child=None):
        for field in ("country", "marketplace"):
            if field in row:
                self.check_site(row[field])
        if child is not None and "asin" in row:
            require(asin(row["asin"]) == child, "returned ASIN differs from request")

    def currency(self, row):
        unit = row.get("currency") or SITE_CURRENCY.get(self.site)
        require(isinstance(unit, str) and re.fullmatch("[A-Z]{3}", unit), "missing provider currency")
        return unit

    def add(self, kind, ident, path, data):
        k = (kind, ident)
        if self.db.execute(f'SELECT 1 FROM "{kind}" WHERE key=? AND attempt=? LIMIT 1',
                           (ident, self.attempt)).fetchone():
            return  # replaying an old receipt must never supersede a later reviewed version
        existing = self.db.execute(f'SELECT revision,data FROM "{kind}_current" WHERE key=?', (ident,)).fetchone()
        prior = json.loads(existing[1]) if existing else {}
        if kind == "keyword" and (existing or k in self.rows):
            return
        if kind == "product":
            base = self.rows[k]["data"] if k in self.rows else prior
            # Keep the reviewed decision, unit and all previously supported attributes.
            additions = {field: val for field, val in data.items()
                         if val not in (None, "", []) and base.get(field) in (None, "", [])}
            if not additions:
                return
            origins = dict(base.get("field_sources", {}))
            origins.update({field: [self.attempt, "payload:" + path] for field in additions})
            data = {**base, **additions, "field_sources": origins}
            data.setdefault("decision", "pending")
            data.setdefault("reason", "待研究者核实是否属于本案及每套包含什么")
        elif k in self.rows:
            require(data == self.rows[k]["data"], f"conflicting rows in single response for {kind}/{ident}")
            return
        if data == prior and existing:
            return
        self.rows[k] = dict(kind=kind, key=ident, locator="payload:" + path,
                            revision=existing[0] + 1 if existing else 1, data=data)

    def product(self, child, path, **fields):
        self.add("product", asin(child), path, fields)

    def word(self, term, path):
        require(isinstance(term, str) and term.strip(), "missing search term")
        self.add("keyword", term, path, {"normalized": term.casefold()})

    def observation(self, parent_path, row, field, objtype, obj, period, grain, metric, unit, method, **extra):
        raw = row.get(field)
        path = parent_path + "/" + field if field in row else parent_path
        data = dict(object_type=objtype, object=obj, period=period, period_kind=grain, metric=metric, unit=unit,
                    method=method, value=None if raw is None else number(raw), source_field=field, **extra)
        if raw is None:
            data["missing"] = "来源未提供此字段的数值"
        self.add("observation", key(self.source, method, objtype, obj, period, metric, unit), path, data)


def seller_product(draft, row, request, path):
    child = asin(row["asin"])
    require(child == request["asin"], "returned ASIN differs from request")
    draft.check_site(row.get("marketplace", request["marketplace"]))
    parent = row.get("parent")
    launched = row.get("availableDate")
    if type(launched) in (int, float):
        launched = dt.datetime.fromtimestamp(launched / 1000, dt.timezone.utc).date().isoformat()
    elif launched:
        launched = dt.date.fromisoformat(launched).isoformat()
    if row.get("title"):
        draft.product(child, path, title=row["title"], listing_title=row["title"], brand=row.get("brand"), parent=asin(parent) if parent else None,
                      launched=launched, bullet_points=row.get("features"), provider_created_time=row.get("createdTime"))
    return child


def seller_history(draft, request, body):
    data = body["data"]
    info = data["asin"]
    child = seller_product(draft, info, request, "/data/asin")
    currency = draft.currency(info)
    points = listed(data["salesTrendPoints"])
    expected = {"childUnitSales", "childSalesRevenue", "parentUnitSales", "parentSalesRevenue", "averagePrice"}
    require(not points or any(expected.intersection(row) for row in points), "unknown monthly ASIN history fields")
    for i, entry in enumerate(points):
        draft.check_echo(entry, child)
        path = f"/data/salesTrendPoints/{i}"
        period = month(entry["month"])
        for objtype, obj, prefix in [("product", child, "child"), ("parent", info.get("parent"), "parent")]:
            if not obj:
                continue
            method = "子款月估算" if objtype == "product" else "父体月估算（查询子款 " + child + "）"
            draft.observation(path, entry, prefix+"UnitSales", objtype, obj, period, "month", "units", "sale_unit", method)
            draft.observation(path, entry, prefix+"SalesRevenue", objtype, obj, period, "month", "revenue", currency, method, currency=currency)
        draft.observation(path, entry, "averagePrice", "product", child, period, "month", "listing_average_price",
                          currency, "页面月均价", currency=currency)


def seller_keywords(draft, request, body):
    for i, row in enumerate(listed(body["data"])):
        draft.check_echo(row)
        path = f"/data/{i}"
        term = row.get("keyword") or row["keywrod"]  # v1's published spelling
        require(term.casefold() == request["keyword"].casefold(), "returned keyword differs from request")
        draft.word(term, path)
        for field, metric in (("search", "searches"), ("purchase", "purchases")):
            draft.observation(path, row, field, "keyword", term, month(row["time"]), "month", metric, field, "关键词月趋势")


def seller_catalog(draft, request, body):
    params = request.get("request", request)
    draft.check_site(params["marketplace"])
    query = params.get("keyword", "")
    exact = isinstance(query, str) and re.fullmatch("[A-Z0-9]{10}", query)
    matched = False
    for i, row in enumerate(listed(body["data"]["items"])):
        if exact and row["asin"] != query:
            continue
        seller_product(draft, row, {"asin": row["asin"], "marketplace": params["marketplace"]}, f"/data/items/{i}")
        matched = True
    require(not exact or matched, "catalogue search did not return the requested ASIN; leave its fields unknown")


def serp(draft, request, body):
    params = request.get("params", request)
    returned = body.get("search_parameters", {})
    for p in (params, returned):
        if "amazon_domain" in p:
            draft.check_site(DOMAIN_SITE.get(p["amazon_domain"]))
    require(params.get("amazon_domain") or returned.get("amazon_domain"), "missing Amazon search domain")
    require(body.get("search_metadata", {}).get("status", "Success") == "Success", "unsuccessful SerpApi response")
    if draft.op == "amazon_product":
        row = body["product_results"]
        child = asin(row["asin"])
        require(child == params["asin"] and returned.get("asin", child) == child, "returned ASIN differs from request")
        entries = [(row, "/product_results")]
    else:
        query = params["k"]
        page = int(params.get("page", 1))
        require(returned.get("k", query) == query and int(returned.get("page", page)) == page, "search query/page mismatch")
        entries = [(r, f"/organic_results/{i}") for i, r in enumerate(listed(body["organic_results"]))]
    for i, (row, path) in enumerate(entries, 1):
        if not row.get("asin") or not row.get("title"):
            continue  # a result block may be an editorial suggestion without a product
        child = asin(row["asin"])
        draft.product(child, path, title=row["title"], brand=row.get("brand"),
                      listing_title=row["title"] if draft.op == "amazon_product" else None)
        if draft.op == "amazon_product" and isinstance(body.get("about_item"), list):
            draft.product(child, "/about_item", bullet_points=body["about_item"])
        if draft.op == "amazon_search":
            placement = "ad" if row.get("sponsored") is True else "organic"
            require(row.get("sponsored") is None or type(row["sponsored"]) is bool, "unknown sponsored marker")
            draft.word(query, path)
            pos = dict(product=child, query=query, rank=row.get("position", i), placement=placement,
                       page=page, array_index=i-1, batch=params.get("batch") or draft.attempt)
            draft.add("position", key(draft.attempt, i), path, pos)
            draft.add("product_keyword", key(draft.attempt, i), path,
                      dict(product=child, keyword=query, role="search_visible", placement=placement, period=draft.day))
        if row.get("extracted_price") is not None:
            currency = draft.currency(params)
            draft.observation(path, row, "extracted_price", "product", child, draft.day, "day", "asking_price",
                              currency, f"页面标价 {draft.attempt} 第 {i} 位", currency=currency)


def xiyou_details(draft, request, body):
    requested = {asin(x) for x in request["asins"]}
    for i, row in enumerate(listed(body["data"]["entities"])):
        path = f"/data/entities/{i}"
        child = asin(row["asin"])
        require(child in requested, f"unexpected ASIN {child}")
        draft.check_site(row.get("country", request["country"]))
        if not row.get("title"):
            continue
        launched = row.get("streetDate")
        draft.product(child, path, title=row["title"], listing_title=row["title"], brand=row.get("brand"), bullet_points=row.get("bulletPoint"),
                      launched=dt.date.fromisoformat(launched).isoformat() if launched else None,
                      package_dims=(row.get("size") or {}).get("package"), package_weight=(row.get("weight") or {}).get("package"),
                      fulfillment=row.get("fulfillmentType"), fba_fee=row.get("fbaFee"), referral_rate=row.get("referralFeeRatio"))
        if row.get("price") is not None:
            currency = draft.currency(row)
            draft.observation(path, row, "price", "product", child, draft.day, "day", "asking_price", currency,
                              "详情页标价", currency=currency)


def reverse_month(draft, request, body):
    data = body["data"]
    child = asin(request["asin"])
    start, end = month(request["start_month"]), month(request["end_month"])
    require(start == end, "use one natural month per reverse-keyword request")
    qperiod = data.get("queryPeriod") or {}
    draft.check_echo(data, child)
    draft.check_echo(qperiod, child)
    require(qperiod.get("granularity", "monthly") == "monthly", "expected monthly reverse-keyword data")
    require(qperiod.get("startMonth", start) == start and qperiod.get("endMonth", end) == end, "returned month differs from request")
    size, page = int(request.get("page_size", 20)), int(request.get("page", 1))
    require(size > 0 and page >= 1, "invalid reverse-keyword pagination")
    sort, order = request.get("sort_field", "traffic"), request.get("sort_order", "desc")
    scope = f"{draft.source} · {sort} {order} · 第 {page} 页，每页 {size} 个词"
    items, total = listed(data["list"]), data.get("total")
    require(total is None or type(total) is int and total >= 0, "invalid reverse-keyword total")
    counts = {}
    for entry in listed(data.get("searchTermCount", [])):
        group, count = entry["type"], entry["count"]
        require(type(count) is int and count >= 0 and counts.get(group, count) == count,
                "invalid or inconsistent reverse-keyword counts")
        counts[group] = count
    all_terms = counts.get("all")
    if total == 0 or all_terms == 0:
        require(not items and not any(counts.values()) and total in (None, 0), "contradictory zero keyword count")
    if all_terms is not None:
        require(max(counts.values()) <= all_terms and (total is None or total <= all_terms),
                "reverse-keyword counts exceed the reported number of distinct terms")
    require(total is None or len(items) <= total, "reverse-keyword result list exceeds total")
    words = set()
    for i, row in enumerate(items):
        path = f"/data/list/{i}"
        draft.check_echo(row, child)
        if "month" in row:
            require(month(row["month"]) == start, "returned keyword month differs from request")
        term = row["searchTerm"]
        draft.word(term, path)
        words.add(term)
        draft.add("product_keyword", key(draft.source, child, start, scope, term), path,
                  dict(product=child, keyword=term, role="reverse_keyword", period=start, scope=scope,
                       source_rank=(page-1)*size+i+1))
    status = "partial"
    if page == 1 and draft.status in ("ok", "empty") and total == 0 and not items:
        status = "empty"
    elif page == 1 and draft.status == "ok" and total and len(words) == len(items) == min(size, all_terms or total):
        status = "complete"
    draft.add("coverage", key(draft.attempt, child, start, scope), "/data",
              dict(product=child, operation="reverse_keyword", period=start, scope=scope, status=status,
                   returned=len(items), available=total))


def aba_weeks(draft, request, body):
    requested = {q.casefold() for q in request["keywords"]}
    first = dt.date.fromisoformat(request["start_week"])
    last = dt.date.fromisoformat(request["end_week"])
    require(first <= last, "invalid requested ABA date range")
    for i, entity in enumerate(listed(body["data"]["entities"])):
        term = entity["searchTerm"]
        require(term.casefold() in requested, "returned ABA keyword differs from request")
        draft.check_echo(entity)
        path = f"/data/entities/{i}"
        draft.word(term, path)
        for j, row in enumerate(listed(entity["trends"])):
            draft.check_echo(row)
            require(row.get("searchTerm", term).casefold() == term.casefold(), "returned ABA keyword differs from entity")
            start = dt.date.fromisoformat(row["reportFromDate"])
            end = dt.date.fromisoformat(row["reportToDate"])
            require(first <= start <= end <= last, "returned ABA week outside requested dates")
            require(start.weekday() == 6 and (end - start).days == 6, "expected an ABA week from Sunday to Saturday")
            draft.observation(f"{path}/trends/{j}", row, "weeklySearchVolume", "keyword", term, start.isoformat(),
                              "week", "searches", "search", "ABA 周搜索量", period_end=end.isoformat())


FORMATS = {"amazon_search", "amazon_product", "product_research", "get_asin_variations", "asin_sales_trend",
           "asin_detail", "keyword_research_trends", "asin_info", "get_asin_info", "get_asin_keywords_monthly",
           "get_keyword_aba_trends"}
PARSER = "amazon-market-sources/1"


def prior_reviews(db, manifest, reviewed_dir):
    """Avoid mixing two key schemes for an existing provider series."""
    operation = manifest["operation"]
    operations = ("asin_info", "get_asin_info") if operation in ("asin_info", "get_asin_info") else (operation, operation)
    rows = db.execute(
        "SELECT i.attempt,i.digest FROM imports i JOIN attempts a ON a.id=i.attempt "
        "WHERE a.source=? AND a.operation IN (?,?) ORDER BY (i.attempt=?) DESC",
        (manifest["source"], *operations, manifest["id"]),
    )
    for attempt, fingerprint in rows:
        doc = json.loads((reviewed_dir / (fingerprint + ".json")).read_bytes())
        if not doc["records"]:
            continue
        if attempt == manifest["id"]:
            return "同一回包已审校入库，本次沿用既有记录。更正时请沿用原记录键并提高修订号。"
        if doc.get("parser") != PARSER:
            raise ValueError(f"{operation} 的原有审校记录 {attempt} 使用另一套记录键。"
                             "请沿用这些键手工登记新回包，或将同一来源、同一接口的原件在新目录重新解析和审校后核对月表。")
    return None


def parse_attempt(project, manifest, request, body, db, reviewed_dir):
    require(manifest["status"] in ("ok", "empty", "partial"), "failed attempts cannot supply market records")
    draft = Draft(project, manifest, db)
    op = draft.op
    require(op in FORMATS, f"no parser for operation {op}; prepare a reviewed import explicitly")
    doc = {"attempt": draft.attempt, "revision": 1, "parser": PARSER, "records": []}
    note = prior_reviews(db, manifest, reviewed_dir)
    if note:
        return dict(doc, note=note)
    if isinstance(body.get("data"), dict):
        draft.check_echo(body["data"])
    if op in ("amazon_search", "amazon_product"):
        serp(draft, request, body)
    elif op == "product_research":
        seller_catalog(draft, request, body)
    elif op == "get_asin_variations":
        draft.check_site(request["country"])
        data = body["data"]
        require(asin(data["asin"]) == request["asin"], "returned ASIN differs from request")
        draft.check_site(data.get("country", request["country"]))
        parent = asin(data["parentAsin"])
        for child in listed(data["childAsins"]):
            # Some variation responses contain no titles. Never invent a product
            # just to record a family link; parse search/details first.
            child = asin(child)
            known = db.execute('SELECT 1 FROM product_current WHERE key=?', (child,)).fetchone()
            if known:
                draft.product(child, "/data", parent=parent)
    elif op in ("asin_sales_trend", "asin_detail", "keyword_research_trends"):
        draft.check_site(request["marketplace"])
        if op == "asin_detail":
            seller_product(draft, body["data"], request, "/data")
        elif op == "asin_sales_trend":
            seller_history(draft, request, body)
        else:
            seller_keywords(draft, request, body)
    elif op in ("asin_info", "get_asin_info", "get_asin_keywords_monthly", "get_keyword_aba_trends"):
        draft.check_site(request["country"])
        if op == "get_asin_keywords_monthly":
            reverse_month(draft, request, body)
        elif op == "get_keyword_aba_trends":
            aba_weeks(draft, request, body)
        else:
            xiyou_details(draft, request, body)
    doc["records"] = list(draft.rows.values())
    return doc
