# 大结果读取实验

2026-12-30 · 本地 v3.9.0a1 源码 · [复验脚本](../../../scripts/validation/read_resources.py) · [契约测试](../../../tests/test_read_resources.py)

**这是第一阶段的游标实验。** 下述数字取自结果整理改动前的快照。保留全量取数、仅减少规范化副本的后续候选及实测见[第二阶段对照](READ_PREFIX_ZH.md)。两组数据不可互换。

**建议保留精确总数，单独评审 SQLite 分批读取。** 在本次 2 万行宽表上，SQLite 的两条路径都把 Python 服务进程峰值 RSS 从 136.6 MiB 降到约 70 MiB，完整回执一致。分批仍要读完整个结果集。单个超长字段仍需单独处理。实验没有修改产品默认值或增加配置项。

## 实验范围

用真实的 [query](../../../src/sql_safety_executor/core/queries.py) 和 [execute_query_skill](../../../src/sql_safety_executor/skills/tools.py) 应用层入口，包含策略、Skill 目录、参数绑定、就绪检查、结果编码和 Skill 审计。每次测量使用新的 Python 子进程，先执行常量查询，再给业务调用计时。不含进程启动、stdio、Host 传输和模型。所有数据库、配置和 Skill 都来自新建的临时目录。

| 模式 | 应用如何取数 | 总数 |
|---|---|---|
| `all` | 保留当前 `fetchall()` 和[结果处理](../../../src/sql_safety_executor/core/results.py) | 精确 |
| `batch` | 先取一行计时，再每批 128 行。在游标有效期内规范化每一行，仅保留能返回的前缀 | 精确 |
| `early` | 先取一行计时，最多再取 100 行。取到第 101 行就关闭游标 | 达到 101 行时记为未知 |
| `stream_batch` 与 `stream_early` | MySQL 仅对被测业务语句启用 `stream_results=True`，验证游标确为 `SSCursor` | 分别同上 |

原型在进程内替换该次业务结果的取数和整理步骤。未向 SQL 拼接 `LIMIT`，未追加 `COUNT(*)`。MySQL 使用临时私有 Unix socket、禁用 TCP，并另建只读业务账号。本次通过 SQLAlchemy 连接事件指定 socket，不能据此推断产品支持配置 socket。

订单按主键排序，首笔金额是 9,007,199,254,740,993，随后含负数和 NULL。宽表每行另有中文、引号、反斜杠、换行和 1,536 个 ASCII 字符。按默认 100 行和 16,000 字符限制，窄表返回 100 行，宽表返回 10 行并同时触发行数与字符限制。另查一条含 4 MiB 文本的订单，预期返回 0 行、总数 1，且注明首行过长。脚本用独立的业务预期逐字段检查数据与顺序，核对连接、截断原因、元数据总数及 Skill 审计。已知总数的同一业务调用还比较完整结构化回执的 SHA-256。

## 2 万行宽表

下表是三轮中位数。峰值取自 Linux `/proc/self/status` 的 `VmHWM`，包含解释器与驱动，不含独立 MySQL 进程。首取从进入应用计至第一次取数返回，基线要等整个 `fetchall()`，分批及提前停止计到 `fetchone()`。总时延计至应用取得完整回执，含游标清理。调用方只能在最终回执中看到数据。共享机器有其他任务，三轮耗时用于反映数量级，不能据此判定稳定提速。

| 数据库与模式 | query 峰值 MiB | 首取 / 总时延 ms | Query Skill 峰值 MiB | 首取 / 总时延 ms |
|---|---:|---:|---:|---:|
| SQLite 全取 | 136.6 | 333.5 / 857.7 | 136.6 | 350.0 / 892.1 |
| SQLite 分批 | 70.1 | 3.5 / 820.2 | 70.2 | 6.7 / 520.0 |
| SQLite 提前停止 | 67.4 | 10.5 / 13.2 | 67.5 | 12.8 / 20.7 |
| MySQL 默认全取 | 140.5 | 312.7 / 609.7 | 140.5 | 284.2 / 583.7 |
| MySQL 默认分批 | 135.4 | 360.8 / 724.0 | 135.5 | 384.6 / 710.1 |
| MySQL 默认提前停止 | 135.5 | 368.3 / 380.3 | 135.4 | 391.4 / 402.2 |
| MySQL 流式分批 | 71.9 | 5.8 / 674.0 | 71.8 | 22.6 / 750.9 |
| MySQL 流式提前停止 | 71.3 | 4.5 / 110.7 | 71.3 | 14.2 / 105.7 |

**驱动预缓冲。** 默认 PyMySQL 游标在 SQLAlchemy 返回结果对象时，内部已保存 20,000 行。此时改用 `fetchmany` 主要减少后续 Python 对象。流式游标未保留这份行数组，但 SQLAlchemy 仍可能预取首行。流式分批值得独立评审，当前样本没有显示稳定的总时延优势。

