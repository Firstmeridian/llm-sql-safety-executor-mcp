# Query Skill 受控热加载

[English](QUERY_SKILL_RELOAD.md)

实例允许发布 Query 时，部署 Query Skill 文件后调用 `reload_skills()`。
服务校验并发布新目录快照。普通业务调用继续使用已发布的定义。

## 适用范围与前置条件

- 启用 `skills.enabled=true`，将文件部署到已配置的 Skill 目录。工具不接受任意路径、SQL 或授权参数。
- 首次安装热加载实现，须先重启／重建服务进程，再更新 Host 工具目录并核验实际
  消费者。单纯配置刷新可能复用健康旧进程；已有热加载实现的服务无需为每次定义更新重启。
- 发布只影响接收调用的服务实例。同一目录可被多个 Host／子进程各自加载，彼此不广播
  或同步快照。主会话发布成功不能证明子会话已获得新定义；相关实例须分别发布并确认。

### 核对发布设置（v3.9.0a1）

运行 `sql-safety-executor config check --config /path/to/server.toml --json`，
查看 `skills.publication`。启用 Skills 后，省略整个 `[skills.publication]` 节沿用旧行为，允许发布 Query。
显式添加该节时，两个开关均默认关闭。若只允许更新 Query，可在主文件引用的 `skills.toml` 中这样设置。

```toml
[skills.publication]
query = true
mutation = false
```

开关作用于整个实例，不改变启动加载或执行权限。[生成的月报示例](FIRST_USE_ZH.md)关闭了两类发布，
仍可运行报表，工具列表中没有 `reload_skills`。若只允许发布 Mutation，工具要求显式传入
`skill_type="mutation"`，空参数调用会被拒绝。

修改配置后需重启服务、刷新 Host 工具目录，并在实际消费会话中核对工具及可用参数。
离线检查只反映磁盘上的配置。

## 使用流程

1. 部署 `skill_def.md` 及其 `source` 引用的 `.sql` 文件。
2. 在需要使用新版定义的服务实例调用：

   ```text
   reload_skills()
   ```

   允许发布 Query 时默认选中 Query。更新可信 Mutation 入口时另用显式 [Mutation 发布](MUTATION_SKILL_RELOAD_ZH.md)。
3. 按下节核对变更回执及受影响定义；任务需要执行时，再用新版参数进行已授权只读调用。
   发现／详情及执行须显式指定同一目标 `connection_id`，不能假定 canary 中指定的连接会被后续调用继承。

已有的详情读取或业务调用可直接用于确认，不要求普通查询增加固定管理步骤。

## 调用Agent的成功确认

调用方应在实际消费会话核验预期更新，再报告完成；不以请求受理或一句“已刷新”代替证据。

| 阶段 | 需要确认 | 可以报告的结论 |
| --- | --- | --- |
| 发布 | `success=true`，`revision` 及 `added/changed/removed` 与预期相符；无变更时版本不递增属正常 | 定义已发布到接收实例 |
| 消费可见 | 同一目标 `connection_id` 下读取受影响详情，核对参数／范围；新增可用发现确认，移除用精确搜索或详情缺失确认 | 该消费会话已看到预期更新 |
| 业务验证 | 任务需要执行时，以新版参数进行已授权只读调用并核对结果 | 本次业务验证通过 |

发布成功不代表数据库已就绪、已授权或业务结果已核验。仅部署／查看定义时，不强制执行
所有 Skill，也不访问未选择的连接；缺少某层证据时准确标为未验。无需另建通用确认工具，
服务端也不能保证任意模型都遵循此调用约定。失败或响应丢失按下节处理。

## 发布与失败契约

### 候选校验

- 复用定义、参数及启动 SQL 校验。无效定义、缺失／空 SQL、路径逃逸及检测到的加载期间
  文件变化拒绝整批候选，旧目录快照保持。
- 根目录缺失为错误；真实空目录可以删除全部 Query。删除完整子目录或 `enabled=false`
  表示移除；旧子目录仍在但定义缺失则拒绝。
- 活动 Query 路径变成普通文件、悬空／循环链接或无法核验的目录，或扫描中检测到其消失、
  目录身份改变，均拒绝整批候选，即使同名项随后恢复。失败保留目录、`revision` 及预览令牌。
  真正删除和解析到配置根目录内的有效目录符号链接仍支持。

### 原子发布与请求快照

校验后一次替换目录引用。每个 MCP 请求跨 await 固定持有同一目录快照。
直接调用 Query Skill 服务时，元数据和 SQL 也取自同一份目录。删除定义不撤销已经准入的工作。
同一实例之后的新请求使用新版。

快照固定本次 Skill 定义。普通调用不重新读取定义文件。发现和执行时仍会核对目标与策略。
部分 MySQL 目标需要建立连接确认会话解释规则。启用 schema readiness 后还可能读取当前数据库元数据。

返回进程内 `revision`、`added/changed/removed`、保留及未激活的新 Mutation。
相同定义不递增版本并保留缓存；参数、范围、SQL 都纳入比较。原加载器不展示的
Markdown 正文不会因此成为运行时提示。

