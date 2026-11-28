# MCP Apps 真实宿主验收

用 VS Code 中的 GitHub Copilot Chat 验收 v3.8.3 Viewer。使用独立 stdio 实例和仓库示例 SQLite 的副本。先记录 VS Code 版本、Copilot Chat 版本、会话所选 harness、实际启动的 Python 路径和包内 Viewer SHA-256。多个候选包都可能显示版本 `3.8.3`，用散列核对具体产物。 [安装包验收](../validation/v3.8/V3_8_3_MCP_APPS_2026_11_07_ZH.md#viewer-refresh-20261120) · [11 月 23 日 VS Code 1.147.0 与 Copilot Chat 0.75.0 实测](../validation/v3.8/V3_8_3_MCP_APPS_2026_11_07_ZH.md#host-acceptance-20261123)

## 准备独立测试配置

在仓库根目录用 Bash 执行以下命令。将 `qa_python` 替换成已安装待验版本的 Python 绝对路径。VS Code 使用 WSL 或远程工作区时，路径以实际运行 MCP 的环境为准。

```bash
qa_python=/absolute/path/to/python
qa_dir=$(mktemp -d)
cp sample_data/demo.db "$qa_dir/demo.db"
mkdir "$qa_dir/skills"
cp -R skills/sample-monthly-sales-report-sqlite skills/sample-monthly-sales-report "$qa_dir/skills/"

cat >"$qa_dir/server.toml" <<'TOML'
schema_version = 1

[files]
connections = "connections.toml"
skills = "skills.toml"

[server]
default_connection = "demo"

[apps]
enabled = true

[observability.telemetry]
enabled = true
path = "tool-calls.jsonl"
sample_rate = 1.0
TOML

cat >"$qa_dir/connections.toml" <<'TOML'
schema_version = 1

[connections.demo]
type = "sqlite"
sqlite.path = "demo.db"
read.mode = "allowlist"
read.tables = ["orders", "users", "products"]
TOML

cat >"$qa_dir/skills.toml" <<'TOML'
schema_version = 1

[skills]
enabled = true
directory = "skills"

[skills.audit]
path = "skill-audit.jsonl"
TOML

"$qa_python" -m sql_safety_executor config check --config "$qa_dir/server.toml"
"$qa_python" -c 'from importlib.resources import files; print(files("sql_safety_executor").joinpath("mcp/apps/assets/manifest.json").read_text())'
printf 'Python: %s\nConfig: %s\n' "$qa_python" "$qa_dir/server.toml"
```

在 VS Code 中选择 **Copilot** 会话目标，通过 **Chat: Open Customizations → MCP Servers → Add Server** 添加临时条目 `sql-apps-qa`。选择 **Command (stdio)**，命令填上面输出的 Python 路径，参数依次为 `-m`、`sql_safety_executor`、`serve`、`--config` 和上面输出的配置路径。保存到可用的 Copilot 配置位置，例如 **Global → Copilot Global**。确认 `chat.mcp.apps.enabled` 已开启，在新对话中选择该测试条目的工具。当前 Copilot 配置用 `mcpServers`，已有编辑器管理的 Local 配置用 `servers`。使用哪种会话与配置格式也记入验收记录。只操作该临时条目。[VS Code 添加 MCP Server](https://code.visualstudio.com/docs/agent-customization/mcp-servers) · [MCP 配置参考](https://code.visualstudio.com/docs/agents/reference/mcp-configuration) · [Apps 设置](https://code.visualstudio.com/docs/agents/reference/ai-settings#_mcp-settings)

## 在对话与卡片中依次验证

先在新对话提示 Copilot 调用测试实例的 Query Skill，等这一轮回复结束。

```text
请使用 sql-apps-qa 的 execute_query_skill。
skill_name 为 sample-monthly-sales-report-sqlite，connection_id 为 demo，
params 为 {"year":2026,"month":1}。请实际调用工具并显示结果。
```

在同一张卡片里完成下列操作。记录宿主实际显示、服务端工具是否收到请求、结果与预期是否一致。

| 操作 | 预期 |
| --- | --- |
| 查看首次结果 | 出现 **Daily sales summary** 卡片，连接为 `demo`，有 5 个日期，从 `2026-01-10` 到 `2026-01-14`。初始列顺序是 Date、Sales、Orders，折线图展开，**Query parameters** 折叠。 |
| 回复结束后继续使用 | 卡片保留时，用搜索、排序和列设置浏览。以 `2026-01-10` 筛选时只显示该日。本地操作的查询计数增量为 0。缩窄聊天面板，确认表格可横向滚动。切换深浅主题并记录是否要重新打开卡片。 |
| 导出筛选结果 | 只筛选 `2026-01-10` 后，用 **Current filtered rows** 导出 JSON，得到一行且含表格初始隐藏的 `avg_order_value`。记录宿主下载或复制文本能否取得同一份内容，查询计数增量为 0。 |
| 在卡片重查 | 清除本地搜索，展开 **Query parameters**，只改 `month` 为 `2`。编辑时仍显示 1 月结果和旧数据提示。点击一次 **Run query** 后，同一张卡片显示 2 月参数和成功的空结果，查询计数增量为 1。把月改回 `1` 后重查，恢复 5 行。示例库的 2 月为空。 |
| 检查参数拒绝 | 在保留 1 月结果时把月改成 `abc` 再提交，预期出现本地整数错误，查询计数增量为 0。再输入 `13` 提交，若宿主放行请求，应看到服务端月范围错误。此前成功的 1 月数据和实际参数仍可辨认。若宿主拒绝发送，记录宿主的提示和服务端是否收到请求。 |
| 检查普通 SQL 卡片 | 发起新的对话请求，指定 `sql-apps-qa` 的 `query`、`connection_id=demo` 和 `SELECT id, 9007199254740993 AS exact_integer FROM orders ORDER BY id`。核对 5 行以及大整数末位 `3`，并确认卡片只有本地交互。也可用同一工具请求 `SELECT * FROM customers`，预期表不在读取白名单的拒绝。 |

在 Copilot 首轮回复结束后，可在准备配置的终端执行 `tail -f "$qa_dir/tool-calls.jsonl"`。核对 `event=tool_call_started`、`tool_name=execute_query_skill` 的新增事件，按 `server_instance_id` 和 `call_id` 对应结束事件。卡片上的 **Result parameters** 用于核对实际参数。宿主可在服务端收到请求前拒绝调用，日志计数与宿主提示应一起记录。[遥测字段与计数边界](CONFIGURATION_ZH.md#默认值与限制)

## 记录宿主差异

- 如果只见文本结果，核对实际调用的服务器、Apps 开关、Copilot 会话和 VS Code 设置。若有卡片但不能重查，记录卡片状态、工具可用性与宿主提示。MCP Apps 渲染和工具转发都要在实际客户端观察。[VS Code MCP Apps 支持](https://code.visualstudio.com/api/extension-guides/ai/mcp#_mcp-apps) · [查看服务器输出](https://code.visualstudio.com/docs/agents/run/manage-mcp-servers#_view-server-output)
- 白名单拒绝核对的是服务端读取策略。App 尝试调用 model-only 工具时的宿主拒绝由 AppBridge 自动化覆盖。当前 Viewer 的按钮只会调用 `execute_query_skill`，实际宿主的 model-only 拒绝仍需能观察该请求的专项测试。
- 切换对话再返回，记录卡片是否保留及能否使用。关闭卡片时记录界面行为。若验收需确认 `ui/resource-teardown`，用能看到宿主与视图协议的记录核对请求及应答。界面消失仅能证明宿主移除了可见卡片。[生命周期说明](MCP_APPS_ZH.md#连接关闭与资源释放)
- 如需评估卡顿，记下结果行列数量、首屏、搜索或排序，以及点击重查到结果更新的实际耗时。将首次显示和重复操作分别记下，再与[自动化宽表数据](../validation/v3.8/V3_8_3_MCP_APPS_2026_11_07_ZH.md#宽表交互性能)对照。
- 完成后，留存版本、产物散列、逐项结果与对应日志，按需移除临时测试条目。在本次验收的 VS Code 编辑器管理配置中，移除 `sql-apps-qa` 再重开会话后，测试卡片停留在加载提示，原始工具输入与输出仍可展开。 [历史卡片恢复说明](MCP_APPS_ZH.md#连接关闭与资源释放)
