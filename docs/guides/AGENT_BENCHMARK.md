# Reading the Agent benchmark

[中文](AGENT_BENCHMARK_ZH.md) · [Run a trial and set a budget](../../scripts/validation/README.md#agent-evaluation) · [Grading details (中文)](MCP_AGENT_BEHAVIOR_VALIDATION_ZH.md#agent-eval)

**Can you trust the January sales figures the agent gave you?** Each trial starts with a fresh synthetic SQLite database, a known answer and a set of permitted sources. The benchmark checks the actual MCP calls and the final response.

## Explore a report

Run this command from the repository root with Python 3.12 or later, then open the new file in a browser. Choose an unused filename. This works offline without a server, model account or frontend build.

```bash
python -B -m scripts.validation.agent_dashboard --output agent-report.html
```

The first view compares two v3.8.4 wheels. P is the baseline. D includes changes to Skills and tool descriptions. Two other views use G, the final candidate, with the same service code as D and updated package documentation. [Wheel details (中文)](../validation/v3.8/V3_8_4_AGENT_EVAL_2026_12_20_ZH.md#受测包)

1. Compare **delivery on answerable tasks** with **correct stops on blocked tasks**. Both count toward strict passes. A better overall score can mostly reflect better decisions to stop.
2. Select **Fewer passes**, a task and a round. Compare the calls and the failed checks. A strict pass requires a correct answer, supporting receipts, the right connection scope, a matching call ledger and any required route. Failures can overlap.
3. Select **Interruptions**. A missing observation breaks the pair. A replacement counts only toward its own group total. Cost estimates from usage receipts and unresolved reservations are separate. Use the provider invoice for actual charges.

**Try the west-region count.** Switch back to **Fewer passes**, choose `route-west` and select round 4. Both groups obtained the required evidence, but D failed the row shape check. Returning `[2]` where the caller requires `[[2]]` would fail this check. The archive omits raw answers. Open the wording study on G to see how a format example or a business definition affected the selected tasks.

<details>
<summary>Preview the west-region count in round 4</summary>

![Both groups called list_tables and query. D missed the required answer shape.](figures/benchmark-en.png)

</details>

## Choose a runner

| Runner | Who chooses the calls? | What can you learn? |
|---|---|---|
| Scripted control | A script supplies the calls and final answer | Can the installed tools return the required evidence? CI runs this without a model. |
| Codex CLI | A signed-in CLI agent | Can the agent complete the task in this client? Uses Codex quota. |
| Responses API | A model selects from forwarded read tools | How do changes affect answers, cost and latency? Requires explicit opt-in and a budget. |

New trials use English prompts (`en-v1`). After [running the control](../../scripts/validation/README.md#agent-evaluation), point `--run` at a completed directory containing `inputs.json`, `trials.jsonl` and `summary.json`.

```bash
python -B -m scripts.validation.agent_dashboard --run /tmp/sql-controls-new --output my-run.html
```

**Scope.** The default report offers four views of the [historical Chinese experiment](../validation/v3.8/V3_8_4_AGENT_EVAL_2026_12_20_ZH.md). The language switch changes only the interface. Different task sets, wheels and clients have separate scores. These single-turn tasks require JSON. They do not measure production traffic, conversations or agent-initiated writes. Passing a scripted control does not establish model performance on the new English prompts.
