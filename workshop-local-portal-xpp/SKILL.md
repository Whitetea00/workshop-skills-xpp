---
name: workshop-local-portal-xpp
description: 把 Workshop 案例或案例库生成、更新并部署为本地 FastAPI 研究项目馆，提供市场调研轮次、全屏市场表格、原版 Wiki 和报告阅读。用于逐轮查看、最终网页交付、刷新资料或重建已有网站。
metadata:
  version: "1.1.0"
---

# Workshop 本地研究项目馆 xpp

读取已交付的案例资料，在独立网站目录部署。市场取样、审校入库、指标计算、候选判断、百科出版和报告写作由对应 Workshop 成员完成。原件里缺少的值保持空白，零值照录。现有案例目录及业务库作为只读输入。

## 生成或刷新

使用本成员随附的 FastAPI 模板。接续已知的本地部署目录；首次使用默认放在案例库旁独立的网页目录。目标内的 `portal-current` 指向一份完整快照。每次刷新完成后重启本网站服务，其他项目和进程保持原状。不要把案例数据、快照或环境提交到 Skill 仓库。

在本成员目录运行其中一种方式：

```sh
python3 scripts/deploy.py --library "$LIBRARY" --target "$PORTAL"
python3 scripts/deploy.py --case "$CASE" --target "$PORTAL"
```

`--library` 取含 `cases/<站点>/<项目>/` 的案例库，整体重建该库；`--case` 取含 `project.json` 的单案，仅更新该站点和项目，保留已展示的其他案例。源更新落盘并通过业务阶段验收后重新执行。数据库用 SQLite backup 取得一致副本。快照保留先前版本，生成失败保留当前入口。

首次在目标创建专用虚拟环境并安装随模板的依赖，以后依赖版本一致时可直接启动：

```sh
python3 -m venv "$PORTAL/.venv"
"$PORTAL/.venv/bin/python" -m pip install -r "$PORTAL/portal-current/requirements.txt"
"$PORTAL/portal-current/start.command"
```

默认只监听本机 8765，可用 PORT 指定端口。同一网站已运行时，先核对监听进程和部署路径，再重启到新快照。端口被其他应用占用时选空闲端口。交付可直接访问的本地网址。用户只要求生成文件时交付启动入口。

## 回读

确认项目入口能打开本案、主报告、已有 Wiki 和引用附件。市场页通过 SQLite 元数据发现表和视图，优先使用已有的当前版本视图；从实际行发现 JSON 字段，普通表按物理列展示。中文标签、优先列序和既有关联跳转属于显示配置。新增字段沿用库内名称，计数、范围和币种沿用产物。抽查本次新增的字段、记录或报告，验证排序、分页和全屏切换。有研究缺项时保留原报告结论，把缺口交回产出成员。

案例包含市场成员从 SQLite 发布的 `market/round-progress.json` 时，打开「市场调研轮次」核对本轮新增、累计商品、反查计划与实收、扩词状态、市场估算收轮和用户主动收尾。按来源词查看自然位、入样子款、反查词和已发布的覆盖分母，按关键词查看 ABA 周趋势与缺值。研究数据更新后先由市场成员重新发布快照，再刷新本网站。
