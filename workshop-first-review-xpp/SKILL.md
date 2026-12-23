---
name: workshop-first-review-xpp
description: 从现有新品案例准备首评会议包、单页决策摘要、候选对照、主持稿、个人判断页与会后验证单。
metadata:
  version: "1.2.1"
---

# Product Workshop · 首次立项评审 xpp

读取 `brief.json`、市场与消费者报告、百科、候选画像及两套经营账。按[阶段交接约定](../workshop-product-development-xpp/references/workflow.md)核对版本、站点、观察期、销售包、购买者、使用者和受益者、价格及可用替代。核对独立父体、有效／计划子款月、可算款月的竞品毛利区间，以及各情景的自营首年利润、首批与下一整批支出和资金低点。将本次待决事项记在 `decision`，研究方的会前建议记在 `review_position`。十问可同时有会前依据、会上取舍、会后须证，团队能力另列。为每个候选写最强支持、反例及正反结果会怎样改变选择。只有一款时，保留沿用原有办法或暂缓的参照。

```sh
python3 scripts/review.py --project "$CASE"
python3 scripts/print_summary.py --project "$CASE"
```

第一条从现有输入汇总首评材料与待补清单，保留已有主持稿、成员独立判断页和验证单。用 `review/首次评审.md` 和 `review/一页决策摘要.html` 核对所有候选及条件情景，打印请用第二条导出的 ReportLab 一页 PDF。PDF 从前两个候选各取第一个可算情景，所有候选、情景和长引文在网页与完整对照。核对删节后的原件位置仍可查，按[报告写作规则](../workshop-product-development-xpp/references/report-writing.md)整理摘录。

五角色流程下，候选对照、网页和打印摘要读取候选引用的当前审定，用同版 Wiki 回查支持、反例与适用条件。把会改变选择且最强的审定材料排在 `review_refs` 首位，供摘要提取。将样品是否改善实际使用、买家看到真实价格和替代时是否改选、该销售包的投入是否可承受，写成分别可回答的验证问题。过期题目先复核。会后将实测和购买反馈按题交回研究主编，规格、价格或包装调整通知经营负责人复算。

将材料交给本次指定的主持人。请未参与编写的读者从摘要回查一个最强反例、有效款月的出处和补货后的余额，并说明什么事实会改变选择。参会人先独立书写倾向与异议，再在会后验证单填实际批准的验证用途、证据、成功与停止条件、额度、期限、负责人及签字。首评批准的是下一笔有限验证，首批由团队依据实际样品、带价选择和复算另议。用[总入口](../workshop-product-development-xpp/SKILL.md)的 `verify` 核对研究交付，再按[后续验证与投入](../workshop-product-development-xpp/references/lifecycle.md)接力。

首评材料独立交付时，将完成核验的会议包与引用资料交[本地研究项目馆](../workshop-local-portal-xpp/SKILL.md)更新本案；整案由总入口统一部署。
