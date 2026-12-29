# Agent 报表评测入门

[English](AGENT_BENCHMARK.md) · [运行与预算](../../scripts/validation/README.md#agent-evaluation) · [评分方法](MCP_AGENT_BEHAVIOR_VALIDATION_ZH.md#agent-eval)

**用户问一月销售额，Agent 最后交付的数字可信吗？** 这套评测用合成 SQLite 数据和真实 MCP 工具检查从取数到答复的过程。每次试验新建数据库和配置，预先确定允许的数据来源与正确答案。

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
