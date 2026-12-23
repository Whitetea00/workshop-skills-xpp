# 可核查的交接包

每个题目/批次的材料保存到项目内，例如 `consumer/web/W1/batch01.json`，原件保存在项目的 evidence 目录内。主编合并时沿用稳定编号；如果两路为同一原文分配了不同名称，按原作者、原评 ID／帖内位置、时间、变体和出处统一 origin_id。不能溯源的摘要在 queries.outcome 或开放问题里说明，不充当独立证据。字符串按记录出现的原样保存，摘录仅限核对该判断所需的短片段。

`queries` 至少保留实际 `query`、查找 `purpose` 和所获 `outcome`。已知时用可选 `source_channel` 登记实际搜索服务、网站内搜索或授权接口。分别说明查到的是摘要、点开的原页还是归档响应。历史包只有检索词时，维持渠道未知。若用接口取到评论，保留响应文件、评论标识、站点、变体和字段定位。页面受限时写下曾打开的位置和缺少的内容，继续沿作者、年月、原句片段或本站评论编号寻找原发材料。

以下为合成交接示例。在演示目录写好注明“合成”的原文文件，正文包含示例摘录，才可运行校验。真实项目将示例替换为实际打开的网页、查阅日期和原话。出版只使用独立复核定稿的内容。

```json
{
  "question_id":"W1","channel":"web",
  "queries":[
    {"query":"first time filling narrow spice jars with a spoon","purpose":"了解从打开包装到装瓶的动作","outcome":"示例取到一份亲历材料 E1"},
    {"query":"filling wide spice jars easily with a spoon","purpose":"寻找反向经历","outcome":"本次示例没有取得可归属的对照"}
  ],
  "evidence":[{
    "id":"E1","kind":"合成买家经历","title":"窄口瓶操作个案","file":"evidence/synthetic.txt","locator":"合成记录第1段",
    "origin_id":"example-first-maker-01","origin_basis":"同一作者同次操作，原帖和转载共用此编号",
    "text":"该操作者说用勺时有调味料洒到瓶外。","quote":"用勺时洒到了瓶外",
    "verification":{"url":null,"accessed_on":"2026-01-01","site":"UK 合成","scope":"窄口瓶、首次操作者，仅该次经历","rounds":[]}
  }],
  "claims":[{
    "id":"V1","statement":"这位参与者在给窄口瓶装调味料时有洒漏。","verdict":"qualified","sources":["E1"],"counter_sources":[],
    "scope":"合成个案","crosscheck":"另查宽口瓶和同款不同工具，尚未取得同条件独立比较。",
    "next_check":"同一人分别使用漏斗和小勺，记录装瓶至收拾全程的洒漏。"
  }]
}
```

从本技能目录执行：

```sh
python3 scripts/check_packet.py --project "$PROJECT" --packet "$PACKET"
```

回执逐项列真实记录中的正反 origin_id，可见几条引文回到了同一原件。脚本核对项目内原件、短引是否可在文件中定位、支持与反驳编号、出处归并及实际回合关联。源自同一文件同一位置却分配两个 origin_id 会报错；跨平台转载的实质归属仍由研究员阅读判断。程序校验通过只代表档案内部一致。

主编逐条把材料的 evidence 放入 `consumer/research.json`，在对应 entries 按适用范围引用，原件地址和题号沿用；若已有此来源，复用其 ID。包里的 verdict 是研究员判断，supported 描述有原件支持的具体说法；qualified 写清条件；disputed 登记独立正反证据；open 可在零原件时写明未知和改判条件。独立复核另行决定哪些内容进入定稿。补证查到资料只解释了动作时，不升级为购买意愿或可盈利。

购物助手研究员使用同一个核对器时，channel 填 `rufus`，每条 claim 加 `assistant_claim`，如 `S01-C2`；每条关联原件 verification.rounds 列实际触发回合（如 `S01-R3`）。登记真实会话后核对，查不到原始资料时可记 open、无来源、已查范围和下一步。被排除主张可交付为缺口，不能借外文转述恢复采用。
