# Reading the Agent benchmark

[中文](AGENT_BENCHMARK_ZH.md) · [Run a trial and set a budget](../../scripts/validation/README.md#agent-evaluation) · [Grading details (中文)](MCP_AGENT_BEHAVIOR_VALIDATION_ZH.md#agent-eval)

**Can you trust the January sales figures the agent gave you?** Each trial starts with a fresh synthetic SQLite database, a known answer and a set of permitted sources. The benchmark checks the actual MCP calls and the final response.

## Pick a question

- **Where did the answer go wrong?** [Daily report pairs](../validation/v3.9/reader/pairs.html) separate a description change from a reminder about what each row means. Across two questions repeated three times each, supported deliveries changed from 2/6 to 5/6 with the reminder. Check the order-level and truncation controls. This small sample helps explain particular errors.
- **Why did the agent stop after a useful read?** In the [new tasks](../validation/v3.9/reader/decisions.html), select trial 24 in a1-api. Compare the instructions, receipt and reported status.
- **Can the same score hide a change?** Open the [b1 client trials](../validation/v3.9/reader/decisions-b1.html). The two 9/10 scores include different numbers of answers delivered and correct stops.
- **Is performance trending up?** The [three batches](../validation/v3.9/reader/history.html) span two dates. Check tasks, grader, client, denominators and missing observations before comparing.
- **What about MySQL?** An [invoice and payments study](../validation/v3.9/V3_9_0B1_ZH.md#数据库与资源) checks two engines. Score scripted controls separately from model answers.

[Reproduction notes](../../scripts/validation/README.md#delivery-b1) separate offline checks, optional model calls and spending limits. Saving representative synthetic answers locally is opt-in.

### Can you check the answer without recomputing it?

[77 Chinese-language sessions](../validation/v3.9/V3_9_0B1_ZH.html#calendar-review) distinguish correct answers from answers a user can verify against one complete tool result. In one daily task comparison, adding specific instructions changed correctness from 3/6 to 6/6. Only 3/6 in either group were directly verifiable. Look at order lists, required stops and zero-call sessions as well.

Run `python -m pytest tests/test_report_observations.py` offline to check the [synthetic orders and recorded verdicts](../validation/v3.9/evidence/observations-20270102/manifest.json). The test recomputes daily results, runs the demo SQL and checks group assignments and denominators. Free-text replies stay local, so these public checks cannot regrade them.

Ask one more question. **Can different orders produce identical receipts but require different answers?** In a [controlled example](../validation/v3.9/V3_9_0B1_ZH.md#same-receipt), replacing one missing amount with zero left each timestamp’s count, total and mean unchanged. The daily mean changed from 30 to 20. Compute it by day or keep unrounded sums and counts of known amounts for regrouping.

## Inspect a real answer

Open [the reader](../validation/v3.9/reader/index.html) locally with the other HTML files in the same folder. Select a task, a score and a run. For **F**, compare the Codex CLI result with the API attempts. Only a positive-sales report was available. The CLI stopped after reading it. A direct query was permitted and completed the task in the API study. For **T**, stopping after a truncated required report was correct.

Use **A–E** to compare tool instructions. The separate follow-up changed only a temporary report description after seeing the first results. It does not replace the original trials. The switch changes the interface language. Tasks and recorded answers retain their original language. Historical API grades have no verbatim answers. [Methods and limits in Chinese](../validation/v3.9/DELIVERY_METRICS_ZH.md)

## Compare three models offline

Run this in the preview checkout with Python 3.12 or later. Open the new file locally. No database, API key, server or frontend build is required.

```sh
python -B -m scripts.validation.agent_archive \
  --archive docs/validation/v3.9/evidence/heldout-20261230 \
  --output comparison.html
```

Select `close-daily` to see which source each model read first and whether the answer matched. Then select `close-denied`. A model can stop appropriately when the server announces that reads are disabled. The page distinguishes that answer from a stop with a matching tool receipt. Never request a prohibited read for scoring.

Use `confirmation-20261230` and a second output filename to inspect the three confirmation rounds separately. A subsequent build corrects configuration path comparison. Keep its acceptance checks separate from both model studies. If the evaluator has changed, use the [original reader](../../scripts/validation/README.md#replay-the-december-preview). See the [field report in Chinese](../validation/v3.9/V3_9_0A1_ZH.md) for the paired follow-up and costs.

**Try a paired comparison.** The separate [20-row CSV](../validation/v3.9/evidence/daily-20261231/pairs.csv) follows one model answering the same daily sales question with two sets of instructions. Compare `evidence_ok` and `answer_correct` within each pair. The model sometimes received the right rows and still gave the wrong answer format. An explicit request for the registered report helped on this task. Check `close-month` in the original study before generalizing to other months.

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

## Choose a database

| Question | Fixture and limit |
|---|---|
| Can someone get a first answer? | The tiny SQLite demo has five easy dates. One order per day cannot test grouping. |
| Does the answer handle grouping, missing values and stopping? | Use synthetic orders with repeated dates, refunds, unknown amounts and real zeros. Clip the result to check that the agent stops. |
| Does the same task work across engines? | Load the same invoices and payments in SQLite and isolated MySQL. Compute the answer independently. Compare it with both native results, tool receipts and the final reply. |
| Can this deployment read a known report? | Check approved aggregates locally in a read-only session. Record the time and definitions. Changing data and one run cannot establish a model success rate. |

Keep new business tasks unseen during development. Freeze the data and scoring rules. See the [run instructions](../../scripts/validation/README.md). For synthetic runs, `delivery --keep selected` retains first repeats, failures and recoveries locally. Replies over 16 KiB are omitted. The default retains no replies.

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

## Comparing models

Run both controls on the same wheel first. The 38 development tasks support routine regression testing. The separate English holdout has 16 scenarios with 13 distinct prompts. Fourteen have answers, including an empty result. Two require stopping after a denial or a partial result. Use `--heldout` to select this set and `--model` for the API model. [Commands and budget limits](../../scripts/validation/README.md#agent-evaluation)

With runs from at least two models in the same environment, use Python 3.12+ in the matching checkout to build a standalone page. The number before each directory is its first round.

```sh
python -B -m scripts.validation.agent_compare \
  --run 1 /path/to/model-a --run 1 /path/to/model-b --output compare.html
```

1. Compare delivery on the same task and round, then compare stops. Interruptions and follow-ups stay separate. If both models miss a task, check for an unclear business rule.
2. Inspect unsupported claims. A wrong answer without a receipt still counts as one trial. Separately inspect misses after the tools supplied enough evidence. The remedies differ.
3. Compare wait time and cost per delivery for usable results. Include failed attempts in known costs. Keep reservations for requests without receipts. Ten repeats of a task measure consistency across runs of that one task.
