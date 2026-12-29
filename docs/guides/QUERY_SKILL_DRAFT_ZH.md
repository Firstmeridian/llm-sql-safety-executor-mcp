# 在本地审查月报 Query Skill 草案

[English](QUERY_SKILL_DRAFT.md) · [检查脚本](../../scripts/validation/query_draft.py) · [测试](../../tests/test_query_draft.py)

用包内的 SQLite 销售月报练习一次修订。开发者或本地编程 Agent **只编辑新目录中的两个文件**。每次检查都使用新的临时演示库。脚本不接收部署配置、凭据、数据库路径或 Python Skill。

## 做一次可复核的修订

从可信的仓库根目录运行，使用已安装项目依赖且 SQLite 版本符合要求的 Python。在现有父目录下选择一个新目录，放在所有已部署的 Skill 目录之外。脚本与 `init demo` 共用同一套模板，无需先创建演示环境。

```bash
PYTHONPATH=src python -m scripts.validation.query_draft start --dir monthly-draft
PYTHONPATH=src python -m scripts.validation.query_draft check --dir monthly-draft
```

首次检查应返回 `success: true` 和空的 `changed_files` 列表。`start` 遇到已有目录就退出，即使目录为空也不会覆盖。

1. 在 `monthly-draft/skill_def.md` 中把 `version: "1.0"` 改为 `version: "1.1"`。更新描述，说明金额未知的订单仍计入订单数。
2. 在 `monthly-draft/query.sql` 中将 `COUNT(*) AS order_count` 改为 `COUNT(id) AS order_count`。演示表的每笔订单都有主键，所以修改后仍应计入所有订单，包括金额为 NULL 的订单。
3. 查看差异，重新检查。

```bash
PYTHONPATH=src python -m scripts.validation.query_draft diff --dir monthly-draft
PYTHONPATH=src python -m scripts.validation.query_draft check --dir monthly-draft
```

`diff` 会显示本地文件改动，包括 SQL。请勿在草案里放敏感数据。逐个核对差异头中的基线与草案 SHA-256 是否匹配检查结果的 `sha256`。内容有变就重新审查。检查通过时退出码为 0，失败时为 1，同时返回 `error_code`。能定位到月份时，`period` 会给出失败期间。

**试一次错误修订。** 把计数改成 `COUNT(total_amount)`。原有 1 月数据仍然正确，但检查应在 `2026-12` 返回 `rows`。12 月 1 日有四笔订单，只有三笔金额已知。恢复 `COUNT(id)` 后，再看一次差异并复验。

## 检查覆盖哪些内容

目录中只能有 `skill_def.md` 和 `query.sql`。每个文件须是普通 UTF-8 文件，最大 8 KiB。链接和额外文件会被拒绝。保留原月报的名称、Query 类型、`query.sql` 来源、授权范围和参数声明。本练习允许改动描述、版本、Markdown 正文和 SQL。SQL 使用单层 SELECT，只读一次 `orders`，保留 `:year` 和 `:month`。本示例不接收连接查询、子查询或 CTE。

脚本把两份草案文件复制到独立临时 demo，加入合成订单，通过应用层 `execute_query_skill` 执行正常的权限和参数检查。它逐行核对顺序和四列取值，最后比较数据库文件内容是否保持不变。年份和月份是必填整数，范围分别为 1–9999 和 1–12。另有八组错误输入覆盖参数缺失、多传、越界和格式错误。

| 期间 | 行数 | 核对内容 |
|---|---:|---|
| 2026 年 1 月 | 5 | 原演示数据每天的订单数、收入和均价 |
| 2026 年 2 月 | 0 | 成功取得空集 |
| 2026 年 12 月 | 4 | 1 日共 4 笔、收入 50、均价 16.67。9 日两笔金额全为 NULL，收入为 0，均价为 NULL。15 日金额确实为 0。31 日有负数金额。 |
| 2027 年 1 月 | 1 | 新年首笔订单只计入 1 月 |
| 2028 年 2 月 | 1 | 包含闰日 |

合成订单同时包含纯日期和带时分秒的时间戳，包括午夜。四列依次为 `date`、`order_count`（整数）、`revenue`、`avg_order_value`。遇到 `columns`，请检查别名、列顺序和计数类型。`parameter_contract` 或 `sql_parameters` 提示核对参数声明和 SQL 占位符。`report_contract` 提示恢复原月报范围。`truncated` 提示检查日期条件和分组。

临时配置每次最多返回 5 行、2,048 个结果字符，任何截断都会导致检查失败。SQLite 长度上限为 16 KiB，查询预算为 1 秒，由进度回调检查。这里只适合在本机核对可信草案，不提供操作系统沙箱，也不保证整个进程一秒内结束。

## 交给审查者

可以把下面这段话交给本地编程 Agent。

> 在新目录中拟议月报修订，说明如何处理金额未知的订单。保留现有授权与参数。提供两份文件的差异、逐文件摘要、核验月份和失败情况。到审查步骤就停止，不要部署，也不要改动现有 Skill 或 Host 配置。

检查过程不启动 MCP 服务，不调用模型。演示配置关闭了发布，脚本不会调用 reload 或开启写入。`published` 始终为 false，`running_host` 仍为未核实。独立审查者还需确认目标库列定义、日期格式、时区、业务口径、权限和负载。获批后再按[受控发布流程](QUERY_SKILL_RELOAD_ZH.md)处理目标实例，在实际使用报表的 Host 中复核结果，并保留旧版本以便回退。
