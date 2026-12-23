# 阶段交接与输入示例

项目配置保存站点、币种、截止日和参考商品。待决事项与已有研究资源在 `brief.json` 的 `decision` 与 `workflow_authorization` 中写明。定义的 `include`、`exclude`、`pending`、`unit` 分别说明纳入条件、排除条件、待核条件与销售单位。用 `references` 中的证据编号回查代表款、边界款和替代品。初筛逐行写 `status`、`evidence`、`counter`、`gap`，每条行内条件都应满足才命中。用 `date`、`sample` 和 `overlap` 记录判断日期、样本及观察期和不同规则的共用来源。把商业机会判断与本轮研究可使用的资源分别留档。

每条 evidence 记录 id、label、path、locator、limit。path 优先选项目相对路径。公开 URL 可以作为附加出处，原件与采集回执仍归档到项目中。定位写清页、行、JSON 字段或会话及轮次。资料改变时使用新编号，列明旧版和现行版本。下例仅演示输入形式，路径须换为本案存在的文件。

~~~json
{
  "id": "E-01",
  "label": "变体核对",
  "path": "evidence/example.json",
  "locator": "items[2].pack",
  "limit": "单一页面只支持该变体的销售包"
}
~~~

每个候选在 candidates 数组使用唯一 id 和 name，另填 buyer、user、task、unit、features、tradeoff、price、comparable、cash、support、counter、gap、next_check、change。evidence 和 counter_evidence 均为证据编号数组。独立父体、可用子款月数、首批及其次补资金写入 comparable 和 cash。所有方案都可能出局时，记录已被否决的候选及其依据、复议门槛与暂缓或放弃的建议。

可用 `comparison_scope` 记录可比口径及纳排出处，`usage_test` 和 `choice_test` 分别记录同条件实物验证、明价且可沿用现有方案或不买的选择验证。`marketing_proof` 用于购前能看到的证明和待验证的表达。`revision` 记录销售包版本，变化时保留上一版及其依据。由[候选成员](../../workshop-product-concepts-xpp/SKILL.md)核实三类材料能分别支持哪些判断。

questions 数组每条填 number（十问为 1–10，团队能力为 11）、candidate（候选 id，共用题可省略）、phase（会前已答、会上取舍或会后待证）、answer 和 evidence。一个问题可以跨阶段重复。经济账与市场出现冲突时将原始条件和各自分母放入答复，必要时继续取证。

receipts 数组每个阶段一条当前回执，stage 从“立题与初筛、采集与四表、市场与替代、消费者与百科、画像与早期资金、两套测算、首次评审”中选，status 从“本次实跑、历史复用、条件估算、资料不足、待认证、未执行”中选，finding 写取了什么、覆盖多少、发生什么判断和未决去向，evidence 给出指向详细验收记录的编号。详细回执登记每种来源尝试与失败、原始页、有效对象数及复验命令。读者路径测试写入独立回执，标明真人或独立执行者。

新读者打开 review/一页决策摘要.html 后指出一个最强反例，打开来源并解释哪条证据会改变选择。保存实际步骤和阅读结果，打印预览核对页数，长画像留在候选对照中。build 是派生成果重建入口，手填会议表保留已经填写的内容。初次导入历史项目，应复制或挂接获准原件到新目录，核对数量与来源后从第一项未完成阶段接续。

首评之后按[各阶段交接](lifecycle.md)保存验证记录、真实批准、上市版本和经营实绩。原有七个阶段回执用于核验首评包。后续阶段每个决定或验证轮次保留自己的底稿和原件，回链对应候选、题目、预算及批次。

会前摘要可在 brief.json 的 review_position 写研究方建议和当前优先验证的一项条件。起草候选说明、主持稿和摘要时用[报告写作规则](report-writing.md)。真人会议决定保留在成员工作页。每个反例原件设置明确的 label，供纸面读者凭名称查索引，电子摘要可直接打开。跨年项目的期末库存及资金写出具体年月。

## 逐轮市场开案和接续

保存一份配置 JSON。开案后品类、站点、范围及每版定义进入案例的 `market/market.sqlite`。以下用虚构项目演示开案。搜索词可写成字符串，或写成带 `chinese` 的对象。

~~~json
{
  "category_id": "DEMO-JAR",
  "category": "调味料分装瓶",
  "site": "US",
  "start_month": "2024-03",
  "end_month": "2024-04",
  "definition": {
    "version": "v1",
    "defined_on": "2024-05-01",
    "definition": "纳入可反复装填干调味料的空瓶。",
    "examples": ["待核：只写收纳用途，未说明适合盛放哪些物品", "排除：仅单独出售漏斗"],
    "from_round": 1
  },
  "month": "2024-04",
  "seed_keywords": [
    {"keyword": "refillable spice jars", "chinese": "可重复装填的调味料瓶"}
  ]
}
~~~

开案和接续时先核对约定的数据源、站点、月份和目标商品定义。节日研究登记约定的历史观察月，查商品与反查采用同一目标月，另记实际查询日。月份不明先对齐，勿套用示例或当前月。按[逐轮市场调研](../../workshop-market-research-xpp/references/rounds.md)预估全任务 MCP 查询次数与单次点数，逐轮复核提醒条件。

