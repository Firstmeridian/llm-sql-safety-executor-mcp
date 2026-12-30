# MySQL 端口与服务端证书校验

2026-12-30 至 31 日 · 本地 3.9.0a1 源码及安装包 · [配置测试](../../../tests/test_mysql_endpoint.py) · [隔离实库脚本](../../../scripts/validation/mysql_endpoint.py)

**需要验证数据库身份时，为该连接配置 `mysql.tls_ca`。** 端口和 CA 文件可以独立配置。下面的示例放在 `connections.toml` 中。将示例域名换成服务端证书覆盖的实际主机名，并在启动服务的环境中提供密码。

```toml
schema_version = 1

[connections.reports]
type = "mysql"
mysql.host = "reports.example.org"
mysql.port = 13306
mysql.tls_ca = "certs/reporting-ca.pem"
mysql.database = "reporting"
mysql.user = "reader"
mysql.password.env = "REPORTS_PASSWORD"
read.mode = "allowlist"
read.tables = ["orders"]
```

| 字段 | 配置后 | 省略时 |
|---|---|---|
| `mysql.port` | 1 到 65535 的 TOML 整数。主机名和端口分别填写 | SQLAlchemy URL 继续省略端口，沿用驱动默认值 |
| `mysql.tls_ca` | 用指定 PEM 文件验证证书链，并按 `mysql.host` 验证服务端身份。填写 IP 时，证书应包含对应的 IP 地址 | 继续使用原有驱动默认行为，不保证加密或身份校验 |

相对路径从 **`connections.toml` 所在目录** 解析。CA 文件只需包含可信证书，不需要私钥。验证使用 Python 的 [PROTOCOL_TLS_CLIENT](https://docs.python.org/3/library/ssl.html#ssl.PROTOCOL_TLS_CLIENT) 和指定的信任文件。启用这项功能要求 [PyMySQL 1.2 或更高版本](https://github.com/PyMySQL/PyMySQL/discussions/1245)，以便显式 TLS 请求在服务端不支持 TLS 时失败。旧配置继续沿用项目的原依赖范围。没有关闭证书或主机名校验的配置项。

## 排查步骤

1. 运行 `python -m sql_safety_executor config check --config /path/to/server.toml`。离线检查会加载 CA 文件并核对驱动版本。`tls_ca_unavailable_or_invalid` 表示应检查文件路径、读取权限和 PEM 内容。`mysql_tls_requires_pymysql_1_2` 表示需在服务实际使用的 Python 环境中检查或升级 PyMySQL。
2. 用 `config explain` 核对端口、解析后的 CA 路径和配置来源。该输出面向运维人员，包含本地路径。更新证书后重启服务，让连接池使用新的验证上下文。
3. 调用 `check_connection` 检查实际握手，再用 `query` 检查获准读取的表。离线配置检查无法判断远端证书是否可信、名称是否匹配或数据库是否可达。连接失败时，核对主机、端口、证书有效期、签发链和服务端 TLS 配置。

## 隔离验证

Linux x86-64、Python 3.12.14、MySQL 8.0.46、PyMySQL 1.2.3、SQLAlchemy 2.1.1。以下命令从仓库根目录运行，需已安装项目依赖。实库脚本还需要 OpenSSL 命令和可信的 MySQL 8.0 安装目录，其中包含 `sbin/mysqld`。

```bash
PYTHONPATH=src python -m pytest -q tests/test_mysql_endpoint.py
PYTHONPATH=src python -m scripts.validation.mysql_endpoint --mysql-basedir /path/to/mysql
```

脚本复用[私有 Unix socket 初始化流程](../../../scripts/validation/read_resources.py)，在开启 TCP 前为临时管理员设置随机密码，给临时读者仅授予测试表的 SELECT 权限。实例只监听 `127.0.0.1` 的非默认临时端口，禁用 MySQL X 协议。客户端检查目标地址，管理连接核对实例数据目录、监听地址、端口和 TLS 状态。合成订单、临时配置、证书和私钥均位于私有临时目录。脚本退出时停止实例并清理目录。

每种条件通过进程内 MCP 客户端分别调用 `check_connection` 和 `query`，独立观察两个物理连接。成功时从服务端会话读取 TLS 版本。失败时从驱动记录数值错误码，避免把其他连接失败误计为校验生效。

| 条件 | 连接诊断 | 业务查询 | 本次底层观测 |
|---|---|---|---|
| 可信 CA，证书 IP 匹配 | 成功 | 得到 `n = 17` | 两个会话均为 TLS 1.3 |
| 另一份有效 CA | 失败 | 无数据 | 两次证书链错误 19 |
| 同一可信 CA，证书只覆盖另一 IP | 失败 | 无数据 | 两次 IP 不匹配 64 |
| 服务端未提供 TLS | 失败 | 无数据 | 两次驱动错误 2026 |

这组结果覆盖本地 IPv4、指定 CA 的服务端认证和连接池初始化。未测公网、DNS、客户端证书或其他 MySQL 版本。无 TLS 对照仅在临时实例使用 MySQL 8.0 的 `--skip-ssl` 启动参数，该版本已提示弃用。表中错误码用于本次验证，不属于 MCP 输出契约。

## 从生成配置到第一份实库报表

连接诊断通过后，用户还需要知道生成的启动条目能否读到正确的数据。另用[首次接库验证](../../../scripts/validation/first_database.py)在隔离实例生成只读配置，检查配置和三个客户端片段，再从另一目录按 Codex 片段中的解释器和参数启动临时 stdio 服务。这里由测试客户端传入所需的口令环境变量，不使用真实客户端的环境。临时 MySQL 只监听回环地址，使用非默认端口和匹配的证书。SQLite 对照从已有文件生成配置。

从源码根目录使用**已安装 wheel 的独立环境**复跑。只测 SQLite 时省略 `--mysql-basedir`。启用 MySQL 时沿用上节 Linux 条件，使用普通用户运行。

```sh
python -B -m scripts.validation.first_database --mysql-basedir /path/to/mysql
```

读者只获准读取 `orders`。用 `COUNT(*)`、`COUNT(cents)` 与 `SUM(cents)` 对照订单总数、已知金额笔数和以分为单位的合计。两次请求均要求成功、行数精确、未截断。下表特意保留 JSON 类型。

| 场景 | 总笔数 | 已知笔数 | SQLite 合计 | MySQL 合计 |
|---|---:|---:|---|---|
| 12 月 1 日，有一笔金额未知 | 3 | 2 | `14900` | `"14900"` |
| 12 月 22 日，唯一一笔金额未知 | 1 | 0 | `null` | `null` |
| 12 月 31 日，确实为零 | 1 | 1 | `0` | `"0"` |

11 月均成功返回空列表。次年 1 月另有订单，不得计入 12 月。这个整数列的 MySQL 汇总在回执中为十进制字符串。调用方比较金额时应按列的数值含义精确处理，保留 `null`。此处直接用 `SUM`，与某些报表主动将全空收入显示为零的口径不同。

安装包见[合批验收](V3_9_0A1_ZH.md)。两条路径均使用临时文件。SQLite 文件散列未变，MySQL 在客户端释放连接后关闭，临时目录均已清理。此试验验证启动参数和公共工具，实际客户端的环境传递仍需在接入时确认。
