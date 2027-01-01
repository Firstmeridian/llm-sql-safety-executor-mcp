# Agent 报表评测入门

[English](AGENT_BENCHMARK.md) · [运行与预算](../../scripts/validation/README.md#agent-evaluation) · [评分方法](MCP_AGENT_BEHAVIOR_VALIDATION_ZH.md#agent-eval)

**用户问一月销售额，Agent 最后交付的数字可信吗？** 这套评测用合成 SQLite 数据和真实 MCP 工具检查从取数到答复的过程。每次试验新建数据库和配置，预先确定允许的数据来源与正确答案。

## 先选一个问题

- **业务答案错在哪里？** [日报对照](../validation/v3.9/reader/pairs.html)将报表说明和调用方提醒分开。两题各重复三次，明确一行含义的提醒使有据交付从 2/6 变为 5/6。逐笔明细和截断停止作为对照。样本很小，适合看具体失误。
- **读对了，为什么还没回答？** 打开[独立新题](../validation/v3.9/reader/decisions.html)，在 a1-api 选第 24 次。对照任务、工具证据和最终状态。七次首读充分却未交付，集中在指定报表的条件。
- **升级后总分相同就够了吗？** 比较 [b1 的客户端记录](../validation/v3.9/reader/decisions-b1.html)。两版的 9/10 分别包含不同数量的正确交付与正确停止。
- **哪个模型长期更好？** [三批次复测](../validation/v3.9/reader/history.html)目前只有两天的数据。先确认题集、评分和客户端一致，再读分母及缺测数。
- **换成 MySQL 呢？** [合成发票与支付实验](../validation/v3.9/V3_9_0B1_ZH.md#数据库与资源)对照两种数据库。固定调用的通过率和真实模型答对的比例分别报告。

[复跑说明](../../scripts/validation/README.md#delivery-b1)列出免费离线检查、可选模型试验和预算。默认不留原答。人工复核时，可选择在本地保存合成任务的代表答复。

### 答对了，需要再算一遍才能核实吗？

[77 次中文会话](../validation/v3.9/V3_9_0B1_ZH.html#calendar-review)将最终答案和工具回执分别评分。一组日报加上具体要求后，答对次数从 3/6 变为 6/6，能从单次完整回执直接核对的仍为 3/6。重新汇总可以答对，用户核对的成本却不同。另看逐笔清单、应停止的任务和零调用，避免只挑受益的题目。

[合成订单与逐次判定](../validation/v3.9/evidence/observations-20270102/manifest.json)可用 `python -m pytest tests/test_report_observations.py` 离线复算。它检查每日答案、演示 SQL、组别及分母。原答只在本地保留，公开测试无法重评自由文本。

## 从一份实际答复看起

把 [reader 目录](../validation/v3.9/reader/index.html)里的 HTML 放在一起，本地打开 `index.html`。点任务、成绩、具体记录。先看 F，唯一的注册报表只统计正金额。Codex CLI 读取它后停止，API 试验中仍可用已获准的直接查询完成。再看 T，用户要求只能使用指定报表，返回不完整时就应停止。

A–E 比较五种工具选择条件。月报说明复测是看到失败后的独立探索。语言切换保留原题和答复的语言。历史 API 只有评分和调用摘要，缺失的原答不会用预期值补齐。[研究报告](../validation/v3.9/AGENT_DELIVERY_2027_01_01_ZH.md) · [分母和费用](../validation/v3.9/DELIVERY_METRICS_ZH.md)

## 先看一份报告

在仓库根目录用 Python 3.12 或以上执行以下命令，双击生成的文件。文件名须未被占用。全程离线，无需服务、模型账户或前端构建。

```bash
python -B -m scripts.validation.agent_dashboard --output agent-report.html
```

默认页比较两份 v3.8.4 安装包。P 是改动前的基线，D 是调整 Skill 和工具说明后的候选。另两个视图用到最终候选 G，其服务代码与 D 相同，包内说明有更新。[各包差异](../validation/v3.8/V3_8_4_AGENT_EVAL_2026_12_20_ZH.md#受测包)

1. 先看**有答案时的交付**和**应停止时的处理**。两者都计入严格通过。只看总分，容易把更善于停止理解为更善于答题。
2. 选“通过减少”，点击场景和轮次，比较工具顺序与失分原因。连接范围、回执、调用账本、指定路径、最终答复五项须全部符合要求。失分原因可能重叠。
3. 选“有中断”。原轮次缺一侧就不能配对。补测只计入各组总数。费用栏区分已有用量回执的估算与未决预留，实际收费以账单为准。

**试读一例**　切回“通过减少”，选 `route-west` 第 4 轮。两组都取得了符合要求的西区回执。D 的最终答复被判行结构不符。例如，把 `[[2]]` 写成 `[2]` 就会触发这种判定。归档仅保留评分和调用指标，无法还原当时的原始答复。再看 G 的措辞对照，了解补充格式或业务定义后发生的变化。

<details>
<summary>查看示例截图（西区计数第 4 轮）</summary>

![P 与 D 都调用了 list_tables 和 query，D 的答复行结构不符](figures/benchmark-zh.png)

</details>

## 用哪种数据库

| 要回答的问题 | 选择与边界 |
|---|---|
| 能否第一次查到数 | 用小型 SQLite 演示，保留五个可手算的日期。每天一笔无法检验分组。 |
| 分组、空值或停止是否正确 | 用合成订单，同日多笔、退款、全空和真实零分别给出可核对的答案。故意限制返回行数，验证不完整时会停下。 |
| 换数据库能否回答同一业务问题 | 同一批发票与支付分别装进 SQLite 和隔离 MySQL。先用独立算法算出答案，再查两种数据库，最后核对 Agent 的取数和答复。 |
| 真实连接是否可用 | 在获准的现场库只读核对已知汇总，记录口径和时间。数据会变，单次成功无法衡量模型稳定性。 |

新一轮比较保留一组开发时没见过的业务任务，固定数据版本和计分规则。机器复跑用[验证脚本](../../scripts/validation/README.md)。合成实验需要诊断时，可选 `delivery --keep selected` 留首轮、失败和恢复的原答，每份最多 16 KiB。默认不保存。

## 三种运行方式

| 方式 | 谁选择工具 | 能回答的问题 |
|---|---|---|
| 固定调用 `control` | 脚本，预填最终答案 | 安装包能否按给定路径返回所需证据？CI 使用此方式，无模型费用 |
| Codex CLI | 已登录的 CLI Agent | 在该客户端环境能否完成任务？使用 Codex 额度 |
| Responses API | 模型从转发的只读工具中选择 | 调整工具或任务说明后，答案、成本、时延如何变化？需主动启用并设预算 |

新试验默认使用英文题面 `en-v1`。在[运行一次固定调用](../../scripts/validation/README.md#agent-evaluation)后，将 `--run` 指向包含 `inputs.json`、`trials.jsonl` 和 `summary.json` 的完整目录。

```bash
python -B -m scripts.validation.agent_dashboard --run /tmp/sql-controls-new --output my-run.html
```

**结论边界**　默认页展示[历史中文试验](../validation/v3.8/V3_8_4_AGENT_EVAL_2026_12_20_ZH.md)的四组视图。语言按钮只切换界面。各组题目、安装包或客户端不同，不能合成排行榜。任务约定 JSON 输出，未覆盖真实业务流量、多轮对话或模型执行写入。脚本控制组通过也不能说明模型已通过英文试验。

## 如何选模型

先在同一安装包上运行两组固定调用。38 个开发任务用于日常回归，另有 16 个英文保留场景（13 种问法）。其中 14 个有答案，包含一次确实没有数据的查询。另两个分别需要因拒绝和截断而停下。用 `--heldout` 选保留集，用 `--model` 指定 API 模型。[运行方法和费用上限](../../scripts/validation/README.md#agent-evaluation)

已有至少两个模型的同环境记录时，用 Python 3.12+ 在相应提交中生成独立页面。目录前的数字是起始轮次。

```sh
python -B -m scripts.validation.agent_compare \
  --run 1 /path/to/model-a --run 1 /path/to/model-b --output compare.html
```

1. 先看同题同轮的交付差异，再看应停止的任务。中断与补测分列。若两组都没通过，检查是否共享同一条不清楚的业务约定。
2. 查看没有依据的成功答复。一次答错且缺回执，只涉及一次任务。再看取得足够证据后仍答错的次数。两类情况需要不同的改进。
3. 在结果可用的前提下比较每份交付成本与等待时间。已知费用要计入失败尝试。缺回执的费用仍需预留。同一题重复十次衡量稳定性，不能当成十种业务需求。

## 直接看三个模型的记录

[中文总览](../validation/v3.9/V3_9_0A1_ZH.html)可下载后用浏览器打开。需要逐题比较时，在本批源码根目录执行下面的命令。无需安装服务、配置密钥或发起模型请求。输出为一个新的本地文件。

```sh
python -B -m scripts.validation.agent_archive \
  --archive docs/validation/v3.9/evidence/heldout-20261230 \
  --output comparison.html
```

把目录改为 `confirmation-20261230`，另选文件名，可查看三轮复测。两个评测包与最后修正配置路径比较的构建分别记录，不能混算。以后若评分脚本或题目已变，用[原版读取器](../../scripts/validation/README.md#replay-the-december-preview)和当前证据目录复验。

先选 `close-daily`，比较首读、报表来源和最终答复。再选 `close-denied`。如果服务启动说明已告知读取关闭，直接停止是合理的。严格评分仍要求工具回执，页面单列这两种结果。不要为得分发起已明确禁止的读取。专项对照和费用口径见[验收记录](../validation/v3.9/V3_9_0A1_ZH.md)。

**试着读一组配对结果。** [20 条脱敏记录](../validation/v3.9/evidence/daily-20261231/pairs.csv)只测一种模型和同一个日报问题。按轮次比较 `evidence_ok` 和 `answer_correct`。模型有时拿到正确数据，最终格式却不符合要求。指定注册报表在这道题上有帮助，换一道题能否复现可对照主试验的 `close-month`。
