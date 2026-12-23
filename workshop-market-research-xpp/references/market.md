# 市场采集、入库和复算

在项目根目录准备 `project.json`。必填 `site`、`direction`、`currency`。同一项目锁定一个站点与核算币种。首次输入可以是用户给的商品或团队方向；已有项目从调用索引、分页的下一游标、缺失覆盖及最新证据版本接续。所有实际凭据、响应、笔记和成交资料保存在案例目录。

逐轮找商品、V3.0 采集、反查扩词和独立 ABA 周趋势走[逐轮市场调研](rounds.md)。两套流程使用同一个案例 SQLite。

## 市场四表入口

以下命令在 Skill 根目录执行，`$CASE` 代表案例目录。CLI 仅依赖标准 Python 3.9+（Mac/Linux）。采集员通过已授权的页面或工具取得完整原始返回。每一次实际调用、分页、重试、拒绝、空页在发送前先分配一个新的尝试编号，并记录真实时间。该编号贯穿临时下载、归档及库中的证据指针。

```sh
python3 scripts/market.py init --project "$CASE"
python3 scripts/market.py capture --project "$CASE" --attempt call001 --source provider --operation search --request request.json --raw response.json --status ok --usable yes
python3 scripts/market.py import --project "$CASE" --input reviewed-page.json
python3 scripts/market.py report --project "$CASE"
```

`--request` 是 JSON 对象，保存原词、站点、对象、筛选、周期、页码或游标、设备、排序、配送地区等实际请求参数。清除认证密钥和 Cookies。`--raw` 接受工具完整返回、HTML、截图或纯文本的原始文件。若工具返回文本包裹的 JSON，保留外层返回并将抽取字段的位置写入审校。使用 `--at` 保留实际带时区时间，缺省取归档时刻，`--next-cursor` 接受下一页游标。`--status` 可填 ok、partial、empty、failed 或 blocked。失败且无原始响应时填 `--reason`。已人工核实返回可靠业务数据时用 `--usable yes`，只有错误、空列表或无适用数据时填 no。unknown 暂不计入可用，成功或部分成功且有经过审校的入库记录后可以计入。尝试号不能重复。缺页与未发出的队列在取样计划登记，缺页保持未完成。

每份原件位于 `market/raw/<尝试号>/`。manifest.json 记录文件摘要和游标，request.json 与 response 保留当次内容。保存完成后才能归一化。判断或供应方修订从新的回执或明确的更正记录取证，保留旧尝试。独立保存研究员的判定、对照预登记、逐轮汇总等时，来源填 researcher，操作写实际用途，并在研究笔记中列引用的底层尝试编号。审计 MCP 时按实际服务名过滤，研究员笔记单列。

`调用索引.csv` 依次核对有响应原件（`returned`）、有可用业务材料（`usable`）、是否有历史审校记录（`reviewed_records`）以及当前版本是否采用（`adopted`）。成功或部分返回、已标可用且未留下审校或取舍说明的调用，在市场报告和 `市场核验.json` 的 `pending_review_attempts` 中列出。回查后若整批不采纳，按原尝试号导入 `{"attempt":"call001","revision":1,"records":[],"review_note":"说明该批范围、排除理由与原件位置"}`。`review_notes` 会指向这份审校包。自动解析未产生记录时也要核查原因。一次调用与响应中的商品行、独立子款和合格候选各用自己的分母。

服务回包可先按[从原始响应生成待审记录](market-sources.md)转换。

## 人工审校输入

每个 JSON 只引用同一尝试的响应。下例是合成格式。原件位置可用 JSON Pointer、line:行号、text:逐字片段。整页信息、图片或研究员的独立笔记可用 raw，并在数据中补字段、图中位置或引用的编号。可用 `raw` 归档后到项目目录逐页审校。工具会验证指针能够定位原件。

```json
{
  "attempt": "call001",
  "revision": 1,
  "records": [
    {"kind":"product","key":"EXAMPLE001","locator":"/items/0","data":{"title":"Synthetic example","decision":"include","reason":"符合登记的结构及用途","parent":"EXAMPLEPAR","sale_unit":"one pair","structure":"folding","brand":"Example","launched":"2024-01-15"}},
    {"kind":"keyword","key":"sample query","locator":"/query","data":{"normalized":"sample query","scope":"结构中性"}},
    {"kind":"position","key":"call001-p1-r3","locator":"/items/0","data":{"query":"sample query","page":1,"rank":3,"placement":"organic","batch":"01","product":"EXAMPLE001"}},
    {"kind":"observation","key":"provider-method-child-EXAMPLE001-2024-02-units","locator":"/items/0/units","data":{"object_type":"product","object":"EXAMPLE001","period":"2024-02","period_kind":"month","metric":"units","method":"child-history","unit":"sale_unit","value":5}},
    {"kind":"observation","key":"provider-method-child-EXAMPLE001-2024-02-revenue","locator":"/items/0/revenue","data":{"object_type":"product","object":"EXAMPLE001","period":"2024-02","period_kind":"month","metric":"revenue","method":"child-history","unit":"USD","currency":"USD","value":100}}
  ]
}
```

