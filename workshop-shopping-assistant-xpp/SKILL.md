---
name: workshop-shopping-assistant-xpp
description: 在明确的 Amazon US 或 UK 站点运行或恢复单场 Rufus／Alexa for Shopping 访谈，交付双语原问答、逐项主张取舍及会话回执。用于新品需求补问或按委托优化已有 Listing。
metadata:
  version: "1.3.0"
---

# Workshop 购物助手访谈 xpp

一次领取一个站点、一个研究问题和一个场次编号。使用项目的站点、真实页面上显示的助手名称、约定的入场页与本场要影响的选择。题目、场地和上下游见[消费者研究](../workshop-consumer-research-xpp/SKILL.md)。已有问答可以直接读取本机原件。

1. 新品问题选择 `research`。有项目时先读 `project.json`、`brief.json` 和 `consumer/research.json`，领取本场编号、计划、会改变的选择及最低有效轮数。初场依据中性派题独立开展，后续场领取已经查明的缺口与反例。把项目 `requirements.min_valid_per_session` 写入新场的 `min_valid_rounds`。单独运行时按[提问、取证和成稿契约](references/research-contract.md)登记主题；现有 Listing 用 `listing` 模式和[标题与五点规则](references/listing-mode.md)。
2. 新场先建 `consumer/<场次>/.state/session.json`。按[浏览器接续规则](references/browser-protocol.md)从目标站首页新开开放研究，单品专项可从商品页进入。首轮前保存实际入场网址、页面语境及新会话基线。先用内置浏览器。故障时保存末轮成功问答和提交未决状态，按当次授权在 Chrome 查同一会话。另开场须独立从 R1 计数。
3. 每轮先保存问题与发送意图，按当前页面确认提交、回答归属、完整正文及结束信号，锁定原答，再用 `annotate` 保存完整中文译文。根据上一答选择下一问，单列采纳、须附条件和排除的主张。单场默认至少四轮有效回答，项目可在初始化时提高门槛。场次最多十次尝试，成稿也需要实质覆盖核心主题。
4. 开放问题从人要完成的事出发，追到购买人、操作者、接收者、做事前后与具体阻碍。若对不同选择有不同解释，一次改变一个关键条件，追问仍选择、改用手边物品或完全放弃的情形。有必要时在新场换产品形式或替代路径，并用原例核对判断何时改变。把使用结果、助手的购买建议和实际购买分开。购物助手指向可查证的买家经历、变体或规则时，依[原件交叉核对](references/crosscheck.md)回读和登记，找不到就交回具体缺口。多个会话复述同一评论仍是同一个出处。
5. 对暂停的场次先用 summary 回读，再核对浏览器。提交未决时只读观察。相同会话可追加切换与恢复事件，保留失败轮；另开场时把原场按部分完成回交主编。
6. 阅读[套件写作规则](../workshop-product-development-xpp/references/report-writing.md)及[单场报告的表格与译文](references/session-report.md)。用随版记录器、渲染器和校验器交付中文报告、双语原文和审校理由。单场回答所能支持的是这位助手的建议，买家经历、场地规则和订单另在本案消费者研究中核对。

从本成员目录运行以下命令。`input.json` 的字段与各次记录载荷见研究契约。初始化只用于新场，继续已有记录时从第二条命令开始。

```sh
python3 scripts/state.py init --input input.json --out "$PROJECT/consumer/$SESSION_ID/.state/session.json"
python3 scripts/state.py summary --session "$SESSION"
python3 scripts/state.py check --session "$SESSION" --analysis
python3 scripts/render_report.py --session "$SESSION"
python3 scripts/validate_report.py --session "$SESSION" --report "$REPORT"
```

`SESSION` 取初始化打印的完整路径，`REPORT` 取成稿命令给出的实际文件。向主编交接场次编号、计划阶段、来源、完成状态、最低有效轮数、尝试和有效数、入场页、记录与报告相对路径，以及下一场仍要查的区别和独立原件。采集工具版本与记录协议版本分别保存。旧 Rufus v1.0 协议的记录可在原身份下接续。未完成场保留已取回的内容，待下一次现场观察再继续。
