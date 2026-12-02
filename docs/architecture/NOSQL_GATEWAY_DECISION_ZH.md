# NoSQL（MongoDB / Redis）接入架构决策

日期：2026-11-30。状态：路线提议，尚未实现 NoSQL 支持。
网关源码基线：`d259cf0`（v3.8.3）。

本轮只新增决策文档和索引，不改变运行时代码、配置、依赖或 SQL 工具；
未连接 MongoDB / Redis，也未部署或运行官方 MCP。
以下阶段是后续实施的准入条件，不是已通过的测试或发布承诺。

## 1. 决策摘要与项目价值

**优先保留网关保证，受管业务首选原生驱动上的薄适配；官方 MCP 可独立使用，
满足相同约束时也可成为只读 Skill 的执行后端。**
不复制官方 MCP 的完整工具集，不把透明代理或挂载本身当作安全增强。

官方 MCP 的价值是数据库能力覆盖、生态集成和厂商维护。
本项目的价值是把业务意图收敛为服务端执行的受审操作：Agent 选择 Skill、
提交业务参数，网关决定已授权的目标、操作形状和限制，并准确说明结果证据。
渐进式发现、定义快照、参数校验、预览绑定和一致的结果解释可以减少重复业务逻辑，
但不据此宣称比所有官方工具更安全，或未经测量便承诺更低 token / 延迟成本。

这也不是标准 Agent Skills 与 MCP 二选一的问题。`skill_def.md` 是本项目的
服务端操作契约，不仅是教 Agent 如何调用工具的说明；改用上游 MCP 执行，
仍需保留服务端契约。反之，官方服务也可以增加业务工具：
MongoDB 已提供嵌入和自定义工具接口，不能以“官方只有底层操作、无法扩展”
作为本项目存在的理由。

| 场景 | 当前选择 | 限制 |
| --- | --- | --- |
| 自由探索、开发诊断、厂商特性 | 独立使用官方 MCP | 独立授权与入口，不宣称受本网关治理 |
| 稳定、受限的业务读取 | Skill + 原生驱动薄适配 | 只实现必要操作，逐后端验证权限、预算和编码 |
| 上游已有合适的只读业务执行能力 | Skill 显式委托指定 MCP 工具，可选 | 必须通过第 5 节全部准入条件，不自动回退 |
| 原样转发官方工具 | 不作为首批受管路径 | 工具改名、过滤或聚合不等于业务参数和执行语义约束 |
| MongoDB / Redis 写入 | 后续单独决策，首批关闭 | 不沿用 SQL 回滚承诺，不自动重试不确定写入 |

## 2. 证据范围与版本

区分三类证据：**网关现状**来自当前源码和安全契约；
**上游证据**来自固定版本的文档及指定实现的静态核对；
**待实测**包括实际数据库、驱动、MCP 协商、Host 和故障场景。
静态核对不代表运行兼容或端到端验收。官方数据库网页按本次查阅日期记录，
实施时仍须选定数据库和驱动版本。

| 编号 | 固定来源 | 本文使用范围 |
| --- | --- | --- |
| M1 | MongoDB MCP `v3.4.0`，提交 `1832d8ba5b16bf80dd098224da6e8758d336660f`：[README][mongo-readme] | 连接、只读、禁用工具、确认和预算配置 |
| M2 | 同提交：[ToolBase][mongo-tool-base]、[MongoDBToolBase][mongo-tool]、[MQL guards][mongo-mql] | 确认能力分支、运行时准入、写聚合和服务端 JavaScript 限制 |
| M3 | 同提交：[find][mongo-find]、[aggregate][mongo-aggregate]、[update-many][mongo-update] | 参数、结构化结果、隐含工作及更新语义 |
| M4 | 同提交：[嵌入与扩展指南][mongo-library] | `@mongodb-js/mcp-*` 包、自定义工具和配置接口 |
| R1 | Redis MCP `0.5.1`，提交 `11e67e44358cd6410d5a7e615a29539ccd71a045`：[README][redis-readme]、[工具注册][redis-server]、[hash 工具][redis-hash] | ACL、工具暴露、字段读取和错误表示 |
| R2 | Redis 开发提交 `75fd57c0df9125fedcc44e80b44894efc5bbc329`：[README][redis-dev-readme] | `MCP_REDIS_ALLOWED_TOOLS`，不归入 `0.5.1` 能力 |
| D1 | MongoDB：[单文档原子性][mongo-atomicity]、[可重试写入][mongo-retries] | 条件更新、事务与驱动重试的后续设计边界 |
| D2 | Redis：[事务][redis-transactions]、[HMGET][redis-hmget] | 无回滚、WATCH / EXEC、过期和字段读取语义 |

