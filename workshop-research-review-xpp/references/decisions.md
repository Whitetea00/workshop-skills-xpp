# 按题审定和补证

从本 Skill 目录运行。新案的 `project.json` 中标记 `research_workflow: "editorial-v1"`。旧案默认继续沿用旧出版方式；明确要迁入复核流程的旧案先在副本运行 init，原有消费底稿保留，已存在的文字逐题复核后进入新版发布。文件 `consumer/adjudication.json` 记录每次独立签发、退回和撤回。

```sh
python3 scripts/adjudication.py init --project "$PROJECT"
python3 scripts/adjudication.py prepare --project "$PROJECT" --id W1 > "$PROJECT/consumer/W1-提审.json"
python3 scripts/adjudication.py apply --project "$PROJECT" --input "$PROJECT/consumer/W1-提审.json"
python3 scripts/adjudication.py status --project "$PROJECT"
```

在 apply 前填写 prepare 打印的提审单。主编为本题归档 `question,answer,conditions,counterexample,next_check,sources,counter_sources` 等完整草稿。“待验证”和“并列解释”仍需明确写出未知点、两种解释或可区分的测试。若草稿还在声称已经证实，先退回；修改草稿后重新准备提审单。调用方须将签发与被审版本绑定，不手填指纹。

主编在工作台为某题登记 `reframe` 后，本题旧签发立即退出当前版本，旧稿和历史回执仍可翻查。要签发改题后的判断，主编稿的 `question` 须与工作台当前问题一致，并在工作台重新进入 `review`。停查后，需先登记新的 `revise`，再写入与当前问题一致的草稿并提审。在改题过程中办理退回、撤回，可用 `prepare --outcome return` 或 `prepare --outcome withdraw` 取得对应提审单。普通研究检查点沿用本题当前审定。其他题目的版本与适用状态可独立延续。

| 提审字段 | 填法 |
|---|---|
| `id,previous,basis` | prepare 生成。上一个签发版本、本题改题记录、草稿或所用原件有变化时，须重新提审。 |
| `editor,reviewer` | 主编与实际独立复核者的不同身份。独立会话可用实际会话或成员代号。 |
| `outcome,reason` | 选择下表动作，引用最强反例和原件，交代初见材料、本次复核独立找到的材料、与上版相比的改变。 |
| `section` | 品类全貌、消费者选择、产品使用、机会与验证四个阅读入口之一。 |
| `impact,claim_kind` | 会影响的产品或商业选择，以及产品事实、使用效果、购买选择之一。涉及不同层级时拆题，成本和盈利交经营成员按同一销售包核算。 |
| `origins` | 为每个正反引用标出最初来源家族。独立原件的 `origin_id` 有值时沿用。用原评论编号或作者原页定位，不同媒体转载及 Rufus 复述同一评论时沿用同一家族。购物助手自身建议用其会话身份；只有原件经定位才能作为外部证据。原始身份无法确认时按共同的“未溯源”家族受限审定。 |
| `return_task` | 退回时必填 `claim,disagreement,test,route`。沿题号逐项写所疑主张、相反证据或漏洞、能区分解释的观察、改变决定的判据及主编下一步派题的对象。 |

| outcome | 结果 |
|---|---|
| adopt / qualify | 带独立原件发表“可采用”或“限条件采用”。具体措辞以本题定稿为准。 |
| disputed | 发表“并列解释”。分别引用相互独立的正反材料，至少一侧可核实为助手以外的原件。一个来源内部有歧义可写入待验证。 |
| open | 希望读者看见的“待验证”。问题、适用范围、待区分解释与验证方法照常审定。 |
| return | 将问题退给主编；暂时从可发表清单移除。只退这一题。 |
| withdraw | 撤回本题用于当前 Wiki 与候选的资格，原因和旧签发版本留在审定记录中。 |

合成示例。W1 主编提交“首次分装调味料的人更需要随瓶附送漏斗”，两路都引用同一买家。复核独立找到宽口瓶用勺子顺利填满的记录，沿各自原件核对调味料、瓶口、已有工具、分装和清理。若漏斗只对窄口瓶有帮助，样品可优先改瓶口或只为这类瓶子配工具。若家中已有的勺子就能完成，保留无配件方案。样品记录回答工具能否改善操作，再独立立题检验买家是否会为配件改变购买。

`load_edition(root)` 供下游读取。旧案返回 None。新案返回 `version,entries,evidence,sources,withheld,returns`。entries 只含本版有效的审定条目，每项附 `review_version,review_state,review_history,claim_kind,allowed_uses,decision,reason,section,origin_count`。采用或限条件采用的条目允许用于本次审定的 `claim_kind` 或设计验证，并列解释与待验证仅允许用于设计验证。`allowed_uses` 从已签发的类别和状态计算，历史签发指纹保持可回查。引用该题的候选保存题号、本题版本和用途，保留原有条件。sources 含受审原件和关联的双语回合。withheld 与 returns 给主编做状态回查。单题未审、退回、撤回或原件变化时，其余有效条目可以照常采用。单题记录仅追加，同一提审单重试不会重复签发。接手时运行 status 读取最新进度，恢复以前的判断须核对当前原件后重新签发。

status 的 published 列出每题的 id、review_version、review_state、claim_kind、allowed_uses 及理由，可直接供候选绑定审定版。

需要核对旧稿时运行 `history --project "$PROJECT" --id W1`，与其他命令共用 adjudication.py 入口。每次签发保存当时的正文、适用条件、反例、关联决定及引用的来源定位/字节摘要；退回和撤回仅保留理由及任务。历史审定用作对照，当前引用仍须通过 load_edition。