**服务器工作量。** 两边全取和精确分批都取回 20,000 行，提前停止交给应用 101 行。SQLite 临时夹具通过恒真的计数函数观测 WHERE 求值次数。主键顺序提前停止时为 102 次，改用 `ORDER BY order_id + 0` 后为 20,000 次。该计数不代表物理读盘量。MySQL 直接读取临时实例 Performance Schema 的语句历史。普通宽表和表达式排序分别记录 `ROWS_EXAMINED` 20,000 和 40,000，`ROWS_SENT` 都为 20,000，包含提前停止的情形。流式提前停止时，关闭游标仍要处理剩余响应，宽表两条路径耗时中位数分别为 100.3 和 87.5 ms。

**窄表与长字段。** 窄表 query 的 SQLite 峰值从 76.0 降至 69.0 MiB，MySQL 从 78.4 降至流式的 71.0 MiB。单条 4 MiB 文本在所有模式下均返回空的 `data`、`total_rows=1` 和 `char_limit`。各组峰值相对调用前高水位的增量中位数仍为 SQLite 12.4–12.7 MiB、MySQL 11.8–12.0 MiB。行数限制不能约束单值的解码、规范化、JSON 编码和字符计数开销。

**中断与复用。** 192 次普通调用和 6 次中断对照都在同一物理连接上复查第二笔金额为 −2。SQLite 两次在首行后调用驱动 `interrupt()`，应用收到 `query_timeout`。MySQL 分别在两种游标、两条入口取出首行后注入 `CancelledError`，在 `finally` 关闭结果。流式两次清理分别耗时 87.0 和 266.2 ms，服务器仍发送全部行。本项只验证客户端栈展开及复用。未模拟真实 Host 的取消传递、服务器主动中断、网络断开或清理失败。

## 兼容性判断

- **保留精确计数的原型通过该组业务对照。** 所有正常分批与基线的完整结构化回执摘要相同。实现时须保留截断范围外的值校验，包括两种上限关闭的情形。测试包含不可序列化的尾行，忽略尾行会把失败变成成功。若后续取数也出错，须保持当前数据库错误优先的行为。
- **提前停止会改变契约。** 第 101 行只证明至少有 101 行。实验中的 `null` 只用于表示未知，不能填入现有[成功回执](../../../src/sql_safety_executor/mcp/contracts.py)。若要正式引入，需同步评审结构化输出、元数据、[审计](../../../src/sql_safety_executor/observability/audit.py)、截断提示和[结果查看器](../../../frontend/src/main.ts)。该模式未通过 MCP 对外发布。
- **进入产品前还要测连接占用与超时。** 当前实现取完行后释放连接，再统一规范化。分批把规范化移入游标存续期间，SQLite 进度检查和连接锁、MySQL 池占用与流式清理都可能受影响。需要在并发、慢消费者、超时和断连场景下重新核验。保持 SQLite 的授权器、快照、进度处理与清理覆盖整个读取周期。若同时关闭行数及字符上限，返回数据本身仍会随结果增长。

## 复验

Linux x86-64、Python 3.12.14、SQLite 3.53.1、SQLAlchemy 2.1.1、PyMySQL 1.2.3、MySQL 8.0.46。以下在仓库根目录使用已安装项目依赖的环境。每次指定新的输出文件。MySQL 复验要求可信的本地安装目录，包含 `sbin/mysqld`，并可创建私有 Unix socket。该目录只提供程序和运行库。脚本不读取现有 MySQL 配置或数据目录。

```bash
PYTHONPATH=src python -m pytest -q tests/test_read_resources.py
PYTHONPATH=src python scripts/validation/read_resources.py --output /tmp/read-sqlite.json
PYTHONPATH=src python scripts/validation/read_resources.py --mysql-basedir /path/to/mysql --output /tmp/read-mysql.json
```

默认三轮，轮换模式顺序。SQLite 74 次、MySQL 124 次，另有 23 项实验测试。原始逐次记录在本地 `local_archive/v390_review/resources/{sqlite-1,mysql-1}.json`，包含脚本和五个相关源码文件的摘要、驱动版本、游标类别、耗时、峰值、计数及回执摘要。早期 240 行冒烟结果不计入表格。

本批使用的脚本摘要前缀为 `9758885cee6c`，结果处理模块为 `2c59444a5785`，MySQL 适配器为 `ac4c100ab8a4`，测量早于本轮可选端口与 TLS 接入改动。SQLite 和 MySQL 两份原始记录的 SHA-256 前缀分别为 `e52147c44448` 和 `d893e78aec2c`。