### 官方 MCP 已有的治理能力

MongoDB M1/M2 已提供 `readOnly`、`disabledTools`、`indexCheck`、
`maxDocumentsPerQuery` 和 `maxBytesPerQuery`。文档中只读和索引检查默认关闭，
查询结果默认最多 100 文档、16 MiB；
`timeoutMs`（驱动 CSOT）默认未设置。文档示例带 `--readOnly`，
不代表程序默认开启它；结果大小限制也不是完整协议包或数据库工作量上限。
只读模式还会拒绝聚合中的 `$out` / `$merge`，不是仅隐藏写工具。

M1 支持配置 `connectionStrings` 命名连接并禁用 `connect` 类工具。
因此，虽然通用连接工具接受连接串，**固定配置与禁用连接工具后，可以满足
“Agent 不提供 DSN”的部署要求**；这不是不可消除的架构冲突。

M1/M2 的 `confirmationRequiredTools` 依赖客户端 elicitation 能力；
不声明该能力时，确认分支会被跳过。声明能力但拒绝确认与完全不支持确认
不是同一种情况。不能把该设置单独视为强制人工审批，
也不能把本项目的 token 或 MRTR 夸大为独立人类认证。

Redis R1 依赖数据库 ACL 控制可执行命令，注册入口加载全部工具模块。
R2 另有工具名正向白名单：未知名称或显式空名单使启动失败，未设置则暴露全部工具。
R1 的 README 和注册实现没有该配置，不能给 `0.5.1` 设置一个开发分支变量
就宣称工具已收窄。ACL 与工具暴露是不同层次的控制；部署时都需核对。

MongoDB M4 的可扩展性也属于复用选项，但当前网关是 Python 包：
通过 MCP 调用官方 MongoDB 服务通常增加 Node 进程及其生命周期；
直接嵌入其 JavaScript 包则需要另一层集成，不能当成 Python 内的零成本复用。
Redis 同为 Python 也不意味着可以直接导入其服务器模块：
须隔离配置、依赖、工具注册和连接状态，不改变本项目显式 TOML 的配置契约。

## 3. 现有契约：哪些能沿用，哪些不能

现状依据：[配置模型](../../src/sql_safety_executor/config/models.py)、
[连接注册表](../../src/sql_safety_executor/database/registry.py)、
[SQL 适配器](../../src/sql_safety_executor/database/base.py)、
[Skill 目录](../../src/sql_safety_executor/skills/catalog.py)、
[受管计划](../../src/sql_safety_executor/skills/mutation.py)、
[预览 token](../../src/sql_safety_executor/core/preview_tokens.py)、
[写入结果](../../src/sql_safety_executor/database/outcomes.py)、
[读取结果编码](../../src/sql_safety_executor/core/results.py)。
保证的权威边界见 [v3.8 安全说明](../security/V3_8_SECURITY.md)。

| 层次 | 当前事实 | NoSQL 接入要求 |
| --- | --- | --- |
| 可沿用的契约 | 命名连接、未知目标拒绝、逐次授权、Skill 发现和参数约束、实例拥有状态 | 复用契约，不让 Agent 提交任意 URI、目标或操作符；发现和 readiness 不是授权 |
| 发布与绑定 | 已发布定义快照、一次性提案、参数/连接/计划绑定 | 新执行格式也要覆盖定义代际、授权变化和预览失效，不能只绑定 Skill 名称 |
| SQL 专属实现 | `DatabaseAdapter` 使用 SQL、关系、CTE、列/索引和 SQLGlot；配置只接受 MySQL/SQLite | 不把 Mongo 查询或 Redis 命令塞进 `execute(sql)`，不制造虚假的表结构 |
| Skill 实现边界 | Query 源文件必须为 `.sql`，Mutation 为可信 `.py`；`ManagedMutationPlan` 是单 SQL 语句 | 需要新后端的受审执行表示；不能仅扩展数据库类型枚举就算完成 |
| 兼容性默认值 | Skill 的 `databases=None` 当前表示未限制数据库类型 | 引入新类型时必须显式限定执行器能力，不能让旧 SQL Skill 自动匹配 NoSQL |
| 读取表示 | 已有大整数、二进制和非有限数标记；不任意字符串化未知对象 | 明确定义 BSON / Redis 字节到业务结果的映射，保留精度和空值语义 |
| 写入证据 | `success` 与 `execution_outcome` 分开；受管 SQL 执行器提供事务证据 | BSON 更新计数、Redis 命令回复不是 SQL COMMIT；需要独立语义和故障验证 |

