# v3.8.3：独立MySQL空闲回收与视图生命周期（2026-11-16）

状态：维护者已批准并实现。当前候选未提交或发布。11 月 16 日的离线回收、事务收尾、并发生命周期、完整回归和安装浏览器结果在下文分列。当天实库连接返回 2003，11 月 19 日用同一冻结候选在 MySQL 8.0.25 补验通过。11 月 20 日追加 Engine 初始化修订及定向源码检查。各批结果保留对应输入身份。[实库补验](#mysql-live-20261119) · [Engine 回归](#mysql-engine-20261120) · [早期 Apps 分层报告](V3_8_3_MCP_APPS_2026_11_07_ZH.md)

## 本轮决定、方案与代价

| 项目 | 原状态／动机 | 本轮方案与收益 | 代价及边界 |
| --- | --- | --- | --- |
| MySQL空闲资源 | 每进程／别名可以长期持有池连接，前端关闭不释放池 | 新增独立、每别名默认关闭的空闲回收；默认1200秒，可TOML定制 | 对普通文本／CLI及Apps一视同仁；首次冷重连有成本，不承诺零延迟 |
| 操作与回收竞争 | 只看最后工具调用时间，无法识别运行中SQL及事务收尾 | 同步adapter边界持有lease至finally完成，回收与入场共锁，查询本体不串行 | 启用别名增加短锁与计数；异步等待取消不能释放仍运行的工作线程 |
| 池与适配器身份 | 调用最终close会重置CTE等状态，可能干扰已准备SQL | 只Engine.dispose换池，保留Engine、connect listener、固定sql_mode／CTE身份；新物理连接按原契约初始化 | 不重建策略、令牌或配置，不重放SQL；仍属同一配置绑定的现有重连语义 |
| 后台管理 | 需要在Host常驻且没有新调用时自动回收 | 每runtime单个受管Event线程，名义等待间隔最长30秒，只扫描已创建的启用别名，无后台SQL／ping | 实际回收还受调度、在途操作与关闭耗时影响；同别名回收期间新操作等锁，不能保证完全无等待 |
| 启动关闭归属 | 初稿close分两段锁可能清掉并发start的新worker引用 | 独立生命周期RLock串行整个start／close，worker不取它，join不持registry锁 | 新增很小的生命周期代码；修复前红测、修复后定点分别留证 |
| SQLite范围 | 内存数据库最后连接关闭会丢数据；文件及连接级状态需单独设计 | 本轮仅MySQL；SQLite启用回收明确拒绝，默认关闭照常使用 | 不宣称释放SQLite句柄或解决WAL；SQLite并未获得本功能 |
| 前端导出缓存 | bridge断开后页面可继续持有大段导出文本 | 仅disconnected时收起导出details调用resetExport，清字符串／textarea／状态，保留rows且可再次本地导出 | 释放应用引用不等于OS内存立即下降；活动桥接的现有行为不变 |
| 两个关闭按钮 | 历史卡片自清空可能不可原地恢复；Host关闭请求没有接受确认 | 维护者决定不增加“释放当前结果”与requestTeardown按钮，保留Host容器职责 | 不将按钮缺失等同于没有自动清理；实际Host卸载时机仍须验收 |

代码：[guard](../../../src/sql_safety_executor/database/idle.py)、[MySQL](../../../src/sql_safety_executor/database/mysql.py)、[registry](../../../src/sql_safety_executor/database/registry.py)、[runtime](../../../src/sql_safety_executor/core/runtime.py)、[配置](../../../src/sql_safety_executor/config/models.py)。没有改权限、写入决议、提示词或重启驻留消费者。

## 配置与当前本机状态

在`server.toml`引用的`connections.toml`中为目标MySQL别名配置：

```toml
[connections.reporting.lifecycle]
idle_reclaim_enabled = true  # 内置默认false；此处示范启用。
idle_timeout_seconds = 1200  # 正整数秒，内置默认20分钟。
```

严格模型拒绝0／负数／bool／小数／字符串超时，以及SQLite启用。配置变更需要新进程，Skill reload不重新读取配置。Apps开关不控制本选项。

按维护者既有“默认值也显式可见”的要求，本机6个MySQL别名已补`false/1200`；新字段补写前后生效模型相同，未实际启用回收，没有触碰业务表／grant或重启消费者。测试仅在自建运行对象中启用回收；不能据源码和磁盘配置宣称驻留服务已生效。

## 四层生命周期及Apps关闭结论

| 事件 | Viewer | Host—MCP连接／进程 | 数据库池 |
| --- | --- | --- | --- |
| 一次查询返回 | Host 保留视图时可继续展示、筛选、导出 | 由 Host 管理 | 本次借用已归还，池可能继续保留物理连接 |
| Agent 回复结束 | Host 保留视图时可继续本地交互，桥接在线且 Host 支持时可重查 | 由 Host 管理 | 依实际操作与池配置管理 |
| Host 准备卸载并发送 `ui/resource-teardown` | `onteardown` 幂等清理并返回 `{}`。协议建议 Host 等待应答后移除容器 | Host 单独管理连接和进程 | 使用独立的池生命周期 |
| `pagehide` | 永久清理并尽力关闭本地桥接 | Host 单独管理连接和进程 | 使用独立的池生命周期 |
| `app.onclose` | 桥接断开，释放活动资源并保留只读行 | Host 单独管理连接和进程 | 使用独立的池生命周期 |
| 启用的MySQL别名达到空闲阈值 | 已收到的数据可继续本地使用 | 保持 | 无活动lease时释放归还连接；下次惰性恢复 |
| 服务正常关闭 | Host可能保留离线卡片 | 服务结束 | 停回收线程后执行最终适配器close |

本项目实现的是Viewer接收和应答；harness可发送并检查ACK。真正Copilot是否在某场景发送、何时移除视图仍由Host控制，不能用工具返回或对话完成代替验收。视图移出视口／折叠可能只是隐藏，当前刻意不在visibilitychange时清空。保留app.onteardown便于重复应答。requestTeardown返回Promise<void>只确认通知发出，不确认Host接受；协议并不限于向导，本项目按结果卡片场景决定不提供该按钮。

5000行／100列是本地分析上限，4000000字符是导出上限，不是整个页面内存上限；完整接收结果、Host副本、DOM／字符串仍可能驻留。图表选择None可销毁Chart，但不关闭数据库连接。

Apps false已跳过纯Viewer执行上下文、对应签名和深拷贝，不读HTML／注册项目UI资源／投影Apps结果元数据；公共integer tag、UI声明校验和共享reload签名保留。展示层按配置可选，执行／权限不依赖浏览器；共享参数／结果／Skill声明仍是显式接口依赖，不能称为可直接删除文件的独立插件或绝对零开销。新MySQL回收有自己的开关，开启后的非GUI连接行为变化应归于该功能。

## 验证、失败及证据归属

原始材料在`local_archive/v383_review/idle_reclamation_20261116/`；可移植证据见[本批manifest](evidence/idle_reclamation_20261116/manifest.json)。测试中的真实QueuePool使用自建SQLite DBAPI连接验证关闭／懒恢复，不冒充真实MySQL SQL及会话验收。

| 层次 | 本批结果 | 范围 |
| --- | --- | --- |
| 最终完整源码回归 | **4194 passed、4 skipped、584 warnings，402.46秒，退出0** | 4198项完整JUnit；4项为未启用的可选MySQL，非实库通过；含25个新增配置／回收／竞争用例及既有Apps关闭隔离 |
| Python类型 | **62文件，0错误／0警告，12.238秒，退出0** | 相同basic／Python3.12及既有venv/typeshed，串行、V8 heap上限384MiB；未改检查规则。早先180／300秒超时保留，不能断言唯一根因 |
| 前端单元／构建 | 14单元通过，tsc及正式build通过 | 保留onteardown，新增断开后折叠导出清缓存；HTML432802bytes，SHA256 `04b020116827b918613d1a1b7030cf4ef7ced1f5f2dc83a1760cdf7536783ebd` |
| 正常wheel | 正常安装／导入与86文件身份通过 | wheel384654bytes，SHA256 `44ad79de388828f570d9eb7b9f13bb365954d28e5636b23e7edce13735a49cd2`；独立venv、无editable回落，依赖复用，非从零安装 |
| 安装协议 | 退出0；两协议×Apps两态、16读取通过 | 资源MIME／CSP／hash／许可、整数精度、提示契约／MRTR可见性及无Node运行 |
| 安装版浏览器 | **16/16，零失败／跳过／flaky，72.164558秒** | 正常安装Python服务＋与安装资源字节相同的打包HTML；harness、非真实Copilot。新增缓存场景与3生命周期场景通过 |
| 源码浏览器两次尝试 | 均未取得完成通过 | 首次initialize超时、第二次page.goto超时；不改断言／flags，保留原报告；不把安装版16改写为源码16通过 |
| 冻结身份 | runtime86／validation167起止相同 | 包含最终同步guard、启动关闭锁及25新测试；文档／私有配置跟进与旧候选分开 |
| 真实MySQL／驻留GUI | 11月16日连接失败／未核验 | 当日返回2003。11月19日只读空闲回收补验独立记录，真实Host行为仍待验 |


已取得的分批证据包括配置11项、回收／恢复及并发操作检查、既有会话／写入结果回归177通过1可选跳过，以及新启动关闭竞争修复前失败／修复后通过。第一次写入故障夹具在SET阶段就失败，修正夹具让会话SET先成功后再模拟业务语句失败；产品事务结论未改。最终完整回归与独立候选身份在上表列明，不把分批结果相加当成一轮全量。

浏览器前两次分别在stdio initialize及page.goto等待load阶段超时，未取得新界面断言通过；原日志保留，独立相同stdio桥接canary后来取得init及close响应。本机观测WSL总内存约3.6GiB、可用约600MiB、1GiB swap接近满载；这是环境事实，不能据此断言唯一根因。保留失败，不放宽断言，不用旧15场景替代新结果。

Pyright初次180秒与后续300秒均未取得完成摘要，不计类型通过；最终通过结果见上表；串行及V8堆上限属于测试资源设置，未更改类型规则。正常wheel构建与正常安装、导入及86个包文件身份已核对，复用既有依赖而非从零安装。安装协议／浏览器与源码结果分列。

## 11月16日实库延期记录

只读探针通过本测试自建MySQLAdapter连接，计划仅SELECT常量／CONNECTION_ID／VERSION／会话模式，释放自己的池后再读；没有业务表、DDL、DML、grant或断开他人连接。首次OperationalError后仅一次脱敏错误码诊断，确认为客户端errno2003，未取得首条SELECT结果，不能记真实连接回收／重连通过。维护者随后选择“稍后补实库验证”，本轮停止所有实库重试。

11月19日，维护者告知服务应已开启并批准补验。探针随后连通。

<a id="mysql-live-20261119"></a>
## 11月19日 MySQL 实库补验

在 `trade_analysis_mysql` 上通过，服务版本为 MySQL 8.0.25，客户端使用 SQLAlchemy 2.1.1 和 PyMySQL 1.2.3。探针从工作区加载 v3.8.3，86 个运行文件与 11 月 16 日冻结候选一致。两组验证各自创建并清理测试专用连接池。

| 场景 | 观察结果 |
| --- | --- |
| 默认阈值 | 通过受控单调时钟推进空闲时间。1199 秒时保留原物理连接并可复用。下一次空闲达到 1200 秒时，扫描释放原池中的 PyMySQL 连接并换池。Engine 与解析上下文保留。 |
| 释放后读取 | 首次读取取得新的 MySQL `CONNECTION_ID()`，随后一次读取复用该 ID。重连前后的会话模式都是 `NO_ENGINE_SUBSTITUTION` 和 `STRICT_TRANS_TABLES`。 |
| 后台自动回收 | 独立测试实例将阈值设为 2 秒并使用真实单调时钟。后台线程启动后约 2.005 秒观察到物理连接关闭。下一次读取重连，`sql_mode` 一致，关闭测试实例后回收线程退出。 |

探针读取常量、连接 ID、版本及会话模式，适配器执行原有的当前会话初始化。测试参数仅在测试实例中启用。TOML 文件核对一致，部署的回收开关仍为 `false`，现用 MCP 进程未重启。本次覆盖实际 MySQL 上的只读回收、重连和暖连接复用。实库写入、并发事务和故障矩阵及真实 GUI 仍独立验收。[补验回执](evidence/idle_reclamation_20261119/receipt.json) · [证据清单](evidence/idle_reclamation_20261119/manifest.json)

官方依据：[MCP Apps teardown](https://apps.extensions.modelcontextprotocol.io/api/classes/app-bridge.AppBridge.html#teardownresource)、[requestTeardown](https://apps.extensions.modelcontextprotocol.io/api/classes/app.App.html#requestteardown)、[SQLAlchemy Engine disposal](https://docs.sqlalchemy.org/en/21/core/connections.html#engine-disposal)、[QueuePool](https://docs.sqlalchemy.org/en/21/core/pooling.html)。资料复核日期2026-11-16；本机执行依赖以实际receipt为准，不把在线最新版本当作已升级。

<a id="mysql-engine-20261120"></a>
## 11 月 20 日 MySQL Engine 初始化回归

已补两种回收状态下的首次构造锁。初次创建和最终关闭使用同一把锁，Engine 在会话初始化监听器注册完成后才发布，实际 SQL 执行在锁外。修复前的定向探针复现关闭回收时重复构造，以及监听器安装前过早发布。修复后并发构造与监听器断言通过。[适配器](../../../src/sql_safety_executor/database/mysql.py) · [回归用例](../../../tests/test_database_idle_lifecycle.py)

定向源码回归 108 项通过，4 项可选 MySQL 实库测试跳过。类型检查覆盖 62 个文件，零错误、零警告。首次沙盒内回归停在 MCP 测试阶段，终止后在沙盒外限时复测通过。本次证据覆盖源码修订。11 月 16 日的完整回归与浏览器，以及 11 月 19 日的实库补验，均属于此前冻结候选。
