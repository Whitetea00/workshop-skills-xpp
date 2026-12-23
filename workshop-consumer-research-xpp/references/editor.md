# 主编工作台与补证

启动时读 status 的 questions、returns、withheld。research.json 的 entries 保存可提审的正文，workbench.json 的 history 记录派题、阶段、判断及变更缘由。主编拥有草稿与工作台写入权。各研究员把同一任务的交接文件分开保存，由主编合并已校验的 evidence 和原件引用，避免多个角色覆盖同一份草稿。

## 用一次真实进展记一个检查点

```sh
python3 scripts/editor.py status --project "$PROJECT"
python3 scripts/editor.py record --project "$PROJECT" --input event.json
```

示例仅演示结构。在项目对应的实际运行中写真实待决事项、归属与题目，下例不代表调研结果。

```json
{
  "event_id":"B01_open_W1","question_id":"W1","expected_revision":0,
  "reason":"团队在考虑附带漏斗，分装时的实际障碍尚未知。",
  "changes":{
    "question":"首次分装调味料时，哪些动作最容易出错？","stage":"explore",
    "decision":"选择应支持的分装步骤与目标买家","judgment":"原始研究问题，尚无个案",
    "alternative":"灌装、盖紧或收拾都可能费时，已有工具也可能足够",
    "next":"两路独立收集实际经历和相反经历，回读当事人动作。",
    "owner":"本案研究主编","channels":["rufus","web"],"sources":[]
  }
}
```

初次 expected_revision 为 0，以后用 status 的本题 revision；同一事件重试复用 event_id 和原载荷。不同题可以当场接续。后续 changes 只填写确实改变的字段，sources 的新数组表达当前判断所依赖的完整来源。源编号指向同编号研究草稿所引的证据、主张或轮次，需先登记原件。检查点使用互斥锁和原子替换，遇到旧题版本时先读回再决定如何整合。

stage 取 explore（开放发现）、deepen（比较解释）、review（主编草稿就绪、交独立审查）、rework（按退回补证）、field_test（等实物或交易观察）、watch（保留小众或暂时未决的线索）。后两项写具体 reopen_when，例如样品回齐、收到一个能辨认瓶口和操作者的反例。渠道 channels 可选 rufus、web、market、editor、review、sample、economics、feedback。每条题按实际情况前进、退回或重开，留下 reason，并决定另几题是否可同时推进。

## 改写问题或停止方向

当原件推翻原先假设并影响目标买家、生活任务、产品形态、候选或营销时，在同一个事件加入顶层 `reframe`。`kind` 为 `revise` 或 `stop`，`affected` 为至少一项有具体取舍的字符串数组，`test` 写能推翻本次改判或触发重启的观察结果。`reason` 写清原先判断、触发变化的原件和因果仍待验证的位置。`changes` 更新实际改掉的题、当前判断、下一步和 `sources`。例如，用户反复借用常见工具已能完成同一任务，主编可以停止专用工具方向，并约定只有在真实同任务下常见工具反复失败且买家主动换工具才重开。

```json
{
  "event_id": "W1_stop_funnel",
  "question_id": "W1",
  "expected_revision": 2,
  "reason": "E07 和 E09 中的两位使用者都能用手边的小勺装满瓶子，两人都把时间花在了辨认和粘贴标签上。",
  "changes": {
    "stage": "watch",
    "judgment": "暂缓为缩短分装时间而增配漏斗的方案。",
    "reopen_when": "取得同种调味料和相同瓶口条件下，用常备小勺反复洒漏的操作记录。",
    "next": "单独比较标签样式对分装时间的影响。",
    "sources": ["E07", "E09"]
  },
  "reframe": {
    "kind": "stop",
    "affected": ["暂停增加漏斗的候选与快速分装卖点"],
    "test": "已有小勺的人在相同瓶口和调味料条件下反复洒漏，并主动换用漏斗。"
  }
}
```

对保留的原题沿用稳定编号，书面重写题和判断。独立新任务可以另开新题，回连促成改判的原题及原件。停止方向使用 `watch` 和可观察的 `reopen_when`。普通进度事件沿用原载荷。在当前题状态中，`reframe` 与 `reframe_event` 保存最近一次明确改题，旧事件与原题留在 `history`。旁及其他已审题时，各自记录 `reframe` 供候选和百科准确识别失效范围。已停止的题可继续记录搜证状态，决定重启并准备发表时须先记新的 `revise` 事件并更新同题草稿。

仍有现行独立审定的题，修改题目文字时须登记 `reframe`，旧审定随之退出当前版本。初次签发前或没有现行审定时可直接更正题目文字。

## 交接一题

主编将有效证据保存在本案内并登记 evidence 的原文位置、origin_id、用例条件和短引。转载与原作使用同一 origin_id。在 entries 使用与 workbench 相同的题号，写 question、answer、conditions、counterexample、next_check、sources、counter_sources 和研究员审校状态。新证据先归档并关联同题草稿，再在检查点列入 sources。把本批改判写入 batch_reviews 并列出相关题号。逐题对比“只在窄口瓶有帮助”“手感改善来自用具”“已有勺子就够”的可区分观察。向候选交代目前可使用的对象、条件、材料和营销措辞，也写出该题仍需验证的支付选择和对经营的影响。

提审前用 record 把该题转为 review，由不同于主编的复核者按[复核技能](../../workshop-research-review-xpp/SKILL.md)独立打开原件。曾改题的草稿须使用工作台上的现题。退回后 status 的 returns 会显示 claim、disagreement、test、route。把争议填入新的 reason，按该题当下 revision 交给 web、rufus 或 sample。来源和判断有变化就修订草稿与批次记录，再提审。退回单、待验证结论和上市反馈始终使用原题号。Wiki 和候选读取审定版本。原件、草稿或明确改题记录变化后，重新审定受影响的题。

## 何时继续

每批结尾看“再取得什么证据，会改变哪一个决定”。还有可得材料时继续。两条评论追溯到同一作者和同次经历时合并引用。若更细的检索只能反复找到同一演示，而分歧实际在装瓶到清洗的总耗时，则指定同人同材料的完整操作，写下会改判的结果。暂时没有商业规模数据的小众线索保留重启条件；相反经历归属未明时，两种解释都可留下。

接班时分两步读 status。questions 是主编最后保存的检查点；published、returns 和 withheld 是此刻独立复核的结果。题目尚停在 review 但已列入 published 时，拿其中的题目版本交百科与候选；退回按 returns 补查；原件变更按 withheld 重开。主编记录新的检查点保留上次交接历史。