必须同时保留以下限制：

- **Host 可信，不等于 Agent 或工具参数可信。** Host 收集人的决定；
  Python Skill 是可信部署代码，不受沙箱约束。当前不是远程多租户授权系统，
  不能把调用方传来的 `tenant_id` 或 `agent_id` 当作已认证身份。
- **token 不是批准证明或持久回执。** 它提供请求绑定与单次消费，
  不证明真人批准，也不能在重启或断连后证明写入结果。
  MRTR 默认关闭且仅适用于现有受管计划；不能自动覆盖新后端。
- **审计是尽力而为。** 审计失败不撤销已发生的写入，不构成完整授权账本。
  新参数、文档字段和缓存内容还需明确日志敏感性。
- **返回截断不限制已发生的数据库工作或峰值内存。** 查询、获取、编码、
  对外响应是不同预算；现有 `result_chars` 也不是字节上限。
- **Apps 不能视为直接兼容。** 首批返回固定平面业务字段；ObjectId、
  Decimal128、BSON Int64、日期、二进制、嵌套文档及非 UTF-8 缓存值
  必须显式转换或拒绝。表格、编辑参数和重跑路径需要单独验收。

结构化 JSON 便于限制形状，但不自动使 MongoDB 比 SQL 容易治理。
任意聚合仍涉及跨集合依赖、嵌套阶段、写阶段、服务端代码和开销；
Redis 的“读”工具也可能包含阻塞、消费状态或大返回值。
首批选择固定业务读取，而不是尝试证明所有 NoSQL 命令安全。

## 4. 四条路线的中立比较

### 同一读取任务

业务问题固定为“按 `order_id` 读取订单摘要”，返回约定字段
`order_id`、`status`、`updated_at`：
MongoDB 从已配置的 `shop.orders` 查询；
Redis 从 `order:summary:<id>` 哈希读取缓存摘要。
Redis 结果标为缓存观察，不是 MongoDB 的权威等价结果，二者不自动回退。
这些名称仅用于设计示例，不是新增工具、连接或 Skill。

| 维度 | A：直接使用官方 MCP | B：透明代理 / 挂载 | C：Skill 显式委托官方工具 | D：Skill + 驱动薄适配 |
| --- | --- | --- | --- | --- |
| Agent 可见内容 | 经上游配置筛选后的通用工具 | 被转发或重命名的上游工具 | 业务 Skill 与参数，内部工具不公开 | 同 C |
| 谁固定参数和目标 | 通常由调用方选择；可结合上游配置、数据库权限进一步限制 | 原样转发不会增加参数约束 | 网关构造固定目标、过滤条件、投影及上限 | 网关构造驱动调用 |
| 数据库最小授权 | 官方服务的专用账号 | 上游账号，仍需独立配置 | 上游专用只读账号 + 网关业务授权 | 驱动专用只读账号 + 网关业务授权 |
| 查询和获取预算 | 采用上游实际支持的能力 | 外层超时/截断不自动约束上游工作 | 要核对包括隐含操作在内的上游预算 | 可减少到必要调用，但须自己实现和验证 |
| 结果和错误 | 依赖各工具契约 | 转发不会修复歧义 | 校验结构并转换；有歧义必须拒绝准入 | 直接解释驱动返回和类型化异常 |
| 业务审计和定义版本 | 需上游扩展或额外实现 | 代理日志不等于业务执行证据 | 网关记录 Skill，上游记录须可关联 | 网关统一记录，仍然尽力而为 |
| 维护代价 | 最少业务封装，覆盖广 | 多一层服务且承担上游变化 | 少写数据库工具，多维护协议、版本和结果转换 | 少一层 MCP 协议，多维护后端语义和驱动适配 |
| 更合适的场景 | 探索、诊断、厂商特性 | 单一入口、命名管理，不新增业务保证 | 已有合适上游执行契约，复用收益明确 | 少量稳定业务操作，重视执行控制和清晰边界 |