### 失败与响应丢失

| 情况 | 返回／处理 |
| --- | --- |
| 未允许发布 Query | 工具未注册，或在扫描文件前拒绝 Query 参数。核对实例配置和 Host 工具目录。 |
| 候选校验或发布失败 | 返回 `query_reload_failed` 及安全原因，保留旧目录；不能报告成功 |
| 并发更新 | 返回原因 `reload_in_progress` |
| 响应丢失 | 先检查已加载详情，不能推断发布失败，也不自动重试 |

## 范围与代价

原有 Mutation 元数据、Python 类、计划及预览令牌保持，即使磁盘定义修改或删除；
保留的 Mutation 名称在探测文件系统目标前跳过。Query 发布只报告新 Mutation，
不导入／激活。类型互转仍需重启。

Query 范围不重载 Mutation Python、共享依赖、连接、授权、配置或核心程序，不增加文件
监听、自动撤销或写入重试。连接、profile、readiness、SQL 策略和 authorizer 继续检查；
加载成功不等于获准执行。

显式更新在工作线程内校验；每次 MCP 请求增加轻量上下文绑定。部署时多一次管理调用及
一份工具定义，普通业务无需新增固定步骤，不承诺延迟或模型 token 普遍下降。

## Codex 重启辅助

核心代码、共享依赖或部署配置变化需要新进程时，见[重启与重连辅助](CODEX_MCP_RESTART_ZH.md)。
它区分配置刷新与真正替换进程，并要求从实际消费会话确认；只管理已有 Host，当前自动维护
只允许影响当前聊天，VS Code Codex 继续人工重连。Host 全局刷新须明确授权。
Query 文件发布则只影响接收实例并保留 Mutation 预览，与重启分开。

## 历史验收与排查

以下记录保留各批日期、失败及当时未验状态；后续成功不回写旧结论，也不替代未来部署的确认。

### 工程与首次运行后新增

[工程验收](../validation/v3.8/V3_8_2_QUERY_RELOAD_2026_10_28_ZH.md)记录源码与安装包检查。
首次运行后新增已有以下证据：

- `tests/test_query_skill_reload.py::test_same_client_add_change_disable_delete_and_policy`
  覆盖同 Client 新增／详情。
- [stdio 验收脚本](../../scripts/validation/query_reload.py)覆盖新增定义的详情与执行，
  原有源码／安装包两种模式记录通过。
- [主 Agent 原生 14 项](../validation/v3.8/V3_8_2_QUERY_RELOAD_RESTART_2026_10_28_ZH.md)
  覆盖运行后新增、列表发现、详情、执行、变更、失败保持及移除。

### 多会话完整任务

验收先校验夹具，再逐一验证实际消费会话可调用、在该实例发布并确认参数，之后才开始业务
轮次；部署、预检和业务成本分开。工具仅出现在 Host 目录不足以通过门槛。首次真实调用
即 Host 不可用时，保留失败并停止，不以父会话成功或反复新建／重启替代。

| 批次 | 结果与范围 |
| --- | --- |
| [消费实例验收（2026-10-28）](../validation/v3.8/V3_8_2_QUERY_RELOAD_CONSUMER_2026_10_28_ZH.md) | 保留三个未通过预检的会话 |
| [启动就绪批次（2026-10-29）](../validation/v3.8/V3_8_2_QUERY_RELOAD_READY_2026_10_29_ZH.md) | 取得准确线程启动状态后，原生就绪 2/3、完整双轮 1/3；保留一项握手失败及一项模型漏传连接别名 |
| [新父轮完整验收（2026-10-29）](../validation/v3.8/V3_8_2_NEW_TURN_BUSINESS_ACCEPTANCE_2026_10_29_REVISED_ZH.md) | 完成 3/3 双轮流程，消费参数更新／删除和六组核心查询与独立真值一致；严格完整任务 2/3 保留一处模型降幅舍入误差 |

最新三个 Luna 任务侧重参数更新和移除；首次新增能力另见前述工程及原生证据。
模型结果与 Query 原子发布、自动重启的限定验收分别归属；最新批次无额外配置编辑／刷新，
不等于通用 Host 修复或速度／token 收益。

### 目录与重启边界补修

[2026-11-05 范围／目录补修](../validation/v3.8/V3_8_2_SCOPE_CATALOG_REPAIR_2026_11_05_ZH.md)
记录严格活动目录检查及隔离验证；不能据此关闭驻留服务未验项。
此前 proxy 初始化超时仍保留为历史证据，直接 WebSocket 路径和当时真实 Host 重启见
[独立验收（2026-10-28）](../validation/v3.8/V3_8_2_CODEX_MCP_RESTART_2026_10_28_ZH.md)，
其成功不证明此前子会话工具不可用的根因已经查明。

## 参考资料

[Codex 官方协议](https://learn.chatgpt.com/docs/app-server)、
[MCP 工具目录通知](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)及
[Python 重载限制](https://docs.python.org/3.12/library/importlib.html#importlib.reload)。
