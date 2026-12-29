# Try your first sales report

This folder is self-contained. The server reads only the synthetic orders
through the demo connection. You do not need to edit any configuration.
Use the same installed command that created the folder.

Run these commands **inside this folder**.

```sh
sql-safety-executor doctor demo --dir .
sql-safety-executor config host --config server.toml --format codex
sql-safety-executor config host --config server.toml --format vscode
```

The first command opens a temporary stdio client and checks the example
monthly report. It only accepts the original demo configuration and Skill.
The last two print snippets. Add only the relevant entry to your chosen
client and keep your existing servers. In VS Code use the editor's mcp.json.
Never paste credentials into a chat. Reconnect the client, then ask it to
use the demo connection and the registered SQLite monthly sales report for
January 2026. Ask for each date, order count and revenue. Compare with the
local check. February has no orders. No real database has been configured.

To retire the demo, disconnect the client and remove its entry. Keep this
directory if you want to reproduce the example. For your own data, create
a separate directory with `init sqlite` or `init mysql`.

## 中文

在该目录执行上面的命令。第一条会启动临时 MCP 进程，验证内置月报。后两条仅打印客户端配置。
保留其他服务，选择对应条目合入客户端，重连后请 Agent 在 demo 连接上使用注册的 SQLite 月报，
列出 2026 年一月每日的订单数与收入。与本地检查结果逐日核对，二月应为空。
演示仅含合成数据。接入自己的数据库时请使用独立的新目录。