**C 是有意义的整合，不是 B 的另一个名字。** 如果代理开始强制业务参数、
固定执行计划、验证结果并承担授权责任，就应按 C 审核，而非继续称为透明转发。
MCP 协议既不阻止这些检查，也不自动提供数据库事务证据；
“代理只能按工具名过滤”和“用了原生驱动自然安全”都不成立。

固定版本证据揭示了两种不同的整合成本：

- MongoDB M3 的 `find` 返回 `structuredContent.documents` 和限制信息，
  适合作为 C 的候选；但它在读取游标外还并行执行 `countDocuments`，
  计数不受该次 `limit` 限制，计数失败时允许省略计数。
  因此“最多取两条”不是“数据库最多只做两条工作”。
  接入方须预算该额外调用，不能把未报告计数补成零或借它证明无结果。
- Redis R1 的 `hget` 把空字符串与未找到走入同一分支，且正常值、
  未找到说明、Redis 异常都可能返回字符串；`hgetall` 会读取全部字段。
  这不能直接满足本例的固定字段和无歧义结果要求。
  **R1 的这些工具当前不准入 C**，不靠解析英文错误文案来猜状态；
  后续上游结构化结果和有界读取满足条件时可重评。

### 同一条件写入任务

第二个比较任务是“只在预览所见的版本/状态仍匹配时更新一个已批准目标”。
预览不持有跨人工等待的数据库事务；执行时必须重新进行原子条件检查。

| 路线 | 能复用的部分 | 对本任务仍需证明的部分 |
| --- | --- | --- |
| A | 官方写工具、数据库权限及可配置确认 | 业务状态机、预览绑定、精确目标、单次执行和断连结果解释 |
| B | 转发确认与结果 | 外层日志或 `isError=false` 不能证明本次变更提交；不能事后补出上游未暴露的证据 |
| C | 网关保留绑定和权限，上游执行条件请求 | 上游必须忠实执行已批准的条件，提供可验证结果且不隐式重试；首批不准入写委托 |
| D | 直接控制单文档/单 key 条件原语和驱动选项 | 仍须处理确认、并发、过期、应答丢失、写确认级别及结果编码失败 |

MongoDB M3 的 `update-many` 确实返回匹配/修改/插入计数，不能说官方完全没有
写入结果信息；但它执行 `updateMany`，不是预览绑定的业务操作。
把过滤器限定到已验证唯一键可以收窄目标，却仍需证明条件、重试和结果语义。
Redis R1 的 `hset` 带过期参数时是 `HSET` 后再 `EXPIRE`，
不能把一个 MCP 调用误认为一次不可分割的条件写入。

## 5. 选型与整合准入

### 受管业务首选 D，探索用途允许 A

首批选择 D，是因为只有两个小范围业务读取，直接控制调用和解释结果更简单；
不是因为官方 MCP 不可信，也不预设驱动方案总是维护成本最低。
使用 PyMongo / redis-py 等已有驱动，不自行实现数据库协议、连接池或整套管理工具。

A 可与网关并列部署在独立的探索 Host / 会话中，并使用权限独立的账号；
生产探索也必须按允许的数据范围授权。不能在同一受管 Agent 旁边暴露一个
可读取更多字段或任意写入的同库官方入口，再宣称所有操作都经过网关。
**只读不等于满足字段、资源和预算限制**，仅写在提示词中的入口选择也不算隔离。
MongoDB 可采用预配置连接、禁用连接类工具、只读模式及最小数据库权限；
Redis 必须配置命令和 key 模式 ACL，而非直接照搬文档中的全 key 示例。

### C 的全部准入条件

1. **固定执行身份。** 配置固定服务、连接别名和版本；禁止模型传入 URI、
   上游名称或工具名。升级时重新校验工具 schema 和行为，新工具不自动获得授权。