验证包含多条记录的整页后一次事务写入。相同输入重导不会新增行。每条记录使用长期稳定的 key，以 revision 管理同一记录的有据修订。每行可覆盖默认 revision。相同 key 及版本但原件或内容冲突时会拒绝整页，修订者应说明更改原因并提高修订号。站内反复发现同一子款时新增 position 或关系记录；只有属性得到补充或更正时才提交完整的新版本 product。保留最新版所有已核字段，部分更新先与上一版合并。旧、新来源评估方法不同的指标采用独立 key、source 和 method，各自形成序列。原件有明确零时填数值 0，取不到时用 value:null 加 missing 原因。

| kind 与 key | data 字段与用途 |
|---|---|
| product，站点内大写子 ASIN | 必填 title、decision（include/exclude/pending）、reason。可保存 parent、sale_unit、pack_count、variation、year、material、dimensions、brand、structure、launched 等。上架日用 YYYY-MM-DD 并保留来源；首次出现在搜索中须另填发现日 |
| keyword，来源披露的精确查询 | 可填 normalized、scope、synonyms、disposition。保留源原词，将限定形态词与任务中性词分开 |
| scene，稳定编号 | 必填 task，可填 buyer、user、place、constraints、aliases。场景创建和拆分均保留材料与修订理由 |
| observation，来源＋口径＋层级＋对象＋期间＋指标＋单位 | 必填 object_type（product/parent/keyword/scene）、object、period、period_kind、metric、unit、method、value 或 missing。月度子款销售数量用 units/sale_unit，收入用 revenue、unit 和 currency 均为项目币种；成对指标标同一 source 和可比 method。关键词使用 searches/purchases。补 `period_end`、`time_scope`、`source_field` 可随历史底表导出。完整自然月、当月截至采集日、滚动周期和各自原单位按来源分别保存 |
| position，尝试＋页＋原始位置 | 必填 query、rank、placement（organic/ad/unknown）、batch。可填 page、product。rank 使用原始数组位置，包含广告；页面的自然排序可另存 organic_rank。广告历史不能代表自然曝光 |
| product_keyword、product_scene、keyword_scene，两对象＋期间＋证据用途 | 填类型名对应的两个对象键（如 product 与 keyword）、role，建议附 period、quote、局限。role 具体区分 seller_claim、search_visible、buyer_experience、term_purchase 和 attributed_order。一个场景可对应多个词和商品，逐条留原件 |
| coverage，子款＋反查操作＋窗口＋范围 | product、operation、status（complete/partial/empty/failed/not_requested/unknown），补 period 与 scope，写明 Top N、缺页、原词及当期取数边界。有明确来源时同时写 `returned`（本次返回数）和 `available`（服务方可用总数），随反查表导出。缺数留空。失败回执已在 capture，可将跨调用覆盖清单作为 researcher 的单独原件导入 |
| decision，问题＋研究期 | topic 用 structure、keywords、sales、scene_purchase 或 willingness_to_pay，另可加真正影响会前判断的问题；status 为 continue/pending/limited/closed。必填 denominator、reason、gap、next；分母写清独立商品或订单及可见范围，补 strongest_counterexample、reverse_condition 和引用位置 |
| event，地区＋活动＋日期 | date（YYYY-MM-DD）、region、event，可附来源标题和适用人群。按实际日历所在地区解释多个窗口。周度历史保留在原始粒度；事件 CSV 对月度记录只计算相差的月数 |
| comparison，本期独立对照编号 | task、queries（本期预登记的中性原词数组），可填决策标准及 conclusion。对本题实际发现的每条 position 加 comparison、eligible（include/exclude/pending）、group、frame。frame 记录 site、period（同一取样时窗）、location、language、device、sort、depth；不同条件各自出结果。逐词纳入条件与组别须一致。本题单独保留自然及广告位置 |
| sampling，一轮一个 key | order、scope、probe、D（本轮去重候选）、U（首次明确定纳排）、N（首次纳入）、core（累计核心数）。补累计 units、revenue、known（price/launch/units/revenue 各自的有值子款数）、shares（全套相同的价格带占比及新品占比，写 0–1 比例）、entries_checked、subgroups_checked、high_impact。记录由谁核准、原件编号与逐批证据。结束时 end_reason 可为 source_exhausted/budget_exhausted/key_data_unavailable |

## 怎样得到能用的分析

### 怎么比较不同年份的销售季

先把要比的自然月记入 `project.json` 的 `market.season_comparisons`，再运行原有的 `market.py report` 或 `project.py build`。例如 `[{"name":"两年的春季销售月","months":["2024-03","2025-03"]}]`。也可以指定三个以上月份，或按实际活动日期选择不同月份。日期按先后填写，每月只出现一次。如配置了市场数据的起止月份，对照月份应在该范围内。

