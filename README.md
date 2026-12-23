# Workshop Skills xpp

## 安装与使用

1. 解压后，将本目录内的 **11 个 `workshop-…-xpp` 文件夹** 一起复制到 `~/.agents/skills/` 或项目的 `.agents/skills/`。保持各文件夹并列，每个目录内都有一份 `SKILL.md`。已有同名目录时先核对版本，避免覆盖本地修改。
2. 新开 Codex 会话，调用 [新品开发总入口](workshop-product-development-xpp/SKILL.md)。也可以单独调用下表中的任一成员。
3. 将案例、原件、导出文件和本地网站放在技能目录外。使用自己的数据源和授权，账号凭据由本机工具管理。

可以先验证离线开案流程。

> 使用 $workshop-product-development-xpp 在当前项目新建一个美国站调味料分装示例，只初始化案例并检查状态，不联网、不采集、不部署。

| 任务 | 调用名 |
| --- | --- |
| 开案、阶段交接与验收 | `$workshop-product-development-xpp` |
| 逐轮市场研究 | `$workshop-market-research-xpp` |
| 消费者研究与统筹 | `$workshop-consumer-research-xpp` |
| 购物助手访谈 | `$workshop-shopping-assistant-xpp` |
| 互联网取证 | `$workshop-web-research-xpp` |
| 独立复核 | `$workshop-research-review-xpp` |
| 品类百科 | `$workshop-wiki-xpp` |
| 候选画像 | `$workshop-product-concepts-xpp` |
| 经营测算 | `$workshop-product-economics-xpp` |
| 首次立项评审 | `$workshop-first-review-xpp` |
| 本地研究项目馆 | `$workshop-local-portal-xpp` |

## 运行条件

- 离线处理使用 Python 3.9 或更高版本、SQLite 和 POSIX 文件锁，适用于 macOS 或 Linux。各成员文档中的命令以该成员目录为起点。
- 实时研究需要已授权的浏览器和相应数据服务。接口、权限、额度与费用按使用者的账户核对。市场批采需自行配置兼容 V3.0 的采集器，通过 `--collector` 和 `--python` 指定，也可用 `copy-import` 导入兼容的已有原件。详见[逐轮市场调研](workshop-market-research-xpp/references/rounds.md)。
- Excel 导出使用 Node.js 和 `@oai/artifact-tool`，可用 `--node` 和 `--artifact-module` 指定。首评 PDF 导出需 ReportLab。本地网站使用[项目馆](workshop-local-portal-xpp/SKILL.md)随附模板及依赖清单，默认只监听本机。