2. **固定操作形状。** 网关从验证后的标量业务参数构造完整调用，
   不透传任意 filter、pipeline、projection、Redis 命令或 key 模式。
   上游资源、提示词和工具结果都是数据，不能成为新的授权指令。
3. **执行侧最小权限。** 专用只读账号限定集合或 keyspace；
   字段限制由固定投影/操作控制，不能假定 MongoDB 集合权限或 Redis key ACL
   也提供字段级权限。上游及其凭据不可由受管 Agent 绕过网关直接使用。
4. **预算覆盖实际工作。** 明确服务器/驱动超时、游标和连接清理、
   获取及响应上限；包括额外计数、元数据查询和协议封装。
   外层取消不是服务器已停止工作的证明，先取全量再截断不满足有界获取承诺。
5. **结果契约无歧义。** 对有效数据、空结果、截断、权限拒绝、超时、
   协议错误和格式漂移分别处理；检查 MCP 错误标记及结构化业务内容。
   不把缺少结果、错误字符串或编码失败当作正常空集合。
6. **先限只读并做契约验收。** 使用相同业务夹具比较 C/D 的答案、权限拒绝、
   实际数据库调用数、获取量和耗时；记录上游版本、数据库版本和部署配置。
   上游不具备的保证不得由外层文案补足。

不满足任一条件就不开放该委托 Skill；不因错误自动切换原生驱动、官方 MCP、
其他连接或更宽查询。外部文档搜索、导出文件资源、Atlas 管理等能力
不随委托工具自动导入，避免扩展当前受管执行边界。

### 重评条件

| 路线 | 何时值得重新选择 | 重评证据 |
| --- | --- | --- |
| A | 需求确实只是已授权范围内的探索，无业务级约束 | 账号、工具暴露和数据范围足够，无需增加本项目依赖 |
| B | 唯一需求是入口聚合或命名管理 | 明确不增加业务保证；若开始承担保证，改按 C 评审 |
| C | 上游已有稳定结构化结果和可执行的预算，或驱动适配成本明显上升 | 同任务实测通过全部准入条件，复用收益大于进程/协议/升级成本 |
| D | 业务变成大量厂商专有工具，薄适配不再薄 | 比较必要维护量，不以全量覆盖为目标继续复制上游 |

## 6. 分阶段路线与验收门槛

### 阶段一：MongoDB 固定只读 Skill

拟议示例：`sample-order-summary-mongo`。只接受有界的 `order_id` 标量，
使用部署声明的库、集合和适当索引，固定相等查询及三个摘要字段投影，
不接受操作符、聚合管道、字段名或连接串。最多读取两条候选：
零条表示该次查询未匹配，一条返回摘要，两条表示业务编号不唯一并拒绝，
不能取第一条掩盖重复。无附带全量计数或自动建索引。

执行器需设置驱动的连接/操作期限和适用的服务端执行限制，
按剩余预算完成获取及关闭游标。定义输出字节预算，不以返回条数限制
替代单文档大小限制。固定字段若出现未声明嵌套值或不能忠实编码的类型，
显式返回表示错误；需要支持 BSON 类型时先定义转换契约。

验收覆盖：正确结果、零匹配、重复编号、额外/错误类型参数拒绝；
越权连接和集合拒绝；大字段、日期和精确整数边界；
数据库拒绝、连接中断、超时及游标清理。
授权失败应观察到零业务查询；有界获取不能暗中增加无上限计数。
公开 NoSQL 工具和元数据入口不自动增加。

### 阶段二：Redis 固定 keyspace 的只读 Skill

拟议示例：`sample-order-cache-summary-redis`。服务端从验证后的编号生成
`order:summary:<id>`，固定哈希类型与三个字段，以一次 `HMGET` 读取，
不使用 `HGETALL`、`KEYS`、`SCAN` 或多轮 `HGET` 拼装所谓原子摘要。
账号限定所需命令与 key 模式；编号不能注入分隔符、通配模式或改变 keyspace。

缺少字段得到 nil，与空字符串不同；全 nil 只报告“未取得缓存摘要”，
**不能据此断言 key 或业务订单不存在**。部分必需字段缺失、类型不符、
非 UTF-8 或非法字段内容属于数据/表示错误，权限与连接失败属于执行错误。
标明数据来自缓存；不自动回源 MongoDB，也不把读取结果保证为读取后的最新状态。

