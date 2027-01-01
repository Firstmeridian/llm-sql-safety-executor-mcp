# v3.9 release notes · 版本说明

## 3.9.0b1 · Local preview · 本地试用版

[Install](../guides/FIRST_USE.md) · [Configuration and review](../guides/WORKSPACE.md) · [Bilingual report](../validation/v3.9/V3_9_0B1_ZH.html) · [逐项验收](../validation/v3.9/V3_9_0B1_ZH.md)

**Preview builds.** Choose `a6254c9a…` in a fresh environment. It includes the corrected Apps first-failure message and separates inspection, draft and publication hints for maintenance clients. `maintenance test` now exits with status 2 on failed or truncated reads and retains the JSON receipt. Inspect the actual values before approving a proposal. [Build identities](../validation/v3.9/V3_9_0B1_ZH.md) · [Preview checks](../validation/v3.9/V3_9_0B1_ZH.md#maintenance-preview).

**试用包选择。** 请在独立环境安装 `a6254c9a…`。此包包含卡片首读失败提示修正，区分维护工具的查看、提案和发布。`maintenance test` 试读失败或截断时退出码改为 2，保留 JSON 回执。审批前仍需核对实际数字。[前几份同名试用包与验证范围](../validation/v3.9/V3_9_0B1_ZH.md)分别记录，均未公开发行。

### What changes

- Hand-edit one TOML file or generate it with `init sqlite --single-file`, `init mysql --single-file` or `config wizard`. Use `config check`, `config explain` and `config plan` before changing a client. Existing split configurations remain valid.
- For reviewed changes, create an independent local maintenance workspace. Its MCP can draft bounded settings and SQL Query Skills and publish a specific version after an operator approves it locally. Read-only deployments need no maintenance tools. Reconnect readers to verify the new revision. Separate operating system permissions are needed to enforce independent review.
- The sample report explains refunds, missing amounts and empty periods. Query Skills can supply short `ui.metric_note` and `ui.empty_note` messages for Apps. The sample's SQL is unchanged.
- `[limits] read_batch_rows` defaults to 0. A value from 1 through 4096 enables batched reads for `query` and Query Skills. Both engines still consume all rows. Test memory and cancellation on your workload. The default Python and SQLite requirements remain 3.12+ and 3.53.1+ respectively. SQLite is loaded on demand.
- **Keep your prior configuration, demo, client entry and environment.** Older versions do not understand the new single-file layout. Use a distinct demo directory per version. Returning to an older reader also requires that reader's compatible snapshot and configuration. Rolling back a workspace changes the selected revision and leaves database contents intact.

### 更新与回退

- 可[手写单文件配置](../guides/WORKSPACE_ZH.md)，也可通过命令或离线向导生成草案。保留原分文件格式。修改客户端之前先检查生效值与变更计划。
- 独立维护进程可以提议调整四项设置、新建或编辑只读 SQL 报表，并在本地维护者批准后发布指定版本。普通读服务不需要维护工具。若要求独立审批，应隔离操作系统权限。发布后需重连并核对实际消费者。
- 示例约定退款按符号计入、均值忽略缺值。Apps 可显示口径和空结果提示。`query` 与 Query Skill 均可按需设置 `[limits] read_batch_rows`，默认 0，启用范围 1 到 4096。仍读取全部结果。Python 和 SQLite 版本要求不变，按需加载 SQLite。
- **保留原环境、配置、演示目录和启动入口。** 旧版不能读取新单文件。不同版本分开保存演示。切回旧版时同步恢复兼容配置和报表快照，再从客户端复验。工作区回退不会改变数据库内容。

### Release rehearsal · 发布演练

The package has **not** been uploaded. The manual [Python release workflow](../../.github/workflows/pypi.yml) becomes dispatchable once the workflow exists on the default branch. Start with `rehearse`, the exact version from `pyproject.toml` and the reviewed full commit ID. Inspect the built archives and checksums. A real upload is a separate decision. Set up a protected `pypi` environment with reviewers and release-tag restrictions, and a [trusted publisher](https://docs.pypi.org/trusted-publishers/creating-a-project-through-oidc/) bound to this repository, `pypi.yml` and that environment. Only an explicit `publish` run on a matching `v<version>` tag can request a publishing token. Verify the SHA-256 pair in that run before approving. The publish job consumes the archives built in the same run.

本轮未公开发包。工作流进入默认分支后才可在 GitHub 手动触发。默认 `rehearse` 只构建、核对、试装及模拟上传。输入版本号和完整提交号。正式发行另行决定，需提前配置审核人、标签限制和 PyPI 可信发布绑定。若将来选择 `publish`，必须选匹配版本的标签，并在批准前核对本次生成的两份文件及散列。不同运行的构建产物需分别确认。

## Changes since a1 included in b1 · 已并入 b1 的前期改动

`doctor demo` now distinguishes the CLI SQLite runtime from the temporary MCP runtime. A typed `sqlite_runtime_unsupported` survives the check. Verify the actual client separately.

`doctor demo` 现在区分当前命令和临时 MCP 的 SQLite 版本，并保留 `sqlite_runtime_unsupported`。真实客户端仍需单独核对。

The [offline study](../validation/v3.9/reader/index.html) adds bilingual trial inspection, scripted controls and a separate wording comparison. The results are tied to the original installations.

[报表交付研究](../validation/v3.9/AGENT_DELIVERY_2027_01_01_ZH.md)新增双语逐次答复、固定调用和独立文案对照。成绩仍按原受测包归属。

## 3.9.0a1 · First local report

[First-use study in Chinese](../validation/v3.9/V3_9_0A1_ZH.md) · [Replay the three-model comparison](../guides/AGENT_BENCHMARK.md#compare-three-models-offline)

**Preview for local stdio trials.** Use a pinned checkout or a verified wheel. This is not a PyPI release or a change to an existing Host. Python ≥ 3.12 and SQLite ≥ 3.53.1 for SQLite connections are unchanged.

- [Install and verify](../guides/FIRST_USE.md) with pip in a venv, uv tool or a locked checkout. Either `sql-safety-executor` or the distribution name runs the CLI. `init demo` creates a standalone folder including the synthetic SQLite file and one monthly Query Skill. `doctor demo` checks a temporary MCP session. Verify the actual client separately.
- `init sqlite` and `init mysql` generate read-only setups for named tables in a new directory. `config check` and `config plan` support versioned JSON. `config schema` helps editors. `config host` prints a Codex, VS Code or generic JSON entry. These commands leave active client settings alone.
- [Query](../guides/QUERY_SKILL_RELOAD.md) and [Mutation](../guides/MUTATION_SKILL_RELOAD.md) publication may be enabled separately. Omitting `[skills.publication]` preserves legacy registration. Including the section defaults both keys to false. With both off, `reload_skills` is absent. With only Mutation publication, an explicit `skill_type="mutation"` is required. Disabling publication does not disable execution of already configured Skills.
- Optional MySQL `port` and `tls_ca` support a non-default endpoint and explicit certificate and host verification. Verification requires PyMySQL ≥ 1.2. Omitting both retains driver defaults. Request `check_connection(include_timing=true)` for worker `elapsed_ms` including setup and disposal. The default reply stays compatible with strict earlier clients. Refresh the client tool schema before using the new argument. Timeout and unattempted results omit it. A successful probe cannot confirm report access.
- `query` advertises an MCP output schema. Preserve error, typed value, NULL and truncation handling. Read results retain fewer normalized copies while preserving exact total row counts. Full driver retrieval still takes place. The response limits do not bound database work.
- Development tools include a [setup Skill](../../agent-skills/setup-sql-safety-executor/SKILL.md), [local report draft checks](../guides/QUERY_SKILL_DRAFT.md) and an [offline multi-model comparison](../guides/AGENT_BENCHMARK.md). The setup instructions and evaluation tools live in the checkout. No API key is required for normal use or the scripted controls.

For a dedicated Codex trial, `sql-safety-executor config host --config my-demo/server.toml --format codex --codex-required` requests up to 90 seconds of startup time and requires that server. A startup failure can block that client session. Keep the optional default for everyday work. On Unix, `doctor demo` checks local event loop signalling before starting the temporary server.

The [source distribution](../../scripts/validation/README.md#fresh-installation) keeps the tests, offline dashboard inputs and templates. To reproduce older reviews with their original attachments, use a full checkout of the corresponding commit.

When comparing deployments, `config plan` reports changes to the resolved paths of `files.connections` and `files.skills`. Even identical settings can come from different files. Check `config explain` locally for full paths.

### Upgrade and rollback

1. Keep the previous interpreter, complete configuration, trusted Skill directory and client entry together. Install the candidate separately. Check the actual interpreter with `doctor sqlite` for SQLite.
2. Compare old and new configuration files with `config plan --baseline OLD/server.toml --config NEW/server.toml --json`. Review resolved paths, read and write grants, publication, secrets and certificate references. Verify referenced files separately.
3. With consumers idle and writes reconciled, change a single client entry. Reconnect. Verify the enabled tools, intended alias, registered report, daily amounts and empty month. Restart each affected instance for changes to configuration or dependencies.
4. To roll back, restore the old client entry and matching environment and reconnect. Older versions may reject the new fields. Preserve the old files rather than feeding new configuration to an older install. A restart discards process-local proposals. Reconcile uncertain writes before deciding what to do next.

## 3.9.0a1 · 第一份本地报表

[图文报告](../validation/v3.9/V3_9_0A1_ZH.html) · [完整验收与限制](../validation/v3.9/V3_9_0A1_ZH.md) · [三模型离线复核](../guides/AGENT_BENCHMARK_ZH.md#直接看三个模型的记录)

**这是本地 stdio 试用版，尚未正式上传 PyPI。** 现有 Host 不会自动切换。仍需 Python ≥ 3.12。使用 SQLite 连接时，Python 实际加载的 SQLite 须 ≥ 3.53.1。

- [首次使用](../guides/FIRST_USE_ZH.md)可选 pip 虚拟环境、uv 工具或锁定提交的源码安装。两个命令名均可用。`init demo` 生成独立的只读配置、演示库和销售月报，`doctor demo` 验证临时 MCP 会话。实际客户端另验。
- `init sqlite` 和 `init mysql` 只为用户指定的表生成新配置。`config check` 和 `config plan` 可输出带版本的 JSON，`config schema` 辅助编辑器补全，`config host` 打印客户端片段。均不改动现用客户端。
- [Query](../guides/QUERY_SKILL_RELOAD_ZH.md) 和 [Mutation](../guides/MUTATION_SKILL_RELOAD_ZH.md) 可分别控制发布。省略 `[skills.publication]` 沿用旧行为。显式写出该表时，两项默认为关闭。两者均关闭时不注册 `reload_skills`。只允许 Mutation 发布时必须明确传入对应类型。关闭发布仍可执行已获准的 Skill。
- MySQL 可指定端口与可信 CA。要求校验证书和主机名时，使用 PyMySQL ≥ 1.2 并配置 `mysql.tls_ca`，省略时沿用驱动默认值。连接探测仅在请求 `include_timing=true` 时附上已完成探测的工作线程耗时 `elapsed_ms`，含准备和清理，不含排队。默认回执兼容旧版严格模型。使用新参数前请刷新客户端工具定义。超时和未检查时省略。连通后仍需复验报表。
- `query` 增加 MCP 输出契约。结果整理阶段少保留一份超出返回范围的数据，保留精确总行数、类型标签、错误与截断语义。驱动仍全量取数，返回上限不限制数据库扫描量。
- 开发工具另有[安装辅助 Skill](../../agent-skills/setup-sql-safety-executor/SKILL.md)、[本地报表草稿检查](../guides/QUERY_SKILL_DRAFT_ZH.md)和[离线多模型比较](../guides/AGENT_BENCHMARK_ZH.md)。这些工具位于源码检出。日常使用和固定任务验收不需要模型密钥。

专用 Codex 试验可用 `sql-safety-executor config host --config my-demo/server.toml --format codex --codex-required` 要求该服务启动就绪，启动超时为 90 秒。失败可能阻断该客户端会话。日常建议保留默认可选模式。类 Unix 系统上的 `doctor demo` 会先检查事件循环使用的本地通知，再启动临时服务。

[源码包](../../scripts/validation/README.md#fresh-installation)保留测试、离线看板输入和模板。复验历史评审及其原始附件时，请检出当时的完整 Git 提交。

`config plan` 会标出 `files.connections` 和 `files.skills` 实际目标的变化。两套配置即使设置相同，也可能指向不同的文件。需要具体路径时在本机运行 `config explain`。

### 升级与回退

1. 将旧解释器、完整配置、可信 Skill 目录和客户端条目作为同一版本保留。在新环境试装，使用 SQLite 时先检查实际解释器。
2. 用 `config plan --baseline OLD/server.toml --config NEW/server.toml --json` 查看差异，复核路径、读写范围、发布开关和密钥及证书引用。另行检查被引用文件。
3. 确认消费者空闲、写入结局明确后，先切一个客户端。重连后核对工具、别名、注册报表、逐日金额和空月份。配置或依赖变更需要逐实例重启。
4. 回退时恢复原客户端条目、原环境和配套旧配置，重连并复查。旧版可能拒绝新字段。重启会丢失进程内的待确认提案。写入结果未知时先对账。

[产品计划](../architecture/PRODUCT_ROADMAP_ZH.md) · [MySQL 实库核验](../validation/v3.9/MYSQL_ENDPOINT_ZH.md) · [取数实验](../validation/v3.9/READ_RESOURCES_ZH.md) · [结果整理](../validation/v3.9/READ_PREFIX_ZH.md) · [Skill 发现](../validation/v3.9/SKILL_DISCOVERY_ZH.md)
