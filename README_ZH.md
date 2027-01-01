# 面向 AI Agent 的数据库安全访问入口 - MCP 服务

![Version](https://img.shields.io/badge/version-3.9.0b1-blue)
![License](https://img.shields.io/badge/license-MIT-green)
![Python](https://img.shields.io/badge/python-3.12+-blue?logo=python)
![MCP](https://img.shields.io/badge/MCP-Protocol-orange)
![AutoGen](https://img.shields.io/badge/Framework-AutoGen-blueviolet?logo=microsoft)

[English](README.md) | 中文

**v3.9.0b1 预览版**　从本地 wheel 或本分支开始，[安装并取得第一份月报](docs/guides/FIRST_USE_ZH.md)。无需手写 TOML、配置真实数据库或修改已有客户端。此版本尚未发布至 PyPI。已有部署请看[迁移与回退](docs/releases/RELEASE_NOTES_v3_9.md)。

> [介绍](#介绍) | 
> [快速开始](#快速开始) | 
> [配置](#配置) |
> [使用本项目的最佳实践](#使用本项目的最佳实践) | 
> [更新日志](#更新日志) | 
> [公开的 MCP 工具](#公开的-mcp-工具) | 
> [使用此 MCP 服务的 AutoGen 多智能体示例](#autogen-多-agent-示例) | 
> [本项目的其它文档](#本项目的其它文档)  
> [项目路线图](#项目路线图) · **v3.8 更新：** FastMCP 4、TOML 配置与可选 MRTR 审批  

> **v3.8 部署更新**：采用 FastMCP 4、显式三文件 TOML、可安装包与实例级状态；新增默认关闭的托管 MRTR 审批。原 `.env` 和根目录启动脚本不再作为运行入口。详见 [配置迁移](docs/guides/CONFIGURATION_ZH.md)、[实施决策](docs/architecture/V3_8_IMPLEMENTATION_ZH.md) 和 [验收范围](docs/validation/v3.8/V3_8_VALIDATION_ZH.md)。

> **v3.8.4 SQLite 报表** 在同一读事务中核验获准 FTS5 报表的存储并执行查询。启动服务的 Python 需加载 SQLite 3.53.1 或以上才能连接 SQLite。[检查现有解释器或安装独立环境](#sqlite-quickstart)。迁移前请用副本演练，关闭重开后核对搜索命中、计数和实际标签。[支持范围与迁移](docs/guides/CONFIGURATION_ZH.md#sqlite-fts5-support) · [开发回顾](docs/architecture/V3_8_4_SQLITE_REVIEW_ZH.md) · [版本说明](docs/releases/RELEASE_NOTES_v3_8.md)

> **v3.8.3 MCP Apps** 提供可选数据库结果表格，支持 Host 主题、精确数值展示、列设置与图表。筛选、排序和导出准备在本地完成。Query Skill 重查经 Host 调用现有 `execute_query_skill` 并刷新当前卡片。设置 `[apps] enabled=true` 开启。公共读取用类型标签表示超出 JavaScript 安全范围的整数。SQLite 月报卡片和卡片内重查已在 VS Code 1.147.0 与 Copilot Chat 0.75.0 验证。 [Apps 指南](docs/guides/MCP_APPS_ZH.md) · [宿主验收](docs/validation/v3.8/V3_8_3_MCP_APPS_2026_11_07_ZH.md#host-acceptance-20261123)

MySQL 别名另支持独立、默认关闭的空闲连接池回收，超时默认 20 分钟且可配置，对 GUI 与文本客户端同样适用。详见[配置说明](docs/guides/CONFIGURATION_ZH.md#mysql-idle-reclaim)。

## 介绍

**面向 AI Agent 的数据库安全访问入口：赋予LLM(Agents)进入数据库的能力。**  
- 使大模型 (LLM) 通过标准化的 MCP 接口，以经过认证的 SQL 安全获取数据库查询。并提供白名单、超时与结果截断等防护。降低误操作风险同时避免 Token 成本失控。  
- 除 MySQL、SQLite 外，NoSQL 支持计划在未来版本中提供。(in progress)
- 另外，本项目还支持基于 Agent Skills 的服务侧插件式动作扩展。用户或开发者可以编写可复用的预定义参数化操作（查询与受控写入）扩展能力，并通过 `skill_def.md` 统一管理。Agent 可按需发现并调用，以扩展复杂查询、敏感变更和特定业务流程的处理能力。  

本项目解决了 LLM “进入数据库”的需求。并可通过与 AI Agent 的配合，扩展 LLM 的能力边界，延伸大模型在实际业务中的应用范围。

## 问题陈述

### 原始挑战
传统的 LLM-数据库集成面临以下限制：
- **安全风险**：LLM 生成的 SQL 可能包含危险操作（DELETE/UPDATE/DROP）
- **Token 爆炸**：大表查询返回海量数据，导致上下文溢出和费用失控
- **紧耦合**：数据库逻辑与 LLM 提示词和编排代码交织，难以维护和复用
- **查询质量**：LLM 缺乏表结构信息时，易生成无效或低效 SQL
- **可扩展性**：无法保证每个 LLM 实例所需的个性化数据库连接和安全配置

### 设计目标
- 为 AI 模型提供保守过滤的查询执行（MCP policy 每次只接受一条 `SELECT`、
  `DESCRIBE` 或非 ANALYZE `EXPLAIN`；schema discovery 使用专用工具，不接受
  raw `SHOW`）
- 防止 Token 爆炸：结果截断、表数限制
- 提供跨不同 AI 平台的标准化 MCP 接口
- 支持 ReAct 模式：提供表结构信息供 LLM 决策
- 可配置的安全策略：白名单、超时、UNION 控制
- 可扩展的动作能力：通过 skills 支持复杂/敏感变更场景的操作扩展

## 解决方案

### 服务架构

本项目实现标准化的 MCP（Model Context Protocol）服务，为 LLM 提供安全的数据库访问：

```
┌─────────────────────────────────────────────────────────────────┐
│                        MCP 客户端                                │
│         (VS Code Copilot / Claude Desktop / Gemini CLI)         │
└─────────────────────────┬───────────────────────────────────────┘
                          │ MCP Protocol (stdio)
                          ▼
┌─────────────────────────────────────────────────────────────────┐
│                   sql-safety-executor (MCP Server)              │
│  ┌────────────────────────────────────────────────────────────┐ │
│  │ 工具层:   query | list_tables | describe_table | ...       │ │
│  ├────────────────────────────────────────────────────────────┤ │
│  │ Skills 层 (可选):  list_skills | get_skill_detail          │ │
│  │                   | execute_query/mutation                 │ │
│  │    skill_def.md → 参数校验 → 预制 SQL/Mutation → 审计日志   │ │
│  ├────────────────────────────────────────────────────────────┤ │
│  │ 安全层:     SQL 验证 | 表白名单 | 结果截断 | 查询超时         │ │
│  └────────────────────────────────────────────────────────────┘ │
└─────────────────────────┬───────────────────────────────────────┘
                          │ SQLAlchemy (连接池)
                          ▼
┌─────────────────────────────────────────────────────────────────┐
│                           Database                              │
└─────────────────────────────────────────────────────────────────┘
```

### 核心设计

**1. 安全性检验**：当前 MySQL/SQLite adapter 的 MCP policy 每次只接受一条
SELECT/DESCRIBE 或非 ANALYZE EXPLAIN，拒绝 raw SHOW、写 DML、嵌套写 DML 的
CTE 文本、会执行底层语句的 `EXPLAIN ANALYZE`，以及服务端语义不同于通用注释
剥离的 MySQL comment 形式。这是保守 gate，不是面向任意
SQL 方言的全面语义分析。

**2. Token 保护**：结果截断（`limits.result_rows`）+ 表数限制（`limits.overview_tables`）

**3. 工具设计**：
- 采用 Model-driven 模式，优先提供决策规则而非固定流程
- 工具返回 `is_large`/`row_count` 等上下文，供 LLM 自主决策
- MCP `ToolAnnotations` 包含只读/破坏性/幂等提示，并统一设置 `openWorldHint=false`，表示工具工作在当前配置的数据库边界内，而不是任意外部系统
- Skills 执行工具返回结构化业务 payload，并通过 `ToolResult.meta` 附加运行时
  元数据（如耗时、行数、截断状态、Skill 版本），用于调试和可观测性
- 支持基于配置的策略指导：服务端 instructions 在启动时按连接列出读取范围类型与 UNION 策略（自 v3.8.1 起），用更短、更相关的指导减少无效工具调用
- 错误反馈面向 LLM 优化：明确失败原因（安全拦截/表未允许/语法/超时/截断等）并给出修正建议，减少反复试错与无效调用，同时避免泄露敏感信息（凭据、系统表细节等）
- 适配 ReAct 模式：推理 → 行动 → 观察 → 再思考

**4. Skills 扩展层**（可选，`skills.enabled=true` 启用）：
- 预定义参数化操作：将复杂查询和敏感写入封装为可复用的 skill，Agent 只需传参数，无需自行编写 SQL
- 服务端强制约束：启动时 SQL 安全校验 + 参数强类型验证（type/min/max/enum）+ 写操作 best-effort 审计状态
- 两阶段写协议：mutation skill 需经 preview（`confirm=false`）→ 携带返回的 `preview_token` execute（`confirm=true`），用于绑定已预览的请求/状态并拒绝 replay 或 preview/execute 漂移。只有可信客户端真正展示 preview 并收集批准时才构成人工批准；参见 v3.8 preview/MRTR Host 示例。
- 事务结论（v3.7.2）：两个内置单语句 mutation 在 COMMIT 前强制
  `expected_rowcount=1`。结构化结果把工具处理 `success` 与
  `execution_outcome`（`not_executed`、`rolled_back`、`committed`、
  `unknown`）分开；宿主不得自动重试结果不确定的 execute。只有保留下来的
  adapter COMMIT 证据才能产生 `committed`；命令式自定义 Skill 成功保守返回
  `success=true, unknown`。
- 渐进式发现：Agent 可先用 `list_skills()` 搜索轻量目录；仅在已知 Skill 但
  参数仍未知时调用 `get_skill_detail(detail_level="execution")`；参数已知（包括
  `list_skills(..., detail_level="full")` 已返回）时直接执行。
- 开启可选 MCP Apps 后，排序、筛选、选列和导出准备使用已返回的数据，MCP 工具调用次数为 0。提交参数重查会经 Host 发起 `execute_query_skill` 的 `tools/call` 并刷新原卡片。服务端执行参数校验、连接与表权限、SQL 只读策略、超时、结果限额及可选审计。 [Viewer 界面示例](docs/guides/MCP_APPS_ZH.md#共享界面与定制)

  <details>
  <summary>查看 MCP Apps 结果表格与折线图示例</summary>

  示例使用 `analytics_rich_sqlite` 的 2025 年 12 月数据。

  ![Query Skill 月报表格](readme_pic/sample-monthly-sales-report-sqlite-2.png)
  ![预设销售额折线图](readme_pic/sample-monthly-sales-report-sqlite-3.png)
  </details>

**5. 典型工作流**：
```
结构未知：只需表名/规模 → list_tables()
         需要全局字段 → 直接 get_full_schema(detail_level="compact")
         仅看目标表 → describe_table(target) → query(sql)
结构已知：query(sql) 直接执行
大表场景：观察 is_large=true → 使用 LIMIT 或聚合
Skills 场景：未知 Skill → list_skills(search=..., detail_level="compact", connection_id=target)
             → 必要时 get_skill_detail(skill_name=..., connection_id=target, detail_level="execution")
             已知 Skill、未知参数 → get_skill_detail(skill_name=..., connection_id=target, detail_level="execution")
             参数已知 → execute_query_skill(skill_name, params, connection_id=target)
             或 mutation preview → 用户批准 → 同一 params/connection_id + 返回的 preview_token
```

### 安全功能
- **查询限制**：当前 MySQL/SQLite adapter 的完整 MCP policy 每次只接受一条
  SELECT、DESCRIBE 或非 ANALYZE EXPLAIN。raw SHOW 会被拒绝，metadata discovery
  使用 `list_tables()`/`describe_table()`；嵌套写 DML、`EXPLAIN ANALYZE`、
  MySQL 可执行／状态设置提示与歧义 `--` 形式仍拒绝；SQLite 块注释按空白处理，MySQL 支持已识别的执行计划 hint 子集
- **SQL 解析验证**：共享 SQLGlot 方言／会话分析及独立读取策略；SQLite 另以 authorizer 核验实际编译操作
- **连接安全**：显式 TOML 与密钥来源管理。命名连接（`connection_id`），工具和模型输出不能传入任意 DSN。
- **错误隔离**：面向LLM的全面异常处理和报告
- **接入隔离**：由宿主/运行环境控制接入边界
- **表白名单**：可配置限制读取的表
- **数据库授权仍是权威边界**：SQL checker 是保守的 statement-shape/应用
  policy gate，不能证明每个外层 `SELECT` 都没有副作用。MySQL stored function
  与 `GET_LOCK()` 等函数可能产生外层语句类型看不出的效果。生产只读 alias
  应只获得对象级 `SELECT`，并撤销不必要的 `EXECUTE`、`FILE`、`PROCESS`、管理
  权限与跨 schema 权限；可行时应分离读写凭据。
- **结果截断**：`limits.result_rows` / `limits.result_chars` 防止 Token 溢出
- **超时控制**：`timeouts.query_seconds` 限制只读查询和 MySQL InnoDB mutation 行锁等待；不保证覆盖所有长时间 DML CPU/IO 执行
- **UNION 控制**：默认禁用，启用时需显式配置有效读取范围
#### Skills 相关
- **Skills 模板即白名单**：SQL 模板启动期校验只读形态并缓存，运行时再按目标连接 policy 复核；调用时不重新读取已缓存定义（防 TOCTOU）
- **Skills 参数强类型验证**：type/min/max/enum 约束 + 拒绝 schema 之外的参数（防 injection/hallucination）
- **Skills 双层开关**：`skills.enabled` + `skills.mutation.enabled`，并同时要求全局连接准入、连接写入开关与 Skill 白名单授权
- **闭合世界工具提示**：MCP 工具统一设置 `openWorldHint=false`，表示工具只触达已配置的数据库连接/服务边界，不访问任意外部实体。该提示用于改善客户端展示和工具选择，不替代权限控制。**未来新增工具检查清单**：任何新工具如果会越过已配置数据库边界（外部 HTTP API、webhook、第三方服务、未配置 DB 调用等），**必须**显式设置 `openWorldHint=true` 并在 review 时核对此条；`tests/test_annotations_consistency.py` 通过显式 allowlist 提供 pytest/本地测试 guardrail。v3.8 CI 已包含这些测试；本地通过不代表远端工作流已运行。
- **Skills 运行元数据**：普通工具响应使用 `ToolResult` 包装结构化 payload，并通过 `meta` 暴露 `tool_name`、`execution_ms`、`success` 及工具特定计数。单连接结果包含 `db_type` 和 `connection_id`；批量诊断使用 `connection_scope="all"` 和汇总计数，不冒用默认连接身份。Mutation 结果还会镜像 `execution_outcome` 和结构化失败的 `error_code`。元数据有意不包含原始 SQL、返回数据行、参数值、DSN、凭据、host 或 SQLite 文件路径。
  - **原始 SQL 可见性策略**：原始 `query(sql)` 工具当前会在结构化 payload 中回显提交的 SQL，并可能为了透明排障通过工具上下文记录日志（现代协议使用服务日志，旧协议使用客户端日志通知）。不要在 SQL literal 中放 secret、token、凭据或敏感个人数据。重复且敏感的工作流优先使用经过 review 的 Skills、低敏谓词或数据库 view。
  - **作用范围（v3.5）**：`ToolResult.meta` 在基础工具（`query`、`check_connection`、`list_connections`、`list_tables`、`describe_table`、`get_full_schema`、`get_table_summary`、`sample`、`list_skills`、`get_skill_detail`）与 Skills 工具（`execute_query_skill`、`execute_mutation_skill`）之间保持一致。基础工具走共享的 `_tool_result(...)`，Skills 工具走 `_skill_tool_result(...)`。核心返回 `OperationResult`，MCP 层转换为框架结果。Python 直接调用方可通过 `result.structured_content` 读取 payload、`result.meta` 读取元数据。
  - **客户端可见性**：依据 MCP 规范，`_meta` 字段是**可选**的，客户端 *MAY* 忽略。实测：服务器中间件、MCP Inspector、显式读取 `_meta` 的客户端可以看到；此前测试的 VS Code MCP UI 不展示（不代表所有当前版本）。请把 `ToolResult.meta` 主要视为服务端可观测钩子和"愿意读 meta 的客户端"的可选信号，而**不能**假定它一定对终端用户可见。
  - **最小示例**（参见[历史响应格式示例](docs/guides/TEST_MCP_CLIENT_GUIDE_v3_7.md)和[当前客户端指南](docs/guides/TEST_MCP_CLIENT_GUIDE.md)）：

    ```jsonc
    // execute_query_skill 响应
    {
      "structuredContent": { "success": true, "skill_name": "sample-monthly-sales-report",
                              "data": [/* rows */], "row_count": 2, "total_rows": 2,
                              "truncated": false, "truncation_note": null },
      "_meta": { "tool_name": "execute_query_skill", "success": true,
          "skill_name": "sample-monthly-sales-report", "skill_type": "query",
          "mode": "query", "execution_ms": 12.3, "row_count": 2,
                  "total_rows": 2, "truncated": false, "audit_logged": false,
                  "db_type": "mysql", "connection_id": "trade_analysis_mysql", "idempotent": true, "skill_version": "1.0.0" }
    }
    ```

  下表描述省略 `[skills.publication]` 时的兼容行为。自 v3.9.0a1 起，显式声明该表时，`query` 和 `mutation` 均默认关闭。两者都关闭时不会注册 `reload_skills`。新月报示例使用此设置。

  | 级别 | 配置 | `skills.enabled` | `skills.mutation.enabled` | 可用工具 | 权限层级 |
  |:---:|------|:---:|:---:|------|------|
  | L0 | 默认 | `false` | — | 基础工具（query, list_tables 等） | 读取需另行授权 |
  | L1 | 启用 Skills | `true` | `false` | + list_skills, get_skill_detail, execute_query_skill, reload_skills | + 预定义只读 Skill 与显式 Query 重载 |
  | L2 | 启用 Mutations | `true` | `true` | + execute_mutation_skill | + 目标授权后的受控写操作（两阶段 preview/execute gate） |

- **MRTR（可选）**：完整配置最多注册 14 个工具；审批等待返回 `InputRequiredResult`，遥测记录 `phase=awaiting_approval`、`success=null`。续接共用同一提案与执行服务，不把等待当成业务成功。
- **Mutation Skill 热加载**：显式 `reload_skills(skill_type="mutation")` 发布可信入口；变更／删除会使受影响的待确认预览失效，已获准执行仍使用原版本。共享依赖及部署设置仍需重启。见[契约与调用方确认](docs/guides/MUTATION_SKILL_RELOAD_ZH.md)。

- **Query Skill 热加载**：部署 Query 定义后调用 `reload_skills()`，校验后发布新快照，无需重启；不更新 Mutation 代码、授权或连接。调用Agent须核对变更清单及实际消费会话中的定义，业务执行按任务需要核验。见[契约与成功确认](docs/guides/QUERY_SKILL_RELOAD_ZH.md)。
- **Codex重启辅助**：替换已核验的本地实例，或显式由Host停用／恢复缺PID或故障客户端，再逐消费者核验；配置切换与全局刷新须明确授权。见[用法与范围](docs/guides/CODEX_MCP_RESTART_ZH.md)。
- **默认审批流程**：继续使用 preview/execute，保持 `skills.mutation.mrtr.enabled=false`。10 月 1 日实测已验证 Codex IDE 的主要原生交互，所测 Copilot 会话则被协议门槛拒绝；结论限于已测客户端支持不一致，不泛化为所有 Host。MRTR 按部署显式开启，并先验证实际 Host。两条流程都不独立认证真人，开启 MRTR 也保留旧写入入口。详见[验收与剩余缺口](docs/validation/v3.8/V3_8_MRTR_NATIVE_2026_10_01_ZH.md)及[审批边界](docs/security/V3_8_SECURITY.md#where-approval-is-enforced)。
- **Skills 两阶段 Preview/Execute Gate**：写操作必须携带匹配的服务端 preview token；它阻止 replay/漂移，但没有可信客户端流程时不能证明人工批准
- **Skills 审计日志**：mutation preview/execute 路径会在服务端尝试 best-effort JSONL 审计，正常工具结果会报告 `audit_logged`

> **审批边界：MRTR 给 `request_mutation_approval` 这个入口增加了服务端强制的“批准轮次”；而 preview/execute 的“人工批准”属于 Host 工作流，Server 强制 preview-token 协议、权限与执行检查，但并不知道是否真的有人批准。** MRTR 同样信任 Host 返回的决定，不独立认证真人；开启它也不会关闭旧写入入口。专用 Host 可用代码强制交互，因此旧流程不必仅靠 Agent 遵守提示词。详见[两种流程对比](docs/security/V3_8_SECURITY.md#where-approval-is-enforced)。

### 关键组件

运行代码统一放在 `src/sql_safety_executor/`：

| 子模块 | 职责 |
|---|---|
| `config/` | 严格 TOML、密钥解析与配置来源 |
| `core/` | 完整读取策略、查询服务、提案与写入执行 |
| `database/` | MySQL/SQLite 适配器、连接注册与事务证据 |
| `skills/` | 可信 Skill SDK、定义加载、发现与就绪检查 |
| `mcp/` | FastMCP 工厂、工具注册、结果转换与 MRTR |
| `prompts/` | 随包分发的服务说明、路由规则与工具描述 |
| `observability/` | 审计与脱敏工具遥测 |
| `cli.py` | 显式启动及离线配置检查/解释 |

根目录 `skills/` 继续存放业务定义。公开入口为 `load_config(path)` 与 `create_server(config)`；基础包导入不连接数据库、不导入业务 Skill、不创建日志。每个服务实例持有配置、连接、目录快照、提案和诊断状态，由 lifespan 清理。详见 [v3.8 实施与决策](docs/architecture/V3_8_IMPLEMENTATION_ZH.md)。

## 设计理念
### 启发：基于LLM/Agents的用户界面
本项目的理念最早起源于2025年初，部分受到GraphQL的影响。最初是计划由LLM或Agents作为前端入口，通过明确的语义向后端获取信息。  
实际上，SQL语句本身就是良好的查询信息载体。与其传递GraphQL，不如进一步直接传递SQL。尤其在目前主流的LLM几乎都可以在不经额外微调的情况下，已能较稳定的生成常用的SQL。  
但在此基础上，需要考虑三个关键问题：
1. 潜在的SQL注入
2. LLM本身的不确定性：生成SQL的安全性
3. 生成SQL的查询准确性、查询质量和查询效率

**关于问题1：**  
此场景并非“前端直接传递 SQL 给后端执行”。LLM（Agent）更接近运行在服务端的程序，SQL 在受控服务端环境中生成；Mutation 推荐使用 stdio。条件性私有 HTTP 使用必须遵守后文的单进程和信任边界，v3.8 仍不定义多用户认证 HTTP mutation。Agent 的输入/输出仍需约束，但 prompt injection 防护只能补充、不能替代服务端 policy 与授权检查。
**关于问题2：**  
LLM的生成具有不确定性。即便有极小概率，这也会导致生成SQL的安全性无法得到保障。需要有SQL安全检查工具对生成的SQL进行检查和过滤。  
**关于问题3：**  
LLM(Agents)不能凭空生成SQL，需要有一定的上下文基础。这里的上下文可以是自然语言提示或数据库文档，但更重要的是数据库结构、查询示例以及数据本身。对于高质量的查询，就目前的情况来讲（截至2025年末），应当采用ReAct方案：即为推理 (Thought) --> 行动 (Action) --> 观察(Observation) --> 再思考决定下一步行动的循环。  
**总的来说，本项目是针对问题2和问题3的解决方案。**

### 项目演进
在早期，本项目的目标是编写一个简易的SQL安全检查工具，用于在执行前对SQL语句检查和过滤。作为方法供LLM(Agents)进行调用(FunctionCall)

- 之后，[在(v1.0)版本](docs/architecture/LLM_TO_MCP_FEASIBILITY_ANALYSIS.md) 为了增加对标准化MCP服务架构的支持，对解决方案进行了重构。同时进行解耦，在增强安全性和可扩展性的同时简化维护。

- [在(v2.0)版本](REFACTORING_LOG_ZH.md) 针对实际的MCP使用场景，进行了查询效率和调用风险的优化。
  1. 通过工具合并以及增加新的常用工具，减少工具调用次数，优化工具调用效率。
  2. 聚焦于真实使用中的Token爆炸风险（这可能导致大量的LLM API费用支出）进行针对性优化。
  3. 同时新增了[多Agent调用该MCP服务的示例](#autogen-多-agent-示例)，基于AutoGen框架，用于示范Agents与本服务的结合。

- [在(v2.1)版本](REFACTORING_LOG.md#update-v21-january-4-2026---tool-optimization--field-naming) 专注于工具设计和输出一致性的改进。优化并重构了大量工具，尽可能地遵守业界相关的最佳实践。整体设计上，采用ReAct方案推理 (Thought) --> 行动 (Action) --> 观察(Observation) --> 再思考决定下一步行动的循环范式。在保证查询效率的同时提升查询准确性和多步骤查询的质量。基于AutoGen的多agent调用示例也同步更新。

经过上述迭代，本项目从最初基于LLM/Agents的用户界面设想，演进到支持MCP的SQL综合查询服务。但需要承认的是，当前的项目虽然出发点不同，但实际上与目前的Text2SQL有所相似。  
在本项目构思初期（2025年3-4月），此类系统还是较为少见的。在当时，类似的Text2SQL实践主要还停留在：接收相关人员的提示，LLM单次生成SQL语句辅助其进行查询的背景下。而本项目的出发点不同，核心动机主要是 **使LLM(Agents)代替传统前端，成为新的“前端”，无论是界面中的数据还是界面本身，都能动态地与用户进行交互。** 让整个系统达到充分灵活且动态的效果。  
就目前来说，**本项目的核心思想是赋予LLM(Agents)进入数据库的能力。** 搭配不同的Agent，可以开发扩展出不同的工作场景。

- [在(v3.8)版本](docs/releases/RELEASE_NOTES_v3_8.md)，迁移到 FastMCP 4 与独立包结构，将配置拆为显式 TOML，隔离服务实例状态并拆出提示词；在保留 preview/execute 的基础上加入可选托管 MRTR 审批。

### 项目路线图
**Agent Skills和扩展性**  
**Skills 扩展层已在 v3.0 版本中添加**（2026年3月）。详见 [MCP_AGENTS_SKILLS_DESIGN.md](docs/architecture/MCP_AGENTS_SKILLS_DESIGN.md)。
在现有的实践中，我们认识到提供（封装成）具体的语义化工具的意义。业界也有对应的最佳实践论述：
> "Offload the burden from the model and use code where possible."  
> "Don't make the model fill arguments you already know."  
> "Combine functions that are always called in sequence."
> [— OpenAI, "Best practices for defining functions" (December 2025)](https://platform.openai.com/docs/guides/function-calling#best-practices-for-defining-functions)

这说明在合理的情况下，一个实用的系统应该加入、并支持添加针对特定场景的额外工具。但是，过多的工具会占用更多上下文，并且会降低准确率/增加成本[1]。而Agent Skills的渐进式披露(progressive disclosure)[2]则可以避免这些问题。
因此，我们可以设想这样一个方案：用户或开发人员可以编写大量依赖于本MCP服务之上的"插件"（代码段/工具），通过`skill_def.md`管理，可以动态的增加与配置工具。而Agent则可以加载这些"插件"，灵活扩展其能力。
当然，与标准Agent Skills不同的是，该项目的Skills是给Agent提供预制的安全操作，位于服务端侧（Server代为执行）。这种差异是合理且有意为之的，主要是[安全考虑](#关于skills层的设计考虑)。

> [1]: ["Keep the number of functions small for higher accuracy."](https://platform.openai.com/docs/guides/function-calling)  
> [2]: ["This filesystem-based architecture enables progressive disclosure: Claude loads information in stages as needed, rather than consuming context upfront."](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/overview#how-skills-work)

**多种类数据库支持（SQLite、NoSQL等）**  
- **SQLite 支持已在 v2.2 版本中添加**（2026年1月）
- NoSQL 支持计划在未来版本中提供

**人工定义的对数据库写入过程方法**  

**基于MCP协议细化权限管理**  

### 关于Skills层的设计考虑

本项目的 Skills 层借鉴了 [Anthropic Agent Skills](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/overview) 的部分设计元素（目录结构、YAML frontmatter、name 规范），但**并未采用标准 Agent Skills 格式。这是有意为之的设计决策，原因如下：**

**1. 执行模型根本不同**

标准 Agent Skills 的前提是 Agent 拥有代码执行环境和文件系统访问权（VM / sandbox），Agent 自己读取 SKILL.md 指令，自己编写并执行代码 [1], [2]。而本项目是 MCP Server：Agent 通过 JSON-RPC 调用远程 tool，无法 `bash: cat skill_def.md` [5]。标准 Skills 的三级渐进式披露（Agent 用 bash 按需读文件）在 MCP 架构下无法实现，也没有意义 [1]。

**2. 信任边界不同**

标准 Agent Skills 信任 Agent 会正确遵循指令 [1]——例如：SKILL.md 写着"用 pdfplumber 打开文件"，Agent 就自行编写 Python 代码去做 [2]。而本项目面对的是数据库写操作，不能信任 Agent 自由发挥：

- 读取 SQL 必须经过共享结构化策略，检查语句形态和目标连接范围
- 参数必须强类型验证（type/min/max/enum），而非自然语言理解
- Mutation（INSERT/UPDATE/DELETE）必须走已审查的 Skill 类：单条语句优先使用
  `ManagedMutationBase` 由框架执行；命令式 `MutationBase` 仅作为可信扩展，整个
  操作的事务结论保守为 `unknown`
- mutation preview/execute 路径由服务端尝试 best-effort 审计记录

标准 Agent Skills 没有这些机制，因为其设计假设是"Agent 在受控 VM 里自由操作"，而本项目的假设是"**Agent 不受信任，Server 强制执行所有安全约束**"。

**3. TOCTOU 安全要求与 lazy loading 矛盾**

标准 Agent Skills 采用按需加载（Agent 运行时用 bash 读文件） [1], [2]，意味着文件随时可能被篡改。对于文档处理类 Skill 这无关紧要，但对于 SQL 模板和 mutation 代码，运行时从磁盘读取会引入 TOCTOU（Time-of-Check-Time-of-Use）风险 [4]。本项目的全量预加载（`discover()` 启动时校验 + 缓存到内存，调用时不重新读取已缓存定义）是刻意的安全设计，与标准 Skills 的 lazy 模型直接冲突。

**4. 标准 Skills 是"教 Agent 怎么做"，本项目是"替 Agent 做"**

| 标准 Agent Skills | 本项目 Skills |
|---|---|
| SKILL.md 告诉 Agent "用这个库、按这个步骤处理 PDF" | `query.sql` / `mutation.py` 是 **可执行制品**，不是指令 |
| Agent 自己生成代码并执行 | Server 执行预制的 SQL/Python，Agent 只传参数 |
| Skill 是知识包（knowledge） | Skill 是操作模板（action template） |

转为标准格式意味着把 SQL 模板变成"指令文档"让 Agent 自己写 SQL——这正是本项目要防止的事情。

**5. 借鉴标准 Skills 的有价值部分**

本项目已经吸收了标准 Agent Skills 中适用于 MCP 场景的设计元素：
- 目录结构：每个 skill 一个文件夹 + 入口文件的目录结构；
- YAML frontmatter： `name`（同正则约束 `^[a-z0-9][a-z0-9-]*$`）和 `description` [3]；
- 渐进式交互：MCP 层面的渐进式交互（`list_skills()` → `get_skill_detail()` → `execute_*_skill()`）；
- 可组合性：`related_skills` 字段可组合性。
不适用的部分（SKILL.md 正文作为 Agent 指令、bash 文件系统访问、Agent 自行执行脚本）则未采用。

> **参考来源**  
> [1] [Anthropic, "Agent Skills — Overview", 2025. 描述了标准 Agent Skills 的三级渐进式披露、VM 执行环境和文件系统架构。](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/overview)  
> [2] [Anthropic, "Equipping agents for the real world with Agent Skills", 2025. 详述了 SKILL.md 格式、Agent 通过 bash 读取文件的加载机制、以及 Skills 作为"知识包"的定位。](https://claude.com/blog/equipping-agents-for-the-real-world-with-agent-skills)  
> [3] [Anthropic, "Agent Skills — Best Practices", 2025. 包含 name 字段约束（≤64字符、`^[a-z0-9-]+$`）和 description 规范。](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/best-practices)  
> [4] [MITRE CWE-367: "Time-of-check Time-of-use (TOCTOU) Race Condition". 本项目第 3 点引用的 TOCTOU 安全风险的标准定义。](https://cwe.mitre.org/data/definitions/367.html)  
> [5] [Model Context Protocol Specification, "Architecture — Transports". MCP 采用 JSON-RPC 2.0 over stdio/SSE，Agent 通过 tool 调用与 Server 交互，无文件系统访问。](https://modelcontextprotocol.io/specification/2025-03-26/basic/transports)

#### Skills层的安全考虑

**安全模型概览**

下图展示了请求从 Agent 到数据库所经过的四层安全检查：

```mermaid
flowchart TB
    subgraph Agent["Agent 侧 (不可信)"]
        A1["LLM Agent<br/>(Claude / GPT / etc.)"]
    end

    subgraph MCP["MCP 协议边界"]
        direction TB
        T1["query(sql, connection_id?)"]
        T2["execute_query_skill(skill_name, params, connection_id?)"]
        T3["execute_mutation_skill(skill_name, params, confirm,<br/>preview_token?, connection_id?)"]
        T4["list_skills(connection_id?) / get_skill_detail(connection_id?) /<br/>describe_table(connection_id?) / ..."]
    end

    subgraph Server["MCP Server 安全层 (可信)"]
        direction TB

        subgraph S1["Layer 1: 输入验证"]
            V1["classify_sql_statement()<br/>仅只读形式；禁止 EXPLAIN ANALYZE"]
            V2["_is_query_safe_extended()<br/>阻止系统状态；按策略检查 UNION 和关系"]
            V3["_check_table_allowlist()<br/>表级访问控制"]
            V4["validate_name()<br/>^a-z0-9- 防路径遍历"]
            V5["validate_params()<br/>类型/范围/枚举约束"]
        end

        subgraph S2["Layer 2: 执行控制"]
            E1["query.sql 模板<br/>启动时结构化策略预校验"]
            E2["参数化绑定<br/>SQLAlchemy text() + params"]
            E3["mutation: validate()<br/>业务规则校验"]
            E4["mutation: preview()<br/>干跑预览"]
            E5["mutation: execute()<br/>事务内执行"]
        end

        subgraph S3["Layer 3: 运行时保护"]
            R1["QUERY_TIMEOUT<br/>超时中断"]
            R2["limits.result_rows/CHARS<br/>结果截断"]
            R3["_handle_error()<br/>错误消息脱敏"]
            R4["skills.directory 路径约束<br/>源码留在声明的可信目录内"]
        end

        subgraph S4["Layer 4: 审计与可见性"]
            AU1["AuditLogger<br/>JSONL 审计日志"]
            AU2["目录快照<br/>可选人工导出总览"]
            AU3["ToolContext<br/>现代服务日志 / 旧协议通知"]
        end
    end

    subgraph DB["数据库"]
        DB1["MySQL / SQLite"]
    end

    A1 -->|"MCP tool call"| T1 & T2 & T3 & T4

    T1 -->|"原始 SQL"| V1 --> V2 --> V3 --> E2 --> R1 --> R2
    T2 -->|"skill_name + params"| V4 --> V5 --> E2 --> R1 --> R2
    E1 -.->|"启动时预校验<br/>保障模板安全"| E2
    T3 -->|"skill_name + params + confirm"| V4 --> V5 --> E3 --> E4 & E5

    E2 --> DB1
    E5 -->|"事务"| DB1
    E5 --> AU1

    DB1 -.->|"异常时"| R3 -.->|"脱敏错误"| A1
    R2 -->|"截断后结果"| A1

    style Agent fill:#fee,stroke:#c33
    style Server fill:#efe,stroke:#3a3
    style DB fill:#eef,stroke:#33c
    style MCP fill:#ffd,stroke:#aa3
```

**1. 标准 Agent Skills 的隐含信任模型**

标准 Agent Skills 的执行流是：

```
用户请求 → Agent 读 SKILL.md → Agent 自己写代码 → Agent 在 VM 中执行
```

Agent **既是决策者又是执行者**，安全保障依赖于：
- VM sandbox 的隔离性（网络、文件系统受限）
- Agent 会"遵循指令"按指令要求操作
- Skills 来源可信（官方推荐只用受信源）

这对文档处理（PDF/Excel）足够——最坏情况是在 sandbox 里生成了错误文件。

**2. 本项目的威胁模型完全不同**

本项目的执行流是：

```
用户请求 → Agent 调用 MCP tool → MCP Server 执行预制 SQL → 生产数据库
```

**攻击面包括：**
- **Prompt injection**：恶意用户输入可能诱导 Agent 传递危险参数
- **Agent hallucination**：Agent 可能“创造性地”调用不存在的 skill 或传递越界参数
- **TOCTOU**：如果运行时从磁盘读 SQL，攻击者篡改文件即可注入任意 SQL
- **SQL injection**：Agent 参数拼接不当直接威胁生产数据

如果套用标准 Agent Skills 的模式，意味着让 Agent 自己读 SQL 模板、自己拼参数、自己决定执行，上述**每一个安全检查点都会消失**。

**3. 本项目的安全纵深与标准 Skills 不兼容**

| 安全机制 | 本项目如何实现 | 标准 Skills 下 |
|---|---|---|
| **SQL 白名单校验** | 启动时共享结构检查，执行前再检查目标连接范围 | Agent 运行时自己读 SQL 文件再执行，绕过校验 |
| **参数强类型验证** | `validate_params()` 强制 type/min/max/enum | Agent 从自然语言理解参数，无硬约束 |
| **防参数注入** | 拒绝 schema 之外的参数 (`unexpected` check) | Agent 自己决定传什么参数 |
| **TOCTOU 防护** | 启动时读入内存，调用时不重新读取已缓存定义 | Agent 每次用 bash 读文件，文件可能已被篡改 |
| **Mutation 事务安全** | Adapter 强制 BEGIN→UPDATE→提交前行数检查→COMMIT/ROLLBACK，并显式报告不确定状态 | Agent 自己写事务代码，可能遗漏回滚或误判 COMMIT 失败 |
| **审计日志** | mutation preview/execute 路径尝试写入 `skills.audit.path`，正常返回中报告 `audit_logged` | 依赖 Agent 自觉调logging（不可靠） |
| **确认机制** | 服务端强制 preview → 一次性绑定 token → execute；可选 preview/MRTR Host 收集精确 `APPROVE`，但服务端不能据此证明人类身份 | Agent 自行决定是否确认，没有硬性的服务端 preview/replay 边界 |

标准 Agent Skills 的安全模型是 **"sandbox 隔离 + 信任 Agent"**。本项目的安全模型是 **"不信任 Agent，Server 强制执行所有安全约束"**。转为标准 Agent Skills 等于把安全控制权从 Server 交还给 Agent——在面向生产数据库的场景下，这是一个降级，不是升级。

### 关于AI辅助开发(copilot, vibe-coding)的实践经验
本项目最初由Gemini CLI创建，在v1.0之后主要使用GitHub copilot进行开发。  
在使用AI辅助开发本项目的时候，基本遵循以下经验。
1. 尽可能的遵循web和GitHub上相关的最佳实践，比如Anthropic，Google，FastMCP和Microsoft等。避免幻觉和局部最优解的产生。
2. 尽可能使AI进行反思自己的输出。
3. 在满足1，2的前提下，尽可能减少对AI的约束。用最简洁的提示和步骤完成任务，并使AI完成完整的工作流。
> 对于上下文，要尽可能的保留充分完整；对于提示和约束，要尽量减少。

这就是本项目虽然保留了最初的GEMINI.md，但仅作为记录使用，并且也未增加AGENTS.md的原因。但SKILL.md或类似的"渐进式"文档是良好的实践。本项目的相关文档 [REFACTORING_LOG_ZH.md](REFACTORING_LOG_ZH.md) 和 [PROMPT_ENGINEERING_BEST_PRACTICES.md](docs/guides/PROMPT_ENGINEERING_BEST_PRACTICES.md) 体现了这一实践。

### 风险和局限
在编写本项目的实践中，使用了大量的AI辅助开发。尽管已经尽可能的review代码和进行测试，并添加了一系列安全设置。但精力有限，无法覆盖全部情况，尤其是考虑到有LLM参与其中的情况。  
**因此，不要在未经测试的情况下直接接入生产环境或与Agent搭配。这可能会导致意想不到的后果！**
贸然接入未经测试的Agent可能会导致 **不稳定、死循环、Token爆炸、巨量查询** 或其它未验证的负面影响。  
在近几次更新中，本项目进行了多次的效率优化，主要聚焦于减少不必要的工具调用次数和提升速度。并已经进行了一定的测试。但因为LLM(Agents)的随机性，在实际使用时，仍可能出现不必要的工具调用情况，尽管概率较小。  

### 已知问题和不足
- **MCP 边界严格按 schema 校验工具输入**：server 已启用 FastMCP `strict_input_validation`，因此 boolean 参数的 `"false"` 或 integer 参数的 `"10"` 会被拒绝，不会自动转换。省略可选参数仍采用声明的默认值。Python 直接调用不经过 MCP 校验；需要契约一致的关键直调参数由 handler 做对应检查。
- **契约升级后必须刷新工具注册**：重启 MCP server 与 IDE Host 重新获取 `tools/list` 是两个独立步骤。工具名、描述、schema 或默认值改变后，应重新连接 MCP 或重载 Host 窗口，并在 Agent 行为实验前从同一 Host 核对当前 schema。
- **行数相关字段可能不精确**：`list_tables()` / `describe_table()` / `get_full_schema()` 和 `get_table_summary(exact_count=false)` 返回的 `row_count` 属于统计估计值：
  - **MySQL**：来自 `INFORMATION_SCHEMA.TABLES.TABLE_ROWS`（InnoDB 可能有明显偏差或滞后）
  - **SQLite**：来自 `sqlite_stat1`（如果已运行 ANALYZE）或最多 10,000 行的有界采样；如果达到采样上限，则该值是下界估算，除非已有统计信息
  - adapter 无法安全提供估计时，单个 `row_count` 可以是 `null`；`null` 表示未知，不表示空表。此时单表工具也会返回 `row_count_approximate=null` 和 `is_large=null`，不会把该表归类为小表。这包括名称超出生成 metadata SQL 所用保守语法的 SQLite 表，以及在 discovery 与有界采样之间被删除的表。
  - 仅建议用于“量级判断/是否加 LIMIT/是否大表”等策略，不应当作精确计数。
  - 如需精确行数，请使用 `SELECT COUNT(*) ...`，或启用 `tools.table_summary=true` 后使用 `get_table_summary(exact_count=True)`（注意大表可能较慢）。

- **通过截断和投影避免 Token 爆炸**：`query()`、Query Skill 和 `sample()` 共用 `limits.result_rows` / `limits.result_chars`，`list_tables()` 使用 `limits.overview_tables`，`get_full_schema()` 使用 `limits.schema_tables`，因此返回的行或表可能不是全量。`limits.result_chars` 不限制列／索引等 Schema 描述。全局解释优先使用 `get_full_schema(detail_level="compact")`，仅在需要某张表的详情时调用 `describe_table()`。`query()` 截断不等于限制数据库执行量或 Python 侧获取量；请在 SQL 中显式使用 `WHERE`、`LIMIT`、`ORDER BY` 来限制工作量并稳定结果顺序。

- **部分“总数”字段是“可见范围”语义**：例如 `total_tables` 表示 allowlist 过滤后、响应截断前的可见表数量，并非数据库物理总表数；`returned_table_count` 才是截断后实际返回的数量。

读取结果要求输出列标签唯一；重复时返回 `duplicate_result_columns` 和唯一 `AS` 提示，不静默丢值。二进制统一表示为 `{"$type":"binary","encoding":"base64","data":"AP8="}`，包括恰好可解码为 UTF-8 的 BLOB；非有限数值表示为 `{"$type":"float","value":"Infinity"}`（也支持 `-Infinity`／`NaN`）。其他不支持值返回 `result_encoding_failed`。先编码再按紧凑 JSON 字符数计算数据限额；首行过大时可返回零行，并以 `truncated=true`、原因及缩小列投影提示说明，不等于数据库无数据。`result_chars` 为 0（关闭）或至少 2；不承诺整个 MCP 帧或模型 token 上限。`sample()` 仍最多请求 20 行。

### 使用本项目的最佳实践

**只有拒绝回执时，告诉用户尚未取得报表结果。** 成功读取的报表可能返回零行，也可能统计到订单但金额全为 NULL。用户要求指定报表时，调用方应使用该报表。用户允许替代时，先核对连接、数据范围、期间、批次和计算口径，再使用另一个独立获准的查询或注册 Query Skill。取得完整结果后注明来源，已确认的误拒继续跟踪。服务逐次核验授权，调用方负责遵守用户指定的业务路径。[报表兜底与验收准则](docs/guides/MCP_AGENT_BEHAVIOR_VALIDATION_ZH.md#report-recovery-evidence) · [复跑合成任务与核对 Agent 的最终答复](docs/guides/MCP_AGENT_BEHAVIOR_VALIDATION_ZH.md#agent-eval)

- **推荐首先接入VS Code的GitHub Copilot进行试用。** VS Code中的GitHub Copilot是一个成熟的AI Agent工具，你可以按当前账户可用模型和额度，在测试数据库中进行使用，并控制额外请求费用。
- **在GitHub Copilot中使用的另一个好处是：可以赋予Copilot这种辅助编码AI进入数据库的能力，** 使其了解目标数据库的结构和数据分布。这在编写程序时可以提供更好的开发辅助和建议。
- **明确要回答的业务问题。** 给出连接、期间和统计口径。必须使用某份已注册报表时，请点名该报表并要求注明来源。已取得完整结果时直接整理答复。仍有缺项时，先确认是否能在现有权限下补齐。
- 在 GitHub Copilot 中选择已启用服务下的工具。生成片段的服务名默认为 `sql-safety`，下文手写示例用 `sql-safety-executor-mcp`。

    ![tools](readme_pic/tools.png)
- **（以GitHub Copilot为例）善用Agent提供的“todo”工具**，这样可以让AI帮助计划查询步骤，提升性能和效率。

    ![todo](readme_pic/todo.png)
- 在最近的几次修改中（截至2026.1.7），进行了多次的安全优化，比如大数据量下的截断，特殊关键词的使用（比如union），表的白名单设置，针对不同配置的动态提示词等。但是 **更高的安全意味着更低的性能、效率和更高的消耗（比如更多的请求参数和Token消耗），因此请酌情配置安全性设置。**
- 实际上，Claude Code、Codex、Gemini CLI这样的AI客户端也与GitHub Copilot类似，但是 **应注意AI调用可能产生大量Token的费用问题。** 此前的测试（包括能力测试）主要集中在 GitHub Copilot；v3.8 的参考 Client、实际 Codex 与尚未完成的 Copilot 验收分别记录在[验收文档](docs/validation/v3.8/V3_8_VALIDATION_ZH.md)。

## 快速开始

<a id="sqlite-quickstart"></a>

### 安装包自带的只读月报

已安装 3.9.0b1 时，在有写入权限的目录运行以下命令。请使用新的目录名。终端命令是 `sql-safety-executor`，也可以用包名 `llm-sql-safety-executor-mcp`。

**任一步失败就停。** 如果 `my-demo` 已存在，换个新名字并同步修改下列路径，避免把原有数据库接入客户端。PowerShell 7 以前请去掉每行末尾的 `&&`，逐条运行，确认 `$LASTEXITCODE` 为 0 才继续。

```sh
sql-safety-executor doctor sqlite &&
sql-safety-executor init demo --dir my-demo &&
sql-safety-executor doctor demo --dir my-demo &&
sql-safety-executor config host --config my-demo/server.toml --format codex
```

临时客户端应取得一月 5 笔订单、总收入 1,709.93 和二月空集。最后一条只打印配置。VS Code 改用 `--format vscode`。接入后在实际客户端重新核对月报。[三种安装路径、接入已有库及常见错误](docs/guides/FIRST_USE_ZH.md) · [可选安装助手](agent-skills/setup-sql-safety-executor/SKILL.md)

### 试用源码中的 SQLite 示例

已安装本版时，用准备交给 Host 的 Python 运行 `python -m sql_safety_executor doctor sqlite`。它显示解释器路径和 SQLite 版本，不加载配置，也不打开数据库文件。全文报表可加 `--require-module fts5`。**仅使用 MySQL 时可跳过这项检查。**

下面是独立的仓库示例，使用 `config/examples/sqlite` 与 `sample_data/demo.db`，关闭了 Skills。`list_tables` 只列出 `orders` 和 `products`。允许名单还列了 `users`，这个文件里没有该表。请使用同版本源码。已有库可用 `init sqlite` 或 `init mysql` 生成配置。

首次安装或系统 SQLite 过旧时，请先安装 [uv](https://docs.astral.sh/uv/getting-started/installation/)，从项目根目录执行下方命令。用新的 `.venv-mcp` 目录保留现有 `.venv`。首次联网下载受管 Python 和运行依赖，无需开发工具。

**Linux / macOS**

```bash
uv python install --no-bin 3.12.14
UV_PROJECT_ENVIRONMENT=.venv-mcp uv sync --frozen --managed-python --python 3.12.14 --no-dev --no-editable
.venv-mcp/bin/python -m sql_safety_executor doctor sqlite
.venv-mcp/bin/python -m sql_safety_executor config check --config config/examples/sqlite/server.toml
```

**Windows**（新开 PowerShell 会话）

```powershell
uv python install --no-bin --no-registry 3.12.14
$env:UV_PROJECT_ENVIRONMENT = ".venv-mcp"
uv sync --frozen --managed-python --python 3.12.14 --no-dev --no-editable
.\.venv-mcp\Scripts\python.exe -m sql_safety_executor doctor sqlite
.\.venv-mcp\Scripts\python.exe -m sql_safety_executor config check --config config/examples/sqlite/server.toml
```

逐条确认命令成功。本次实测的 Linux x86_64 和 Windows x64 受管 CPython 3.12.14 均加载 SQLite 3.53.1，其他构建可能不同。`config check` 离线检查 TOML 和密钥引用。配置 [VS Code](#vscode-stdio) 或[其他 Host](#配置-mcp-客户端) 时，请保留 `doctor` 显示的虚拟环境解释器路径。

若版本号未变但源码已更新，给上面的同步命令追加 `--reinstall-package llm-sql-safety-executor-mcp`，再重启服务。[uv 缓存机制](https://docs.astral.sh/uv/concepts/cache/) · [pip 和离线部署](docs/guides/CONFIGURATION_ZH.md#sqlite-runtime-minimum)

<a id="vscode-stdio"></a>

### 使用 VS Code 快速调用 MCP 服务

**已生成月报的用户**请保留 `sql-safety-executor config host --config my-demo/server.toml --format vscode` 打印的条目，按[客户端接入步骤](docs/guides/FIRST_USE_ZH.md#host)允许发现和调用报表（`list_skills`、`execute_query_skill`）。下方手写 JSON 指向源码中的 `config/examples/sqlite`。两处连接名都叫 `demo`，只有 `init demo` 生成的示例注册了月报。

VS Code 中的 GitHub Copilot Chat 可以调用本项目的 SQL 工具。首次配置 Copilot harness 时，使用下方图形向导并选择 Copilot 配置位置。手写 JSON 示例适用于编辑器管理的 Local 会话。交互 Viewer 的验证步骤见 [MCP Apps 真实宿主验收](docs/guides/MCP_APPS_HOST_ACCEPTANCE_ZH.md)。

#### 1. 准备工作
*   先按[SQLite 示例](#sqlite-quickstart)完成安装，或使用已安装服务包的 Python 3.12+ 环境和自己的[配置](#配置)。
*   VS Code 1.116 及以后使用内置 **GitHub Copilot Chat**；较早且仍受支持的版本可能需要安装相匹配的独立扩展，见[官方变更说明](https://code.visualstudio.com/updates/v1_116#_github-copilot-is-now-builtin)。

#### 2. 编辑器管理的 Local 配置文件
在项目根目录打开或新建 `.vscode/mcp.json`。

#### 3. 填写配置 (关键步骤)
新文件可采用以下示例。已有文件只需将 `sql-safety-executor-mcp` 条目合并到 `servers` 中。请将**两处绝对路径**换成 Host 启动服务进程所在系统的实际路径。

```json
{
  "servers": {
    "sql-safety-executor-mcp": {
      "type": "stdio",
      "command": "/absolute/path/to/project/.venv-mcp/bin/python",
      "args": [
        "-m",
        "sql_safety_executor",
        "serve",
        "--config",
        "/absolute/path/to/project/config/examples/sqlite/server.toml"
      ]
    }
  }
}
```

**配置详解：**
*   `command` 填写已检查的 Python 绝对路径。Windows 可使用 `C:/project/.venv-mcp/Scripts/python.exe`。
*   `args` 将 `-m sql_safety_executor serve --config` 拆成四个参数，最后加主 TOML 绝对路径。实际部署改用自己的 `server.toml`。
*   TOML 内部路径相对于声明文件解析。服务不会加载 `.env`。
*   VS Code `.vscode/mcp.json` 使用顶层 `servers`。Copilot 原生配置使用顶层 `mcpServers`。见 [VS Code MCP 配置参考](https://code.visualstudio.com/docs/agents/reference/mcp-configuration)。

**也可以用以下方式在 VS Code 的图形界面中配置：（推荐）**

1. 完成 “1. 准备工作” 。
2. 打开 VS Code 命令面板 (`Ctrl+Shift+P` / `Cmd+Shift+P`)。
3. 输入并选择 `MCP: Add Server`。

    ![MCP: Add Server](readme_pic/MCP-AddServer.png)
4. 根据引导一步一步添加上面的内容（请根据实际路径修改）。

按当前会话选择配置位置。新建个人 Copilot 配置时，可在向导提供的选项中选择 **Global → Copilot Global**。请核对实际保存位置和 command/args。原截图展示编辑器管理的配置流程。[VS Code 图形向导](https://code.visualstudio.com/docs/agent-customization/mcp-servers)

#### 4. 验证与使用
1.  重启 VS Code，或使用 VS Code 命令面板重新加载窗口。
2.  打开 GitHub Copilot Chat ，确保处于Plan或Agent模式。
3.  点击输入框下方，模型选择框旁边的 **工具图标**。
4.  找到刚配置的服务，勾选本次示例所需的 `list_tables` 和 `query`。

    ![Add tools](readme_pic/Addtools.png)
5.  在对话中请 Agent 列出 `demo` 的所有表。

    ![ask](readme_pic/ask.png)
6. 之后可以看到 MCP 工具被调用。

    ![answer](readme_pic/answer.png)

要用仓库中的 SQLite 示例核对实际服务进程，请 Host 在 `demo` 上调用 `query` 执行 `SELECT sqlite_version() AS runtime, COUNT(*) AS n FROM orders`。对照 `doctor` 的版本，并确认订单数为 5。

注意：先使用可丢弃测试库，并按当前账户可用模型和额度选择。用户提供的 Copilot 试验在表单出现前被 MCP 2026-07-28 协议门槛拒绝，交互 MRTR 仍未验收；工具可见不等于支持 MRTR，见[验收记录](docs/validation/v3.8/V3_8_VALIDATION_ZH.md)。

#### 常见问题
*   **找不到工具？** 检查 `Output` (输出) 面板，切换到 "GitHub Copilot" 查看是否有报错。
*   **路径错误**：Windows 用户请注意 JSON 中的反斜杠转义 (例如 `C:\\Users\\...`)。

### MCP 服务用法

以下命令可独立执行。Windows 将 `.venv-mcp/bin/python` 替换为 `.\.venv-mcp\Scripts\python.exe`。开发者运行[测试](#测试)前，另在开发环境中安装 `dev` 依赖组。

```bash
# 通过应用查询内置示例库
.venv-mcp/bin/python scripts/query.py --config config/examples/sqlite/server.toml 'SELECT COUNT(*) AS n FROM orders'

# 启动新的 stdio 进程检查协议和工具，不探测数据库连接
.venv-mcp/bin/python scripts/inspect_mcp.py --config config/examples/sqlite/server.toml

# 仅需手动启动时使用，stdio 服务会等待客户端发起请求
.venv-mcp/bin/python -m sql_safety_executor serve --config config/examples/sqlite/server.toml
```

### AutoGen 多 Agent 示例

AutoGen 示例保留多 Agent 团队（PlanningAgent、SQLExecutorAgent、AnalystAgent）的用法，依赖改为独立环境。模型凭据须显式导出，不加载 `.env`。

```bash
python3 -m venv .venv-autogen
.venv-autogen/bin/pip install -r examples/autogen/requirements.txt
.venv-autogen/bin/python -m examples.autogen.autogen_sql_agent_new \
  --server-python /absolute/path/to/project/.venv-mcp/bin/python \
  --config /absolute/path/to/project/config/examples/sqlite/server.toml \
  "List all tables and describe their structure"
```

[示例说明](examples/autogen/README.md)记录环境隔离与验证范围；当前未宣称 AutoGen/模型实测兼容。

### 配置 MCP 客户端

以下示例适用于要求顶层 `mcpServers` 的客户端。[VS Code 的 `.vscode/mcp.json`](#vscode-stdio) 使用 `servers`。Codex 请参见 [TOML 示例](docs/guides/CONFIGURATION_ZH.md#host-stdio)。

```json
{
  "mcpServers": {
    "sql-safety-executor-mcp": {
      "type": "stdio",
      "command": "/absolute/path/to/project/.venv-mcp/bin/python",
      "args": [
        "-m",
        "sql_safety_executor",
        "serve",
        "--config",
        "/absolute/path/to/project/config/examples/sqlite/server.toml"
      ]
    }
  }
}
```

- 将 `command` 换成[运行库检查](#sqlite-quickstart)显示的虚拟环境解释器绝对路径。Windows 示例为 `C:/project/.venv-mcp/Scripts/python.exe`。
- 最后一个参数填示例或部署用 `server.toml` 的绝对路径。Host 进程要能读取配置引用的文件及所需环境变量。
- 保存后重新连接，在 Host 中调用 `list_connections`。采用示例库时，可[核对 5 行订单](#vscode-stdio)来验证实际进程。

## 配置

**首次配置只读连接**时，可以为 `init sqlite` 或 `init mysql` 加上 `--single-file`，直接编辑一份 TOML。也可以运行 `sql-safety-executor config wizard --output setup.html`，在本地浏览器填写表单。保存后运行 `sql-safety-executor config check --config server.toml`。[单文件、离线表单与变更审核](docs/guides/WORKSPACE_ZH.md)共用同一套配置加载和校验逻辑。

已有分文件配置可继续使用。普通读者无需启动管理服务。可选的独立 stdio 管理服务能为专用工作区提交限定设置或 SELECT 报表提案，由本地维护者逐项审核批准。发布后的快照在读服务下次启动时生效。


v3.8 将原 `.env` 配置拆为三份 TOML。旧文件保留作迁移参考，服务不再自动加载它，也不再读取 `DB_*` / `SKILLS_*` 作为配置覆盖。每份文件声明 `schema_version = 1`；未知字段、错误类型、负数限额和越界令牌配置会在启动时拒绝。

| 文件 | 配置内容 |
|---|---|
| `server.toml` | 子文件引用、默认连接、Apps、工具、输出限额、公共超时、日志与遥测 |
| `connections.toml` | 每个连接的类型、目标、密钥、读取策略、连接级写入授权与 MySQL 空闲回收 |
| `skills.toml` | Skills 目录、发现/就绪、全局写入准入、预览令牌、MRTR 与审计 |

仓库提供可整组复制的配置模板。生效项可运行内置的只读 SQLite demo，注释覆盖可选字段、默认值和填写规则。参见[复制与路径说明](config/examples/README_ZH.md#查阅和复制完整参考模板)，取用 [server 模板](config/examples/reference/server.toml)、[connections 模板](config/examples/reference/connections.toml)和 [Skills 模板](config/examples/reference/skills.toml)。

在仓库根目录可用以下命令校验示例。复制后改传新位置的 `server.toml`。

```bash
.venv-mcp/bin/python -m sql_safety_executor config check --config config/examples/reference/server.toml
```

以下配置片段假设三份文件放在仓库 `config/` 下。同一文件的片段应合并，每个表头只定义一次。复制其它目录中的模板时，务必同步调整相对路径。

主文件 `config/server.toml`：
```toml
schema_version = 1
[files]
connections = "connections.toml"
skills = "skills.toml"
[server]
default_connection = "trade_analysis_mysql"
tool_timeout_seconds = 120
```

`files.connections` 和 `server.default_connection` 必填；默认连接必须存在。省略 `files.skills` 即关闭 Skills。显式引用的文件缺失或错误会报错，不静默忽略。

### 数据库类型选择

每个 `connections.<id>` 都显式设置 `type = "mysql"` 或 `type = "sqlite"`，并仅声明对应后端。数据库身份与凭据不从默认连接继承。

### MySQL 配置（type = "mysql"）

可选 `mysql.port` 指定端口。`mysql.tls_ca` 选择受信任的 PEM 文件，要求 PyMySQL ≥ 1.2 并验证证书链和主机名。省略时沿用驱动默认行为。[配置示例](docs/guides/FIRST_USE_ZH.md#mysql)

在 `config/connections.toml` 中填写：
```toml
schema_version = 1
[connections.trade_analysis_mysql]
type = "mysql"
[connections.trade_analysis_mysql.mysql]
host = "your_database_host"
user = "your_database_user"
database = "your_database_name"
password = { file = "secrets/mysql.password" }
[connections.trade_analysis_mysql.read]
mode = "allowlist"
tables = ["products", "orders", "customers"]
allow_union = false
```

密码可使用 `{file="secrets/mysql.password"}`、`{env="MYSQL_PASSWORD"}` 或 `{value="..."}` 三选一。环境来源仅在明确引用时读取，不会加载 `.env`。密钥来源失败不回退；文件采用 UTF-8、最多 64 KiB，空密码拒绝，空格和末尾换行均属于内容。实际密钥文件中不要添加注释或引号。

### SQLite 配置（type = "sqlite"）

在同一个 `connections.toml` 中增加：
```toml
[connections.analytics_demo_sqlite]
type = "sqlite"
[connections.analytics_demo_sqlite.sqlite]
path = "../sample_data/demo.db"
progress_handler_interval = 100
[connections.analytics_demo_sqlite.read]
mode = "allowlist"
tables = ["orders"]
allow_union = false
[connections.analytics_demo_sqlite.timeouts]
query_seconds = 30
```

> `sample_data/demo.db` 是仓库自带测试库。`:memory:` 创建初始为空的内存库，重启即丢失。`progress_handler_interval` 是检查超时的 SQLite 虚拟机指令间隔，越小检查越频繁，也有更多回调开销。

### 命名连接

单连接和多连接使用同一种显式定义方式，不再有 `DB_CONNECTIONS` 功能开关或旧身份回退。工具和 Query Skills 省略 `connection_id` 时使用 `server.default_connection`；未知目标拒绝，绝不回退。只有 `check_connection(scope="all")` 明确选择所有配置目标。

推荐使用语义化连接 id，例如 `trade_analysis_mysql`、
`analytics_demo_sqlite`、`orders_primary`。裸 `mysql`/`sqlite` 虽合法，
但容易和 DB 类型混淆。示例中不使用 `default`，因为实际默认目标已由
`server.default_connection` 表示。
连接 id 是不透明的路由 alias：不要根据 alias 名称或后缀推断 `db_type`。
应使用配置的 `connections.<id>.type`，或 `list_connections()` 返回的结构化
`db_type` 字段；也不要从 alias 推断业务用途或角色。已确定目标须来自用户明确
选择、适用于本请求的可信应用绑定，或用户仅指定数据库类型时唯一的结构化
`db_type` 匹配。模型猜测、别名名称、默认标记、一次连接成功，都不能证明用户
选定了某个用途的目标。

用途/角色尚无已确定目标、指代不明、类型无唯一匹配或范围限制无法协调时，可按需调用
`list_connections()` 展示候选项，然后请用户选择或澄清，**等待答复**。
在此之前，不为该未确定目标的请求查看结构、查询、发现/执行 Skill 或运行
连接诊断。已知候选项无需重复列出。这条规则优先于“先查结构/数据”的
工作流建议；没有目标线索的普通请求仍保留原有默认路由。
这是 Agent 行为指引；服务器不会验证聊天上下文或强制用户选库。需要确定性的
目标限制时，应由可信应用/Host 校验，数据库现有策略继续独立生效。
对要求硬性限制每次请求目标的部署，该校验是上线前置条件，必须覆盖显式别名、
单目标调用省略别名时的实际默认连接及 `check_connection(scope="all")` 的全部配置目标，见[部署验收条件](docs/guides/MCP_AGENT_BEHAVIOR_VALIDATION_ZH.md#18-限制优先级与配置解读的可复用验收)。
受信任的本地使用可明确保留已知 Agent 行为限制；当前服务器不提供这套当次授权机制。

明确禁止访问某个目标也包括禁止对它进行连接诊断。
对于明确要求的连通性诊断，如果宽泛请求又明确限制为一个已确定别名或默认库，
只检查该目标，并说明其它连接未检查。如果用户明确不接受部分检查、允许的目标
仍未确定或限制本身仍矛盾，则澄清并等待。这不授权写操作或任意选库，也不能把
单库结果说成整个环境都正常。

v3.8 的连接约定与妥协：

- 先解析目标，再做 SQL policy、schema readiness、执行、元数据、审计和遥测；工具不能传入任意 DSN。
- `read.mode` 默认为 `deny`；`allowlist` 的空名单不授权；显式 `all` 覆盖配置默认 schema，仍受其它读取规则约束。跨 schema 使用显式 allowlist；裸授权表示默认对象，也接受其默认 schema 限定写法。`tables` 只在 allowlist 下使用，不接受 `"*"`。
- UNION 还需 `allow_union=true` 与有效表范围。旧空白名单不能机械转换成同时允许全部表和 UNION。
- 写入必须通过 Skills 总开关、全局写入开关、全局连接准入、连接写入开关及连接 Skill 白名单；不再有 default-only 隐式授权。读取表范围不构成 Mutation 的通用写入范围。
- 只有 query/connect timeout 允许“内置 → 公共 → 连接”覆盖；结果限额属于服务实例。`sql_assistant` 保持连接中立，通过 `list_connections()` 查看选定目标策略。
- Skill `connection_ids` 与 `databases`、profile 和执行策略取交集；未配置的 portable 别名显示 unavailable，不创建连接，不授予权限。省略请求目标仍使用默认连接，不会自动取 Skill 列表第一项。
- 公开连接信息不暴露 DSN、host、账户、密码或 SQLite 路径。SQLite 数据库显示为 `sqlite:<connection_id>`；诊断以别名标识。

### 可选服务配置

以下片段加入 `server.toml`：
```toml
[tools]
schema = true
table_summary = false
large_table_threshold = 1000
[defaults.timeouts]
query_seconds = 30
connect_seconds = 10
[limits]
result_rows = 100
result_chars = 16000
sql_chars = 20000
schema_tables = 50
overview_tables = 100
[observability.logging]
level = "INFO"
# path = "../logs/server.log"
[observability.telemetry]
enabled = false
path = "../logs/tool_calls.jsonl"
sample_rate = 1.0
[apps]
enabled = false
```

`apps.enabled` 控制可选 MCP Apps 结果视图（默认关闭），详见 [MCP Apps 指南](docs/guides/MCP_APPS_ZH.md)。`tools.schema` 保留历史语义，只控制 `sample`；基础 metadata 工具仍注册。`table_summary` 控制可选计数工具，精确 COUNT(*) 可能扫描大表。限额中 0 表示不限额；工具超时中 0 表示禁用；数据库 query/connect 超时必须为正整数。结果截断不限制数据库扫描量或所有瞬时内存。MySQL Mutation 的 query timeout 限制行锁等待，不保证覆盖全部 DML CPU/IO 工作。

服务日志始终到 stderr，设置 `logging.path` 后同时写文件；stdout 专用于 MCP。遥测只记录脱敏调用元数据，`sample_rate` 范围为 0～1。每次调用只抽样一次，记录 `tool_call_started`／`tool_call_finished`，结果统计仅筛选结束事件。按 `(server_instance_id, call_id)` 配对；请求／会话 ID 仅保存可缺失的摘要，缺记录不证明未到达。详见[计时与关联契约](docs/validation/v3.8/V3_8_2_HOST_REQUEST_CORRELATION_2026_10_28_ZH.md)。配置、已解析密钥和共享依赖仍是快照，修改后需重启；`reload_skills()` 默认只发布 Query，显式 `skill_type="mutation"` 发布可信入口并使受影响的待确认预览失效。各实例分别发布，普通调用继续使用已加载快照。

**Skills 配置说明**：

Skills 层允许你将常用的 SQL 查询和数据变更操作封装为可复用的“技能”。默认关闭；启用后仍受目标策略约束。完整 `config/skills.toml` 示例：
```toml
schema_version = 1
[skills]
enabled = false
directory = "../skills"
[skills.discovery]
default_detail = "summary"
available_only = true
[skills.readiness]
check_schema = true
[skills.policy]
exclude_profiles = []
[skills.mutation]
enabled = false
allowed_connections = []
[skills.mutation.preview]
ttl_seconds = 300
max_entries = 10000
[skills.mutation.mrtr]
enabled = false
[skills.audit]
queries = false
path = "../logs/skill_audit.jsonl"
agent_id = "unknown"
```

| 字段（均位于 skills 下） | 默认值 | 说明 |
|---|---|---|
| `enabled` | false | 关闭时不导入业务 Skill、不注册其工具、不探测就绪 |
| `directory` | ../skills | 可指定外部可信目录；解析后的定义和源码必须位于声明目录内，Python 并非沙箱 |
| `discovery.default_detail` | summary | compact / summary / full；可被单次调用覆盖 |
| `discovery.available_only` | true | 隐藏当前目标不可执行的 Skill；false 用于目录诊断，不授予权限 |
| `readiness.check_schema` | true | 影响发现与执行；缺表或元数据不可用时 fail closed，禁用不等于已证实就绪 |
| `policy.exclude_profiles` | [] | 字符串去首尾空白、转小写并去重；空白项报错。匹配 profile 不可执行，并从默认发现面隐藏 |
| `mutation.enabled` | false | 写入总开关，还需其它四层配置条件 |
| `mutation.allowed_connections` | [] | 精确连接准入，空名单不授权；还需连接 Skill 名单 |
| `mutation.preview.ttl_seconds` | 300 | 1～86400 秒；非法值启动报错，不静默回落 |
| `mutation.preview.max_entries` | 10000 | 1～100000 条；满时拒绝签发，不驱逐有效提案 |
| `mutation.mrtr.enabled` | false | 可选托管单语句审批工具；要求 Skills 和写入均开启 |
| `audit.queries` | false | 可选查询 Skill 审计，Mutation 审计仍按既有流程尽力记录 |
| `audit.path` / `audit.agent_id` | ../logs/skill_audit.jsonl / unknown | 审计路径与来源标签；标签不是认证身份 |

读取和受管写入计划均只用现有 SQLGlot 实现。`skills.mutation.managed_plan_parser`、Python 解析器选择参数及 sqlparse 依赖已删除，无自动回退。重启前须删除显式旧字段，包括值为 `"sqlglot"` 的声明：严格配置会报错，不会静默忽略。

**Preview-token 部署边界**：

- 状态位于服务实例的有界内存 Store，preview/execute 必须留在同一 server 实例。正式 CLI 使用 stdio。
- 重启使未消费提案失效；缺记录不证明从未执行。结果不确定时先复核业务状态，不自动重试写入。
- 不支持多 worker/副本间共享批准，不提供持久完成记录、stateless fallback 或跨重启恢复。
- Python Skill 属于受信任代码；目录边界和计划校验不隔离模块导入、preview 或任意进程内副作用。

**人工批准 Host 示例（preview / MRTR）**：

`examples/manual_mutation_approval.py` 用当前 Python 启动安装后的包，要求 `--config`；`--flow preview` 为默认。它在同一 stdio Client/子进程中保留精确参数和提案，只接受截止时间内的字面值 `APPROVE`。`--flow mrtr` 需要在 Skills TOML 显式启用 MRTR、托管单语句 Skill、MCP `2026-07-28` 及 Host 表单能力。

MRTR 保存最多 64 KiB 的同一审阅快照，用框架密封状态续接；缺回答重发，不重新 preview，不延长原期限。只有有效 accept 且布尔 approve=true 才执行。拒绝/取消关闭提案；既有 preview 示例的本地拒绝不主动撤销服务端令牌，令牌仍按 TTL 过期。两条流程都不自动重试未知写入。

参考 Host 的两条流程都强制执行外层审批期限、校验展示内容未被修改，并在接受批准前复核有效期。MRTR 等待/重发遥测使用已验证的目标，拒绝/取消分别记录 `approval_declined` / `approval_cancelled`；未取得可信目标的调用保留空目标字段。SDK 在中间件前拒绝的请求可能没有遥测事件。详见[评审修复与验收](docs/validation/v3.8/V3_8_REVIEW_FIXES_2026_09_27_ZH.md)。

批准仍信任 Host，并非独立的人类身份认证。审阅及终端结果可能含业务数据；密封状态也应视为敏感。子进程仍继承调用者导出的环境，生产 Host 应按自身需要收窄环境。此行为不恢复旧 `.env` 配置通道。

原有 preview/execute 本身不弹出审批表单，由 Host 收集决定；拥有工具权限的 Agent 可以自行携带预览令牌提交 `confirm=true`。MRTR 通过协议请求表单并验证批准响应，但自动化 Host 也能提交该响应。启用 MRTR 仍保留旧 Mutation 工具，不是全局强制人工批准开关。两者均不能独立保证 Agent 无法自我批准，详见[审批边界对比](docs/security/V3_8_SECURITY.md#where-approval-is-enforced)及 DRR-2026-050。

**隐私与日志运维说明**：

- Skill audit params 只做长度截断，不按 key/value 脱敏。请把 Skill 参数视为业务审计数据，不要把 secret、token、凭据或敏感个人数据作为 Skill 参数传入。
- 开启 mutation skills 后，mutation audit 会自动尝试记录，但审计写入失败不会阻断操作；query skill audit 仍保持 opt-in（`skills.audit.queries=false` 默认关闭），避免意外记录读查询参数。v3.5 审计条目可包含安全别名 `connection_id` 和实际 `db_type`，仍不包含 DSN、host、密码、SQLite 文件路径、SQL 文本或返回行。
- 静态参数无效时可能直接返回工具错误，尚无审计回执。动态校验拒绝会尝试记录审计。分别核对回执元数据中的 `audit_logged` 和业务结果。受管确认不执行动态 Skill 校验。
- 执行后的通知或响应准备失败时，备用回执可返回 `success=false`，同时保留原有事务证据。已确认提交的受管写入保留 `execution_outcome=committed`，命令式执行保留 `unknown`。已有成功审计仍然有效。响应完全丢失时，客户端只能判为未知。已消费令牌不会恢复，后续操作前请先核实业务状态。
- 进程本地 preview-token store 支持本项目的 stdio 部署；自定义 transport 嵌入仍限于受信任单进程边界；多用户认证 HTTP、跨 worker/跨副本 mutation 不属于当前设计，且绝不回退到 stateless token acceptance。
- `skills.audit.path`、`observability.telemetry.path` 和 `observability.logging.path` 都是本地文件。生产环境应放在可信存储上，限制文件权限，并使用外部轮转/保留机制，例如 `logrotate`、平台日志、cron cleanup 或托管日志 sink。常见起点是按天或按大小轮转、压缩，并根据合规需求保留 14-90 天。

**典型配置场景**：

以下是修改对应字段的场景提示，不要把所有场景重复追加到同一 TOML 表中。

| 场景 | 配置调整 |
|---|---|
| 只读查询 Skills | `skills.enabled=true`，`skills.mutation.enabled=false`，并授权连接读取范围 |
| 查询及写入 Skills | 两个开关设 true，填写 `skills.mutation.allowed_connections`，并设置下方连接授权 |
| 自定义目录与审计 | 修改 `skills.directory`、`skills.audit.path`、`skills.audit.agent_id` |
| 完整目录审查 | `skills.discovery.available_only=false`，或单次调用传 available_only=false |
| 跳过实时 schema 检查 | `skills.readiness.check_schema=false`；需要完全离线检查配置时使用 CLI check/explain |
| 排除 demo | `skills.policy.exclude_profiles=["demo"]`，同时影响发现与执行 |
| 审计 Query Skills | `skills.audit.queries=true`，可能记录业务参数，不记录结果行 |
| 托管 MRTR | 写入授权完整后再设 `skills.mutation.mrtr.enabled=true`，核验实际 Host 能力 |

请保持 `analytics_demo_sqlite` 只读，它指向仓库自带的 `sample_data/demo.db`。[写入示例](config/examples/mutation/connections.toml)另用 `demo_write` 连接到 `local_data/mutation-demo.db`，只允许 `sample-update-order-status`。如需试用重置 Skill，请在私有配置副本中，显式将 `sample-reset-order-to-pending` 加入该测试连接的写入名单。

**Demo Skills schema**：

仓库中的销售报告、订单状态变更和重置 Skill 均为 demo profile，依赖兼容的 orders 表。运行 [SQLite 写入示例](config/examples/README_ZH.md#受控写入示例)时，请准备可丢弃的测试库，并填写私有参数文件的实际路径。批准后会真实修改该库。

```bash
.venv-mcp/bin/python scripts/setup_sqlite_demo.py --output local_data/mutation-demo.db
.venv-mcp/bin/python -m examples.manual_mutation_approval \
  --config config/examples/mutation/server.toml --flow preview \
  --skill sample-update-order-status --connection-id demo_write --params-file /path/params.json
```

SQLite 初始化拒绝覆盖已有文件。公开[写入模板](config/examples/mutation/server.toml)默认关闭 MRTR。

另需准备 MySQL 测试库时，先将下面的配置路径和别名换成独立的可丢弃目标。初始化脚本遇到现存 orders 表时，需显式选择 `--drop-existing` 或 `--seed-existing` 才会修改。

```bash
.venv-mcp/bin/python scripts/setup_demo_db.py --config /path/server.toml --connection-id mysql_demo
```

额外保护包括 `strict_input_validation=True`、`mask_error_details=True`、工具超时和自由 SQL 长度限额；显式安全校验错误仍向调用者提供可操作的原因。

### MCP 客户端集成

公共模板见 [mcp_config.json](mcp_config.json)。本地可采用 `config/*.toml`、`config/secrets/` 和 `mcp_config.local.json`，均被 Git 忽略；不要提交真实凭据。完整逐字段迁移、默认值、SDK 导入表和切换/回退步骤见 [配置指南](docs/guides/CONFIGURATION_ZH.md)。先检查 TOML、停止旧进程，再使用新依赖与入口启动；回退也须同步恢复代码、依赖和配置。

## 更新日志

### v3.9.0b1 预览 · 配置与报表交付

- 新连接可以使用[单文件配置或离线表单](docs/guides/WORKSPACE_ZH.md)，也可试用经独立审核的工作区。原部署无需转换。
- 月报示例说明退款、金额缺失及空月的含义。见 [Agent 如何选择和交付报表](docs/guides/AGENT_BENCHMARK_ZH.md)。
- 为 query 和 Query Skill 设置 `limits.read_batch_rows` 为 1–4096 可分批取数。默认值 0 保留原行为。仍读取并统计所有行，请用 SQL 限定范围，并设置有限的返回上限。

### v3.9.0a1 只读首用、显式发布控制和诊断

[首次使用](docs/guides/FIRST_USE_ZH.md) · [本地草稿](docs/guides/QUERY_SKILL_DRAFT_ZH.md) · [Agent 评测](docs/guides/AGENT_BENCHMARK_ZH.md) · [版本说明](docs/releases/RELEASE_NOTES_v3_9.md)

### v3.8.2 方言语义与执行检查（2026 年 10 月 16 日）

11月5～6日补修：区分范围拒绝及恢复方向，两个演示采用显式受控读取，无统计SQLite估算分批；源码／Skill变更触发实库门槛。见[行为、实测成本及验收边界](docs/validation/v3.8/V3_8_2_SCOPE_READ_PERFORMANCE_2026_11_05_ZH.md)。

本轮Agent指导围绕四项目标更新：

- [结果解释] 明确取回／返回／截断行数、单位来源及预览期限。最新自然期限／状态任务完整5/6，仍保留一次无依据的日期有效性判断。
- [探索效率] 衔接请求提案与实际预览，保留有效结构探索。重复定义研究仅给出有界展示字符空间，尚无实测token或速度收益。
- [状态解释] 保留写入结果声明，区分预览取消与当前核验，明确演示终态来源。最新状态／动作6/6，不代表普遍弱提示可靠性。
- [耗时定位] 识别一项Host审批审核超时，内部根因及旧长等待仍开放。

详见[按目标组织的重构日志](REFACTORING_LOG_ZH.md)、[发布摘要](docs/releases/RELEASE_NOTES_v3_8.md)及[逐批证据索引](docs/README_ZH.md)。上述有界结果不能推导整体模型、token或耗时改善。

读取和受管写入计划现均只用 SQLGlot。受管计划在发现、预览及消费一次性令牌后仍按实际目标方言／会话复验；保留原 SQL／绑定、独立读取与写入准入、批准、SQLite authorizer 及事务结果。解析成功不证明数据库语义或授权正确。[10 月 20 日迁移报告](docs/validation/v3.8/V3_8_2_MANAGED_PARSER_2026_10_20_ZH.md)保留当时观察期的历史身份，不代表当前配置。

受管分类现按原 SQL、完整目标上下文和声明绑定名集合，在每个服务实例中复用最多 128 项不可变结果；schema readiness 不再重复运行执行策略。实际目标语义、授权、参数值及一次性令牌仍逐次核验，见[范围与成本](docs/validation/v3.8/V3_8_2_MANAGED_CLASSIFICATION_REUSE_2026_10_20_ZH.md)。

现支持 SQLite 注释语义、MySQL 执行计划 hint 子集，以及按实际 HIGH_NOT_PRECEDENCE 解释 NOT／!；保留原 SQL、会话约定、授权与批准。SET_VAR、资源／超时提示和未知 hint 形式仍不支持，见[范围与验证](docs/validation/v3.8/V3_8_2_DIALECT_COMMENTS_NOT_2026_10_20_ZH.md)。

单句读取现保留终止分号后的普通注释；受管计划共享执行侧的字面量感知绑定识别，并复验实际目标。Query Skill 启动首个候选通过即停止，MySQL 全库 schema 仅批读已授权并返回的表的列。无新增 Agent 步骤或开关，见[补修、成本及分析复用研究](docs/validation/v3.8/V3_8_2_READ_PLAN_REPAIR_2026_10_20_ZH.md)。

10 月 20 日 FTS 补修在执行前检查可达内容视图的受限函数，并恢复已显式授权的限定 FTS 调用。完整视图定义检查会保守拒绝未使用的受限表达式；见[范围及验收](docs/validation/v3.8/V3_8_2_FTS_FOLLOWUPS_2026_10_20_ZH.md)。

10 月 20 日元数据优化仅为授权、截断后实际返回的表补行数估算，批量读取 SQLite 统计，并跳过无冒号 SQL 的传输分词。缺少统计时仍走受控限量读取，不改变 grant、Agent 必需步骤或默认行数契约；决定、成本及验收状态见[优化记录](docs/validation/v3.8/V3_8_2_METADATA_OPTIMIZATION_2026_10_20_ZH.md)。

10 月 19 日补修派生表视图、已知 JSON 表函数及受控 FTS5 读取，统一默认对象身份和 all 范围，拒绝执行型锁读并改善诊断／元数据复用。SQLite authorizer 保持启用，不提供 TOML 绕过开关。最终安装、重启和完整 Agent 状态单列于[补修记录](docs/validation/v3.8/V3_8_2_READ_CAPABILITIES_2026_10_19_ZH.md)，下方旧计数保留各自源码归属。

共享 SQLGlot 分析保留 schema/name、引用、作用域及原 SQL；新增 `read.relations` 与 Skill `relations`，可声明单个含点名称。MySQL 每个物理连接初始化完整 SQL 模式约定；SQLite 在连接独占、关闭语句缓存的条件下检查实际编译操作和视图来源。readiness 仍只核验默认 schema，视图授权不授予直接底表访问。见[设计与限制](docs/architecture/V3_8_2_SQL_SEMANTICS_ZH.md)和[本版本验收](docs/validation/v3.8/V3_8_2_VALIDATION_2026_10_16_ZH.md)。10 月 17 日补齐视图采样／计数／估算读取边界，恢复 SQLite 非执行型 DML／REPLACE 计划。后续触发器／WITH REPLACE／UPDATE OR 补修回归 **2067 passed／4 skipped**，类型／提示契约通过；最终安装包及重启后原生 42/42 核验见[计划后续报告](docs/validation/v3.8/V3_8_2_EXPLAIN_FOLLOWUP_2026_10_17_ZH.md)。前批安装包两协议、MySQL 及原生 28/28 保留[当时源码范围](docs/validation/v3.8/V3_8_2_READ_BOUNDARIES_2026_10_17_ZH.md)。前批 Host／Luna 失败、评分限制和成本测量保留各自源码归属。

后续局部 CTE 补修新增 129 项回归（**2196 passed／4 skipped**）及 340 次安装 stdio，覆盖 WHEN、纯 SELECT 触发器和触发器重复局部名。重启后限定验收 57 项通过，旧 42/42 保留前批源码范围；探索预期偏差、外层重复 CTE 既有限制、成本及覆盖范围见[CTE 补充报告](docs/validation/v3.8/V3_8_2_TRIGGER_CTE_2026_10_17_ZH.md)。

相邻复查的触发器 WHEN 边界已补修：**2275 passed／4 skipped**、394 次安装定点调用通过；Host 缓存目录／就绪客户端的诊断与已验证恢复办法另列，原业务 2/3 不改写。维护者重启后原生限定核验 57/57 通过，另三次完整双轮 Luna 销售任务最终 3/3 通过，保留一次初稿形态拒绝与恢复；见[WHEN 修复报告](docs/validation/v3.8/V3_8_2_TRIGGER_WHEN_2026_10_17_ZH.md)。

SQLite IS／IS NOT 与 LIKE ESCAPE 操作数现保留 COLLATE 结合位置及参数绑定；源码／安装验证及维护者重启后的 25/25 项限定原生复验通过。见[操作数补修](docs/validation/v3.8/V3_8_2_COLLATE_REPAIR_2026_10_18_ZH.md)。

SQLite 完整 ISNULL／NOTNULL／NOT NULL、IN／NOT IN 判断现保留后缀 COLLATE 及算术／拼接续接。最终 **2565 passed／四项跳过**、524 次安装定点调用通过；维护者重启后 71/71 项限定原生复验也通过。见[完整判断补修与限制](docs/validation/v3.8/V3_8_2_PREDICATE_COLLATE_REPAIR_2026_10_18_ZH.md)。

### v3.8.1 复核修正与完整任务验收（2026 年 10 月）

- 读取、Skill readiness 与元数据共用有范围的关系身份；保留上下文表名及 Unicode 身份，按标准引用识别既有 PRAGMA／账户／文件调用限制。
- CTE 查询体继续检查保留函数，声明名称与列列表按标识符处理。
- 共享 CTE 结构分析支持上下文／Unicode 名称、带引号列列表、普通注释与 SQLite 物化提示；读取策略、Skill 依赖及 readiness 对齐，无法确定的形态仍提供读取恢复提示。
- 分日期变更与决定见[重构日志](REFACTORING_LOG_ZH.md)；详细测试、完整 Agent 任务与限制见[验收索引](docs/README_ZH.md#发布与验收)及[发布说明](docs/releases/RELEASE_NOTES_v3_8.md)。

### v3.8.1 Skill 拒绝后的恢复线索（2026年10月1日）

- `execute_mutation_skill` 遇到 `validation_failed` 时，可返回 `related_available_skills`：在同一连接上当前可执行、且被声明为关联的写入 Skill 名称。它只是线索，不含建议、授权或批准；替代路径中的每次写入仍需单独预览和批准。查找失败时省略该字段，不改变原失败结果。
- 更新 Skill 写明正向生命周期并关联重置 Skill；演示数据恢复按独立批准、非原子的步骤记录。工具说明禁止绕过拒绝，并将令牌有效性交由 execute 判定。
- 响应仍只返回绝对期限 `preview_token_expires_at`；试验性恢复的 `preview_token_expires_in_seconds` 已撤回。子代理被问及令牌是否仍可用时仍会按自身日期误判（偏保守，过期始终由 execute 校验）。
- 写入工具说明新增结果解读规则：以 `execution_outcome` 而非 `success` 判断写入；`success=false` 但 `committed` 不得重做；`unknown` 可能已写入也可能未写入；不带 `execution_outcome` 的错误不证明任何结论；不得自行重试或改走其他入口。回放试验从 12/18 提升到 16/18（MRTR 协议错误 0/3 → 3/3），每次请求输入约增加 159 token；引导不替代服务端控制。
- 服务端 instructions 现按连接列出读取策略（禁止读取或表范围类型、是否允许 UNION），并写明所有连接都拒绝 FROM 子查询（改用 CTE）；UNION 拒绝提示不再建议在回答中合并结果。禁止 UNION 的 MySQL 任务从 11–15 次调用（58k–78k token）降至 2 次（约 44k）；允许 UNION 的 SQLite 任务从首条被拒变为 1 次调用（约 28k），答案均正确。每次请求固定开销约增加 184 token。
- 在更丰富的本地 SQLite 库上做真实工具通道复测：`committed` 与 `rolled_back` 均 3/3 报告正确。预览令牌在框架写入边界前拒绝，其文本由“run preview again”改为说明本次未写入、先核对状态并由用户决定是否重新预览；清楚报告由 0/3 升至 3/3。该历史验收时，受信任命令式Skill构造可早于令牌校验；10月31日已改为确认令牌先匹配／消费，再构造Skill。readiness仍在令牌检查之前。可信构造／复验运行后失败不再承诺本次未写入，命令式复验失败返回unknown。预览被拒后把预览时状态说成当前状态（0/3）仍是已记录的残余风险。
- `describe_table()` 现返回结构化索引（名称、是否主键、是否唯一、按序键列；SQLite `partial`；MySQL 非 BTREE 的 `type`）及 `indexes_status`；原始 SHOW 仍被拒绝。列出表索引在 MySQL 与 SQLite 上均由 0/3 变为 3/3，调用由 2–5 次（43.6k–93.5k token）降至 1–3 次（约 28.4k–43.4k token）；每次请求固定输入约 +68 token。
- 读取策略现拒绝以 SELECT 读取服务器、账号与文件路径状态（`@@` 系统变量、`CURRENT_USER()` 等函数、SQLite `pragma_*` 函数）；MySQL 白名单按表名大小写精确匹配，因为在 Linux 上 `Orders` 与 `orders` 可能是不同的表。在不区分大小写的 MySQL 服务器上，白名单条目应使用存储名；大小写不同的引用现会被拒绝（DRR-2026-075/076）。
- 各项更新后全量依次为 796 → 797 → 799 → 820 passed、4 skipped；Pyright 0 errors。子代理测试仅在逐条批准后写入专用本地测试数据。详见[发布说明](docs/releases/RELEASE_NOTES_v3_8.md#v381--skill-rejection-recovery-clue-october-1-2026)。

**10 月 12 日复核：** 修复引用 PRAGMA、CTE／表范围漏查；SQLite 元数据固定 main，结构化索引在固定采集预算内保留方向、collation、前缀长度和可见性。两个写入工具各自携带先核对有效性的结果指导及缺失行数说明。最终 **941 passed、4 skipped**，Pyright 无错误，两库真实对照与两协议仓库外 wheel 验证通过。GPT-6 Luna 原生任务、模拟结果失败及实际用量分开归档；上面的历史 token 数不能代表最终提示成本。维护者重启后，当前 Host 描述与最终源码一致，两类解释各 3/3、原生索引／预览 3/3；完整恢复路线 2/3，一个漏掉 confirmed 的原答案保留，复核后修正，实际预览拒绝该跳转；无执行。详见[评审与证据](docs/validation/v3.8/V3_8_1_REVIEW_2026_10_12_ZH.md)。

**10 月 14 日矩阵／函数／AST 后续：** 已记录当前 SQLite/MySQL CTE 真值及成本基线；raw query 与 Query Skill 在 I/O 前拒绝真实 GET_LOCK／RELEASE_LOCK／RELEASE_ALL_LOCKS／SLEEP／BENCHMARK 调用，保留字符串、普通列和 CTE 声明；危险模板启动时离线跳过。SQLGlot 30.22.0 已隔离验证，生产 AST／authorizer 接入留待下一轮。**1089 passed、4 skipped**，Pyright／提示契约与 12 次安装包 stdio 调用通过；维护者重启后，主会话 13 次原生检查通过。初期工具缺失保留，required 原生 CLI 对照每阶段 3/3 通过。见[决议与证据](docs/validation/v3.8/V3_8_1_PHASE123_2026_10_14_ZH.md)。

**提交前最终补修：** 保留引号内连续空白，从原始标识符 token 仅解码一层，防止物理名称被当成 CTE／授权对象及转义名形成假依赖。最终 **1114 passed、4 skipped**，类型／提示契约及两协议 22 次安装包 stdio 调用通过；旧模型结果仍对应其源码快照。维护者最后重启后，主会话 **11/11 原生核验通过**，见[完整补充](docs/validation/v3.8/V3_8_1_PHASE123_2026_10_14_ZH.md#提交前完整复核与补修2026-10-14)。

**10 月 14 日 CTE 修复：** Skill 声明与按目标推断的依赖分开，发现、表搜索、readiness 与执行一致；MySQL 通过缓存的常量探测获取 CTE 大小写规则，未知时保守。SQLite 身份只折叠 ASCII，并保留引号／声明表名的真实空格。full Query Skill 返回依赖来源字段。新源码验收及已完成的原生核验与 13 日模型快照分开记录，版本仍为 3.8.1。 验收：**1042 passed、4 skipped**，另行四项 MySQL 实库通过；Pyright 和两协议安装验证通过。

**10 月 13 日复评整改：** SQLite IN/NOT IN 关系纳入表／PRAGMA 检查，token 检查保留字符串中的 UNION/FROM。结构化读策略与类型化查询异常提供固定 error_code 和恢复提示；Query Skill 依赖复用作用域解析，策略拒绝先于 readiness，SQL／策略错误返回业务 success=false。验收为 **1002 passed、4 skipped**，Pyright 无错误，两协议安装 wheel 验证通过。版本仍为 3.8.1；发布前旧配置／SDK 兼容不纳入本轮。重启后原生检查及同任务 Luna 验收 3/3，每次 MCP 调用 4→3；输入 token 均值 +2.7%、中位数 +5.4%，未据此宣称成本改善。详见[决议与最终验收](docs/validation/v3.8/V3_8_1_FOLLOWUP_2026_10_13_ZH.md)。

13 日追加定点验证：四项 opt-in MySQL 实库测试全部通过，独立竞争测试表已删除并核验无残留。两协议确认 SQLite F/f CTE 在 Skill 中产生假依赖，all 模式也会 readiness 误报缺表；14 日已修复该复现边界，最新原生 Host 十次核验通过。新增证据规范与固定成本限制见同一验收记录。

### v3.8.0 FastMCP 4、TOML 与托管 MRTR（2026年9月）

- FastMCP 4.0.10 / MCP SDK 2.2.0；由框架负责协议协商，验证现代 `2026-07-28` 和旧 `2025-11-25` stdio。
- 重构为 `src/sql_safety_executor` 安装包；配置、连接、Skill 目录、令牌与诊断由实例持有，提示词作为资源随 wheel 分发。
- 三文件 TOML、显式 `--config`、严格模型、密钥来源、离线 `config check/explain`；读取默认 deny，写入要求全部准入条件，移除 default-only 兼容授权和弱 `execute_sql()` 入口。
- 默认关闭的 `request_mutation_approval` 仅支持托管单语句；密封续接、64 KiB 审阅上限、严格批准值、原期限校验及单次消费，不自动重试未知写入。
- 公开 Skill SDK 导入迁移，允许显式外部可信目录；更新客户端、AutoGen 隔离环境、迁移文档、依赖锁与 CI。
- 早期本地自动化记录为 744 passed、4 skipped；提交 `1be44b4` 后 CI 因旧工具说明断言失败，详见[评审修复与当前验收](docs/validation/v3.8/V3_8_REVIEW_FIXES_2026_09_27_ZH.md)。实测已验证 MySQL 连通/基础读取、原生 Codex 的 SQLite preview/execute 及数据恢复，以及三组隔离 Luna 六轮路由任务。后续[10 月 1 日 MRTR 更新](REFACTORING_LOG_ZH.md)记录了原生 Codex IDE 批准、取消和未勾选拒绝通过；[后续原生实测](docs/validation/v3.8/V3_8_MRTR_NATIVE_2026_10_01_ZH.md)确认长等待后批准被框架拒绝且未写入；独立真实进程重启验收及新提案正常执行对照已通过，业务 TTL 有模拟时钟覆盖；原生业务 TTL/重启 UI 与 MySQL 写入仍未验收；用户提供的 Copilot 试验触发协议门槛拒绝，未进入 MRTR 表单，保留早期 MRTR 调用拦截记录。

参见 [v3.8 发布说明](docs/releases/RELEASE_NOTES_v3_8.md) 和 [验收记录](docs/validation/v3.8/V3_8_VALIDATION_ZH.md)。以下历史条目保留当时版本的配置、路径与结论，不作为 v3.8 部署指令。

历史版本条目保留当时的 Skill 原名；当前名称见
[v3.7.2 迁移表](docs/releases/RELEASE_NOTES_v3_7.md#sample-skill-names-and-local-files)。

### 受管单语句 Mutation（2026年9月16日）

本轮补充纳入首次正式发布前的同一 v3.7.3。以下 Skill 作者接口调整仍需迁移，
版本号不变不表示扩展契约完全兼容；详见
[版本范围与兼容性说明](docs/releases/RELEASE_NOTES_v3_7.md#managed-single-statement-mutation-contract--september-16-2026)。

- 新增不可变的 `ManagedMutationPlan`，只允许一条参数化 INSERT、UPDATE 或 DELETE。
  discovery 会校验语句、命名绑定、frontmatter 参数引用、精确行数约束和结果字段。
- 受管 preview 的 `preview_sql`、`bound_params` 由框架从缓存计划和最终 binding
  生成，拒绝 Skill 自行提供；SQL 值和结果映射必须在签发 token 前解析成功。
  结果映射同时保留 `error`、`error_code`，避免成功审计夹带错误字段。
- 确认阶段消费 preview handle 后，由框架解析缓存计划并直接调用 adapter；该路径不
  实例化 Skill，也不调用其 `validate()`、`execute()` 或 `execute_with_binding()`。所有可变业务条件
  必须进入 SQL 谓词，并由 `expected_rowcount` 在 COMMIT 前验证。
- 两个内置 mutation 示例已迁移。精确结论只描述框架唯一执行的受管数据库语句，
  不证明模块导入或 preview 阶段的 Python 没有其它副作用。
- 命令式 `MutationBase` 保留为可信、实验性逃生口；回调可能多次写入或产生框架
  无法观察的副作用，所以整个 Skill 的成功和失败仍为 `unknown`。
- `SKILLS_ALLOW_MUTATIONS=0` 时只解析 mutation 元数据并校验 source 路径，不导入
  自定义 `mutation.py`。启用写入并重启后才会导入模块。
- 删除 `exact_transaction_outcome` 扩展标志及内置名称/路径/类注册机制。发布前的
  自定义 Skill 应迁移到 `ManagedMutationBase`，或明确保留命令式语义。

### 统一连接诊断（2026年9月22日）

- 默认、指定及全部诊断统一为 `check_connection`；全部范围显式使用 `scope="all"`，
  输出统一为带必填 scope 的报告，删除复数工具且不保留兼容别名。
- 单查改用工作线程持有的独立连接，共享现有预算、忙及清理失败禁用机制。
  这是工具及输出的破坏性迁移，仓库版本号保持不变。
- [当前设计记录](docs/guides/V3_7_CONNECTION_DIAGNOSTICS_DESIGN_ZH.md)说明迁移、
  收益和代价、分阶段验收及未改变的当次授权边界。以下历史条目保留当时状态。
- 评审验证：**675 passed、4 skipped**；十个变更 Python 文件 Pyright 通过。
  重启后的 Host 已暴露统一工具，默认 MySQL、指定 SQLite 及全部连接冒烟通过。
  [分阶段 Agent 证据](docs/validation/v3.7/V3_7_3_LIVE_MCP_TEST_UNIFIED_CONNECTION_DIAGNOSTICS_2026_09_22_ZH.md)
  保留路由失败，DRR-2026-066 仍开放；C 文案试验已恢复为 B，不宣称普遍准确率
  或计费 token 改善。

### v3.7.3 连接路由与工具契约说明修正（2026年9月）

仓库版本于 9 月 15 日准备完成；创建 tag 和正式发布是后续步骤。

- 明确默认、已确定目标和明确允许全部连接的诊断选择。用途未确定时先等待；
  明确的单目标限制收窄已请求诊断的范围，不得检查被禁止的目标，限制无法协调时暂停。
- 为 `list_connections` 增加配置性质说明：允许表不证明实际存在，也不是物理
  全库清单；列配置仍不连接数据库。
- 当前参数示例统一为 `table_name` / `skill_name`，同步 MCP 说明。
  两个诊断工具保留既有 API、连接及资源机制。
- 补充协议回归、原生及 fixture Agent 实测记录。源码验证：**640 passed、
  4 skipped**，七个 Python 文件 Pyright 通过。明确禁止访问的 fixture 仍有失败，
  DRR-2026-066 保持开放；最新说明仍需原生 Host 重新发现并验收。
- 兼容性及证据边界见 [v3.7.3 发布说明](docs/releases/RELEASE_NOTES_v3_7.md#v373--connection-routing-and-tool-contract-clarity)。
  批量连接诊断归属此前的 v3.7.2 工作。

### v3.7.2 写事务结论与宿主不重试（2026年9月）

- MySQL/SQLite `execute_write()` 新增仅限关键字的 `expected_rowcount`；两个
  内置 Mutation Skill 的预期一行检查移到 COMMIT 前，零行或多行均回滚。
- 新增结构化 `execution_outcome` 和稳定失败 `error_code`；`success` 只说明
  工具处理结果，与数据库状态分开。
- COMMIT 抛错一律视为 `unknown`；之后的 rollback/cleanup 不能证明 COMMIT
  失败。已确认的 COMMIT 不会因审计或响应错误降级成 rolled back。
- 人工批准 host 会先校验 Skill、连接和 DB 类型身份；一次 execute 后绝不自动
  重试、重新 preview 或切换目标。
- 修复成功路径无条件声明 `committed`：内置 Skill 保留类型化 adapter 证据，
  缺少整个操作证据的自定义成功保持 `unknown`，畸形或自报失败的 Skill 结果改为
  结构化 unknown 失败；COMMIT 阶段的 `asyncio.CancelledError` 在仍可响应时也会
  转换为类型化 `commit_outcome_unknown`。
- 将 `MutationBase.run_execute()` 固定为框架拥有的包装入口。loader 会在发现期
  拒绝直接覆盖或通过中间父类继承的覆盖；自定义业务逻辑应放在 `execute()` 或
  `execute_with_binding()`。这是有意的发布前扩展契约调整，用于集中保证结果校验、
  错误脱敏和执行审计。loader 还把 `exact_transaction_outcome=True` 限定给框架登记的
  两个内置 Skill：会核对内置源码路径并登记实际加载的类身份。仅在 `SKILLS_DIR`
  中复用内置名称不能取得精确结论；自定义 exact 声明会在发现期被拒绝，普通
  自定义执行结果仍为 `unknown`。
  连接级 `MUTATION_SKILLS` 白名单仍按当前目录的 Skill 名称授权；更换
  `SKILLS_DIR` 时须同时复核目录源码与连接权限。
- 完整公共契约、兼容影响、接受边界、测试和经过 review 的一手资料见
  [v3.7.2 发布说明](docs/releases/RELEASE_NOTES_v3_7.md#v372--write-transactions-and-uncertain-results)。

### v3.7.1 不透明 Preview Handle 与 Agent 工作流优化（2026年8月）

- 将 self-describing HMAC preview-token envelope 替换为随机 256-bit opaque
  bearer handle，同时保留精确请求/状态绑定、TTL、有界进程内 Store、原子一次性
  消费和同进程 mutation 部署边界。
- 新增紧凑的 `get_skill_detail(detail_level="execution")` 执行投影，并保留
  `full` 作为默认值；`list_skills(..., detail_level="full")` 已返回参数或
  参数本来已知时，不再建议重复获取 detail。
- 对模糊数据库类型和仅描述用途的连接请求采用 fail-closed 路由指导。共享 prompt
  不再把默认连接的 UNION policy 当成全局能力；调用方通过 `list_connections()`
  检查目标别名，runtime 对该目标的 policy 做权威校验。
- 精简重复 mutation preview 字段，并将 `MUTATION_PREVIEW_TOKEN_SECRET` 标为废弃；
  响应兼容性细节和当前验证证据见 v3.7 release-family 发布说明。

### v3.7.0 Scoped Skills、批准 Host 与 SQL 加固（2026年8月）

- `skill_def.md` 新增可选严格 `connection_ids` 元数据；单个别名可直接绑定，
  多个别名支持复用；使用已文档字段并省略它的已有 Skill 路由行为不变。
- 未知 frontmatter 字段与重复 YAML mapping key 会 fail closed，避免
  `connection_ids` 拼写错误后静默取消预期限制。
- 在 adapter 构造前校验 Skill 别名范围与 DB 类型；既有
  profile/schema/table/query/mutation policy 仍作为独立层，在实际查询或写入前
  校验。未知或冲突目标按目标 fail closed，不会禁用同一 Skill 的其它有效成员。
- 新增 stdio-only、无 AutoGen 依赖的人工批准 host 示例及确定性状态机测试；
  token 不进入批准视图/输出，不会自动重试结果不确定的 execute。
- 新增用于一次性 MySQL/SQLite fixture 的跨数据库
  `reset-demo-order-to-pending` mutation。它要求精确声明预期源状态，目标固定为
  `pending`；这是 demo/test 补偿操作，不是事务回滚或生产订单重开 API。
- 收紧已知 Skill metadata 与嵌套参数 constraint 的值类型；轻量自定义 DSL 会在
  discovery 阶段拒绝畸形 boolean、列表、enum 与边界。
- SQL safety 声明收窄为当前支持的 Oracle MySQL/SQLite。完整 MCP policy 只接受
  一条 statement，拒绝 raw SHOW 与 executable comment/hint，保留 qualified table
  identity，并在限制性 allowlist 下保守提取 comma/nested/CTE/EXPLAIN 表。

### v3.6.1 Preview-Token 加固（2026年8月）

- 保留 v3.6 的有界进程内 memory store，通过原子 issue/consume 实施一次性消费，
  并正式明确同进程部署边界。
- Execution binding 改为使用 preview 真正展示的状态；失败 preview 不再签发
  token；内置状态敏感 Skill 的公开无绑定 `execute()` 路径已禁用。
- 加固 secret 轮换、脱敏、数据库失败后消费、并发消费与 memory store 测试。

### v3.6 Mutation Preview Token 与命名写策略（2026年5月）

本版本增加强制 preview-token 绑定，以及跨配置化命名连接的 opt-in 严格 mutation 路由：

> 历史格式说明：v3.6 使用 self-describing HMAC envelope。自 v3.7.1 起，当前实现保留
> `preview_token` API 字段，但返回 256-bit opaque handle，并把全部绑定状态保存在
> 进程内 Store；签名 secret 配置以及客户端可见的 `jti`/payload 格式均已废弃。

- v3.6 的 `execute_mutation_skill(confirm=false)` 返回 API-opaque、HMAC 签名但未
  加密的 bearer `preview_token`、过期字段和 token 相关 `_meta`。
- v3.6 execute 会在写入前拒绝缺失、过期、篡改或 params/skill/connection 不匹配。
- v3.6 envelope 绑定 Skill 名、版本、规范化参数 hash、解析后的连接、DB 类型、
  签发时间和过期时间，并携带随机 `jti`；进程内 Store 原子消费以拒绝 replay。
- Preview 敏感状态独立绑定；内置订单 mutation 使用 preview 展示状态做乐观锁。
- 可选 `connection_id` 的严格路由同时要求全局目标 allowlist、per-connection 开关和
  Skill allowlist。
- TTL/容量配置限制未消费记录；即使历史签名 key 固定，进程重启也使记录失效。
- v3.6 回归覆盖目标隔离、policy 拒绝、过期、篡改/version 绑定、secret reload、
  replay 与 token 不暴露。

### v3.5 命名多连接只读工具与查询 Skills（2026年5月）

本版本新增配置化命名数据库连接，同时保留旧的单默认连接路径：

- 在 `db_adapter.py` 中新增 `DatabaseConfig` / `ConnectionPolicy` 注册表，以及按 `connection_id` 懒加载的 adapter cache；不带参数的 `get_adapter()` 仍返回默认连接，保持向后兼容。
- 新增 `list_connections()`，并为只读核心工具（`query`、`check_connection`、`list_tables`、`describe_table`、`get_full_schema`、可选 `get_table_summary`、可选 `sample`）加入可选 `connection_id`。
- Raw SQL 工具现在先解析目标连接，再做只读策略、表 allowlist、方言相关内部 SQL 和执行，修复了历史上“用一个 adapter quote、通过默认 adapter 执行”的潜在串线风险。
- 表 allowlist 现在会识别常见 quoted identifier 形式，包括反引号、双引号、方括号和 schema-qualified 引用，再判断目标表是否允许访问。
- 查询 Skills 在列表、详情、执行、运行元数据、可选查询审计和遥测中都按目标连接处理。`SkillMetadata.databases` 仍表示 DB 类型兼容性，不是连接 id allowlist。
- 查询 Skill 启动校验仍检查只读形态和结构性 deny 规则，但表 allowlist 在运行时按目标连接执行。这个妥协来自 allowlist 已经变成 per-connection policy。
- Mutation Skills 在 v3.5 中仍只支持默认连接。非默认连接的发现结果会明确标记为不可执行；多连接写策略、preview/execute 目标一致性和 per-connection mutation 权限留到后续版本。
- `ToolResult.meta`、可选 telemetry JSONL 和 Skills audit JSONL 可包含安全的 `connection_id` 与实际 `db_type`，仍不会记录 DSN、凭据、SQL 参数、返回行或数据库内部信息。公开工具 payload 中的 SQLite database name 使用安全别名 `sqlite:<connection_id>`。
- 新增 `tests/test_multi_connection_v35.py`，并扩展 registry/meta/audit 测试，覆盖同连接 policy/execution、未知连接 fail-closed、Skills 展示与执行一致性。

### v3.4.3 有界 SQLite 估算与设计风险登记表（2026年5月）

本版本聚焦于有界元数据行为和长期设计风险跟踪：

- `SQLiteAdapter.get_row_estimate()` 现在优先使用 `sqlite_stat1`，没有统计信息且大表达到 10,000 行采样上限时，返回该上限作为下界估算，不再自动运行完整 `COUNT(*)`
- 查询截断提示现在明确：截断只限制返回 payload；仍需在 SQL 中使用 `WHERE`/`LIMIT`/`ORDER BY` 来限制数据库工作量并稳定顺序
- `list_tables()` 和 `get_full_schema()` 描述改为 visible/truncated 语义，不再暗示一定返回所有表或完整 schema
- 安全文档措辞区分 sqlparse 语句类型 allowlist、MCP 层扩展检查、Skills 参数校验和基础 SQL/table 校验
- 新增 [设计风险登记表](docs/security/DESIGN_RISK_REGISTER_ZH.md) 与 [English version](docs/security/DESIGN_RISK_REGISTER.md)，长期跟踪已接受、暂缓、拒绝和需要策略决策的设计风险
- 最终复审补充修复了 SQLite timeout 分类、MCP client smoke test 的断言/结果解析、完整配置工具数量表述，以及 SQLite 写锁风险措辞。直接 MCP stdio 验证覆盖了基础工具、Skills 工具、mutation preview 和脱敏 telemetry。

### v3.4.2 统一 ToolResult、输出 Schema 与可选遥测（2026年5月）

将 v3.4.1 的元数据模式推广到全部工具，同时增加两项可选可观测性能力：

- **完整配置下注册的所有 MCP 工具**（v3.5 起最多 12 个：核心 SQL 工具、可选 schema/table-summary 工具、连接发现、Skill 发现/详情工具和 Skill 执行工具）现在返回 `ToolResult`：`structuredContent` 保持原有业务负载不变，`meta` 携带非敏感运行诊断（`tool_name`、`execution_ms`、`db_type`、`connection_id`、`success`，以及适用时的 `row_count`、`total_rows`、`truncated` 等）
- Skills 执行工具也携带相同的通用 `meta.tool_name` 和 `meta.success` 字段；`meta.success` 来自 `structuredContent.success`，因此正常返回的校验/安全拒绝也会在遥测中表现为业务失败（简而言之，系统把“工具有没有崩溃”和“这次业务算不算成功”分开记录。比如一个 Skill 因为参数不合法、安全规则拒绝、状态流转不允许而被拦下，服务器可能是正常返回一个失败结果，而不是直接抛异常。这种情况下，遥测里会是 call_completed=true，但 success=false。这样你就能分清，这不是程序崩了，而是一次被规则正常拒绝的业务失败。）
- `execute_query_skill` 和 `execute_mutation_skill` 现在声明 MCP `outputSchema`，兼容客户端可以直接校验 `structuredContent` 的结构
- 新增可选开关 `ENABLE_TOOL_TELEMETRY=1`：启用后一个 FastMCP 中间件会在 `TOOL_TELEMETRY_LOG_PATH`（默认 `logs/tool_calls.jsonl`）为每次 `tools/call` 追加一条脱敏后的 JSONL 记录，仅包含 `timestamp`、`tool_name`、`execution_ms`、`call_completed`、`success`、`error_class`、`db_type`，以及 v3.5 起的 `connection_id`——不记录 SQL、参数、返回行、连接串或凭证。`call_completed` 反映工具是否未抛异常返回；`success` 优先读取工具自身 `ToolResult.meta.success`，因此业务级拒绝（例如安全校验返回 `success=False` 但未抛异常）能与传输级崩溃正确区分
- 可选 `TOOL_TELEMETRY_SAMPLE_RATE`（有限浮点数，0.0–1.0，默认 1.0）控制高流量场景下的 JSONL 写入概率；越界值会被夹紧，非法值或非有限值（`nan`、`inf`）回退为 1.0。这里的“默认 1.0”是指在已经启用 `ENABLE_TOOL_TELEMETRY=1` 的前提下，如果未显式配置 `TOOL_TELEMETRY_SAMPLE_RATE`，就按 1.0 处理，也就是默认每次 `tools/call` 都写一条遥测记录。项目默认不启用遥测中间件，也不会写 JSONL 日志，因为 `ENABLE_TOOL_TELEMETRY` 的默认值是 `0`。（可以把它理解为：`ENABLE_TOOL_TELEMETRY` 决定“记不记”，`TOOL_TELEMETRY_SAMPLE_RATE` 决定“记多少”。）
- 新增 pytest 标注一致性测试（`tests/test_annotations_consistency.py`），保证每个工具的 `ToolAnnotations`（`readOnlyHint`/`destructiveHint`/`idempotentHint`/`openWorldHint`）与设计意图保持一致
- 按 MCP 规范，`_meta` 是可选字段，客户端可以忽略；VS Code 的 MCP UI 仅呈现 `structuredContent`，请将 `meta` 视为服务端可观测性输出
- 进程内直接调用者请使用 `getattr(result, "structured_content", result)` 解包（参考 `tests/test_skills_disclosure.py::run_tool`）

### v3.4.1 ToolResult 运行元数据与闭合世界标注（2026年5月）

完成 v3.4 后续的协议语义和可观测性补充，同时不改变原有结构化业务 payload：

- `execute_query_skill` 与 `execute_mutation_skill` 现在返回 `ToolResult`，原有业务 payload 保持在 `structuredContent`，运行诊断信息放入 `meta`
- 运行元数据包含耗时、模式、Skill 版本/类型、数据库类型、幂等性、行数、截断状态和适用时的审计记录状态
- 运行元数据有意不包含原始 SQL 模板、参数值、返回数据行、凭据和数据库连接内部信息
- 所有 MCP 工具统一设置 `openWorldHint=false`，表示工作范围限制在当前配置的数据库/服务边界内；该字段只是客户端提示，不是权限控制
- 测试覆盖 Skills `ToolResult.meta` 行为，并验证所有已列出的 MCP 工具都暴露闭合世界标注

### v3.4 MCP 加固和 Skills Profile 策略（2026年5月）

实施了一轮保守的安全强化措施：

- 启用 FastMCP `mask_error_details=True`，保留显式 `ToolError` 的安全错误提示
- 增加 `MCP_TOOL_TIMEOUT_SECONDS`，为已注册 MCP 工具配置前台执行超时
- 增加 `MAX_SQL_LENGTH`，并在 MCP schema 中暴露 `query(sql)` 的长度约束
- 增加 `SKILLS_EXCLUDE_PROFILES`，生产环境可隐藏并阻止 `demo` profile 的示例 Skill
- 增加可选 `SKILLS_AUDIT_QUERIES=1` 查询 Skill 审计；不会记录返回数据
- 修复 `test_bug_fixes.py` 中 pytest 测试返回布尔值导致的 warning
- v3.4 当时明确暂缓（`ToolResult.meta`）、（session schema cache）和（`db://schema` Resource）；其中 `ToolResult.meta` 已在 v3.4.1/v3.4.2 渐进落地，session schema cache 与 `db://schema` Resource 仍保持暂缓

### v3.3 Skills 可用性和元数据按需披露（2026年5月）

新增 Skills 层的按需元数据披露，同时保留启动期校验和缓存语义：

- `list_skills(search, category, detail_level, available_only)`：可搜索目录，支持 `compact`、`summary`、`full` 三档投影和可用性过滤
- `get_skill_detail(skill_name)`：按需获取单个 Skill 的缓存参数 schema 和执行元数据
- `SKILLS_LIST_DEFAULT_DETAIL`：通过环境变量控制默认投影，默认 `summary`
- `SKILLS_LIST_AVAILABLE_ONLY_DEFAULT`：默认隐藏当前不可执行的 Skill；开发者可用 `available_only=false` 查看完整目录
- `SKILLS_CHECK_SCHEMA_ON_LIST`：可选实时表存在性 readiness 检查；默认发现面会隐藏缺少所需表或当前无法验证表 readiness 的 Skill
- 安全边界保持不变：运行时不读取 SQL/Python 源文件，也不向 Agent 暴露原始源码
- 新增 category 聚合；缺失 category 的 Skill 归入 `uncategorized`
- 可选 `databases` Skill 元数据用于防止数据库特定 Skill 在不兼容适配器上执行
- 可选 `profiles` Skill 元数据用于将仓库内置示例标记为 `demo`
- 新增 `monthly-sales-report-sqlite`，作为 MySQL 月报示例的 SQLite 对应版本

### v3.0 Skills 扩展层（2026年3月）

新增 Skills 扩展层 —— 预定义、参数化的 SQL 操作，用于结构化的 Agent 交互：

- **Skills 基础设施** (`skills/_lib/`)：
  - `skill_loader.py`：技能发现、YAML frontmatter 解析、参数校验、启动时 SQL 安全检查
  - `mutation_base.py`：实现 validate/preview/execute 模式的写操作抽象基类
  - `audit.py`：线程安全的 best-effort JSONL 审计日志，用于 mutation preview/execute 路径
- **新增 MCP 工具**（通过 `ENABLE_SKILLS` 条件注册）：
  - `list_skills()`：渐进式披露 —— 返回技能元数据（名称、类型、风险、触发词）
  - `execute_query_skill(name, params)`：执行预审计的 SQL 模板，支持参数化绑定
  - `execute_mutation_skill(name, params, confirm)`：两阶段写操作（预览 → 确认）
- **安全模型**（`skills/SAFETY.md`）：模板即白名单、参数化查询、双层开关、错误脱敏、审计/隐私边界，以及 v3.5 连接作用域约束
- **数据库适配器扩展**：`execute()` 新增可选 `params`、新增 `execute_write()` 方法
- **示例技能**：`monthly-sales-report`（MySQL 查询）、`monthly-sales-report-sqlite`（SQLite 查询）、`update-order-status`（通用业务 mutation）和 `reset-demo-order-to-pending`（跨数据库 demo/test 补偿操作）
- **58 个新测试**：覆盖技能加载器、查询技能、写操作技能、审计日志
- **新增依赖**：`pyyaml` 用于 skill_def.md 的 frontmatter 解析；新增 `SQLAlchemy>=2.0` 版本约束
- **完全向后兼容**：`ENABLE_SKILLS=0`（默认）时零开销，不注册任何工具

设计详情参见 [MCP_AGENTS_SKILLS_DESIGN.md](docs/architecture/MCP_AGENTS_SKILLS_DESIGN.md)。

### v2.2 SQLite 支持（2026年1月）

新增 SQLite 数据库支持，同时保持与 MySQL 的完全向后兼容：

- **新增数据库适配器架构**：引入 `db_adapter.py`，采用抽象基类模式
  - `DatabaseAdapter` ABC 定义所有数据库后端的统一接口
  - `MySQLAdapter`：保留所有现有 MySQL 功能
  - `SQLiteAdapter`：新增 SQLite 支持，带原生超时机制
  - `create_adapter()` 工厂函数自动选择适配器
- **SQLite 特定功能**：
  - 通过 `set_progress_handler()` 实现查询超时（SQLite 原生回调）
  - `StaticPool` 连接池（单连接，避免文件锁问题）
  - 使用 `sqlite_master` 和 `PRAGMA table_info()` 进行元数据查询
  - 行数估计使用 `sqlite_stat1` 或有界采样
- **新增环境变量**：
  - `DB_TYPE=mysql|sqlite` - 数据库类型选择（默认：mysql）
  - `SQLITE_DATABASE_PATH` - SQLite 文件路径或 `:memory:`
  - `SQLITE_PROGRESS_HANDLER_INTERVAL` - 超时检查频率
- **向后兼容**：所有现有 MySQL 配置继续正常工作
- **新增 `db_type` 字段**：工具响应包含 `db_type` 字段标识当前数据库类型（v3.5 起语义为目标连接的 DB 类型）
- **完整测试套件**：53 个测试覆盖 MySQL 和 SQLite 适配器

详细设计决策、妥协和实现细节请参阅 [SQLITE_ADAPTER_DESIGN.md](docs/architecture/SQLITE_ADAPTER_DESIGN.md)。变更日志详情请参阅 [REFACTORING_LOG_ZH.md](REFACTORING_LOG_ZH.md)。

### v2.1 工具优化（2026年1月）

专注于工具设计和输出一致性的改进：

- **`get_table_summary` 现为可选工具**：默认禁用（`ENABLE_TABLE_SUMMARY=0`），因为 `describe_table()` 已提供估计行数。仅在需要精确 COUNT(*) 时启用。
- **增强的 `describe_table`**：现在返回 `row_count`、`row_count_approximate`、`is_large` 标志和 `recommendation` 查询建议。
- **重构 `list_tables` 输出**：
  - `data` → `tables`，更清晰
  - 新增 `database_name`、`returned_table_count`、`total_tables`、`truncated`、`truncation_note`
- **一致的字段命名**：`returned_table_count` vs `total_tables` 规范同时应用于 `list_tables` 和 `get_full_schema`
- **新增环境变量**：
  - `ENABLE_TABLE_SUMMARY=0` - 控制 `get_table_summary()` 工具
  - `LARGE_TABLE_THRESHOLD=1000` - `is_large` 标志的阈值
  - `MAX_OVERVIEW_TABLES=100` - `list_tables()` 最大表数
- **AutoGen Agent 提示更新**：移除 `get_table_summary()` 引用，更新工作流为 `list_tables() → describe_table()` 模式

详细变更请参阅 [REFACTORING_LOG_ZH.md](REFACTORING_LOG_ZH.md)。

### v2.0 重构（2025年12月）- 历史分支：`feature/v2.0-mcp-server-refactoring`

遵循 FastMCP 最佳实践的重大改进：

- **扩展 SQL 支持（历史 v2 行为；v3.7 完整 MCP policy 已拒绝 raw SHOW）**：当时新增多种只读语句类型
  - `SELECT`：标准数据检索
  - `SHOW`：历史版本曾加入；v3.7 完整 MCP policy 已拒绝 raw SHOW，metadata 改用
    `list_tables()`/`describe_table()`
  - `DESCRIBE`：表结构信息
  - `EXPLAIN`：查询执行计划分析
- **工具整合**：从 6 个工具减少到 5 个，然后通过新的优化工具扩展到 7 个
  - `validate_sql_query` + `execute_safe_sql` → 合并为 `query`（自动验证）
  - 新增 `list_tables` 工具用于数据库发现
  - 重命名工具以提高清晰度：`check_connection`、`describe_table`、`sample`
  - **新增（12月23日）**：添加 `get_full_schema` 和 `get_table_summary` 用于 Token 优化
- **优化服务器指令**：减少 LLM 的"探索性行为"（不必要的工具调用）
  - 明确工具优先级：`query` 优先，其它仅在出错时使用
  - 预期减少：每次查询从 4-5 次工具调用减少到 1-2 次
- **安全增强（2025年12月23日）**：
  - 查询超时保护（P0 安全）
  - 表白名单支持（`ALLOWED_TABLES`）
  - 可配置的 UNION 策略（`ALLOW_UNION`）
  - 结果截断以防止 Token 溢出
- **代码质量**：在保持功能的同时减少约 40% 的代码（约 460 → 约 280 行）
- **增强元数据**：添加 `ToolAnnotations` 以改善 LLM 工具选择
- **生命周期管理**：正确的异步资源生命周期（FastMCP 最佳实践）
- **SQL 注入防护**：为动态表名添加标识符验证

详细变更请参阅 [REFACTORING_LOG_ZH.md](REFACTORING_LOG_ZH.md)。

### v1.0 - MCP 服务架构

本项目已从直接函数调用方式转变为标准化的 MCP 服务架构，提供：

- 面向服务的架构：将直接的 LLM 函数调用转换为独立的 MCP 服务器
- 标准化协议：实现 MCP 工具以实现一致的 AI 模型集成
- 增强的关注点分离：将服务器启动逻辑分离到专用的 `start_server.py`
- 改进的可扩展性：单个服务器实例支持多个并发 LLM 客户端
- 更好的安全性：通过 MCP 协议进行服务隔离和受控访问

## 公开的 MCP 工具

该服务公开 6–13 个标准化的 MCP 工具（取决于配置）。下方响应示例展示主要字段；示例表名需要对应的读取授权：

### 0. `list_connections`
用途：列出已配置的数据库连接 id 和非敏感 policy 元数据。

列配置不连接数据库，也不代表用户已选定目标。用途不明时中立展示候选项后等待
用户选择；不能仅凭默认标记把某个连接说成“分析库”，或顺便进行诊断、查表。
`policy.allowed_tables` 是访问策略配置，不证明表已存在，也不是物理数据库的完整表清单。
结果中的简短 `hint` 会再次说明这个区别，方便 Agent 读取配置后准确转述；
列配置仍不检查数据库，原有字段含义保持不变。
自行使用封闭响应模型的客户端需要声明或允许新增的 `hint` 字段；不能保证所有
此类客户端都自动接受额外字段。

输出：
```json
{
  "success": true,
  "default_connection_id": "trade_analysis_mysql",
  "connection_count": 2,
  "hint": "Configuration only; no database was inspected. allowed_tables is an access policy, not proof of table existence or a complete table inventory. Say 'configured to allow orders', not 'the database only has orders'.",
  "connections": [
    {
      "connection_id": "trade_analysis_mysql",
      "db_type": "mysql",
      "is_default": true,
      "policy": {"read_mode": "allowlist", "read_enabled": true, "allow_union": false, "allowed_tables_mode": "allowlist"}
    },
    {
      "connection_id": "analytics_demo_sqlite",
      "db_type": "sqlite",
      "is_default": false,
      "policy": {"read_mode": "allowlist", "read_enabled": true, "allow_union": false, "allowed_tables_mode": "allowlist"}
    }
  ]
}
```

该工具不暴露 DSN、host、用户名、密码或 SQLite 文件路径。返回的 alias 可传给只读
工具和 Query Skills，但仍受目标 policy 与 Skill scope 约束。Mutation Skill 必须通过
全局连接准入和连接级 Skill 授权，默认 alias 同样适用。
发现连接本身不授予写权限。

### 1. `query`（自由形式只读工具）
用途：执行带有自动安全验证的只读 SQL 查询

这是自由形式只读 SQL 的主要工具，而不是所有数据库任务的通用入口。Schema 发现
使用 metadata 工具，已定义工作流优先使用经过 review 的 Query Skills。安全验证是
自动的——完整 MCP policy 每次只接受一条 `SELECT`、`DESCRIBE` 或非 ANALYZE
`EXPLAIN`。raw `SHOW` 会被拒绝，metadata discovery 使用
`list_tables()`/`describe_table()`。

SQL／策略失败返回普通结构化结果：`success=false`、`error_code`、`error`
及可选恢复 `hint`，MCP 的 `isError` 可以仍为 false。例如 `unknown_column`
提示在同一连接使用 `describe_table()`。数据库异常映射为固定安全文本，不回传
驱动异常原文；策略拒绝可说明配置的表范围。提示不授予访问权限或写入批准。

query、Query Skill 和 sample 成功结果中，`row_count` 是返回行数，`total_rows`
是该 SQL 已取回行数，可能已受 LIMIT 或采样限制；均不当然代表全库匹配总数。
字符截断时空 `data` 可能表示首个取回行放不下；`truncated=false` 仅表示未作输出截断。

输入：
```json
{
  "sql": "SELECT COUNT(*) as total FROM orders",
  "connection_id": "analytics_demo_sqlite"
}
```

输出：
```json
{
  "success": true,
  "connection_id": "analytics_demo_sqlite",
  "db_type": "sqlite",
  "query": "SELECT COUNT(*) as total FROM orders",
  "data": [
    {"total": 5}
  ],
  "row_count": 1
}
```

### 2. `check_connection`

用途：通过一个入口诊断默认连接、指定别名或全部已配置连接的新建连接能力。

```python
check_connection()                              # 默认连接
check_connection(connection_id="analytics_demo_sqlite")  # 指定连接
check_connection(scope="all")                   # 全部已配置连接
```

`scope` 只接受 `"single"`（默认）或 `"all"`。只有单查范围中省略／传 null
的 `connection_id` 才表示默认连接；全查要求别名省略或为 null，同时传入非 null
别名会在打开连接前拒绝。非法 scope、空白或未知别名、错误类型和额外参数均严格
拒绝，不猜测别名或回退。

只在用户要求或排查连通性时调用，不作为自动启动检查或普通查询前置步骤。没有
目标线索、也没有已确定目标的普通连通性请求使用默认连接；已有确定目标须显式传别名。
用途未确定、指代不明或限制无法协调时，先澄清并等待，期间仅可用
`list_connections()` 提供配置候选。明确的单目标限制可以收窄宽泛请求，禁止访问
也包括连接诊断；用户拒绝部分检查时应等待。全查须确认请求允许全部已配置目标。
这些说明及 `scope` 参数都不是当次请求的授权机制。

所有调用（包括单查）均使用临时独立诊断连接，不验证业务连接池健康、表、Skill
可用性或写入权限。`list_connections()` 仍只列配置。

单连接返回示例：

```json
{
  "scope": "single",
  "all_connected": true,
  "complete": true,
  "connection_count": 1,
  "connected_count": 1,
  "cleanup_failed": false,
  "results": {
    "analytics_demo_sqlite": {
      "db_type": "sqlite",
      "status": "connected",
      "connected": true,
      "cleanup_failed": false
    }
  }
}
```

两种范围使用同一 schema。结果按配置顺序排列，计数及 `all_connected` 仅针对
本次范围。单查只有一个结果项，不为其它配置生成 `not_checked`。仅有一个配置时，
全查仍返回 `scope="all"`，不能按连接数量推断范围。

`complete` 表示所选连接都已有成功或失败结论；`all_connected` 表示所选连接
全部成功。`failed` 使用 `connected=false` 及安全错误；`timeout` 表示已经开始但
截止时没有结果，`not_checked` 表示截止前尚未开始或清理失败导致停止提交；后两者
均使用 `connected=null`。连接失败、超时及观察到的清理异常均属于正常诊断报告。
非法输入、忙、服务停止及清理失败禁用使用 MCP 工具错误通道，不属于报告 schema。

所有诊断共用进程级执行器，最多四个工作线程，一次仅接纳一轮诊断，等待预算为
30 秒。若 `server.tool_timeout_seconds=T` 为正数，则使用 `min(30, 0.8*T)`；关闭
外层超时仍保留 30 秒。前一轮线程结束清理尝试前，单查或全查均会收到忙错误，
超时／取消后也一样。不增加排队、自动重试或轮询接口。预算不能强制终止驱动调用，
进程退出也可能等待线程；长期无人值守部署前应隔离验证网络故障和进程监管策略。

适配器创建、检查及关闭都在同一工作线程内完成，不进入业务缓存。SQLite 文件
使用正确编码的 `mode=ro` URI，不创建不存在的数据库；`:memory:` 只验证新建的
临时内存库。只读不保证文件系统绝无写入，WAL 读取可能创建或更新 `-wal`、`-shm`
辅助文件，不使用 `immutable=1` 假设。

清理失败保留已经确认的连通性结果，记录 `cleanup_failed`，停止后续提交并禁用
**全部诊断**，直至重启服务器进程。重连客户端或重新进入 lifespan 不会恢复，其它
工具仍可使用。false 仅表示报告时没有观察到清理失败，不证明全部资源已释放；
延迟发现的异常仍禁用后续调用，但不改写已经返回的报告。

单查 `_meta`／telemetry 记录实际别名、类型及范围；全查记录
`connection_scope="all"` 和计数，不冒用默认别名／类型。
`success = all_connected and not cleanup_failed`，`call_completed` 表示正常返回
报告；生成元数据不需要业务适配器。

**破坏性迁移：** 删除 `check_connections()` 且不保留别名，改用
`check_connection(scope="all")`。旧单查输入写法仍可使用，但应将顶层 `connected`
改读为 `results[alias].connected`；旧 `message`、`database_name`、`config` 字段
移除。单查现在也受独立诊断、预算、忙及清理失败禁用约束。见
[中文设计与迁移记录](docs/guides/V3_7_CONNECTION_DIAGNOSTICS_DESIGN_ZH.md)
（[English](docs/guides/V3_7_CONNECTION_DIAGNOSTICS_DESIGN.md)）。

### 3. `list_tables`
用途：可见数据库概览 - 列出返回/允许访问的表及其估计行数

轻量级的初始探索工具。表列表可能被 `limits.overview_tables` 截断。MySQL 行数为 INFORMATION_SCHEMA 估计值（InnoDB 粗略估算可能与实际行数有明显差异），SQLite 来自统计信息或采样。

无法安全取得估计时，单个 `row_count` 为 `null`；它表示未知，而不是空表。此时
仍会保留表发现结果，必须生成 metadata SQL 的工具则会明确拒绝不支持的标识符。

若 adapter 元数据无法读取，本工具返回 `success=false` 和
`error_code="metadata_query_failed"`，不会伪装为空结果。

输出：
```json
{
  "success": true,
  "database_name": "mydb",
  "returned_table_count": 2,
  "total_tables": 2,
  "tables": [
    {"table_name": "users", "row_count": 150},
    {"table_name": "products", "row_count": 500}
  ],
  "row_count_approximate": true,
  "truncated": false,
  "truncation_note": null,
  "hint": "Row counts are estimates; null means unavailable, not empty. total_tables = visible after allowlist."
}
```

### 4. `describe_table`
用途：获取表结构 - 列信息、索引、估计行数和查询建议

SQLite 按数据库列序返回普通列及 VIRTUAL／STORED 生成列；生成列以
`generation_type: "virtual"`／`"stored"` 标记，不能直接写入。虚表隐藏列
（`table_xinfo.hidden=1`）不混入默认列和计数；FTS `rank` 等字段仍可在相同授权下
显式查询。元数据不返回或求值生成表达式。full schema 保留 `generation_type`，
compact 以 `generated_columns` 标明生成列，分组时区分其元数据。
详见[补修契约与验收](docs/validation/v3.8/V3_8_2_RELATION_CALLS_COLUMNS_2026_10_20_ZH.md)。

SQLite 的 `data_type`（full schema 的 `type`、compact 列对的第二项）保留原生
PRAGMA 类型字符串，包括 `""`。空字符串表示 SQLite 未提供非空类型信息，
不代表 `TEXT`，也不能据此确定亲和性或实际值的存储类。compact 分组比较可见
元数据，不保证 SQLite 完整语义相同。见[声明类型补修](docs/validation/v3.8/V3_8_2_SQLITE_DECLARED_TYPES_REPAIR_2026_10_21_ZH.md)。

实际 PRIMARY 成员在 describe／summary 列及 full schema 中携带可选的
`primary_key_position`（从 1 开始）；非成员省略该字段。原生 `key_type`
（full 中为 `key`）保留展示标记：MySQL 无 PRIMARY 时，非空唯一索引也可能显示
`PRI`。compact 的 `primary_key` 按真实键序列出成员，无 PRIMARY 时为 `[]`。
这是成员摘要，SQLite 重复物理键项、方向和 collation 应查看 describe 的索引部分，
不能将摘要当作完整物理键。见[共享主键契约](docs/validation/v3.8/V3_8_2_PRIMARY_KEY_METADATA_REPAIR_2026_10_21_ZH.md)。

返回 adapter 可见的完整列元数据、索引，以及来自适配器元数据/统计信息的估计行数
（MySQL 使用 INFORMATION_SCHEMA；SQLite 使用 PRAGMA 与 sqlite_stat1 或有界采样）。自
v3.8.1 起，每个索引返回 `name`、`primary`、`unique` 和按序排列的键列 `columns`
（表达式键部分为 `null`，并标记 `has_expression: true`）；MySQL 对非 BTREE 索引
返回 `type`，SQLite 始终返回 `partial`。SQLite 的隐式 rowid 主键以
`name: null` 返回。不返回索引注释、表达式、部分索引条件和基数。这不等于完整
DDL：外键、check 和其它 backend-specific 属性不在结果中。
包含 `is_large` 标志用于查询规划，并避免自动执行 COUNT(*) 全表扫描。

SQLite 优先整表或已核验非部分索引统计（含 WITHOUT ROWID 主树），不可用时
回退到最多 10,000 行的受控读取。统计可能过期，有界结果可能只是下界；
需要当前精确基数时应明确选择精确计数。

若 adapter 元数据无法读取，本工具返回 `success=false` 和
`error_code="metadata_query_failed"`，不会伪装为缺表或 0 行结果。
若只是索引元数据读取失败，响应仍为成功，但 `indexes_status="unavailable"`、
`indexes=null`；这不表示该表没有索引。

`key_parts` 补充每个键项的 `column`、`sort_order`（`asc`/`desc`/null），SQLite
另有 `collation`，MySQL 另有 `prefix_length`；MySQL 索引级 `visible` 未知时为 null。
`complete` 仅表示索引清单完整，不表示完整 DDL。索引采集独立限制为 128 个索引、
2048 个键项、64 KiB UTF-8 JSON；超限整组不可用，不截半复合索引。这不是
`limits.result_chars`，也不是整个工具的硬超时。SQLite 元数据显式读取 main；
`get_full_schema()` 仍不采索引。见[本轮审查与边界](docs/validation/v3.8/V3_8_1_REVIEW_2026_10_03_ZH.md)。

若 MySQL 返回不可用的估算值，成功响应会使用 `row_count=null`、
`row_count_approximate=null` 和 `is_large=null`，不会根据未知值生成大表建议。

输入：
```json
{
  "table_name": "users"
}
```

输出：
```json
{
  "success": true,
  "table_name": "users",
  "row_count": 1500,
  "row_count_approximate": true,
  "column_count": 2,
  "columns": [
    {"column_name": "id", "data_type": "int", "nullable": "NO", "key_type": "PRI", "default_value": null},
    {"column_name": "name", "data_type": "varchar", "nullable": "YES", "key_type": "", "default_value": null}
  ],
  "is_large": true,
  "recommendation": "Large table (~1500 rows). Use LIMIT or aggregation (COUNT/GROUP BY).",
  "indexes_status": "complete",
  "indexes": [
    {"name": "PRIMARY", "primary": true, "unique": true, "columns": ["id"], "key_parts": [{"column": "id", "sort_order": "asc", "prefix_length": null}], "visible": true},
    {"name": "idx_name", "primary": false, "unique": false, "columns": ["name"], "key_parts": [{"column": "name", "sort_order": "asc", "prefix_length": null}], "visible": true}
  ]
}
```

### 5. `sample`（可选）
用途：从指定表中检索示例数据

**注意**：此工具由 `tools.schema` TOML 配置控制（默认：启用）

`limit` 默认 5；MCP 输入 schema 只接受 1 到 20（含端点）的整数。越界 MCP 调用会
在 SQL 执行前被拒绝，不再静默 clamp。Python 直接调用也会得到同样的明确拒绝，
两条入口共用一个范围契约。

SQLite 的采样和精确计数明确读取 `main`，避免同名 `temp` 对象替代，也不会在主表缺失时回退到附加库。MySQL 的生成读取与元数据绑定配置库，但同一会话的临时表仍可能遮蔽同名永久表；会话清理或隔离需要单独设计。下例使用 SQLite。

输入：
```json
{
  "table_name": "users",
  "limit": 5
}
```

输出：
```json
{
  "success": true,
  "table_name": "users",
  "data": [
    {"id": 1, "name": "Alice"},
    {"id": 2, "name": "Bob"}
  ],
  "row_count": 2,
  "query": "SELECT * FROM \"main\".\"users\" LIMIT 5"
}
```

### 6. `get_full_schema`
用途：在一次调用中获取 compact 或 full 的可见数据库 Schema 概览

`detail_level="compact"` 是机器可见的默认值，适用于全局表说明和多表规划；省略该参数等同于显式传入 `compact`。它返回 `[字段名, 类型]` 二元组、按真实键序排列的 PRIMARY 成员、字段数和每张表的近似行数。默认 `group_identical=true`，只有当前 adapter 可见的全部列元数据和字段顺序均相等的表才会共享一个分组。对 MySQL 而言，判等范围包括字段名、基础数据类型、可空性、key 标记、默认值及实际 PRIMARY 位置；它**不能**证明完整 DDL、索引、外键、check、长度/精度、unsigned、collation 或生成表达式等价。响应以 `grouping_basis` 明示这一边界；compact 需要每张表独立保留时传 `group_identical=false`，full 模式会忽略该参数。

需要跨多张表查看 `nullable`、`default` 和 key 元数据时，应显式传入 `detail_level="full"`。数据库/元数据读取失败会返回 `success=false` 和 `error_code="metadata_query_failed"`，不会再伪装成空数据库、空 schema、表不存在或 0 行估计。无法取得行数估计时，`row_count` 可以为 `null`，不表示空表。若 table discovery 返回超出 schema 工具方言名称支持包络的数据库对象名，投影会明确返回 `error_code="unsupported_metadata_identifier"`，不会把它误报为查询失败或输出空表。可见表可能受 allowlist 过滤并被 `limits.schema_tables` 截断；单表深入查看使用 `describe_table()`。

Compact 输出：
```json
{
  "success": true,
  "detail_level": "compact",
  "schema_groups": [
    {
      "tables": [{"name": "users", "row_count": 150}],
      "column_count": 2,
      "columns": [["id", "int"], ["name", "varchar"]],
      "primary_key": ["id"]
    }
  ],
  "schema_group_count": 1,
  "grouped_by_schema": true,
  "grouping_basis": "adapter_visible_column_metadata_and_order",
  "returned_table_count": 1,
  "total_tables": 1,
  "total_columns": 2,
  "row_count_approximate": true,
  "truncated": false,
  "truncation_note": null
}
```

Full 输出继续使用以表名为 key 的 `schema` 映射；每个字段包含 adapter
返回的 `name`、`type`、`nullable`、`key` 和 `default`。

### 7. `get_table_summary`（可选）
用途：获取表统计信息，支持可选的精确行数计算

**注意**：此工具由 `tools.table_summary` TOML 配置控制（默认：**禁用**）。`describe_table()` 工具已经提供估计行数，因此只有在需要精确计数时才需要此工具。

**警告**：`exact_count=True` 会运行 COUNT(*)，在大型表上可能很慢（全表扫描；
MySQL 还可能遇到 metadata-lock contention）。该成本警告也写入机器可见的参数说明。
若 `exact_count=false` 时的 adapter 行数估计或任一模式的列元数据无法读取，本工具
返回 `success=false` 和 `error_code="metadata_query_failed"`，不会伪装为空结果、
缺表或 0 行。显式 `COUNT(*)` 执行失败返回类型化的脱敏业务错误，例如 `unknown_table` 或 `query_timeout`。
如果 MySQL 在查询成功时返回不可用估算，approximate 响应会保留
`row_count=null`、`row_count_approximate=null` 和 `is_large=null`；
`exact_count=true` 仍返回整数行数和布尔分类字段。

输入：
```json
{
  "table_name": "users",
  "exact_count": false
}
```

输出：
```json
{
  "success": true,
  "table_name": "users",
  "row_count": 1500,
  "row_count_approximate": true,
  "column_count": 2,
  "columns": [
    {"column_name": "id", "data_type": "int", "nullable": "NO", "key_type": "PRI", "default_value": null},
    {"column_name": "name", "data_type": "varchar", "nullable": "YES", "key_type": "", "default_value": null}
  ],
  "is_large": true,
  "recommendation": "Large table (~1500 rows). Use LIMIT or aggregation (COUNT/GROUP BY)."
}
```

### 8. `list_skills`（Skills 扩展，可选）
用途：列出预定义技能（查询和写操作），支持搜索、category 过滤、元数据粒度选择和可用性过滤。

**注意：** 需要 `skills.enabled=true`。`detail_level` 是非空的 `compact|summary|full` 枚举，其机器可见默认值等于启动时解析的 `skills.discovery.default_detail`（默认 `summary`）。`full` 已包含参数 schema，之后不应再调用 `get_skill_detail()`。`available_only` 是非空布尔值，其机器可见默认值也等于启动时解析的 `skills.discovery.available_only`（默认 `true`），因此 Agent 发现面会隐藏目标 `connection_id` 下因可选 Skill `connection_ids` 范围、DB 类型、mutation 开关/写策略、查询连接 allowlist、缺少所需表，或已启用但 metadata 不可用的 schema readiness 检查而不可执行的 Skill。最后一种情况以 `schema_check_available=false` 区分“无法验证”和已知 `missing_tables`。传 `available_only=false` 可查看完整开发者目录和失败原因。这只影响 Agent 看到的元数据；执行期会再次做权威检查，并在已启用的 readiness 无法验证时 fail closed。查询 Skills 接受 `connection_id`；严格命名写策略授权目标时，mutation Skills 也接受该参数。

Query Skill 可用性还会针对已解析连接，用执行侧完整静态策略预检缓存 SQL，
包括 UNION 和解析后的表范围。某连接禁止的模板仍可在另一明确授权连接上发现。
预检不执行报表 SQL。部分 MySQL 目标需要建立连接确认会话解释规则，开启 schema readiness 后还可能读取元数据。执行时仍会复核。

搜索按子串匹配。若翻译后的关键词或分类没有匹配任何目录项，可在同一连接去掉这两个筛选条件再列举一次，保留原有的可用性设置。目录返回零项不能说明报表有多少行。

summary/full 输出中的 `configured_connection_ids` 只表示该 Skill 声明的
`connection_ids` 中当前部署已配置的子集，并不是服务端全部连接列表；
`unconfigured_connection_ids` 是声明但未配置的 portable 成员，
`connection_type_conflicts` 则记录已配置成员的实际 DB 类型与 `databases` 冲突。

输入：
```json
{
  "search": "revenue",
  "category": "reporting",
  "detail_level": "summary",
  "available_only": true
}
```

输出：
```json
{
  "success": true,
  "skills": [
    {
      "name": "sample-monthly-sales-report-sqlite",
      "type": "query",
      "risk": "low",
      "description": "Generate a SQLite monthly sales summary report...",
      "category": "reporting",
      "executable": true,
      "schema_ready": true,
      "source": "query.sql",
      "triggers": ["monthly sales", "revenue report"],
      "idempotent": true,
      "databases": ["sqlite"],
      "connection_ids": null,
      "configured_connection_ids": [],
      "unconfigured_connection_ids": [],
      "connection_type_conflicts": [],
      "connection_scope_allowed": true,
      "profiles": ["demo"]
    }
  ],
  "total_skills": 4,
  "matched_skills": 1,
  "matched_catalog_skills": 2,
  "available_skills": 1,
  "unavailable_skills": 1,
  "filtered_unavailable_skills": 1,
  "schema_unready_skills": 0,
  "connection_scope_blocked_skills": 0,
  "connection_type_conflict_skills": 0,
  "query_skills": 1,
  "mutation_skills": 0,
  "mutations_enabled": false,
  "schema_check_enabled": true,
  "schema_check_available": true,
  "detail_level": "summary",
  "available_only": true,
  "current_database_type": "sqlite",
  "connection_id": "analytics_demo_sqlite",
  "search": "revenue",
  "category": "reporting",
  "categories": [{"category": "reporting", "count": 1}],
  "hint": "If params are not already known, call get_skill_detail(skill_name, connection_id, detail_level='execution') with the same target connection before execution."
}
```

### 9. `get_skill_detail`（Skills 扩展，可选）
用途：获取单个 Skill 的执行字段或完整缓存元数据。

**注意：** 需要 `skills.enabled=true`。`detail_level` 是非空的 `execution|full` 枚举，机器可见默认值为 `full`。已知 Skill 名但不知道参数时直接调用 `execution`，无需先列出目录；它是获取参数 schema 和下一步操作的推荐投影。`full` 只用于显式需要 catalog/readiness 诊断的场景；若 `list_skills(detail_level="full")` 已返回参数，则不要再调用。本模式仅返回执行字段、解析后的连接/DB 类型和下一步操作。该工具不会在运行时读取 Skill 文件，也不会暴露原始 SQL 或 mutation Python 源码。MCP 响应只可能包含解析后的 YAML frontmatter 值；YAML 注释和 Markdown 正文仍是开发者文档，不消耗 Agent 上下文。

输入：
```json
{
  "skill_name": "sample-monthly-sales-report",
  "connection_id": "trade_analysis_mysql",
  "detail_level": "execution"
}
```

输出：
```json
{
  "success": true,
  "skill": {
    "name": "sample-monthly-sales-report",
    "type": "query",
    "params": {
      "year": {"type": "int", "required": true},
      "month": {"type": "int", "required": true, "min": 1, "max": 12}
    },
    "executable": true,
    "requires_confirmation": false
  },
  "connection_id": "trade_analysis_mysql",
  "current_database_type": "mysql",
  "usage_hint": "Call execute_query_skill(skill_name, params, connection_id) with this same target connection and params matching the schema."
}
```

### 10. `execute_query_skill`（Skills 扩展，可选）
用途：执行预定义的查询技能，支持参数化 SQL。

**注意：** 需要 `skills.enabled=true`。查询 Skills 是经过 review 的 SQL 模板：启动期会做只读/结构性安全校验，运行时仍会针对已解析的目标连接重新检查，包括 per-connection table allowlist。它们不再依赖纯启动期 trust 路径。 SQL／策略失败返回 `success=false`、`error_code`、`error`、可选 `hint`、`skill_name`、`connection_id` 和 `db_type`；参数、目标、Skill 范围、profile 和 schema readiness 错误仍可走协议 ToolError。策略拒绝先于 readiness 读取。

输入：
```json
{
  "skill_name": "sample-monthly-sales-report",
  "params": {"year": 2026, "month": 1}
}
```

### 11. `execute_mutation_skill`（Skills 扩展，可选）
用途：通过两阶段 preview/execute gate 执行预定义的写操作技能。

**注意：** 需要 `skills.enabled=true` 和 `skills.mutation.enabled=true`。遵循 validate → preview → execute 模式。

先准备[独立演示库](config/examples/README_ZH.md#受控写入示例)。在新建的 `demo_write` 上，订单 1 的初始状态为 `pending`。

```json
{
  "skill_name": "sample-update-order-status",
  "connection_id": "demo_write",
  "params": {"order_id": 1, "new_status": "confirmed"},
  "confirm": false
}
```

`confirm=false`（默认）返回预览和 `preview_token`。`confirm=true` 只有在同一次调用携带匹配的 `preview_token` 时才会执行写操作。每个可返回 payload 都包含
`execution_outcome`；结构化失败还带稳定 `error_code` 和脱敏 `error`。静态参数、
权限、Skill 或 token 拒绝仍抛 `ToolError`。客户端必须同时检查 `success` 和
`execution_outcome`：提交后响应阶段失败可能是
`success=false, execution_outcome=committed`，而异常或响应缺失对客户端仍是未知。
`committed` 只来自已校验受管计划保留下来的成功 adapter COMMIT 证据；
命令式自定义 Skill 成功为 `success=true, execution_outcome=unknown`，参考宿主将其作为
terminal unknown。自定义结果若缺失 `success`、类型错误或显式为 false，会成为
结构化 unknown 失败，不会被服务端升级。对 COMMIT 前清理，`rollback_failed`
表示 rollback 调用抛异常；`rollback_unconfirmed` 表示调用在本地正常返回，但事务/
连接无法提供充分的数据库侧证据。两者均为 `execution_outcome=unknown`，不得自动重试。
`MutationBase.run_execute()` 在命令式路径中由框架拥有：若自定义类直接覆盖它，或从中间自定义父类
继承了替代实现，discovery 会拒绝该 Skill。业务逻辑必须放在 `execute()` 或
`execute_with_binding()`，避免绕开框架的事务结论、错误脱敏与审计包装。Python
`@final` 用于提示类型检查器，loader 检查才是运行时强制；这仍不是不可信代码
sandbox。MCP 会直接调用基类 wrapper，因此 discovery 后替换子类同名方法也会被
忽略；可信代码仍可篡改框架基类或其它同进程对象。
`exact_transaction_outcome` 已不再支持。自定义 Skill 若需要单条语句的精确数据库
证据，必须继承 `ManagedMutationBase` 并声明有效的不可变 `ManagedMutationPlan`。
确认阶段使用 discovery 时缓存的计划，不调用 Skill 执行回调。该结论只覆盖这条
受管数据库语句，不证明模块导入、preview 回调、恶意同进程 monkeypatch 或其它
同一信任边界代码没有副作用。
受管 Skill 的 `preview_sql`、`bound_params` 在 token 签发前由框架从同一缓存计划
和最终 binding 生成。Skill 回调只提供业务说明、warnings 和 binding 所需状态；
自行提供这两个保留字段或解析失败都会返回工具错误，不签发 token。业务文字与估计值
仍是 Skill 提供的内容，需要审核。
`error_code` 是可扩展字符串集合：已公布含义保持稳定，但客户端不能假设不再增加，
应以身份校验、`success` 和 `execution_outcome` 为主；未知码绝不构成自动重试许可。
`managed_plan_resolution_failed` 表示确认期值解析在 adapter 写调用之前失败，
对应 `execution_outcome=not_executed`。
自 v3.8.1 起，`validation_failed` 结果可附加 `related_available_skills`：
被拒 Skill 自己的 `related_skills` 中、在同一连接当前可执行的写入 Skill 名称。
它是发现线索，不是建议、授权或批准；查找失败时省略，不改变原结果。
Copilot 等 Host 不会把 `outputSchema` 的字段说明交给模型，因此写入工具说明也写明了结果解读规则。
本版没有持久 operation ID 或回执查询。后来观察到业务状态符合请求预期，不能证明
请求级归因；未来查询不到回执，也不能单独证明已回滚，除非该协议已明确权威一致性、
处理中状态、保留期和 terminal-not-found 语义。暂缓设计的触发条件统一登记在
DRR-2026-061，不另建推测性计划文档。

### 12. `request_mutation_approval`（可选 MRTR 审批）

用途：为托管单语句 Mutation 准备不可变提案，通过可信 Host 收集批准，并在有效续接时执行一次。

**条件**：`skills.mutation.mrtr.enabled=true`、Skills 与写入均启用、完整目标授权、MCP `2026-07-28` 与客户端 form elicitation。默认不注册；旧协议或命令式 Skill 会明确拒绝，既有 preview/execute 工具保留。

请在[写入示例](config/examples/README_ZH.md#受控写入示例)的私有配置副本中启用 MRTR。下面的独立试验要求订单 1 仍为 `pending`。若已批准过同一变更，请另备新的测试库。

```json
{
  "skill_name": "sample-update-order-status",
  "params": {"order_id": 1, "new_status": "confirmed"},
  "connection_id": "demo_write"
}
```

首轮返回 `InputRequiredResult`，展示目标、Skill、规范化参数、SQL、绑定值和有效期限，不执行托管写入。Host 通过框架处理 input responses 与密封 request_state；模型无需复制原始令牌。服务端保存同一审阅快照（最多 64 KiB），缺回答时重发，不能重跑 preview 后沿用旧批准。

只有有效 accept 且布尔 `approve=true` 才进入共享执行边界。拒绝或取消关闭提案；原期限、绑定和原子单次消费继续生效。等待不占事务或行锁，重复续接不能授权第二次执行。消费后异常不恢复令牌；丢失响应或找不到状态不意味着“之前没有执行”。最终仍检查 `success` 和 `execution_outcome`，未知写入不得自动重试。

这验证了可信 Host 的批准消息与提案绑定，并不独立认证真实人类。参考 Host 的 `--flow mrtr` 与协议测试已经覆盖；具体 Codex/Copilot 的验收限制见 [实测记录](docs/validation/v3.8/V3_8_VALIDATION_ZH.md)。

### Skills 扩展详解（始于 v3.0）

Skills（技能）是预定义的、参数化的 SQL 操作，封装了常见的业务查询和数据变更逻辑。与核心工具 `query()` 允许 Agent 自由编写 SQL 不同，Skills 提供经过代码审查的 SQL 模板，Agent 只需传入参数即可执行，无需（也无法）自行编写 SQL。

**为什么需要 Skills？**
- **降低出错概率**：复杂的多表 JOIN、聚合查询容易出错，预定义模板确保 SQL 正确性
- **安全写操作**：核心工具仅支持只读查询（SELECT），Skills 通过服务端强制的 preview/token gate 和 best-effort 审计元数据支持写操作；可信 Host 可通过保留的 preview 流程或可选 v3.8 MRTR 收集批准
- **效率提升**：Agent 无需多轮探索表结构再编写 SQL，一步调用即可完成
- **可扩展**：开发者可以根据业务需求自行添加新的 Skill

#### 示例 1：`sample-monthly-sales-report`（查询技能）

**目标**：生成指定月份的每日销售汇总报告，包含日收入、订单数量和平均订单金额。

**目录结构**：
```
skills/sample-monthly-sales-report/
├── skill_def.md    # 技能定义（YAML 元数据 + 使用说明）
└── query.sql       # SQL 模板
```

**`skill_def.md` 中的元数据**（YAML frontmatter）：
```yaml
name: sample-monthly-sales-report   # 必填；必须与 skill 目录名一致
type: query              # 只读查询，不修改数据
source: query.sql        # 显式声明关联的执行文件（必填）
risk: low                # 低风险
databases: [mysql]       # 可选：支持的数据库类型（省略 = 全部）
# connection_ids: [sales_primary, sales_reporting] # v3.7 可选部署专用范围
params:
  year: {type: int, required: true, description: "年份，如 2026"}
  month: {type: int, required: true, min: 1, max: 12, description: "月份 (1-12)"}
triggers:                # 关键词提示，帮助 Agent 匹配到此技能
  - monthly sales
  - revenue report
  - sales summary
```

**`query.sql` 内容**：
```sql
SELECT
    DATE(order_date) AS date,
    COUNT(*) AS order_count,
    SUM(amount) AS revenue,
    ROUND(AVG(amount), 2) AS avg_order_value
FROM orders
WHERE YEAR(order_date) = :year
  AND MONTH(order_date) = :month
GROUP BY DATE(order_date)
ORDER BY date ASC
```

**调用方式**：Agent 通过 `execute_query_skill` 工具调用：
```json
{"skill_name": "sample-monthly-sales-report", "params": {"year": 2026, "month": 1}}
```

**工作原理**：服务器启动时，`sql_safety_executor.skills.catalog.SkillCatalog` 扫描 `skills/` 目录，解析 `skill_def.md` 的 YAML frontmatter，读取 `source` 字段声明的源文件，并通过共享结构性策略检查；执行时完整结构化策略在 schema readiness 之前检查目标连接与显式依赖。运行时，Agent 传入参数 `year` 和 `month`，服务器通过 SQLAlchemy 的参数化绑定（`:year`、`:month`）安全地执行查询，防止 SQL 注入。

#### SQLite 对应版本：`sample-monthly-sales-report-sqlite`

仓库同时提供 `sample-monthly-sales-report-sqlite`，用于示例 SQLite 数据库。它刻意做成独立 Skill，而不是在 MySQL Skill 里写方言分支：

```yaml
name: sample-monthly-sales-report-sqlite
type: query
source: query.sql
risk: low
databases: [sqlite]
profiles: [demo]
params:
  year: {type: int, required: true, description: "Year (e.g. 2026)"}
  month: {type: int, required: true, min: 1, max: 12, description: "Month (1-12)"}
category: reporting
related_skills:
  - sample-monthly-sales-report
```

SQLite 查询使用 demo schema 中的 `orders.total_amount` 字段和 ISO-8601 文本日期：

```sql
SELECT
    date(order_date) AS date,
    COUNT(*) AS order_count,
    COALESCE(SUM(total_amount), 0) AS revenue,
    ROUND(AVG(total_amount), 2) AS avg_order_value
FROM orders
WHERE order_date >= printf('%04d-%02d-01', :year, :month)
  AND order_date < date(printf('%04d-%02d-01', :year, :month), '+1 month')
GROUP BY date(order_date)
ORDER BY date ASC
```

仓库内置的 `sample-monthly-sales-report`、`sample-monthly-sales-report-sqlite`、`sample-update-order-status` 和 `sample-reset-order-to-pending` 都标记为 `profiles: [demo]`，因为它们依赖 demo `orders` schema。开启 `skills.readiness.check_schema=true` 时，如果目标连接没有所需表，或数据库 metadata 不可用而无法验证 readiness，`available_only=true` 都会默认隐藏这些 Skill。方言相关 query SQL 保持为独立 Skill，跨数据库 mutation 则显式声明两种受支持类型；这能保持启动期校验简单，并让 `available_only` 对 Agent 的过滤结果更加确定。

#### 示例 2：`sample-update-order-status`（写操作技能）

**目标**：安全地更新订单状态，使用状态机约束防止非法转换（例如不能直接从 "pending" 跳到 "delivered"）。

**目录结构**：
```
skills/sample-update-order-status/
├── skill_def.md                  # 技能定义
├── mutation.py                   # preview 逻辑 + 不可变受管写计划
└── references/
    └── status-transitions.md     # 状态转换规则文档
```

**元数据**：
```yaml
name: sample-update-order-status
type: mutation                     # 写操作
source: mutation.py                # 已校验的实现文件
risk: medium                       # 中等风险
requires_confirmation: true        # 请求 preview/execute 与客户端确认 UX；不证明人类身份
params:
  order_id: {type: int, required: true, description: "订单 ID"}
  new_status: {type: str, required: true, 
    enum: [pending, confirmed, shipped, delivered, cancelled, returned],
    description: "目标状态"}
```

**状态转换规则**（内置于 `mutation.py`）：
```
pending    → confirmed, cancelled
confirmed  → shipped, cancelled
shipped    → delivered, returned
delivered  → returned
cancelled  → (终态，不可转换)
returned   → (终态，不可转换)
```

**两阶段调用流程**：

1. **预览**（`confirm=false`，默认）—— 只看不做：
```json
{"skill_name": "sample-update-order-status",
 "connection_id": "demo_write",
 "params": {"order_id": 1, "new_status": "confirmed"},
 "confirm": false}
```
返回将要执行的 SQL、预期影响，以及随机 256-bit、对 API 调用方不透明的
bearer `preview_token` handle，不实际修改数据。

2. **执行**（`confirm=true`）—— 确认并验证 token 后写入：
```json
{"skill_name": "sample-update-order-status",
 "connection_id": "demo_write",
 "params": {"order_id": 1, "new_status": "confirmed"},
 "confirm": true,
 "preview_token": "<preview 返回的 token>"}
```

服务端 Store record 会绑定 skill name、skill version、规范化后的 params、解析后的
`connection_id`、DB 类型、过期时间，以及最小 preview-time execution state。
Handle 只能使用一次：execute 会在命令式动态 validation 或受管/命令式数据库写入前
原子匹配并消费 record；若此后 validation、数据库、timeout、audit 或响应失败使结果不确定，调用方
必须先核查当前业务状态，再决定是否进行新的 preview/mutation，不能盲目重试。
静态 request/policy 拒绝或 request-binding 不匹配不会消耗有效 record。默认有效期
为 `skills.mutation.preview.ttl_seconds=300`，有效范围是 `1-86400` 秒。进程内
memory store 在重启时丢失全部未消费 handle。Preview 与 execute 必须到达同一
进程；跨 worker/跨副本 mutation 不受支持，且绝不会开放 stateless token acceptance。

客户端不得解析 token 或依赖其内部格式。Token 必然经过授权客户端，并可能进入
模型上下文；客户端应尽量避免持久保存和日志记录，并保护上下文与日志的访问。
Bearer confidentiality 在 token 消费或过期前仍然重要；短 TTL、精确绑定和一次性
消费只能限制、不能消除泄露影响。适用工具 metadata 中的短
`preview_token_id` 仅用于客户端关联；audit 和 telemetry 既不持久化完整 token，
也不持久化这个短标识。

**安全机制**：
- **状态机验证**：`validate()` 检查当前状态是否允许转换到目标状态
- **Preview token 绑定**：`confirm=true` 必须携带匹配预览调用返回的 token
- **一次性消费**：一个 token 最多授权一次 execute 尝试；结果不确定时不自动重试
- **Preview 状态绑定**：受管 Skill 通过 `build_execution_binding()` 捕获展示状态；
  确认阶段把 binding 解析进缓存 SQL 谓词，不再调用 Skill Python
- **失败 preview 处理**：preview 结果含 `error` 或报告 `success=false` 时不签发 token
- **乐观锁**：执行时使用 `WHERE status = :expected_status`，并在 COMMIT 前强制 `expected_rowcount=1`；零行或多行都会回滚
- **事务结论**：只有确认 rollback 的提交前失败才报告 `rolled_back`；COMMIT 回执失败报告 `unknown`；MySQL 保证仅限事务性 InnoDB DML
- **读取分析绑定**：MySQL 同步核验分析对应的原 SQL；合法匹配调用和原参数保持正常，错配在执行器前拒绝。
- **SQLite 写入**：DML 前建立真实事务，完成并关闭 RETURNING 后核对直接受影响行数，按物理事务证据确认回滚；`unknown` 仍不得自行重试。触发器／级联修改和返回行不加入直接计数。见[契约与验证](docs/validation/v3.8/V3_8_2_SQLITE_WRITE_TRANSACTIONS_2026_10_22_ZH.md)。
- **审计日志**：mutation preview/execute 路径尝试 best-effort 写入 JSONL 审计文件；审计写入失败不会回滚数据变更

#### 示例 3：`sample-reset-order-to-pending`（跨数据库 Demo Reset）

这个 demo/test Skill 接收 `order_id` 和前一项 live-test mutation 应产生的准确
非 `pending` 状态。目标在已 review 的代码中固定为 `pending`，SQL 同时兼容
MySQL 和 SQLite：

```yaml
name: sample-reset-order-to-pending
type: mutation
source: mutation.py
risk: medium
requires_confirmation: true
idempotent: false
databases: [mysql, sqlite]
# connection_ids: [orders_demo_mysql, orders_demo_sqlite]
profiles: [demo]
tables: [orders]
params:
  order_id: {type: int, required: true, min: 1}
  expected_status: {type: str, required: true,
    enum: [confirmed, shipped, delivered, cancelled, returned]}
```

reset 会先断言当前状态等于调用方的 `expected_status`；preview 展示并绑定这个
状态，execute 再把它放入
`WHERE id=:order_id AND status=:expected_status`。因此一次调用同时是测试结果
断言和补偿性清理 mutation。它不是事务回滚或生产订单重开 API；前一次写入提交后，
清理仍可能失败。

受支持 schema 必须把 `orders.id` 定义为 `PRIMARY KEY` 或 `UNIQUE`。注释中的
aliases 在部署者启用前不是 route 或权限。该 Skill 会刻意形成
`pending -> X -> pending`；应使用专用 demo/test 记录，避免同一订单存在重叠
preview，并优先为每个 live-test 场景启动新的 stdio server 进程。

#### 如何添加自定义 Skill

仓库示例统一使用保留前缀 `sample-`。自定义 Skill 请使用不带此前缀的目录，
例如 `skills/my-report/`。Git 默认忽略 `skills/` 的直接子目录，仅放行
`.gitignore` 中明确列出的四个内置示例目录；框架 SDK 已移入安装包。
新建的 `sample-*` 目录也会被忽略；新增内置示例时需同步更新 `.gitignore`。
目录名仍须与 frontmatter 的 `name` 一致。
此前缀仅用于仓库命名与版本管理，不授予执行权限或受管计划资格；元数据/路径校验、
Mutation 开关、连接白名单和受管计划校验仍然生效。

`skills/SKILLS.md` 是可显式导出的本地清单，v3.8 服务启动不自动写出；旧 `skills/_audit.jsonl` 仍被忽略，当前默认审计路径由 skills.toml 所在目录解析为 `../logs/skill_audit.jsonl`。共享示例说明保留在本文和各示例的 `skill_def.md` 中。
`.gitignore` 不会自动停止跟踪已有自定义文件；可使用
`git rm --cached -r -- skills/my-report/` 将已有目录移出索引，同时保留本地文件。
若配置其它可信 `skills.directory` 或审计路径，需要为这些路径补充忽略规则。
现有配置升级请参阅[名称迁移表](docs/releases/RELEASE_NOTES_v3_7.md#sample-skill-names-and-local-files)。

部署或重启服务前，应审核自定义 Skill 的所有文件及其依赖。Git 忽略规则不影响
发现流程，也不提供执行隔离：`skills.mutation.enabled=true` 时 mutation 模块会在 discovery 阶段导入，
执行模块顶层的 Python 代码。数据库账号应遵循最小权限原则，并将实际 Skill
目录与连接策略一起审核，详见[技能安全规范](docs/security/SAFETY.md#11-mutationpy-execution-constraints)。

**查询技能**（只读）：
1. 在 `skills/` 下创建目录，如 `skills/my-report/`
2. 编写 `skill_def.md`（YAML frontmatter + 说明文档），须包含 `source` 字段指向 SQL 文件（如 `source: my-report.sql`）
  - frontmatter 中的 `name` 为必填，必须与目录名一致，并满足 `^[a-z0-9][a-z0-9-]*$`
  - 未知 frontmatter 字段和重复 YAML mapping key 会被拒绝，避免安全字段
    拼写错误后被静默忽略；未来自定义 metadata 需使用明确支持的扩展字段
  - 可选 `connection_ids` 必须是合法别名标识符的非空列表。只有当前部署已
    配置的成员可以执行；portable Skill 中未配置的成员会保留并显示 unavailable。
    它只收窄目标；省略时保持旧行为，调用不传 `connection_id` 时仍使用全局
    默认连接，不会自动选择列表第一项
3. 编写对应的 `.sql` 文件（使用 `:param_name` 作为参数占位符），文件名须与 `source` 字段一致
4. 重启服务即可自动发现和注册

v3.8 扩展从安装包导入 SDK，不再向 `sys.path` 注入 `skills/_lib`：

```python
from sql_safety_executor.skills import (
    ManagedMutationBase, ManagedMutationPlan, ManagedMutationValue,
    MutationBase, OperationError,
)
```

业务错误使用 `OperationError`，由 MCP 边界转换；完整导入迁移表见 [配置指南](docs/guides/CONFIGURATION_ZH.md#扩展导入与切换)。外部目录必须显式配置且可信，定义/源码解析后仍需留在目录内；这些检查不构成 Python 沙箱。

**写操作技能**（mutation）：
1. 同上创建目录和 `skill_def.md`（`type: mutation`），须包含 `source` 字段指向 Python 文件（如 `source: mutation.py`）
2. 优先编写继承 `ManagedMutationBase` 的具体 `Mutation` 类，声明不可变
   `ManagedMutationPlan`：一条直接参数化 INSERT/UPDATE/DELETE、命名值来源、
   `expected_rowcount` 和可选结果字段。`validate()`、`preview()` 与可选的
   `build_execution_binding()` 仅服务 preview；所有可变条件都必须进入 SQL 谓词。
   受管 `preview()` 只返回业务说明、warnings 和状态，删除自行生成的
   `preview_sql`、`bound_params`；框架负责生成，并在 token 签发前拒绝未解析的 SQL/
   结果值。[结果保留字段清单](docs/security/SAFETY.md#11-mutationpy-execution-constraints)
3. 只有无法用一条语句表达、且经过信任审查的工作流才使用 `MutationBase`。实现
   `validate()`、`preview()`、`execute()`，需要时再实现 binding 方法；整个操作始终
   返回 `execution_outcome=unknown`
4. 不要覆盖 `run_execute()`，也不要通过中间自定义父类替换；它是命令式路径的框架包装器
5. 删除 `exact_transaction_outcome`；discovery 会拒绝这个旧标志。受管资格来自已
   校验的 plan 类型，不来自 Skill 名称、文件路径、布尔声明或 Python 返回对象
6. 设置 `skills.enabled=true` 和 `skills.mutation.enabled=true`，将目标加入 `skills.mutation.allowed_connections`，再在该连接设置 `mutation.enabled=true` 并将 Skill 名称加入 `mutation.skills`。所有条件都必须满足，包括默认连接；数据库账户也须具备对应权限。
7. 审核 Skill 代码与连接策略后，重启服务

> **关于 `source` 字段**：`source` 是必填字段，显式声明技能定义文件（`skill_def.md`）与执行文件的关联。
> 这遵循**显式配置原则**（Explicit Configuration），与 GitHub Actions（`action.yml` 的 `main` 字段）、
> npm（`package.json` 的 `main` 字段）等行业标准一致。
> `source` 文件名会经过安全校验：禁止路径遍历、后缀须匹配 `type`（query→`.sql`, mutation→`.py`）。

设计背景请参阅 [MCP_AGENTS_SKILLS_DESIGN.md](docs/architecture/MCP_AGENTS_SKILLS_DESIGN.md) 和[历史 Skills 安全策略](docs/security/SAFETY.md)。当前部署与扩展契约以 [v3.8 配置指南](docs/guides/CONFIGURATION_ZH.md)及[安全边界](docs/security/V3_8_SECURITY.md)为准。

#### Skills 设计架构

**Skill 生命周期**

每个 Skill 从编写到运行经过三个阶段。核心设计决策是**将启动期 artifact 校验与运行时目标连接策略执行分离**。启动期会尽早拒绝格式错误或结构上不安全的 Skill artifact；运行时仍会解析目标连接，并执行 DB 兼容性、schema readiness、per-connection allowlist、参数校验、执行控制、metadata、audit 和 telemetry。

```mermaid
flowchart LR
    subgraph Author["阶段 1: 编写"]
        D1["skill_def.md\nYAML 元数据\n+ 文档"]
        D2["query.sql\nSQL 模板"]
        D3["mutation.py\nPython 逻辑"]
    end

    subgraph Startup["阶段 2: 服务启动 — discover()"]
        S1["扫描 skills/ 目录"]
        S2["解析 YAML frontmatter"]
        S3["结构化 SQL 策略\nPolicyDecision"]
        S4["写入启用时导入 Mutation 类\nimportlib.util"]
        S5["写入实例目录快照\nSkillCatalog"]
        S6["可选导出清单"]
    end

    subgraph Runtime["阶段 3: 运行时 — Agent 交互"]
        R1["list_skills()\n元数据目录"]
        R2["get_skill_detail()\n缓存参数 schema"]
        R3["execute_query_skill()\n缓存 SQL + 参数"]
        R4["execute_mutation_skill()\n缓存类 + 参数"]
    end

    D1 --> S1
    D2 --> S1
    D3 --> S1
    S1 --> S2 --> S3 & S4
    S3 --> S5
    S4 --> S5
    S5 -.-> S6
    S5 -.->|"内存缓存"| R1 & R2 & R3 & R4
```

> 启动时校验遵循 **fail-fast 原则**——如果 Skill 的 SQL 不安全或其源模块格式错误，
> 服务器在启动时拒绝注册，而不是在首次运行时才报错。
> 这与 [MCP 规范 §7 — 安全](https://modelcontextprotocol.io/specification/2025-03-26/basic/security) 一致：
> *"Validate all inputs"* 和 *"Implement proper access controls."*

**Mutation 两阶段执行流程**

写操作 Skill 提供供审核的中间 preview，借鉴 [Anthropic Building Effective Agents](https://www.anthropic.com/engineering/building-effective-agents) 中在工作流步骤间加入程序检查的思路；这是本项目的设计，并非 Anthropic 规定的协议。Agent 可以检查它；只有客户端/host 实际展示并收集决定时，用户才会参与审阅。

```mermaid
sequenceDiagram
    participant Agent
    participant MCP as MCP Server
    participant Mutation as MutationBase
    participant Adapter as DatabaseAdapter
    participant Audit as AuditLogger
    participant DB as Database

    Note over Agent,DB: 阶段 1: 预览 (confirm=false)
    Agent->>MCP: execute_mutation_skill(skill_name, params, false)
    MCP->>MCP: validate_name() + validate_params()
    MCP->>Mutation: validate(params)
    Mutation->>DB: SELECT 查询当前状态
    DB-->>Mutation: 当前记录
    MCP->>Mutation: preview(params)
    Mutation-->>MCP: 业务说明 + binding 状态
    MCP->>Mutation: build_execution_binding(params, validation, preview)
    Mutation-->>MCP: 最终 binding
    MCP->>MCP: 解析计划值、生成 SQL/bound_params、签发 token
    MCP-->>Agent: 预览 + preview_token（无框架写入）

    Note over Agent,DB: 阶段 2: 确认执行 (confirm=true)
    Agent->>MCP: execute_mutation_skill(skill_name, params, true, preview_token)
    MCP->>MCP: validate_name + validate_params（重新校验）
    MCP->>MCP: 查询 handle、比较请求绑定并原子消费
    MCP->>MCP: 解析缓存 ManagedMutationPlan + preview binding
    MCP->>Adapter: execute_write(UPDATE ... WHERE status=:expected, expected_rowcount=1)
    Adapter->>DB: BEGIN → UPDATE → COMMIT
    DB-->>Adapter: rowcount
    MCP->>Audit: log(操作详情)
    MCP-->>Agent: 执行结果
```

> **设计参考**：
> - 优先简单、可组合的工作流，收益明确时才增加复杂度（概括）。— [Anthropic, Building Effective Agents](https://www.anthropic.com/engineering/building-effective-agents)。受管单语句路径是本项目对该建议的应用。
> - 受管确认不会重复 Python `validate()`。它通过 preview-bound SQL 谓词和 COMMIT
>   前行数约束防止 TOCTOU；命令式 Skill 仍会再次校验，但整个操作只能报告 `unknown`
> - 参数绑定使用 SQLAlchemy `text()` + 参数字典，遵循 [OWASP SQL 注入防护](https://cheatsheetseries.owasp.org/cheatsheets/SQL_Injection_Prevention_Cheat_Sheet.html) 规范

**skill_def.md 格式设计**

`skill_def.md` 采用 YAML frontmatter + Markdown body 的分层设计，服务于不同的受众：

- **YAML frontmatter**（上半部分）：由 `sql_safety_executor.skills.catalog.SkillCatalog` 在服务启动时机器解析，提取 `name`、`type`、`params` 等结构化字段用于注册和校验。Agent 通过 `list_skills()` 和 `get_skill_detail()` 获取这些元数据（经过格式化），而非直接读取文件。
- **Markdown body**（下半部分）：面向开发者的自然语言文档（使用说明、工作流提示、注意事项等）。**不会发送给 Agent**——这是与标准 Agent Skills 的关键差异：标准 SKILL.md 的 body 是给 Agent 读的指令，而本项目的 body 是给人读的文档。
- **参数约束声明**：`type`/`min`/`max`/`enum` 在 YAML 中声明，由 `validate_params()` 统一执行。Skill 作者无需在代码中重复实现验证逻辑。

**示例**——以 `sample-monthly-sales-report` 的 `skill_def.md` 为例：

```yaml
---
name: sample-monthly-sales-report          # 名称约束：^[a-z0-9][a-z0-9-]*$
type: query                         # query | mutation
source: query.sql                   # 显式声明执行文件（必填，后缀须匹配 type）
risk: low                           # low | medium | high
databases: [mysql]                  # 可选：支持的数据库类型（省略 = 全部）
# connection_ids:                   # v3.7 可选部署专用范围
#   - orders_primary
#   - orders_reporting
params:                             # 参数 schema（Server 侧强制校验）
  year: {type: int, required: true} #   → validate_params() 检查类型
  month: {type: int, required: true,
          min: 1, max: 12}          #   → 范围约束，阻止越界
triggers:                           # 关键词提示（Agent 匹配用）
  - monthly sales
  - revenue report
---
## Usage                            ← Markdown body：仅开发者可见
execute_query_skill("sample-monthly-sales-report", {"year": 2026, "month": 1})

## Notes
- 使用 MySQL YEAR()/MONTH() 函数，SQLite 需替换
```

上例中，Server 从 YAML 提取参数 schema 后：
1. Agent 调用时传入 `{"year": 2026, "month": 13}` → Server 拒绝（`month` 超出 `max: 12`）
2. Agent 传入未定义参数 `{"year": 2026, "month": 1, "limit": 10}` → Server 拒绝（`unexpected` 参数）
3. Agent 传入 `{"year": "2026", "month": "1"}` → Server 自动类型转换（`_coerce_type()` → `int`）

这遵循 Google 的 [Function Calling 最佳实践](https://ai.google.dev/gemini-api/docs/function-calling#best_practices)：*"Use strong schema: specify types, limits, enums, and valid patterns"* ——在 schema 层面约束参数，而非依赖 Agent 的自然语言理解。

**行业最佳实践对齐**：
| 最佳实践 | 来源 | 本项目实现 |
|----------|------|-------------|
| *"Offload the burden from the model and use code where possible."* | [OpenAI — Function Calling (2025)](https://platform.openai.com/docs/guides/function-calling#best-practices-for-defining-functions) | Skills 预制 SQL/Python 逻辑，Agent 只传参数 |
| *"Use clear and descriptive function/parameter names and descriptions."* | [Google Gemini — Function Calling](https://ai.google.dev/gemini-api/docs/function-calling#best_practices) | YAML frontmatter 提供结构化的名称、描述和参数约束 |
| 优先简单、可组合的工作流（概括） | [Anthropic — Building Effective Agents](https://www.anthropic.com/engineering/building-effective-agents) | 本项目设计：受管 plan 指定一条框架执行的语句 |
| *"Validate all inputs"* | [MCP 规范 §7 — 安全](https://modelcontextprotocol.io/specification/2025-03-26/basic/security) | Skills 执行调用校验 skill 名称和参数；基础工具使用 SQL/table 专用校验 |
| 参数化查询 | [OWASP — SQL 注入防护](https://cheatsheetseries.owasp.org/cheatsheets/SQL_Injection_Prevention_Cheat_Sheet.html) | SQLAlchemy `text()` + 参数绑定，零字符串拼接 |

完整设计详情、执行流程图和行业最佳实践对齐分析，请参阅 [MCP_AGENTS_SKILLS_DESIGN.md](docs/architecture/MCP_AGENTS_SKILLS_DESIGN.md)。

## 依赖要求

- Python 3.12+，MySQL 或 SQLite 数据库。
- SQLite 连接要求实际启动服务的 Python 加载 SQLite 3.53.1 或以上。可用该解释器执行 `python -c "import sys, sqlite3; print(sys.executable, sqlite3.sqlite_version)"`。低于下限时，首次尝试使用 SQLite 别名会返回 `sqlite_runtime_unsupported` 并报告两个版本。MySQL 别名仍可使用。[配置与迁移](docs/guides/CONFIGURATION_ZH.md#sqlite-runtime-minimum)
- FastMCP 4.0.10 / MCP SDK 2.2.0；SQLAlchemy、SQLGlot、PyMySQL、Pydantic 和 PyYAML 等依赖由 `pyproject.toml` 管理、`uv.lock` 锁定。
- AutoGen 示例采用独立环境，不进入核心运行依赖。间接依赖中可能存在 python-dotenv，不代表项目继续支持旧配置。

## 测试

默认 pytest 通过 `pyproject.toml` 只收集 `tests/`，使用隔离的临时配置和 SQLite fixture，不加载本地 `.env`。可选 MySQL 集成检查需显式设置 `RUN_MYSQL_INTEGRATION_TESTS=1` 并导出测试凭据；这只是测试夹具接口，不是服务端环境配置回退。

当前验收使用[统一契约验证入口](scripts/validation/README.md)。确定性 `fast` 通过仍将实库标为未验；`release` 显式运行隔离 SQLite／MySQL 矩阵。验收安装包时须使用正常安装 wheel 的解释器且省略 `--source`。缺少环境或发布出现意外跳过时不能算通过。依赖／运行环境升级后，即使产品源码未变也须相关复验；baseline 比较不自动复用旧结果。

**10 月 22 日本机验证：** 正常安装 wheel **3541 项通过／初始四项可选跳过**，随后 **860 次应用调用**和**四项实际 MySQL 测试零跳过通过**。GitHub Hosted 发布工作流尚未运行。这些检查不新增模型 token 或性能收益结论，见[证据与限制](docs/validation/v3.8/V3_8_2_PORTABLE_RELEASE_GATES_2026_10_22_ZH.md)。以下早期记录保留各自时点与范围。

开发测试使用独立环境。下方命令在项目根目录的 POSIX shell 中运行。

```bash
UV_PROJECT_ENVIRONMENT=.venv-dev uv run --frozen --managed-python --python 3.12.14 pytest -q -rs
UV_PROJECT_ENVIRONMENT=.venv-dev uv run --frozen --managed-python --python 3.12.14 pyright
uv build
```

[`139d53a` 的远端 CI](https://github.com/Firstmeridian/llm-sql-safety-executor-mcp/actions/runs/36330541822) 已完整通过：**786 passed、4 skipped**，类型、构建和安装后 wheel 验证均成功。此前 `1be44b4` 的失败和本地结果保留在[9 月 27 日记录](docs/validation/v3.8/V3_8_REVIEW_FIXES_2026_09_27_ZH.md)。[9 月 28 日复评](docs/validation/v3.8/V3_8_REREVIEW_2026_09_28_ZH.md)进一步修复 Query Skill 静态策略发现，干净副本本地验证为 **792 passed、4 skipped**；这次新补丁仍待远端 CI。四项 MySQL 实库测试未启用，原生 MRTR UI 验收继续单独记录。

后续[本地实测与原生重连测试](docs/validation/v3.8/V3_8_LIVE_REVIEW_2026_09_26_ZH.md)验证了 MySQL 连通/基础读取及原生 SQLite 预览、执行和补偿。三个隔离上下文 GPT-6 Luna 各完成六轮任务（共 22 次调用，未观察到误访问）；主持者写入试验的夹具已恢复。这与四项跳过的 MySQL 集成测试分别记录，不代表原生 MRTR、人工审批 UI 或 MySQL 写入已通过。原生子代理未暴露 usage/协商协议，不据此推算费用或协议版本。

**10 月 1 日提交前检查：** 完整待提交 v3.8.0 改动经干净副本、锁定依赖验证，结果为 **793 passed、4 skipped**，三项警告均为已有旧协议日志弃用。Pyright、sdist/wheel 构建及仓库外安装后验证通过。版本仍为 **3.8.0**；新提交的远端 CI 和剩余原生 UI 项目分别管理，详见[最终本地验证](docs/validation/v3.8/V3_8_MRTR_NATIVE_2026_10_01_ZH.md)。

**v3.8.1 检查（10 月 1 日）：** 加入拒绝恢复线索后，本地全量测试为 **796 passed、4 skipped**，Pyright 0 errors；随后加入结果解读引导后为 **797 passed、4 skipped**，加入按连接读取策略指导后为 **799 passed、4 skipped**，修复服务器状态读取、MySQL 表名大小写并加入结构化索引后为 **820 passed、4 skipped**。这些结果来自现有开发环境，不是干净副本，未宣称构建或远端 CI 结果。见 [v3.8.1 说明](docs/releases/RELEASE_NOTES_v3_8.md#v381--skill-rejection-recovery-clue-october-1-2026)。

### 测试脚本

以下示例沿用[服务运行环境](#sqlite-quickstart)，请按实际安装位置替换 Python 路径。

#### 1. `scripts/query.py` — 核心查询检查

通过与 MCP 相同的完整读取策略执行查询，并实际连接所选数据库；仅在适当的测试目标运行：

```bash
.venv-mcp/bin/python scripts/query.py --config config/examples/sqlite/server.toml \
  --connection-id demo 'SELECT 1 AS value'
```

#### 2. `scripts/inspect_mcp.py` — MCP 协议检查

启动新 stdio 子进程，展示协商协议、工具定义、instructions 和配置连接，不主动执行数据库探测或业务查询：

```bash
.venv-mcp/bin/python scripts/inspect_mcp.py --config config/examples/sqlite/server.toml --mode auto
.venv-mcp/bin/python scripts/inspect_mcp.py --config config/examples/sqlite/server.toml --mode legacy
```

启动仍会加载已启用的可信 Skill。仅需离线检查时使用 `config check/explain`；`scripts/check_prompt_contract.py` 可检查已安装提示词。详情见[客户端指南](docs/guides/TEST_MCP_CLIENT_GUIDE.md)。

## 本项目的其它文档

- [配置示例说明](config/examples/README_ZH.md)包含三文件参考模板与 SQLite、MySQL、多连接和受控写入示例。
- [MCP Apps 只读分析界面](docs/guides/MCP_APPS_ZH.md)：可选表格／图表／表单、开关边界、生命周期及 [真实宿主验收](docs/guides/MCP_APPS_HOST_ACCEPTANCE_ZH.md)
- [v3.8 配置与迁移](docs/guides/CONFIGURATION_ZH.md)：三文件 TOML、权限变化、SDK 导入与部署切换
- [v3.8 实施决策](docs/architecture/V3_8_IMPLEMENTATION_ZH.md)：包结构、状态归属及参考稿评审
- [v3.8 安全边界](docs/security/V3_8_SECURITY.md)：可信 Python/Host、MRTR、审计与未知结果
- [v3.8 发布说明](docs/releases/RELEASE_NOTES_v3_8.md)及[验收记录](docs/validation/v3.8/V3_8_VALIDATION_ZH.md)
- [文档索引](docs/README_ZH.md)：区分当前契约与历史资料

- [Skills 设计文档](docs/architecture/MCP_AGENTS_SKILLS_DESIGN.md)：v3.0 Skills 扩展层架构和设计决策
- [历史 Skills 安全策略](docs/security/SAFETY.md)：旧版安全治理说明；当前边界以上方 v3.8 文档为准
- [v3.5-v3.7 命名连接、Skills 与批准流程说明](docs/guides/V3_5-V3_7_SKILLS_GUIDE_ZH.md)：解释命名连接、Mutation 写策略、preview-token、Skill 连接范围、单 mutation worker 与批准边界
- [v3.5 发布说明](docs/releases/RELEASE_NOTES_v3_5.md)：命名多连接版本摘要、兼容性、限制和验证证据
- [v3.6/v3.6.1 发布说明](docs/releases/RELEASE_NOTES_v3_6.md)：Mutation preview-token、命名写策略、execution binding 修复与同进程部署边界定稿
- [v3.7/v3.7.3 发布说明](docs/releases/RELEASE_NOTES_v3_7.md)：v3.7 能力、事务结论及当前连接路由/工具契约修正
- [设计风险登记表](docs/security/DESIGN_RISK_REGISTER_ZH.md)：长期维护的设计、安全与运维风险登记
- [可行性分析](docs/architecture/LLM_TO_MCP_FEASIBILITY_ANALYSIS.md)：LLM 到 MCP 转换的详细分析
- [原始上下文](GEMINI.md)：项目背景和开发指南
- [重构日志](REFACTORING_LOG_ZH.md)：持续维护重构决策与验证记录（v2.0 — v3.8）
- [MCP 客户端测试指南](docs/guides/TEST_MCP_CLIENT_GUIDE.md)：通过客户端测试 MCP 服务器的指南
- [MCP Agent 编排行为验证方法](docs/guides/MCP_AGENT_BEHAVIOR_VALIDATION_ZH.md)：验证 Agent 自然工具选择、重复调用、连接路由和渐进披露效果
- [MCP 工具契约与评测指南](docs/guides/PROMPT_ENGINEERING_BEST_PRACTICES.md)：面向本项目的工具 schema、描述、instructions、安全边界与评测指南
- [Agent 示例开发日志](examples/autogen/AGENT_DEVELOPMENT_ZH.md)：AutoGen 多智能体示例的设计与决策

## 贡献

1. Fork 仓库
2. 创建功能分支（`git checkout -b feature/amazing-feature`）
3. 进行更改并进行适当的测试
4. 为新功能添加测试
5. 根据需要更新文档
6. 提交 Pull Request

## 支持

对于技术问题、功能请求或疑问：
- 在 GitHub 仓库中创建 issue
- 包含相关错误消息和配置详细信息
- 提供重现问题的步骤

---