`HMGET` 只限制字段数，不限制字段值长度，Redis key ACL 也不限制字段。
首批仅接入可信生产方维护、具有明确字段大小约束的摘要 keyspace。
若无法建立该前提，须先设计并验证有界获取方案，否则不准入；
读取后发现超大值再截断，不能宣称已经保护了驱动峰值内存。
不得通过先查长度、随后读取来假装消除了并发变化。

验收覆盖：正确摘要、全 nil、空字符串、部分缺字段、错误 key 类型、
非法编码、超大字段、越权 key、权限拒绝及网络错误；
并发更新/过期时不返回由多次读取拼出的摘要。
观察命令应为已审查的固定调用，不出现扫描、回源或写命令。

### 公共准入与最小接口

两个示例实施前都须把参数长度、字段大小、时间和返回字节预算落实为明确值；
验收分别测边界值及超一单位，而非只检查配置项存在。
数据预算、传输预算和数据库执行预算分开记录，未提供的硬限制直说。
本 ADR 不新增配置字段或擅自设定生产默认值。

阶段一只增加完成 MongoDB 示例所必需的后端边界；
阶段二用 Redis 验证后再提取共享部分：解析命名目标、检查能力与策略、
执行受审读操作、规范化结果、管理资源生命周期。
**不先重写整个 `DatabaseAdapter`，不建立万能 NoSQL 查询接口。**
当前 SQL 工具仍走完整 SQL 读策略；新后端不借“结构化解析成功”绕过授权。

新 Skill 源格式、配置模型、类型兼容性、发布快照及 Apps 投影
必须随实际实施一并设计和验证。适配器方法名不必统一数据库原语；
后端能力未声明或无法验证时拒绝，而不是把 Redis keyspace 假装成 SQL 表。
现有 MySQL/SQLite 的加载、连接路由、读取策略和写入流程须保持原有行为。

### 后续阶段：条件写入单独决策

以下是后续 ADR 的问题清单，不是本次批准开放写入。
共同约束是逐次权限检查、可信 Host 审阅、一次性提案、执行时原子检查
预览状态及已批准意图；错误、冲突或不确定结果后不得自行重发、换入口或新建提案。
任何“重试安全”字段都不自动授予重试权限。

| 后端 | 拟评估的最小原语 | 必须明确的结果边界 |
| --- | --- | --- |
| MongoDB | 已验证唯一 `_id` + 预览版本/状态的 `updateOne`，`upsert=false`，版本与业务字段同次更新 | 确认应答且零匹配表示本次未施加变更，不证明当前文档状态；匹配数与修改数分别解释；写关注失败或应答丢失保守为 `unknown` |
| Redis | 单 key 的已审查条件操作；哈希可评估短生命周期 WATCH/读取/MULTI/EXEC | WATCH 仅覆盖从观察开始到 EXEC 的区间，必须再比对预览绑定；明确被中止的 EXEC 未执行队列，不叫已回滚；EXEC 应答丢失为 `unknown` |

MongoDB 的单文档原子性不等于多文档事务；多文档事务需要副本集或分片部署，
不属于首批。固定唯一键只是收窄影响范围，仍需版本/状态条件防止覆盖，
若业务要检测“修改后又改回”，只比较当前状态不够。
不能在非事务写入后检查计数，再声称可像 SQL 那样回滚。
现代驱动默认可能启用 retryable writes；本项目路线应显式禁用自动重试，
并验证实际发送次数，不能只保证网关代码没有循环。
`retryWrites=false` 也不是未来事务 commit/abort 路径从不重试的证明，
该路径须另审（D1）。

Redis 不支持事务回滚，MULTI/EXEC 中一个命令执行失败不保证其他命令未生效。
预览等待期间不持有 WATCH 连接；执行时重新 WATCH、读取并比较绑定，
并以固定版本核对过期/驱逐触发 WATCH 的行为，禁止自动重读重试。
若考虑脚本，只能是受审的固定单 key 业务逻辑，不能向模型开放 EVAL；
脚本原子执行也不等于错误时回滚。Redis D2 已记录 8.4 的字符串条件 SET /
DELEX，可在字符串业务中评估，不能据此推定哈希字段有同样原语。