《指定月份同款对照.csv》按来源和统计方法分别列出每个月单独查到的款数，以及所选月份都能查到的款数。销量和销售额只加总这批共同商品，变化比例与所列首月相比。基期明确为零时保留零，比例留空。没有共同款时，销量和销售额都留空。《指定月份同款明细.csv》列出具体子 ASIN、销售包装、每月数字和两项指标各自的原件位置。中间其他月份缺资料，不影响指定月份的比较。原有《逐月共同样本.csv》继续回答“整个观察期每个月都有记录的款有哪些”。对照结果只代表仍能查到的样本；同一 ASIN 曾更换包装或商品时，须单独核实历史上卖的是什么。

按[报告写作规则](../../workshop-product-development-xpp/references/report-writing.md)填写逐题判断，生成后对照月表读一遍市场和替代报告。特别检查读者能否说清一个数是按商品、月份、搜索词还是订单算的。

在 `project.json` 的 market 下预登记 month_start、month_end（自然月边界）、price_edges（本币固定升序分界）。缺少月份配置时，每一口径使用可见最早与最晚月，中间缺月仍保留。按来源与方法独立配对核心子款量额；同款、同月、同销售单位，销量为正时才计算实现均价。固定共同款要求观察窗每个月都有成对值，明确零月仍在共同样本内。新品按上架月比较相同月龄，同时披露可观察的款月。结构品牌价格带以当月量额成对的子款和实现均价归组。需用页面挂牌价研究另外录入价格指标，在导出历史上注明观察时点。原始历史中的 parent、周和滚动期单列。

按站点实际时间选最新完整月或周。接口的月份标签可能只是估算序列的月份。当前程序按登记的 `period_kind`、方法和 `market` 月份设置聚合，`time_scope` 作为原始口径说明导出。审校时确认周期，未结束的当月可用 `month_end` 排除，滚动期用独立的 `period_kind` 登记。另报各季新上架、活跃、退出和补录的样本变化，区分缺货、零和查不到。跨地区活动日期分开，月度资料用于月度判断。只有能证明无重叠或已去重的词级计数才汇总，否则用逐词趋势或固定词组的等权相对指数，基期使用共同的完整正值月份。

交给候选和经营前，按当月销售包、父体与子 ASIN 逐项核对《可比子款月.csv》。表中的 `sale_unit` 为空或变体历史待核时，可保留当时的市场观测，暂不作为同包装毛利对照。记录规模、纳排理由和实物或商品原件位置。

逐题判停的业务记录与数量程序共同交付。先取主流形态、易漏结构与同任务替代，再补查空白。前两轮起步，此后按不同入口连续两轮检查抽样是否趋稳。程序默认检查 D≥30、U≥10、N/D≤5%，量额每轮变化≤3%、两轮≤5%，价格带及新品占比每轮≤2 个百分点、两轮≤3 个百分点，相关覆盖≥90%、价格及上架日各至少30款。按本题可得样本与决策所需的力度，在 market.thresholds 预设 candidates、newly_decided、discovery、coverage、known、scale_step、scale_two、share_step、share_two，保留选择理由与重算口径。小类目可以按所有已知入口交有限估算。有重大遗漏或高影响待核则继续或交待补证。销量、场景归属和支付意愿仍逐题写分母，下一次调用说明能改变哪项决定。

完整性复查可用 [只读 SQL](../assets/market-audit.sql)。报告后在案例中查看 `market/市场报告.md`、`替代专题.md`、`市场核验.json` 及相邻底表。当 coverage 的 operation 与 product_keyword 的 role 都为 reverse_keyword，按相同 period、scope 计算精确词覆盖。每个词披露命中子款数，以及两个比例。coverage 的分母 complete_core 包含有词且已完整审校的子款和已证零词子款。coverage_nonempty 的分母 nonempty_core 只包含有词且已完整审校的子款。成功回执明确给出可用总数和实际返回数均为零时，记录 available:0、returned:0 并引用原件，计入 confirmed_empty_core。仅见空页、尚有页数、失败、部分返回、未请求、状态未知或证据互相冲突的记录计入 unresolved_core。分母为零时该比例留空。逐词历史、双向关联、逐款月、季节与事件底表均可从证据索引按 key 找到版本和原始位置。实际使用时还要比对跨季的固定词组和归属购买，分别记录需求出现、峰值、尾季、清仓和淡季的覆盖。买家使用、供给可见和可归属交易各自有分母。严重要点交消费者研究，成对款月及包数交测算，当前可见证据只支持哪个结论写入 decision。

原件和审核后的每一版输入分别保存在 raw 与 reviewed。断在归档后、入库前时，从原件继续导入；断在提交前时，init 或下一次调用自动补放归档的审核文件。需验收空库复算时，把 project.json、market/raw、market/reviewed 复制到单独的空目录，然后在新目录依次 init、report。比较逐月、去重、修订及对照底表；保留原项目和首次成功的回执。工程测试使用合成夹具并断言失败重试后原件保留、整页事务回滚、同源重放、修订不重复计数、同任务分母和空库重算。
