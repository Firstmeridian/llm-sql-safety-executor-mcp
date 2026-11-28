# v3.8.3 MCP Apps：草案审阅与实施计划

日期为 2026-11-07，最近核对为 2026-11-28。11 月 16 日关闭路径门控及前端清理单独验证，随后冻结的资源生命周期候选通过正常 wheel 安装、协议及 16 个浏览器场景。11 月 19 日完成该候选的只读实库空闲回收补验。11 月 20 日完成 Engine 初始化修订及 Viewer 改版。11 月 22 日新版安装包通过 19 个 Chromium 场景，11 月 23 日通过 VS Code Copilot 的隔离 SQLite 月报展示、本地浏览和卡片重查验收。[新版 Viewer](#viewer-refresh-20261120) · [真实宿主留证](../validation/v3.8/V3_8_3_MCP_APPS_2026_11_07_ZH.md#host-acceptance-20261123) · [资源生命周期报告](../validation/v3.8/V3_8_3_IDLE_RECLAMATION_2026_11_16_ZH.md)

结论：保留概要草案的完整目标，采用现有查询服务、FastMCP Apps 集成和固定前端完成纵向闭环。实施前补齐工具可见性、实际执行上下文、大整数保真及前端发布身份四项契约；不合并旧实验分支，不新增查询服务或授权体系。

本文是仓库当前基线上的实施依据，原概要保留为需求出处。自动化完成与真实 GUI 兼容分别验收，不把本计划、现有回归或浏览器模拟记作 Apps 已交付。

## 基线、授权与已确认决定

| 项目 | 本次核对结果 |
| --- | --- |
| 需求出处 | 维护者提供的 `local_archive/MCP_Apps_v1_Overview_Implementation_Handoff_ZH.md`（2026-11-07，本地非产品发布材料） |
| 产品基线 | `feature/v3.0-skills-extension`，`d26c43914487a2edff87f4271c84ac5e3329a531`；审阅时包版本为 3.8.2，目标版本为维护者指定的 3.8.3；当前工作区已更新为该候选版本 |
| 原有未提交改动 | 两份重构日志、v3.8 发布说明、11月6日 Agent／输入指纹／sqlparse 三份报告，共六份文档；本次保留原改动 |
| Python 环境 | `.venv-v38`：FastMCP 4.0.10、MCP 2.2.0、Pydantic 2.13.5；现有 FastMCP 已支持 `app=`、`AppConfig`、`ResourceCSP`，无需为 Apps 升级 Python 框架 |
| 旧实验分支 | 本地无对应 ref、无 `mcp/apps.py`；通过 GitHub 只读取得旧模块和 Viewer。素材可参考，不能将其视作当前实现或直接 cherry-pick |
| 原 GUI 验收顺序 | 维护者决定先自动化验证，再确定真实 GUI 环境。11 月 23 日完成所选 Copilot 月报验收。 |
| 改版前 GUI 反馈 | 维护者初步确认旧 Viewer 在 Copilot 可用，并提出改进界面的请求。改版后的真实宿主结果见[验收记录](../validation/v3.8/V3_8_3_MCP_APPS_2026_11_07_ZH.md#host-acceptance-20261123)。 |
| 大整数（维护者已决定） | **统一读取结果编码**：超出 JavaScript 安全范围的整数使用带类型的十进制字符串；影响 `query`、Query Skill、`sample`，Apps 关闭时也适用。不是仅在 Viewer 补救 |
| 原审阅阶段范围 | 审阅、基线核对及计划；当时没有变更产品代码、版本、私有配置、grant，没有重启或向配置数据库写入 |
| 后续实施授权 | 维护者已明确批准并要求实施；另批准本次经 `trade_analysis_mysql` 运行既有隔离 MySQL release profile，仅随机 `mcp_contract_*` schema、测试 DML／触发器／自建连接故障与清理，不改业务表、配置或 grant |

后续实施沿用 Prototype-First；不改无关提示词，不重跑已封存模型试验，不将历史一次性写入／部署授权扩大到新操作。隔离 SQLite 夹具可自行构造；配置数据库写入仍按已有逐项批准约定执行。

## 草案审阅：保留目标，修订实施细节

| 项目 | 草案／当前状态及问题 | 方案与原因 | 收益、代价及边界 |
| --- | --- | --- | --- |
| 完整交互 | 草案已包含表格、三种图表、参数表单、重查及导出 | 全部保留；先完成一个 Skill，再推广；普通 `query` 仅展示、本地交互 | 能验证交互价值；不把表单推迟到下一版本 |
| 工具可见性 | FastMCP／Apps 缺省 visibility 是 `model,app`，只标记查询工具会遗漏其他入口 | Apps 开启时，**所有注册工具**明确声明 audience；仅 `execute_query_skill` 为双方，其余为 `model`，覆盖独立注册的 MRTR 工具 | 避免意外开放；这是合规 Host 的路由限制，服务器仍逐次检查既有权限，不能证明调用源 |
| 查询快照与版本 | Catalog 对象有请求快照，`catalog_revision` 是快照外的全局计数；成功结果不含规范化参数 | 从同一执行中的 SkillMetadata、`validated_params`、实际连接形成协议无关上下文；定义身份用同快照 `skill_signature`＋作者 version | 不混用新声明和旧 SQL；增加一个小型上下文载体，不建 UI 会话注册表 |
| 大整数 | Python int 原样编码，跨 JS 链路可能舍入；本轮已有实际观察 | 按下节统一编码，在原结果限额之前处理，UI 不再维护第二种无损解析路线 | 跨客户端表示一致；属于已批准的读取结果契约变更，需迁移说明及回归 |
| 表单真相 | 实际 Schema 只有 `int/float/str/bool`，不是通用 JSON Schema；可选字段省略 | 基于现有定义投影，保留未提供／空字符串／0／false，复用服务端转换；不添加 default、nullable、数组或日期参数类型 | 不产生第二套业务规则；前端仍需少量控件状态 |
| UI 声明校验 | 当前无 `ui` 字段；启动加载与严格 reload 的失败规则不同 | 增加纯数据、Query 专用可选字段；启动按现有规则隔离坏条目，显式 reload 非法候选原子拒绝，保留旧目录 | 不静默丢弃非法声明；合法声明遇结果不匹配仅降级展示 |
| 协议与能力 | 现有框架 API 可用不等于每种协议握手已通过；helper 只查部分能力路径 | 静态注册由配置决定，始终保留文本／结构化结果；UI 握手后判断 Host 能力，定点验证两种协议与降级 | 避免按请求改全局目录；不预先维护框架分叉 |
| 元数据隐私 | 当前 `_meta` 注释限定非敏感诊断；规范化参数属于新用途 | 执行上下文与诊断分开，Apps 适配器生成项目命名空间 `_meta`；只传重现所需参数，不传原 SQL、凭据、额外结果；遥测保持字段允许名单 | 表单能准确重现；不能把 `_meta` 宣称为保密通道或跨 Host 均对模型隐藏 |
| 资源与发布 | 包运行指纹只收 `.py/.md`，CI 没有前端步骤；任何 `dist/` 默认忽略 | 前端源码＋锁文件＋包内生成 HTML 入库；CI 冻结重建、核对一致性；同步指纹、实际 collectors 与安装验证 | Python 安装后不需要 Node；引入构建工具和受控生成文件维护成本 |
| 旧分支复用 | 被动 Viewer 无图表／表单／重查；手写协议及初始化失败流程不足 | 仅复用 `importlib.resources`、资源注册、文本渲染思路；改用官方 App SDK | 不继承旧协议桥或另留兼容层 |

主要代码依据：

- [MCP 注册与结果适配](../../src/sql_safety_executor/mcp/server.py)、[独立 MRTR 注册](../../src/sql_safety_executor/mcp/mrtr.py)。
- [Query Skill 执行](../../src/sql_safety_executor/skills/tools.py)、[元数据／参数转换／签名](../../src/sql_safety_executor/skills/catalog.py)、[请求快照与发布](../../src/sql_safety_executor/core/runtime.py)。
- [统一读取结果边界](../../src/sql_safety_executor/core/results.py)、[OperationResult](../../src/sql_safety_executor/core/types.py)、[遥测字段投影](../../src/sql_safety_executor/observability/telemetry.py)。
- [严格配置](../../src/sql_safety_executor/config/models.py)、[发布门槛](../../scripts/validation/release_gate.py)、[安装验证](../../scripts/verify_installed.py)。

## 最小实施契约

### 统一结果编码与精度

采用与现有 tagged binary／非有限浮点一致的纯数据表示，建议固定为：

```json
{"$type":"integer","value":"9007199254740993"}
```

- 安全范围 `[-9007199254740991, 9007199254740991]` 内仍返回 JSON number；布尔值保持 boolean，不能因 Python `bool` 是 `int` 子类而误编码。
- 仅调整公共读取归一化边界：先编码再计算结果字符限额，三条读取路径共用；不顺带重写 Mutation 自定义结果。
- 表格、排序和 JSON 导出保留上述对象及精确十进制内容；不能用 `Number()` 转换后覆盖原值。CSV 导出值及公式防护规则单独说明。
- Decimal／日期仍沿用当前字符串，binary／非有限浮点沿用现有 tagged 值，重复列继续返回既有错误；不在 UI 自动改列名。
- 绘图使用独立且有明确规则的数值投影。超安全整数不默默近似，先提示不适用；Decimal 绘图如需转换，保留原始表格值并说明图表是近似显示。
- 参数整数输入保留十进制文本，使用既有服务端 coercion；UI 参数上下文中的大整数 `min/max/enum` 也需安全表示，不能让约束在到达控件前舍入。普通服务端参数定义的业务规则不变。

迁移影响：直接消费读取单元格的调用方应识别新 tag，或在业务 SQL 显式转换；普通小整数不变。当前项目未公开发布，此项由维护者明确接受；文档、边界测试和真实通道复核仍必须补齐。采用统一方案后，不再默认加入 lossless JSON parser 或依赖 `content.text` 恢复数据。

### Apps 注册、资源与降级

配置建议放在现有 `server.toml`，不新增配置文件：

```toml
[apps]
enabled = false
```

在 `ServerFile` 增加配置模型，复用 `config check/explain`。FastMCP 的同名类型导入为 `MCPAppConfig`，避免与项目 `AppConfig` 混淆。

| 工具类别 | 资源关联 | Apps 开启时 visibility |
| --- | --- | --- |
| `query` | 固定 Viewer | `["model"]` |
| `execute_query_skill` | 同一 Viewer | `["model", "app"]` |
| 其他所有工具，含 Mutation、reload、MRTR 审批、元数据 | 无 | `["model"]` |

资源使用版本化 `ui://` URI，MIME 固定为 `text/html;profile=mcp-app`。`resources/read.contents[*]._meta.ui` 中声明最小 CSP，无 CDN、外部连接、嵌套 iframe 或不需要的权限。资源缓存与协议兼容分开：破坏前端契约时换 URI，资产 SHA256 随构建记录。

Apps 关闭时不注册项目资源、不附项目 UI 描述／调用上下文；不要要求 FastMCP 自带的框架级 UI capability 同时消失。Apps 开启但客户端不支持 UI 时，现有 `content/structuredContent` 仍完整可用；不用客户端名称判断能力，不增加终端 HTML 渲染。

### Skill UI Metadata 与执行上下文

首个示例选用已有 `sample-monthly-sales-report-sqlite`，使用隔离 SQLite 的 `orders(order_date,total_amount)` 夹具，明确两个月的独立期望结果；不改维护者现有连接或 grants。示例声明使用真实输出列：

```yaml
ui:
  title: 每日销售摘要
  columns:
    date:
      label: 日期
    revenue:
      label: 销售额
      format: decimal
  chart:
    type: line
    x: date
    y: revenue
  form:
    order: [year, month]
```

不猜测币种，只有 Skill 作者知道单位时才声明 `unit`。第一版只需要 `title`、列 `label/format/unit`、一个 `chart(type,x,y)`、`form.order`；格式采用有限集合，不引入任意 formatter、模板或组件路径。表单标签和帮助文本优先复用参数 description。未知键、重复／不存在的 form 参数、非法 chart type、非纯数据声明应报错；结果列是否存在则在展示时判断，不为此执行查询。

建议在 `OperationResult` 增加可选的、协议无关的读取执行上下文，承载本次已选定义和规范化参数；仅成功取得相应信息的 Query 路径提供。Apps 模块负责转为带上下文版本的 `_meta["sql-safety-executor/apps"]`，包含 Skill 名称／定义签名／参数定义／展示声明／实际连接／执行参数。只显式投影这些字段，不能对 SkillMetadata 整体 `asdict()`，避免包含 SQL 模板和内部分析状态。它不重新加载 Catalog、不重跑参数转换、不导入 Adapter。诊断和展示上下文不可混为通用日志对象。

同一请求跨 reload 时，执行 SQL、UI 声明、参数 Schema、定义签名均来自同一旧快照；新请求使用新快照。签名仅标识内容，不是权限或防重放凭证。下一次提交仍执行当前定义；参数不兼容返回错误并明确旧结果状态，不悄悄运行旧 SQL，不为表单建立独立 Skill 缓存。当前参数校验错误是 ToolError，不会附带新 Schema；首版提示经现有 Agent 流程重新获取定义／打开结果即可，不额外开放 `get_skill_detail` 给 App，不假定错误响应能刷新表单，也不自动重试。

### 前端交互与资源上限

建议使用 vanilla TypeScript＋官方 `@modelcontextprotocol/ext-apps`，Vite／singlefile 构建，Chart.js 按需注册三类图表。先用简单原生表格；当前默认结果上限是 100 行，无需先引入 React、通用 grid 或 UI DSL。P0 锁定实际发布的依赖和 Node 版本，不复制文档中的旧 CDN 版本，也不将 GitHub main 版本当作已安装发布版。

- 在 `connect()` 前注册结果／输入／Host 状态处理器；初始化失败显示明确错误，不发送伪成功状态。握手成功且有 `serverTools` 能力才启用重新查询。
- 本地只保留一份已返回数据及筛选后的行索引；分页从该集合切片，图表与导出用整个所选范围。显示“抓取／返回／筛选／本页”数量；`total_rows` 是本次 SQL 已抓取数，不是数据库全匹配数。
- 初始结果来自 Host 通知；重新查询直接处理 `callServerTool()` 的返回，兼顾重复通知、迟到响应及销毁。提交锁与请求代次避免重复操作或旧结果覆盖；超时／断开不自动重试。
- 区分 draft、submitted、last-success 参数与连接。MCP `isError`、协议异常及业务 `success=false` 都是失败；旧结果可留存但需标清来源，不能伪装零行或新结果。UI 更新不宣称模型已获知。
- 不可信数据统一文本渲染；用 `Map/Set` 或无原型结构处理列名；不给图表库传数据库列名作嵌套路径，改用固定 `{x,y}` 投影。空值不自动变零，折线保持返回顺序，不暗中聚合重复类别或猜时区。
- 界面行数、列数、单元格预览长度和图表点数采用集中常量，首轮浏览器测量后固定并记录数值；不新增多组部署开关。显示截短不改导出原值；若 Viewer 必须截掉数据，导出范围与提示随之明确，不能称导出完整返回集。
- CSV 正确处理列名及数据中的引号／换行／分隔符；公式防护针对文本且说明表示变化，不破坏正常负数，也不承诺所有电子表格软件绝对安全。JSON 保留协议表示。
- 优先采用 SDK／Host 实际支持的下载能力；无下载时显示可选择复制的导出文本，无剪贴板权限时支持手动复制。只有取得对应成功结果才报告成功。

## 分步实施与退出条件

各步是可审阅检查点，不减少本次最终范围。无需为普通实现选择重复请求维护者确认；权限或范围变化按现有授权边界处理。

| 顺序 | 实施内容及主要文件 | 退出条件 |
| --- | --- | --- |
| P0 工具链与协议探针 | 固定 Node／npm 和发布版 ext-apps；建立最小 App/AppBridge 浏览器 harness；隔离配置验证现有 FastMCP `app=`、MIME、CSP、visibility 及 wire 能力 | legacy `2025-11-25`、现代 `2026-07-28`、无 UI、错误 MIME／无工具能力各有预期；不存在为试验改生产配置或全局目录的依赖 |
| P1 读取与声明契约 | `core/results.py` 大整数；`core/types.py` 查询上下文；`skills/catalog.py` 可选 UI 声明及签名／reload；配置开关 | 三种读取路径保真，安全小整数／bool 不变；非法 UI reload 保旧；无 UI 的 Skill 仍执行 |
| P2 完整纵向闭环 | 新建 `mcp/apps/`，装配 `server.py/mrtr.py`；最小前端；SQLite 月报示例 | **执行 → 表格／折线 → 表单改月份 → 用户重查 → 新结果／导出**全部通过；只改表单或搜索不查询；失败不替换旧成功结果 |
| P3 通用能力与关键边界 | 补普通 query Viewer、柱状／散点、排序搜索筛选分页、CSV／JSON、能力降级及异步状态 | 下表行为矩阵通过，所有非 UI 工具的调用限制得到验证；执行仍只有原查询路径 |
| P4 交付与发布证据 | 前端源码／lock＋生成 HTML；CI、wheel/sdist、`verify_installed.py`、release 指纹／collectors；必要中英文说明、安全与 DRR | 冻结重建一致；仓库外安装能读 UI 资源且无需 Node；指纹对源码／锁／运行资产变化敏感，各门槛资源字典一致 |
| P5 原生通道与 GUI | 精确消费者身份核验、无 UI 实际调用；待维护者确定 GUI 后验证显示／重查／拒绝行为 | 记录 Host／插件／协议版本、能力和失败；GUI 未测时保持“自动化完成、GUI 未验”，不宣称 v3.8.3 完整交付 |

P0 中框架已知限制先定点复现：已安装 FastMCP helper 读取 `session.client_params` 而非所有现代请求能力，且源码提示 legacy capability 序列化有限制。本轮**没有**复现协议故障，不先打补丁／升级依赖。优先静态注册和结果降级；如确有 wire 阻断，再选最小修复并报告证据。

生成资源已放包内明确的 `mcp/apps/assets/`，前端源码放仓库 `frontend/`，避免唯一资产落在被忽略的 `dist/`。提交可信源码、依赖 lock 和生成 HTML。实际 CI 顺序为：检查三个资产已跟踪 → `npm ci` → `npm run build`（含类型检查）→ 比较生成文件 → 前端核心用例 → Python 安装 → 浏览器行为检查；发布 workflow 的浏览器使用正常安装 wheel，普通 CI 使用其开发环境。wheel 与 sdist 均保留运行资产，Python 安装过程不下载 Node；第三方许可证随资产交付。

指纹范围包括实际包内运行资源，以及仓库中的前端源码、lock、构建配置、浏览器夹具。同步 `release_gate.py` 和 release profile 实际调用的 `installed_semantics.py`、`read_boundaries.py`、`sqlite_writes.py`、`mysql_writes.py`、`stabilization_mysql_reads.py`，先核对各自资源收集点；不改封存证据。现有重复收集可共享一个小型验证 helper，但不扩展成通用缓存／监听体系。发布 workflow 增加前端路径触发，避免只改前端而漏掉门槛。

## 验证矩阵与报告边界

| 层次 | 必测行为 | 不能替代的证据 |
| --- | --- | --- |
| Python 定点 | int 安全边界±两侧、int64／BIGINT 范围、bool；Decimal／binary／非有限浮点；字符限额；三读取路径；合法／非法 UI，UI-only reload，执行中 reload | 仅 Python 编码通过不代表 JS 收到值准确 |
| 参数与授权 | 四参数类型及 typed enum；省略／空字符串／false／0；拒绝 Mutation Skill、范围外连接／表、非法参数；拒绝在 DB 调用前发生 | UI 隐藏按钮不证明服务端权限；不为测试调用真实写入工具 |
| 协议契约 | 开关两态、工具逐项 visibility、独立 MRTR、MIME／resource contents CSP、结果 meta／文本；两协议及无 UI 路径 | 工具目录可见不证明实际可调用；框架能力广告不证明 GUI 通过 |
| 浏览器行为 | 单 Skill 闭环；三种图表；分页后图表／导出范围；空结果／超大首行；错误／断开／迟到／重复通知；HTML、`__proto__`、`constructor`、点号列名、CSV 公式／引号／换行、宽表／长文本／点数限制 | 执行打包后的 HTML＋受控 AppBridge，不能用源字符串断言或截图替代行为测试；harness 不替代真实 GUI |
| 安装／身份 | wheel、sdist；仓库外 stdio `resources/read`；无 Node 运行；重建一致性；仅修改 HTML／TS／lock 能改变对应指纹 | editable 运行不证明正常安装可用；起止 hash 不保证全程未变 |
| 全量与发布 | 按实际代码变化运行 pytest、Pyright、提示词契约、fast profile；最终执行现有实库 release profile，保留 MySQL 版本及跳过项 | fast 不替代实库；MySQL 未测不要求追加 MariaDB；不得沿用旧批成绩宣称新候选通过 |
| 模型与 GUI | 无 UI 查询业务保真；提示词确有改动才按现有约定冻结模型行为对照；GUI 确定后验证真实重查和 model-only 调用拒绝（可用无副作用替身） | 不以 UI 操作少一次模型调用就推断普遍 token／延迟下降 |

## 本次准备工作验证记录

本节只记录审阅阶段已取得的证据，不是 v3.8.3 验收。

1. 核对工作区、当前源码、安装依赖及旧实验素材；没有合并／切换分支。
2. 在实际 MCP 通道先列配置，再显式对 `analytics_demo_sqlite` 执行一条无表访问的常量 SELECT。`canary=1` 成功；`content.text` 中大整数是 `9007199254740993`，本轮 JavaScript 编排层可见的 `structuredContent` 是 `9007199254740992`。文本对照值、HTML 文本和 CSV 文本原样返回。**只确认当前链路观察到差异，未定位 Host／连接器／编排层中具体舍入点，也不证明尚不存在的 Viewer 已安全渲染。**
3. 现有 Query／reload／读取结果／配置／stdio 定点回归 **149 passed，16 warnings，46.85s**。先前沙盒内整组持续等待后手动中止；reload 单组诊断在首个异步用例等待、45s 上限退出 124，均不计通过；获准在沙盒外以 180s 上限重跑后通过。尚未定位等待原因，不认定产品故障或明确沙盒根因。warnings 为现有 MCP logging 弃用提示；未运行全量／实库 release profile。
4. 本机 `node/npm` 不在 PATH，常见 `/usr/bin`、`/usr/local/bin` Node 路径不存在；本轮未安装工具链。P0 实施时采用可审阅的固定版本安装方式；下载受沙盒限制时申请对应命令权限。

常量查询的工具返回压缩记录及采集边界见[本轮 manifest](../validation/v3.8/v383_mcp_apps_review_2026_11_07/manifest.json)。记录中的结构化数值已经过本轮 JS 反序列化；不能称为原始双向协议帧。测试摘要由工具输出转录，没有独立保留完整 pytest 日志。

## 外部依据及采用判断

资料读取日期为 2026-11-07；在线页面和分支可变，实施时按实际选择的 SDK 发行版固定版本／锁文件。规范优先于宣传和简化示例，不把厂商支持声明算作本项目通过。

| 来源 | 对本项目采用的内容／不直接照搬的部分 |
| --- | --- |
| [MCP Apps 规范](https://github.com/modelcontextprotocol/ext-apps/blob/main/specification/2026-01-26/apps.mdx)／[概览](https://apps.extensions.modelcontextprotocol.io/api/documents/overview.html)／[App API](https://apps.extensions.modelcontextprotocol.io/api/classes/app.App.html) | 标准资源／元数据、桥接生命周期、工具能力和降级；外层 Server 协议与 iframe 的 UI 握手分别核对，不照抄旧实验消息 |
| [FastMCP Custom HTML](https://gofastmcp.com/apps/low-level) | 复用现有 `app=`、CSP、visibility；明确缺省双方可见且不是服务端鉴权。页面仍有旧 CDN SDK 示例，不据此选版本或引入外网依赖 |
| [OpenAI UI 指南](https://developers.openai.com/plugins/build/chatgpt-ui)／[结果参考](https://developers.openai.com/plugins/reference) | 采用标准 `_meta.ui` 和能力检测；不把 `window.openai`、私有别名或“meta 对模型隐藏”的 ChatGPT 行为当跨 Host 保证。其独立 render-tool 建议针对复合加工／频繁重挂载；本项目首版直接展示权威查询结果，先复用工具，出现实测问题再调整 |
| [OpenAI 接入示例](https://developers.openai.com/plugins/build/app-quickstart) | ChatGPT 的远程 HTTPS 接入与当前本地 stdio 不同，不在本轮默默增加隧道、远程服务或部署 |
| [Microsoft VS Code 支持说明](https://code.visualstudio.com/blogs/2026/01/26/mcp-apps-support)／[Anthropic interactive tools](https://claude.com/blog/interactive-tools-in-claude) | 作为 GUI 候选的依据；不是具体版本、传输方式或本项目兼容证明。GUI 顺序遵循维护者“稍后确定”的决定 |
| [官方 quickstart 源码](https://github.com/modelcontextprotocol/ext-apps/blob/main/docs/quickstart.md)／[Chart.js 集成](https://www.chartjs.org/docs/latest/getting-started/integration.html)／[数据结构](https://www.chartjs.org/docs/latest/general/data-structures.html) | 可复用单 HTML 构建及按需图表组件；不复制 Node 服务端或把任意列名作嵌套字段路径 |
| [ECMAScript 安全整数](https://tc39.es/ecma262/multipage/numbers-and-dates.html#sec-number.max_safe_integer)／[OWASP CSV Injection](https://community.owasp.org/attacks/CSV_Injection) | 解释大整数界限及电子表格文本风险；采用准确表示和带限制的 CSV 策略，不承诺通用 CSV 防护 |
| [旧 Apps 模块](https://github.com/Firstmeridian/llm-sql-safety-executor-mcp/blob/copilot/support-mcp-apps/src/sql_safety_executor/mcp/apps.py)／[旧 Viewer](https://github.com/Firstmeridian/llm-sql-safety-executor-mcp/blob/copilot/support-mcp-apps/src/sql_safety_executor/mcp/ui/result_viewer.html) | 只读审查素材；当前分支无相应实现，保留少量资源装配思路，替换手写协议与被动展示限制 |

没有为覆盖机构名称而加入 Google／xAI 的通用 MCP 说明；只有能影响本项目具体取舍、且得到核实的来源才进入实施依据。

## 11月7日接续检查点（保留原批次状态）

- [x] 审阅范围及仓库事实核对；确认无须为 Apps 升级 Python 框架。
- [x] 维护者确定先自动化、GUI 稍后；批准统一读取大整数编码。
- [x] P0 复用 Node 24.19.0／npm 11.17.0，固定已实际安装的 ext-apps 2.0.4；现有 FastMCP 两协议 Apps 声明与无 UI 路径通过。
- [x] P1—P4 实现及主要本地门槛通过：源码浏览器 12 场景、冻结重建、正常 wheel／sdist、完整 4165 项回归和 7 场景实库发布门槛，范围以实施报告为准。
- [ ] 额外正常 wheel 浏览器重放：首次中止，原临时环境消失；本轮相同 wheel 已重建，安装器／浏览器恢复限时失败，没有启动新断言。保留原输入及未验状态。
- [ ] P5 真实 GUI 环境确定与验收。

后续安装包和宿主验收见 11 月 22 日和 23 日的独立记录。上表保留 11 月 7 日冻结候选的中止及恢复失败。[新版安装包及宿主验收](../validation/v3.8/V3_8_3_MCP_APPS_2026_11_07_ZH.md#viewer-refresh-20261120)

建议提交标题为 `feat(v3.8.3): add optional MCP Apps query analysis`。提交包含前端源码及 lockfile、包内三个受管资产、文档引用的截图和公开验收证据。宿主验收按实测版本和场景记录。[验收范围](../validation/v3.8/V3_8_3_MCP_APPS_2026_11_07_ZH.md#host-acceptance-20261123)

## 2026-11-16 后续方案：Viewer、空闲回收与隔离验证

本节保留维护者对 Viewer 外观、Apps 关闭路径成本及连接生命周期的实施前讨论。关闭路径门控与统一清理见[当时的验收](../validation/v3.8/V3_8_3_MCP_APPS_2026_11_07_ZH.md#followup-20261116)。已批准的 MySQL 回收及不增加关闭按钮的决定记录在下节。现行布局、数据展示和配置取舍见[新版 Viewer](#viewer-refresh-20261120)。

### 范围、收益与代价

| 项目 | 当前问题／动机 | 后续方案 | 预期收益 | 代价及边界 |
| --- | --- | --- | --- | --- |
| Viewer 视觉与主题 | 维护者反馈 Copilot 初步可用，但当前界面不满意；主题及信息层次尚有改进空间 | 在现有原生 TypeScript／固定 HTML 内调整布局，消费初始及动态 Host context | 更贴近宿主，窄面板和长结果更易阅读 | 需要重建受管资产、浏览器及真实 Host 验收；不承诺一次改版适配所有客户端 |
| Viewer 本地释放 | 历史视图可能继续保留结果数组、图表和导出对象 | 可选“释放当前结果”，统一清理本地重资源；Host 关闭请求单独处理 | 用户可明确释放当前结果，降低历史视图资源保留 | 释放后不能承诺原地无成本恢复；不关闭 MCP 进程或数据库连接池 |
| Apps 关闭分支 | 关闭后不应承担仅为 UI 构造上下文的额外工作 | 用负探针证明 UI 上下文、声明签名及展示副本等不在关闭路径执行 | 缩小关闭模式的额外成本，并保留既有读取契约 | 只改变 UI 附加工作；实际性能结论限于本轮受控测量，不能推导 token／GUI 收益 |
| 每 alias 空闲回收 | 多客户端／进程及多 alias 可分别保留连接；低频连接可能长时间闲置 | 独立、默认关闭的后端选项，候选阈值 20 分钟，按需调为 10–30 分钟 | 在低频使用场景释放空闲数据库连接及其句柄 | 需要完整租约计数和并发控制；内存库排除；下次使用有非零冷启动成本 |

Viewer 方案继续使用现有原生 TypeScript、SDK 和 Chart.js，不引入 React、通用 grid、UI DSL、CDN、远程字体或新的查询服务；不允许 Skill 提供任意 JavaScript、HTML 模板、组件路径或执行代码。不将界面改版或资源回收顺带扩大为授权、审批、提示词及 Skill 运行机制重构。

### Viewer 改进提案

1. **主题先行。** 在 `connect()` 前注册 Host context 处理器，连接完成后读取并应用初始 `getHostContext()`；动态事件按实际 SDK 契约合并变化。使用宿主提供的 `theme` 和受支持的样式变量，保留无 Host 变量时的浅／深色回退。文字、输入框、焦点、边框、悬停、错误和图表坐标轴一起更新，不只改背景。已核对锁定 SDK 2.0.4 的 `app.d.ts` 导出 `applyDocumentTheme`／`applyHostStyleVariables`，优先复用这些 vanilla helper，不按在线 main 的接口直接改依赖。显式 Host 主题应优先于系统 `prefers-color-scheme`；只有缺 Host 主题时用系统回退。图表从相同变量更新文字／网格／系列色。现有无外网 CSP 继续适用，Host 字体声明也不能成为新增外部字体访问的理由。
2. **建立阅读顺序。** 顶部只保留标题、实际连接及成功／加载／旧结果状态；紧凑工具栏放搜索、视图切换和导出。参数区、结果表格、图表有清楚的分区标题和间距；普通 `query` 不出现空参数表单。参数变更仍只是 draft，只有用户明确“重新查询”才调用原 Query Skill。
3. **压缩诊断，保留关键事实。** 定义签名、上下文版本等技术诊断放入原生可折叠区域；截断／仅当前返回集、旧结果、失败、权限／能力不足等直接影响使用判断的信息始终可见，不能折入“更多”。继续显示抓取／返回／筛选／当前页数量，不把本次 SQL 的 `total_rows` 写成全库匹配总数。
4. **响应式与可访问性。** 工具栏可换行，参数控件随宽度排布；表格局部横向滚动，图表按容器尺寸布局，避免撑破 Host 面板。使用原生按钮、表单标签、表头和可见键盘焦点；排序提供状态、错误关联到控件、加载状态可被辅助技术识别。不只用颜色区分成功／错误或图表系列；考虑宿主高对比配色及 `forced-colors`，并验证键盘顺序、缩放和较窄容器。
5. **保持结果与操作契约。** 表格、三类图表、筛选排序分页、CSV／JSON、参数重查和能力降级继续可用；不以改版为由增加数据库调用或自动刷新。更新主题／布局时保留参数 draft、筛选和正确的旧结果来源，不重放 SQL，也不把视图更新写成模型已获知。

可选的“释放当前结果”与“请求 Host 关闭”是不同动作：前者由 Viewer 清空结果引用、销毁图表、撤销对象 URL、停止定时器／观察器，并留下简短占位；后者通过 `app.requestTeardown()` 通知 Host，是否卸载 iframe 由 Host 决定，其 Promise 只表示通知已发出。清理应幂等，并用已释放状态／请求代次阻止迟到回调重新填入结果。Host 的 `ui/resource-teardown` 处理器执行同一清理并及时应答，不能在应答前先关闭桥接导致回执丢失。保留轻量处理器以接受 Host teardown，与已经释放大量结果数据并不冲突。

标准要求 Host 卸载前请求 teardown，但当前核对的 VS Code 上游实现没有处理 `ui/notifications/request-teardown`，也未发送 `ui/resource-teardown`；它另有可见性、引用及 App 工具能力相关的保留／销毁逻辑。因此，本地资源释放不能只依赖 Host 回调；也不能承诺切换聊天、收起结果或关闭某个面板必定结束 MCP 服务。上游 main 是读取时的实现证据，不代表维护者当前激活版本已按该行为实测。此项实施前先确认所选 Host 的关闭路径，再决定按钮文案和无响应处理，避免把“请求已发送”报告为“已关闭”。

### 适配器空闲回收：独立可选方案

**建议先评估 MySQL，随后再决定文件 SQLite；不与 Viewer 改版捆绑交付。** 空闲回收放在服务端运行期／适配器管理层，按 alias 生效，与 Apps 开关及 iframe 生命周期独立。Viewer 长时间显示已返回数据，不应为了保活而发送查询、ping 或重连。

先校正资源判断：

- SQLite WAL checkpoint 的关键是活跃读事务持有的 end mark，不能把一个没有活跃事务的空闲打开句柄直接描述成 checkpoint 阻塞。连接仍开着通常使 `-wal/-shm` 文件保留，但 checkpoint 可复用 WAL，不等于文件必须随时删除。最后一条连接正常关闭可做最终 checkpoint／清理，也可能短暂持有独占锁；频繁关闭重开并非没有成本。
- 当前 MySQL 业务 QueuePool 的 `pool_size=5`、`max_overflow=10` 是**每个进程内每个 alias 的 Engine**额度，不是项目全局上限，也不是启动即创建 15 条连接。连接按需创建，最多保留 5 条空闲连接，最多同时借出 15 条；溢出部分归还后断开。多个客户端启动的独立 stdio 进程会分别拥有自己的池。
- `Engine.dispose()` 关闭池内已经归还的连接并更换池；借出的连接不会被它强制关闭。只看“多久没有新调用”就执行 `close()`／`dispose()`，无法证明没有长查询、事务收尾或并发请求。`pool_recycle` 又是在下一次 checkout 按连接年龄判断，并不是定时空闲回收。

候选实现约束：

| 环节 | 设计要求 |
| --- | --- |
| 开关与计时 | 默认禁用，20 分钟仅为候选；使用单调时钟，记录最后一次完整操作结束时间。失败操作也必须完成连接／事务清理后才视作结束，不以请求开始时间计算空闲 |
| 租约覆盖 | 所有实际使用业务 adapter 的读取、元数据、Skill、写入及结果／事务收尾都计入活跃 lease；不只统计 Viewer 重查。前端断开或异步请求取消不等于工作线程／SQL结束，必须等待实际操作及清理完成才释放lease。已有诊断隔离路径仍按其自身短连接作用域管理 |
| 并发屏障 | 新操作获得 lease、reaper 检查阈值与 `active_leases == 0`、池切换使用同一生命周期锁；条件不满足便跳过，不等待长操作或强制中断。不得只依赖一份可能立刻过期的 `pool.checkedout()` 快照 |
| 回收职责 | 增加语义明确的空闲池释放入口，保留 adapter 身份、策略与必要语义快照，区分最终 runtime shutdown 的 `close()`。回收锁只保护生命周期与切换，不把 MySQL 正常并发查询全部串行化 |
| 内存库例外 | 默认排除 SQLite `:memory:`、URI `mode=memory`／共享内存库及依赖连接级临时对象的配置；最后连接关闭会销毁内存数据库。不能用保留 schema 缓存冒充数据库仍存在 |
| 写入结果 | 不在执行、commit／rollback 或结果归档尚未完成时回收；不清除审批／决议／执行结果记录，不因重连自动重试写入。结果不确定仍按既有 uncertain 契约处理 |
| 会话与缓存 | MySQL 继续保持已固定的 `sql_mode` 契约，每条新物理连接重新初始化并校验。按 alias／连接代次处理元数据与能力缓存，不能沿用重连前的结构观察作为当前授权事实，也不能静默采用变化的全局模式 |
| 恢复与观测 | 下次调用惰性恢复，合并并发首次恢复，失败保留清楚的连接错误；记录回收原因和冷启动耗时，避免记录凭据、SQL 参数及结果。只有实测后才能给出延迟范围，不能承诺零重连成本 |

以下保留 11 月 16 日实施获批前的连接配置示意。当时这些键尚未注册，严格模型会拒绝。当前已实现在连接 TOML 中，适用范围和使用方法见[配置指南](../guides/CONFIGURATION_ZH.md#mysql-idle-reclaim)。

```toml
# 获批前示意，展示每个别名的配置位置。
[connections.example_mysql.lifecycle]
idle_reclaim_enabled = false
idle_timeout_seconds = 1200
```

MySQL `wait_timeout` 是数据库端对非交互连接等待活动的时限，须按目标会话实值评估，不据文档默认值修改用户服务器。若只需减少非高峰保留连接，可先比较 LIFO＋现有 `pre_ping` 与定时回收；LIFO 让多余连接更易保持空闲，由服务器超时，下次借出再恢复，但它同样不能保证零延迟或挽救执行中断开的事务。主动回收的收益应与连接／鉴权／会话初始化／元数据校验成本一起评估；尚未证明资源压力前，不将该功能设为默认。

### 性能与关闭分支隔离验证计划

此节规定验证范围，**计划条目本身不表示已通过**。本轮实际实现、回归与采样结果单列在验收报告；原版本的历史成绩不自动成为本候选的成绩。

| 层次 | 需要证明的行为 | 证据边界 |
| --- | --- | --- |
| 关闭路径负探针 | Apps 关闭时，用会报错的替身监测仅供 UI 的查询执行上下文、声明签名计算及展示数据复制入口，证明三条读取路径不会调用它们；不能仅检查输出没有 UI 字段 | 证明执行路径隔离，不把耗时很小或数据相同当作没有执行 |
| 两态协议及三条读取 | Apps 开／关分别检查 legacy `2025-11-25`、现代 `2026-07-28` 的工具定义、资源、结果 metadata 和无 UI 降级；覆盖 `query`、`execute_query_skill`、`sample` | 关闭模式无项目 UI 资源／关联／上下文；普通读取内容、结构化结果及统一大整数编码仍有效。框架 capability 不等同于项目资源 |
| 原核心语义 | 对照权限拒绝、非法参数／SQL、数据库错误、读取行数及字符限额、截断和审计投影；保持原错误类型、拒绝时机及脱敏规则 | 不以省略 UI 元数据为由绕过参数、授权、限额、声明校验或审计 |
| 开启路径回归 | 开启后仍提供真实 Query 执行上下文；合法 `ui` 声明、UI-only reload、签名身份和在途请求定义快照保持；交互与迟到结果处理不退化 | 验证关闭分支优化没有通过删除开启功能实现；不把现有集成回归替代视觉改版验收 |
| Viewer 方案实施后 | 初始浅／深色、动态主题／变量变化、缺少变量、高对比、窄容器、缩放和键盘；截断／stale／错误常显；释放时及释放后的晚到回调、重复 teardown、Host 忽略关闭请求 | 先用打包 HTML＋受控 Host harness，再选定真实 Copilot 版本留证；harness 不能证明 Host 会卸载 |

受控微基准使用 `before_off`、`after_off`、`after_on` 三种代码／配置状态交错采样，固定相同输入、解释器、依赖和设备条件，并保留源码身份、预热方法和原始耗时样本。只测**暖 SQLite 的直接函数路径**，区分普通查询、Query Skill、sample 及必要的空／小／限额内结果；基线和优化版对照结果必须先等价。采用中位数及分布描述，不预设必须快多少比例的硬门槛；若小幅差异落在噪声内，应如实写无法证明提升。

该微基准不测 MCP 传输／Host、GUI 渲染、MySQL、RSS 或模型 token；也不包含数据库冷启动，不能外推这些层次的延迟、内存或 token 收益。权限、错误及重载隔离由功能回归证明，计时不替代正确性检查。是否需要扩大测试由新失败或未解决的问题决定，不为增加数量重复已封存实库矩阵。

获批前的空闲回收验证计划覆盖阈值和失败后计时、跨阈值运行、lease 与扫描竞争、别名隔离、首次恢复并发，以及提交／回滚／uncertain 状态不重放。实际 MySQL 验证范围见[资源生命周期报告](../validation/v3.8/V3_8_3_IDLE_RECLAMATION_2026_11_16_ZH.md)。内存 SQLite 数据保留、文件 SQLite 的 checkpoint 和重开场景留待 SQLite 回收方案。新实库故障、写入或连接管理试验须另行确认范围，历史 release profile 的一次性批准仍归原矩阵。

### 本节官方依据及适用范围

资料复核日期：2026-11-16。在线 SDK 文档及 VS Code main 会变化，实施仍以仓库锁定的发行版和实际激活 Host 为准；下列资料提供设计依据，不构成本项目的新验收成绩。

| 来源 | 采用判断与边界 |
| --- | --- |
| [MCP Apps Host context 模式](https://apps.extensions.modelcontextprotocol.io/api/documents/patterns.html) | 初始 context 与后续变化都要应用；采用 vanilla 方式，不因示例出现 React 而添加框架，不复制示例中的外部字体来源 |
| [App.requestTeardown](https://apps.extensions.modelcontextprotocol.io/api/classes/app.App.html#requestteardown)／[AppBridge.teardownResource](https://apps.extensions.modelcontextprotocol.io/api/classes/app-bridge.AppBridge.html#teardownresource) | App 请求关闭与 Host 实际卸载不同；teardown 用于保存状态／资源清理，不是数据库关闭或工具取消保证 |
| [VS Code MCP Apps 支持](https://code.visualstudio.com/api/extension-guides/ai/mcp#_mcp-apps)／[视图实现](https://github.com/microsoft/vscode/blob/main/src/vs/workbench/contrib/chat/browser/widget/chatContentParts/toolInvocationParts/chatMcpAppModel.ts)／[历史视图保留](https://github.com/microsoft/vscode/blob/main/src/vs/workbench/contrib/chat/browser/agentSessions/agentHost/agentHostMcpAppToolsService.ts) | VS Code 当前以 inline 呈现，生命周期受 Host 实现控制；源码审阅不能代替安装版本与 GUI 实测，也不推广到同 IDE 的其他插件 |
| [SQLite WAL](https://www.sqlite.org/wal.html)／[内存数据库](https://www.sqlite.org/inmemorydb.html) | 区分活跃读事务、文件存在和空闲句柄；内存库关闭会丢失数据，回收不能假设透明 |
| [SQLAlchemy QueuePool／recycle／LIFO](https://docs.sqlalchemy.org/en/20/core/pooling.html)／[Engine disposal](https://docs.sqlalchemy.org/en/20/core/connections.html#engine-disposal) | 长期 Engine／按需连接是正常设计；dispose 不终止借出连接；阈值与并发屏障是本项目候选方案，不称为官方统一的 20 分钟要求 |
| [SQLAlchemy MySQL sql_mode 初始化](https://docs.sqlalchemy.org/en/20/dialects/mysql.html#changing-the-sql-mode)／[MySQL wait_timeout](https://dev.mysql.com/doc/refman/8.4/en/server-system-variables.html#sysvar_wait_timeout) | 新物理连接恢复并验证会话语义；服务端空闲超时须核实实值，重连与事务中断不能承诺完全无感 |


## 已批准实施：MySQL空闲回收与视图关闭边界

维护者在同日后续讨论中批准独立服务端空闲回收，并要求TOML可自定义、默认20分钟；同时决定不添加“释放当前结果”或“请求Host关闭”按钮。MySQL回收现已实现，SQLite（含文件／内存）不纳入首轮；配置启用SQLite回收显式拒绝，避免静默失效。实际结果及原始失败见[本轮资源生命周期验收](../validation/v3.8/V3_8_3_IDLE_RECLAMATION_2026_11_16_ZH.md)。

配置位置为`server.toml`引用的`connections.toml`中`connections.<alias>.lifecycle`，默认`idle_reclaim_enabled=false`、`idle_timeout_seconds=1200`，后者为严格正整数秒。用户现有6个MySQL别名已显式补默认值，未启用回收，模型生效配置相同；默认关闭沿用原获批方案。开关独立于Apps，开启后所有使用该别名的GUI／CLI／读取／元数据／Skill／写入路径共用同一池生命周期。

实现采用同步adapter边界lease和每runtime单个受管扫描线程；只扫描已经创建的启用别名，不发保活／探测SQL，名义扫描等待间隔最长30秒，实际回收受调度、在途操作及关闭耗时影响。所有实际SQL、commit／rollback和连接清理仍在lease内，异步调用者取消不提前释放工作线程所有权；入场和回收共锁，查询本体不串行。`start()`与整个`close()`另用生命周期锁串行，worker不取该锁，join不持registry锁，修复并测试启动／关闭交错失去worker归属的问题。

空闲时只`Engine.dispose()`释放池内归还连接并换池，**保留Engine对象、connect listener、固定sql_mode与CTE能力身份**；不调用最终adapter.close，不清tokens/grants，不自动重放SQL。这个实现细化了上节“代次／缓存”候选：同一配置绑定上换池遵循既有pre_ping重连语义，不重置解析身份，避免prepare与execute之间因回收产生上下文漂移；每条新物理连接仍运行原会话初始化。下次借连接有冷启动成本，不承诺零延迟。

Viewer 实现 `onteardown` 清理和重复应答。Host 决定请求发送、容器卸载以及独立的 MCP 会话和进程生命周期。协议 harness 验证了发送与应答，真实 Copilot 的关闭帧仍待观察。工具返回或回复结束后，只要 Host 保留容器，卡片即可继续使用。桥接断开后收起导出区释放文本缓存并保留结果。保留 `onteardown`，沿用 Host 提供的视图操作。[Copilot 已验场景](../validation/v3.8/V3_8_3_MCP_APPS_2026_11_07_ZH.md#host-acceptance-20261123)

11月16日实库连接返回2003。经维护者同意，11月19日在MySQL 8.0.25补验通过，覆盖空闲阈值、后台关闭物理连接、按需重连、暖连接复用及会话模式一致性。[实库结果](../validation/v3.8/V3_8_3_IDLE_RECLAMATION_2026_11_16_ZH.md#mysql-live-20261119)

11 月 20 日两种回收状态都获得首次 Engine 构造锁，监听器注册后才公开 Engine。SQL 执行留在锁外。定向源码验证与之前冻结候选分开归档。[Engine 回归](../validation/v3.8/V3_8_3_IDLE_RECLAMATION_2026_11_16_ZH.md#mysql-engine-20261120)

<a id="viewer-refresh-20261120"></a>
## 11 月 20 日数据库结果 Viewer 改版

维护者批准共享 Viewer 的响应式布局、Host 主题、精确数据展示及两项 Skill 预设。首屏优先显示结果和可见的状态。类型推断来自本次返回数据，Skill 格式和卡片选项提供业务语义。Decimal 和大整数的比较保留精度，原结果用于导出。长文本和复杂值的详情按需打开，截断、空值和缺字段分别显示。

Skill 可声明 `ui.table.priority_columns` 及 `ui.chart.initially_open` 作为可选展示预设。其余列可从列设置选回，导出覆盖返回字段。参数表单和图表默认收起，月报示例显式展开图表。临时列选择、格式、坐标轴和分页大小保存在卡片内。重查通过 `execute_query_skill` 绑定实际连接，本地清理、断桥浏览及 Host teardown 由同一生命周期管理。[用户指南](../guides/MCP_APPS_ZH.md) · [改版验证](../validation/v3.8/V3_8_3_MCP_APPS_2026_11_07_ZH.md#viewer-refresh-20261120)