两类后端都必须核对驱动自动重试、事务辅助函数的重试循环和写确认级别。
MongoDB 已确认修改或 Redis 主节点成功应答的持久性范围需要单独说明；
是否以及如何映射到现有 `committed` 尚待后续契约批准，不能等同于 SQL
COMMIT、跨副本持久化或永不丢失。没有权威证据时使用 `unknown`，
不能通过重新读取“现在正好是目标值”推断本次请求成功。
持久回执与跨重启恢复仍归 [DRR-2026-061](../security/DESIGN_RISK_REGISTER_ZH.md)
的既有暂缓范围。

写入准入还须覆盖：批准后状态改变、过期或重建目标、并发消费 token、
定义发布使预览失效、Host 不支持/拒绝确认、发送前失败、发送后应答丢失、
结果编码失败和审计失败；以数据库侧证据核对发送次数和实际变更，
不能只断言工具返回成功。

## 7. 非目标与后续决策点

本轮不开放自由 Mongo 聚合、通用 Redis 命令、Atlas 管理、向量检索、
Streams / Pub/Sub、全库扫描、多语句/跨库事务或自动缓存回源；
不实现远程多用户鉴权、持久回执、通用脱敏引擎或 NoSQL Apps 界面。
这些需求出现时另评，不因为官方工具可用就纳入网关的保证范围。

后续实施前需确定：新 Skill 执行格式与版本规则；Mongo/Redis 配置及最小权限；
旧 Skill 的数据库能力匹配；示例字段和具体预算；类型编码和输出 schema；
驱动与数据库版本；实际 Host / Apps 验收范围。
对比试验应使用相同夹具、明确授权的隔离数据库和相同业务答案，
分别记录正确性、实际调用、数据量、失败语义和维护成本。
本次只完成源码/文档核对，不把上述待验项记为通过。

相关契约：
[v3.8 实施决策](V3_8_IMPLEMENTATION_ZH.md)、
[Skills 设计](MCP_AGENTS_SKILLS_DESIGN.md)、
[Query 发布](../guides/QUERY_SKILL_RELOAD_ZH.md)、
[Mutation 发布](../guides/MUTATION_SKILL_RELOAD_ZH.md)、
[安全边界](../security/V3_8_SECURITY.md)。
现有历史证据保持原样，本文不覆盖旧版本的事实与验收范围。

## 8. 实施记录：阶段一与阶段二（分支 `feature/nosql-read-skills`）

