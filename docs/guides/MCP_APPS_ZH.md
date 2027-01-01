# MCP Apps 只读分析界面（v3.9.0b1）

[English](MCP_APPS.md) | 中文

Apps 是可关闭的图形增强。`query` 和 Query Skill 继续返回文本和结构化结果。支持 MCP Apps 的 Host 可展示表格、图表及 Query Skill 参数表单，部署无需 Node 开发服务器。11 月 23 日在 VS Code `1.147.0` / Copilot Chat `0.75.0` 验收隔离 SQLite 月报展示、本地浏览和卡片重查。普通 `query` 卡片、参数及 model-only 拒绝、宿主原生下载和 teardown 协议帧仍缺该次现场记录。[实施计划](../architecture/V3_8_3_MCP_APPS_PLAN_ZH.md) · [宿主验收记录](../validation/v3.8/V3_8_3_MCP_APPS_2026_11_07_ZH.md#host-acceptance-20261123)

**判断是否取得结果。** 第一份结果到达前，卡片显示等待。拒绝、取消或连接断开且没有可用结果时，新版显示 `No usable result received.`。成功返回空集才显示 `No rows returned.`。已有成功结果时，重查失败会标明旧结果，先核对结果参数再使用。[Inspector Web 2.21.0 实测](../validation/v3.9/V3_9_0B1_ZH.md#inspector-web)另验了普通查询、拒绝、重查、取消下载和实际 JSON 文件。桌面客户端需分别核对。

## 启用与使用

在现有 `server.toml` 顶层加入并按现有方式重新启动消费者：

```toml
[apps]
enabled = true
```

缺省为 false。先用 `config check --config ...` 验证；配置变更需要新进程，Skill reload 不重新读取配置。Apps 不支持的客户端继续得到文本／结构化结果。

- **开启时（`apps.enabled = true`）**：**不会暴露任何新的 MCP 工具**，工具名称、数量、输入 schema 与服务端 instructions 保持不变。服务端仅注册版本化 `ui://` 视图资源、为既有工具附加受众与视图声明（仅 `execute_query_skill` 向 `model` 和 `app` 开放；`query` 绑定只读视图但保持 `model`-only；其余工具全部 `model`-only），并在 `execute_query_skill` 结果的 `_meta["sql-safety-executor/apps"]` 中投影展示上下文。
- **关闭时（`apps.enabled = false`，默认）**。服务端停用项目 UI 资源注册、包内 HTML 读取、工具 Apps 描述和结果展示元数据。`execute_query_skill` 跳过 Viewer 专用执行上下文、该次执行的定义签名计算及三份深拷贝。带有合法 `ui` 声明的 Query Skill 仍可发现、重载和执行。

两种模式下，`query`、Query Skill 和 `sample` 均使用 `$type: "integer"` 保留超出 JavaScript 安全范围的整数，内部 `COUNT` 保持原生数值。Catalog 启动和 `reload_skills()` 均校验 `ui`，热加载使用共享定义签名识别仅 UI 发生的变化。`list_skills` 与 `get_skill_detail` 均省略 `ui`。安装包仍包含共享模型、配置与 Viewer 资源。MySQL 空闲回收由各连接的配置独立控制。[关闭路径验证与开销观察](../validation/v3.8/V3_8_3_MCP_APPS_2026_11_07_ZH.md#followup-20261116) · [MySQL 空闲回收](#独立的-mysql-空闲回收)

参数表单还需要现有 Skills 功能已开启，并有目标连接可执行的 Query Skill；Apps 开关不会自动开启 Skills、授予连接权限或开放写入。

1. **首次打开与回合后继续使用。** 支持 Apps 的 Host 可用 Agent 调用 `query` 或 `execute_query_skill` 的结果打开 Viewer。回复结束后，如果 Host 仍保留该卡片，用户可继续在本地浏览结果。Query Skill 重查还需要桥接在线且 Host 提供 `serverTools` 能力。
2. **本地交互。** 排序、搜索、筛选、分页、选列、切换列格式和选择图轴均处理已接收的数据，产生零 MCP 工具调用和零数据库查询。文件下载通过 Host 的 `ui/download-file` 保存前端生成的文本。
3. **参数重查。** 展开 **Query parameters** 修改参数。编辑只更新卡片里的草稿。桥接在线、Host 支持工具转发且输入通过本地检查时，点击 **Run query** 或在输入框按回车，Viewer 经 Host 发起一次 `tools/call`。MCP 工具名是 `execute_query_skill`，`skill_name` 和 `connection_id` 取自当前卡片，`params` 取自本次提交。服务端按当前发布的定义再次执行对应的 Query Skill，仍应用参数校验、连接与表权限、SQL 只读策略、查询超时、结果限额及可选审计。结果直接刷新当前卡片，无需新的 Agent 回合。普通 `query` 卡片提供本地浏览和导出。
4. **导出范围与对话记录。** 导出可选全部已接收数据或当前筛选结果，跨所有本地分页，并包含表格中隐藏的列。下载不可用时提供可选择复制的文本。Viewer 在本地维护重查与筛选状态。Host 决定写入对话记录或提交给模型的内容。需要 Agent 基于新数据继续分析时，可在对话中提出。

`row_count` 是服务器返回行数，`total_rows` 是本次 SQL 抓取行数，SQL 的 LIMIT 本身可能已限制结果。`truncated`、Viewer 的显示限制和本地筛选各自标明。界面保留 draft 与实际结果参数；重查失败可留存上次结果，但不会冒充新参数结果或零行。没有自动重试、逐键查询、轮询或完整数据补查。

使用仓库自带的 SQLite 示例库副本，可在 VS Code Copilot Chat 核对回合结束后的浏览、一次重查的调用计数、空结果与失败提示，以及导出的实际内容。[真实宿主验收步骤](MCP_APPS_HOST_ACCEPTANCE_ZH.md)

## Skill 展示声明

从 `3.9.0b1` 起，`ui.metric_note` 和 `ui.empty_note` 各可填写最多 512 字符的非空纯文本。前者解释当前报表的口径，后者仅用于成功、未截断、总行数和返回行数均为零且数据为空的结果。筛选后无匹配、没有一行能装进返回限额或重查失败时，不应据此解释为无业务活动。卡片提示不会自动更新模型上下文。需要模型选报表时，将关键口径同时写入 `description`。见[月报示例](../../skills/sample-monthly-sales-report-sqlite/skill_def.md)。

在 Query Skill 的 `skill_def.md` YAML frontmatter 增加可选纯数据 `ui`：

```yaml
ui:
  title: 每日销售摘要
  columns:
    date: {label: 日期, format: date}
    revenue: {label: 销售额, format: decimal}
    order_count: {label: 订单数, format: integer}
  table:
    priority_columns: [date, revenue, order_count]
  chart: {type: line, x: date, y: revenue, initially_open: true}
  form: {order: [year, month]}
```

示例字段对应捆绑的 `sample-monthly-sales-report-sqlite`。列提示为 `label`、`format`、`unit`，列格式为 `text/integer/decimal/date/datetime`。单位已知时可填写 `unit`。`form.order` 指定参数展示顺序。

- `table.priority_columns` 接受 1–100 个互不重复的结果列名。初始按声明顺序显示本次有匹配的列，其余可在 **Column settings** 加回。省略此字段或完全匹配不到时，显示 Viewer 可用列并沿用结果顺序。搜索、选图轴和导出仍可使用既有限额内的隐藏列。
- `chart` 要求 `type`、`x`、`y`，支持 `line/bar/scatter`。声明只需预选图型和坐标列，图表区默认收起。设 `initially_open: true` 且数据可绘制时，卡片才会初始展开。卡片打开以后，用户可以选择收起、展开或调整图轴。声明的列缺失时仍可浏览表格。

两个预设只影响展示。使用新字段的定义需由支持它们的服务端构建加载，关闭 Apps 时也如此。Catalog 沿用严格校验，并将这些字段纳入现有的重载签名。

参数规则仍只在原 `params` 声明：`int/float/str/bool`、`required/min/max/enum/description`。表单顺序只影响展示；可选参数的未提供、空字符串、0、false 是不同输入。日期仍是字符串，不增加新业务参数类型。整数输入保留十进制文本交服务端转换。

没有 `ui` 的 Query Skill 同样得到通用表格与参数表单。非法声明沿用 Catalog 的启动加载规则；显式 `reload_skills()` 会原子拒绝非法候选、保留旧目录。定义与执行参数来自同一次 Catalog 快照；重查使用当前定义，reload 后参数不兼容会报错。此时经 Agent 重新获取定义／打开界面，不自动执行旧 SQL，也不自动重试。

## 共享界面与定制

所有结果使用共享 Viewer。卡片顶部展示标题、连接与状态，截断、失败和旧结果提示保持可见。表格在卡片内横向滚动，表头可排序。搜索常驻，按需展开筛选、列设置、图表和导出。Query Skill 的参数表单默认收起，当前结果对应的参数显示在表单上方。

在 **Column settings** 中可切换列显隐，或者为单列选择 **Default**（默认）、**Text**（文本）和 **Exact number**（精确数值）。临时 SQL 查询中的 Decimal 字符串可选精确数值，按数值排序并作为可绘制的坐标。编号 `00123` 等普通字符串默认保留文本语义。数值靠单元格末端对齐，显式声明的标准日期可以按日期排序，日期和时间展示仍保留原文及偏移量。界面区分 `NULL`、缺失字段、空字符串、`0` 和 `false`。长文本、结构化值和二进制提供有界预览及键盘可打开的详情。

设置仅作用于当前卡片。在同一个连接上重查同一个 Skill 成功后，保留仍适用的列和图表选择，清除本地搜索与筛选并回到第一页。导出使用原始返回值和字段。Skill 按上节的声明定制业务展示，卡片继续使用统一布局、配色和控件。

以下截图展示 VS Code Copilot Chat 中的 `sample-monthly-sales-report-sqlite`，使用 `analytics_rich_sqlite` 的 2025 年 12 月数据。11 月 23 日验收使用隔离的 `demo` 连接与 2026 年 1 月数据。 [宿主验收记录](../validation/v3.8/V3_8_3_MCP_APPS_2026_11_07_ZH.md#host-acceptance-20261123)

1. **首屏与表格**顶部显示标题、连接状态与当前结果参数，`Query parameters` 默认折叠。表格按 `ui.table.priority_columns` 优先展示 `Date`、`Sales`、`Orders`，提供搜索、筛选、列设置与分页控件。

   ![Query Skill 月报卡片首屏与表格](../../readme_pic/sample-monthly-sales-report-sqlite-2.png)

2. **预设折线图**由 `ui.chart.initially_open` 在卡片初始展开，绘制范围内的筛选行可跨表格分页。图表下方的导出与 `Result details` 面板处于折叠状态。

   ![预设销售额折线图与折叠面板](../../readme_pic/sample-monthly-sales-report-sqlite-3.png)

3. **展开参数表单**后，可编辑 `year`、`month` 并点击 `Run query` 刷新当前卡片。

   ![展开参数重查表单与 Run query 按钮](../../readme_pic/sample-monthly-sales-report-sqlite-1.png)

展开 `Export returned data` 可导出当前筛选行或全部已接收行为 CSV／JSON，包含 `avg_order_value` 等隐藏列。可复制生成的文本，Host 支持下载时也可保存文件。`Result details` 显示 Skill 名称、版本及定义签名。

统一视觉修改位于 `frontend/src/style.css`，结构位于 `frontend/index.html`，表单／图表及交互位于 `frontend/src/main.ts`。修改前端后按 [frontend/README](../../frontend/README.md) 重建包内资产，重启实际服务并重新打开视图；不要直接编辑生成 HTML。只改 Skill 声明可走原 Query reload，再执行查询取得新声明；已打开页面不会自动接收声明更新。

Viewer 应用初始和后续的 Host 主题及受支持的样式变量。Host 省略主题时跟随系统配色，高对比强制颜色模式使用系统色。展开的图表跟随卡片配色，主题变更时保留表格、参数和图轴状态。[官方主题模式](https://github.com/modelcontextprotocol/ext-apps/blob/main/docs/patterns.md)

## 数值与导出契约

v3.8.3 调整三种公共读取结果（`query`、Query Skill、`sample`）：大于 `9007199254740991` 或小于 `-9007199254740991` 的整数表示为：

```json
{"$type":"integer","value":"9007199254740993"}
```

**Apps 关闭时同样适用。** 安全范围的小整数、boolean 保持原表示。消费单元格的扩展需识别该 tag，或在业务 SQL 显式转换；Mutation 自定义结果不随之重写。图表不能将这类值默默转换为不精确 Number。Decimal／日期字符串、binary／非有限浮点 tag 均保留；JSON 导出保持服务器表示，不承诺还原数据库原生类型。

CSV 处理引号、分隔符及换行，并对文本公式做防护；它可能改变文本表示，无法保证所有电子表格软件的解释方式一致。电子表格还可能自行转换长数字，核对大整数和精确表示时使用 JSON。显示长文本时截短不应改动导出原值。

导出上限为 5,000 行、最终文本 4,000,000 个 UTF-16 代码单元，包含 CSV 表头及两种格式的分隔符和换行。导出区显示本次格式、范围和结果。新导出、切换范围、修改筛选或排序会清除旧的可复制内容。查询失败提示独立保留。当前文本生成成功后，宿主下载失败仍可手动复制。

## 连接、关闭与资源释放

单次工具调用／Agent 回复、前端 Viewer 卡片、Host 与 MCP Server 的会话／进程、服务端既有数据库引擎／连接池属于四条独立生命周期，不能根据其中一层结束推断另一层已关闭：

| 事件 | 前端 Viewer | Host↔MCP 与数据库连接池 |
| --- | --- | --- |
| 查询返回 | Host 可将结果显示在新卡片或当前卡片中 | 本次查询借用的连接已归还到池，物理连接、MCP 会话及进程可继续保留 |
| Agent 完成当轮回复 | 卡片仍保留时可以在本地继续浏览。重查需要桥接在线且 Host 支持调用工具 | MCP 会话和数据库资源仍由 Host 与服务端各自管理 |
| Host 发送 `ui/resource-teardown` 请求 | 清理视图数据和资源并应答 `{}`，随后由 Host 移除容器 | 共享 MCP 会话和数据库池的生命周期独立于卡片 |
| 页面触发 `pagehide` | 清理视图数据和资源，并尝试关闭桥接 | 浏览器侧补充清理路径，无 teardown 请求应答。共享 MCP 会话和数据库池由各自的生命周期管理 |
| `app.onclose`（桥接断开） | 释放图表与尺寸观察、禁用重查，保留已收数据供只读表格与文本导出 | 不能仅凭前端桥接断开判断后端服务或连接池已释放 |
| 已启用的 MySQL 空闲回收 | 卡片仍保留时可浏览已接收的数据 | 释放闲置池中已归还的 MySQL 连接，MCP 服务继续运行，下次数据库操作时惰性重连 |
| MCP 服务正常退出 | Host 决定卡片是否继续显示 | 停止运行中的回收线程，再关闭已创建的适配器 |

Apps 不为每个页面创建独立数据库连接；资源注册时读取一次 HTML 并保留，读取 UI 资源不查库。数据库调用复用现有连接作用域和连接池，服务实例正常退出时清理。见[官方架构](https://apps.extensions.modelcontextprotocol.io/api/documents/overview.html)。

页面没有空闲自动退出、自动重连或定时查询；10 秒仅为初始化握手等待。视图保留／卸载由 Host 决定，收起、屏外或切换聊天不等于销毁。活动页面会持有数据、DOM、图表及监听器；前端用一个可清理的 ResizeObserver 与最多一个待执行的 animation frame 合并尺寸通知，没有尺寸轮询。没有持续模型推理或后台 SQL，但保留页面仍有内存／CPU 成本。5,000 行分析和 4,000,000 字符导出是操作限额，不是页面内存上限：页面仍可能持有完整已接收结果及字符串副本，Host 也可能保留自己的结果副本。

协议要求 Host 在卸载视图前发送 `ui/resource-teardown`，并建议等 Viewer 清理并应答后再移除容器。本项目实现 Viewer 的接收与应答，并在受控 Host harness 中验证。是否以及何时发送请求、何时真正移除视图，由 Copilot 等实际 Host 决定。协议未规定回复完成时触发卸载。如果关闭面板或会话会让 Host 移除该视图，这时才可能触发这条关闭流程。见 [MCP Apps 协议规范](https://github.com/modelcontextprotocol/ext-apps/blob/main/specification/2026-01-26/apps.mdx#notifications-host--view)。

前端已注册 `app.onteardown`，复用 `frontend/src/lifecycle.ts` 的幂等清理：停止等待中的 SDK 请求，销毁图表，取消尺寸观察与待执行的 animation frame，清除结果／参数／导出数据、相关 DOM 及监听器，然后返回响应；处理器不提前关闭桥接，以便 Host 收到响应。永久清理保留 `app.onteardown`，重复请求仍可取得合法的 `{}` 应答。`pagehide` 复用永久清理并尝试关闭桥接，作为离开页面时的补充路径。

`app.onclose` 表示桥接已断开：同样释放图表、尺寸观察及待处理请求，禁用重查，但保留已经收到的数据供本地表格、筛选和文本导出；不会自动重连。在该断开状态下收起导出区，会清空导出字符串／textarea 缓冲；结果行仍在，重新展开并点击导出即可在本地重新生成，活动连接状态下的收起行为不变。晚到的响应不会恢复已释放的视图。停止本地等待或收到 Host 取消通知，都不能证明服务端 SQL 已中断。

维护者决定不增加“释放当前结果”及“请求 Host 关闭”按钮：结果卡片应继续可读，容器关闭交给 Host。SDK 2.0.4 的 `app.requestTeardown()` 是通知，发送成功不表示 Host 已接受或完成，当前也没有可据以承诺支持的 capability。此 API 留作协议说明；本 Viewer 不调用它。见 [App API](https://apps.extensions.modelcontextprotocol.io/api/classes/app.App.html#onteardown) 与 [Host teardown API](https://apps.extensions.modelcontextprotocol.io/api/classes/app-bridge.AppBridge.html#teardownresource)。

以上前端清理均不会关闭 MCP 服务进程、Host↔MCP 会话或共享数据库池。数据库连接可能继续保留，直到独立的空闲回收或正常服务退出。

**重开会话后的历史卡片**依赖 Host 保存的工具结果，以及能否通过原服务器条目加载 `ui://sql-safety-executor/results-v1.html`。恢复的卡片可显示历史结果。提交重查需要桥接在线且 Host 支持工具转发。在本次验收的 VS Code 编辑器管理配置中，移除 `sql-apps-qa` 再重开会话后，测试卡片停留在加载提示，原始工具输入与输出仍可展开。

## 独立的 MySQL 空闲回收

在 `connections.toml` 的既有 MySQL 别名下可配置：

```toml
[connections.reporting.lifecycle]
idle_reclaim_enabled = true
idle_timeout_seconds = 1200
```

默认关闭，默认超时为1200秒（20分钟），可设置为严格正整数秒；SQLite 启用此功能会明确报错。本轮只回收 MySQL 已归还的池连接，保留 Engine、连接初始化监听器、固定会话模式及 CTE 语义身份。没有实际活动操作且最后完整操作结束后达到空闲阈值，才可回收；在途查询、事务收尾和仍在工作的同步线程不会因前端关闭而被视为空闲。

回收线程按最长30秒的名义等待间隔检查已创建的适配器；实际回收还受调度、在途操作及关闭耗时影响，不发送 SQL／ping；下次使用惰性重连，可能有非零冷启动延迟，不自动重试写入。服务关闭时停止回收线程。此设置独立于 `[apps]`，同一别名的普通文本／CLI 调用、元数据和 Skills 也会受它影响；关闭 Apps 仍可使用这项后端功能。配置为进程快照，修改需重启，完整约束见[配置指南](CONFIGURATION_ZH.md#mysql-idle-reclaim)。

建议从默认关闭开始。服务经常常驻数小时而目标 MySQL 别名一天只用几次，或多个进程长期占用连接槽位时，可针对该别名开启并先用 `1200` 秒。连续查询频繁且连接槽位充足时，保留暖连接。卡片本地筛选、翻页和导出不会刷新这项空闲计时。

## 运行成本与开关边界

启用时增加 HTML 读取和驻留、工具描述、Query Skill 展示上下文的序列化和传输，以及 Host 内的表格、图表和导出计算。生成 manifest 记录 HTML 字节数。搜索和排序在有界的返回数据内执行。翻页只改变表格页，图表仍覆盖全部筛选行。收起图表会释放 Chart.js 实例。文件大小和局部计时只描述对应输入和测量链路。[生成 manifest](../../src/sql_safety_executor/mcp/apps/assets/manifest.json) · [验收报告](../validation/v3.8/V3_8_3_MCP_APPS_2026_11_07_ZH.md)

开启 `apps.enabled=true` 但当前 Host 不渲染视图时，服务端的 UI 资源注册与 `execute_query_skill` 展示上下文投影仍会发生；不需要 GUI 时保持 `apps.enabled=false` 即可跳过上述运行期展示开销（与 v3.8.2 仍保留的公共契约差异见上文[启用与使用](#启用与使用)）。修改 TOML 文件本身不会主动销毁 Host 已保留的旧视图，也不撤销已有读取授权。

## 边界与交付

- 只有 `execute_query_skill` 向 App 开放；`query`、Mutation、MRTR 审批、reload 和元数据工具均为 model-only。该声明由合规 Host 执行，不是服务端对调用源的密码学证明；所有调用仍受原授权约束。
- 页面绑定当前 Skill／连接属于交互设计。通用重查入口允许既有权限内的 Query Skills，不声称恶意 View 只能访问初次打开的那一个 Skill。
- 固定 HTML 通过版本化 `ui://` 资源提供；最小 CSP 不依赖 CDN 或外部请求。Skill／数据库文本不能注入 HTML、脚本、formatter 或动态模板。
- `_meta["sql-safety-executor/apps"]` 包含重现表单所需的执行上下文；Host 能读到它，不应当成保密通道。默认遥测保持字段投影，不记录完整参数或结果上下文。
- 前端源码及依赖锁位于 `frontend/`，生成 HTML 与 manifest 随 Python 包发布。构建／验证命令见 [frontend/README](../../frontend/README.md)，运行已安装 Server 不需要 Node。
- 真实 Host 未验部分必须保留未验状态；浏览器 AppBridge harness 和 stdio 契约测试不能替代 GUI 显示、沙箱下载或实际调用拒绝验收。