从总入口运行 `project.py init --project "$CASE" --market-config "$CONFIG"`。可用 `--direction`、`--currency`、`--cutoff`、`--unit`、`--window` 和 `--decision` 补充整案立题。默认项目方向采用品类名称，币种采用对应站点的 GBP 或 USD。已有案例只在采用逐轮方法时登记市场配置，已有历史案例的四表和审校原件可继续使用。

运行 `project.py market-resume --project "$CASE"` 从最后登记的一轮接回已保存原件，并读回当前工作清单。加 `--round N` 可看指定轮次。市场成员从该清单继续，把未发送、已保存和已发待核分开处理。继续已有项目时直接用 `market-resume`。品类边界修订及后续轮次从[市场研究成员](../../workshop-market-research-xpp/SKILL.md)登记新版或继续。通常在已完成步骤后停下来核阅。

交接时区分可追查全部候选的研究底稿和按当前定义审定的可用商品库。后者只交付高相关、部分相关的采纳款，按站点与子 ASIN 核对增量及回读结果。依[竞品库来源规则](../../workshop-market-research-xpp/references/rounds.md#竞品库的-asin-来源)生成单字段，主表显示首次实际命中轮内最佳自然位所对应的目标月和原词，保留旧来源与多轮多词明细。

独立交付用 `project.py market-verify --project "$CASE"` 只读核验数据库及原件，读取 `market/逐轮市场研究.md` 的覆盖、停止状态与未决项。完整性核验通过的部分结果，可带明确缺口交付。预览和导出使用 `market/round-progress.json`；接续会刷新这份结果，工作簿及研究项目馆按各自入口导出或部署。整案 `status` 同时列出最近市场轮次及其他阶段缺口，整案 `verify` 仍按原件、市场估算和后续阶段回执核首评。无新达标词、市场估算趋稳及用户主动结束在市场记录中分别保存。

## 接手时怎样确认资料还在

`project.py status` 和 `verify` 都用当前输入核对阶段回执。市场数据库须能找到对应的采集原件和审校记录，商品、关键词、使用场景和历史观测之间的引用须能对上。某张表确实没有可取的数据时，在 `brief.json` 的 `market_table_gaps` 下按 `product`、`keyword`、`scene`、`observation` 指明是哪张表，在 `reason` 说明原因，并在 `evidence` 列出已登记的原件编号。程序从当前数据和月份设置核对市场底表及报告。空白项目即使建好了四张表也仍待调查。

消费者报告须有 `consumer/research.json` 和能追到来源的研究条目。程序从原始会话重数场次和有效轮数，再按当前条目与证据在临时目录生成一份报告和百科，与实际交付文件核对。已明确约定场数时，可以在 `brief.json` 的 `consumer_requirements` 中保存 `min_new_sessions`、`min_valid_per_session` 两个正整数。未指定数量时不设统一门槛。只用独立资料的研究应按实际记录零场购物助手对话。若报告按旧模板生成或有人工增补，先把需要保留的判断写回对应输入，再重建派生文件。验收命令只读现有项目。

经营阶段逐个核对简报中的候选、竞品的观察月份和自营情景，在临时目录用 `economics/input.json` 重算三张账表和《两套测算》正文。某个竞品月份查不到利润，可以留下有出处的缺数记录。缺失候选、空白预算、算不出结果的自营情景或单个试点、与当前输入不符的旧结果，都会出现在 `pending`。例如，只改了一个试点的可售日，三张主账可能完全相同；仍需重建正文，才能看到该试点新的仓储费和年利润。只完成一个阶段时，把该阶段的产物和待办交给下一位研究者。完整的首次评审须等 `verify` 退出码为零。

普通验收也会查主情景的仓储费。旧预算里各月单价不同，若不能说明是逐月报价、不能核实原库存批次，需补回当时适用的仓储规则。即使删掉所有可售日试点，主情景还会单列为待补。要核对旧报表里的数字，可按[经营测算说明](../../workshop-product-economics-xpp/references/economics.md)运行历史回算。


## 审定版本怎样进入首评

新项目的 `research_workflow` 为 `editorial-v1`。主编按题保存工作台，Rufus 和互联网分别保留原件；独立复核以问题编号、原件及本次审定生成每题的 `review_version`。在复核成员的 `adjudication.py status --project "$CASE"` 查看当前版本，再把与具体候选有关的题目登记到 `brief.json` 的候选内。不同问题可以异步审定，一题仍待实测时，其余已审题可以出版。

候选的 `review_refs` 是对象数组，每项填写 `id`、`review_version`（完整复制本题版本）和 `use`。支持性引用的用途选「产品事实」「使用效果」或「购买选择」，须与复核审定的 `claim_kind` 一致；讨论弱线索或相反解释时选「待验证」。核算盈利需另引市场、报价和经营数据。候选另写 `beneficiary`（谁受益）、`buy_trigger`（何时动念）、`alternative`（替代或放弃）、`marketing_proof`（购前如何证明价值、哪些表达还需验证）。

候选和首评读取同一份审定，百科链接便于读者查原话。原件变化、题目被退回、撤回或重审后，原版本的引用显示待重核。主编与候选成员回看受影响的规格、营销和价格假设，核实后主动更新引用；勿自动刷新版本。若销售包装或批量有改，按最新报价与费档重跑经营测算。会后签署的判断页继续保留原文。