以下记录实施结果，不改写前文的决策与证据。配置与使用见
[配置指南](../guides/CONFIGURATION_ZH.md#nosql-read-skills)。

**接口与隔离。** 未新增公开工具。NoSQL Skill 仍是 `type: query`，经
`list_skills`、`get_skill_detail`、`execute_query_skill` 使用，读取规格为
`source: read.yaml`（`find_unique` 或 `hmget`），没有通用查询入口。
NoSQL 别名位于独立的 `[nosql_connections]` 命名空间，不与 SQL 别名重名，
不能作为默认连接或写入授权目标；SQL 工具、`check_connection`、SQL Skill
和 Mutation Skill 均拒绝它们，NoSQL Skill 也必须显式传入别名。
SQL Skill 的签名、目录内容和执行路径不变；`list_connections` 只在配置了
NoSQL 别名时增加 `nosql_connections` 字段。

**预算落实。** 前文“本 ADR 不新增配置字段或擅自设定生产默认值”针对决策阶段；
实施时新增以下字段，默认值是本次实现的选择，生产部署仍须按数据评估：

| 预算 | 字段 / 位置 | 实施值 |
|---|---|---|
| 参数长度 | 读取规格 `match.max_length` / `key.max_length` | str 参数必填，1–1024；int 参数不设 |
| 单文档 / 单字段数据预算 | `limits.max_value_bytes` | 默认 16384，上限 16 MiB |
| 执行时间 | `timeouts.query_seconds`（Mongo `timeoutMS`，Redis `socket_timeout`） | 继承连接默认值 |
| 连接时间 | `timeouts.connect_seconds` | 继承连接默认值 |
| 投影 / 字段数 | 读取规格 | 1–32 |
| 结果字符 | 复用 `server.limits.result_chars` | 与 SQL 相同 |

数据预算在驱动收到数据之后检查，**不能限制驱动峰值内存**。Redis 侧仍依赖
前文要求的“可信生产方、字段大小受控”前提；本次没有实现有界获取。

**验收对照。** `tests/test_nosql_read_skills.py` 用伪客户端覆盖：正确结果、
零匹配、重复编号、未声明字段、缺字段、嵌套值/ObjectId、日期、Decimal128、
int64 上界、单文档与单字段预算的边界值及超一单位、参数类型/长度/NUL/Redis
分隔符与通配符、越权连接/集合/前缀（断言未创建客户端）、驱动超时/权限/连接/
查询错误映射（断言只调用一次）、游标关闭、全 nil、空字符串、部分缺字段、
错误 key 类型、非 UTF-8、驱动缺失、配置与 Skill 定义的拒绝项、密钥脱敏。
设置 `NOSQL_TEST_MONGO_URI` / `NOSQL_TEST_REDIS_HOST` 后，两项实机测试分别
观察到 MongoDB 只有一次 `find`（无计数），Redis `commandstats` 中只有一次
`hmget`（无 `SCAN`/`KEYS`/`HGETALL`）。本次实机环境为 MongoDB 8 与
Redis 8 容器，驱动为 pymongo 4.20.2、redis-py 8.2.0。

**未验证与限制。** 未在真实 Host 中做 Agent 端到端验收；未测副本集故障切换、
TLS 和 Redis ACL 的实际部署；不支持 MCP Apps、schema readiness、
`check_connection` 及写入。条件写入仍按第 6 节另行决策。

[mongo-readme]: https://github.com/mongodb-js/mongodb-mcp-server/blob/1832d8ba5b16bf80dd098224da6e8758d336660f/README.md
[mongo-tool-base]: https://github.com/mongodb-js/mongodb-mcp-server/blob/1832d8ba5b16bf80dd098224da6e8758d336660f/packages/core/src/toolBase.ts
[mongo-tool]: https://github.com/mongodb-js/mongodb-mcp-server/blob/1832d8ba5b16bf80dd098224da6e8758d336660f/packages/tools-mongodb/src/mongodbTool.ts
[mongo-mql]: https://github.com/mongodb-js/mongodb-mcp-server/blob/1832d8ba5b16bf80dd098224da6e8758d336660f/packages/tools-mongodb/src/helpers/mqlGuards.ts
[mongo-find]: https://github.com/mongodb-js/mongodb-mcp-server/blob/1832d8ba5b16bf80dd098224da6e8758d336660f/packages/tools-mongodb/src/tools/read/find.ts
[mongo-aggregate]: https://github.com/mongodb-js/mongodb-mcp-server/blob/1832d8ba5b16bf80dd098224da6e8758d336660f/packages/tools-mongodb/src/tools/read/aggregate.ts
[mongo-update]: https://github.com/mongodb-js/mongodb-mcp-server/blob/1832d8ba5b16bf80dd098224da6e8758d336660f/packages/tools-mongodb/src/tools/update/updateMany.ts
[mongo-library]: https://github.com/mongodb-js/mongodb-mcp-server/blob/1832d8ba5b16bf80dd098224da6e8758d336660f/MCP_SERVER_LIBRARY.md
[redis-readme]: https://github.com/redis/mcp-redis/blob/11e67e44358cd6410d5a7e615a29539ccd71a045/README.md
[redis-server]: https://github.com/redis/mcp-redis/blob/11e67e44358cd6410d5a7e615a29539ccd71a045/src/common/server.py
[redis-hash]: https://github.com/redis/mcp-redis/blob/11e67e44358cd6410d5a7e615a29539ccd71a045/src/tools/hash.py
[redis-dev-readme]: https://github.com/redis/mcp-redis/blob/75fd57c0df9125fedcc44e80b44894efc5bbc329/README.md
[mongo-atomicity]: https://www.mongodb.com/docs/manual/core/write-operations-atomicity/
[mongo-retries]: https://www.mongodb.com/docs/manual/core/retryable-writes/
[redis-transactions]: https://redis.io/docs/latest/develop/using-commands/transactions/
[redis-hmget]: https://redis.io/docs/latest/commands/hmget/
