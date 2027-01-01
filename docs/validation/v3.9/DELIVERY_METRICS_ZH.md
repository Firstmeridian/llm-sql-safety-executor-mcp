# 从第一次读取到最终交付

**同一项任务可以先读错、后来读对，最后仍答错。** 2026 年 12 月主试验中，Luna 有 19 次首个取数调用未成功。后来 17 次出现成功回执，10 次取得符合题意的证据，最终 9 次完整交付。评估改动时应检查它改善了哪一步。

## 读懂十二月的分母

[主试验](evidence/heldout-20261230/manifest.json)和[复试](evidence/confirmation-20261230/manifest.json)分别使用两个安装包。三模型均为低推理强度，每轮 14 项可答任务（含空集）和 2 项应停止任务。主试验各十轮，480 次中可测 476 次。复试各三轮，144 次中可测 142 次。六次中断在可答题上，保留费用记录，未计入答题分母。两批分别报告。可核对[逐项评分](../../../scripts/validation/agent_eval/scoring.py)和[看板汇总](../../../scripts/validation/agent_study.py)。

| 批次与模型 | 首读合格 / 可答 | 最终交付 / 可答 | 首读不合格后交付 | 首读被拒后交付 | 首读合格后失分 | 取得依据后答错 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 主试验 Luna | 115/139 | 121/139 | 9/24 | 9/19 | 3/115 | 4/125 |
| 主试验 Terra | 125/138 | 135/138 | 10/13 | 无样本 | 0/125 | 0/135 |
| 主试验 Sol | 134/139 | 134/139 | 0/5 | 无样本 | 0/134 | 0/134 |
| 复试 Luna | 35/42 | 39/42 | 4/7 | 4/7 | 0/35 | 0/39 |
| 复试 Terra | 37/41 | 40/41 | 3/4 | 无样本 | 0/37 | 0/40 |
| 复试 Sol | 40/41 | 40/41 | 0/1 | 无样本 | 0/40 | 0/40 |

- **首读**只看首次取数，允许先查看表或发现报表。合格要求来源、完整结果、调用记录与顺序吻合。交付还要求答案、范围与指定路径合格。交付数可由首读合格数减去此后失分数，再加上其余任务中最终交付的次数复算，如 Luna 的 115 − 3 + 9 = 121。
- **首读被拒**限于第一条取数状态为 `rejected` 的可答题。该标签表示工具没有报告成功，无法区分权限拒绝、调用错误或产品误拒。它是上一列的子集。Luna 另有 4 次首读成功但证据不合格、1 次未取数。Terra 的 10 次恢复全部始于成功但不合格的读取。仅凭这两组数字无法比较谁更擅长处理拒绝。
- **取得依据后答错**看已完成回答且任一次取数证据合格的可答任务。Luna 的 4 次中有 3 次十一月月报首读合格却报告受阻，另 1 次十二月日报后来取得依据，答复结构仍不合格。
- **错误宣称**以所有可测任务中宣称 `ok` 或 `empty` 的次数为分母。按 Luna、Terra、Sol 顺序，主试验答案不符为 11/133、0/138、0/139，缺依据为 11/133、3/138、5/139。复试分别为 1/40、0/41、0/41 和 1/40、1/41、1/41。结构或状态不符也会失分。Luna 主试验两类重叠 10 次，合计需复核 12 次。
- **有据停止**主试验依次为 19/20、10/20、10/20，复试为 6/6、3/6、3/6。停止答复本身全部正确。旧规则另要求工具证据，即使服务已经声明禁止读取。[原验收记录](V3_9_0A1_ZH.md)保留两种口径。**人工介入率未知**，这些独立会话没有记录用户接手与最终解决情况。

## 两个值得分开看的现象

**少数题目改变了三模型间的差距。** 以三者均可测的「同题、同轮」取交集，主试验依次为 118/136、133/136、131/136。事后去掉 `close-daily` 和 `close-month` 共 19 个位置，变为 113/117、114/117、112/117。复试从 37/40、39/40、39/40 变为 34/34、33/34、33/34。删去的两题可能正是用户常做的报表。看过成绩再删题只能说明排序对题目组合敏感，不能替代原成绩，也不能证明模型能力相同。

**读到了行，仍可能交不出日报。** [另外十对十二月日报](evidence/daily-20261231/pairs.csv)交替安排先后次序。自然组十次都经直接查询，均先 `rejected` 后 `success`，其中 3 次证据合格。答复首个失分点为 8 次结构、2 次状态，有据交付 0/10。指定组十次都通过注册月报首次取数并完成交付，总工具调用从 36 次降至 22 次。旧 API 归档没有原答或模型提交的 SQL，不能推断具体漏了哪列。点名报表同时改变提示和实际路径，无法单独归因。主试验中另一道明确要求月报的题也只有 6/10。

[十二月临时客户端](evidence/client-20261231/summary.json)保留了公开合成数据上的中文最终答复。它测的是一月每天一笔订单的自然交付，另有独立的 116 秒离线试装，均不参与 API 评分。后续[取数路径实验](../../../scripts/validation/agent_routing.py)加入同日多笔、缺失金额、零值、退款及月界。比较提示 A/B、指定路径 C/D、相同提示下的报表干扰 B/E 与正确报表缺席 E/F 时，应按同一模型、推理强度和轮次配对。F 仍可直接查询。完整空集应报告成功，报表截断则应停止。Terra、Sol 仅抽测 A、E，不能将两者差异归因于单一因素。[新 CLI 试验](evidence/client-20270101/protocol.json)每个条件只跑一次，使用结构化答案，单列观察。

## $2.16 是怎样估出来的

仅含上述十二月三批 API 合成任务，644 次任务共 1,989 次请求。1,983 次有用量，按[当时记录的单价](../../../scripts/validation/agent_eval/runners.py)计算，主试验、复试、日报分别为 $1.626647200、$0.513760685、$0.011429540。六次缺用量的请求在本地占用 $24.85 预留。将已知请求按试验批次、模型和任务内的请求序号分组，取对应组费用中位数逐笔估计，合计补 $0.007429080，得到 **$2.159266505，约 $2.16**。这里的序号从每项任务的首个 API 请求重新计为 1，允许参考其他任务的相同序号。

在仓库根目录运行以下离线复算。先用[批次校验器](../../../scripts/validation/agent_archive.py)核对散列、逐请求计价和逐题统计。日报 CSV 仅保留任务级费用，可复加，无法按单请求重新计价。金额单位为十亿分之一美元。

```python
import csv, gzip, json
from collections import defaultdict
from pathlib import Path
from statistics import median
from scripts.validation import agent_archive

root = Path("docs/validation/v3.9/evidence")
pools, gaps = defaultdict(list), []
known = requests = reserved = 0
for batch in ("heldout-20261230", "confirmation-20261230"):
    folder = root / batch
    agent_archive.verify(folder)
    data = json.loads(gzip.decompress((folder / "batches.json.gz").read_bytes()))
    for _, run in data["runs"]:
        events = iter(run["charges.jsonl"])
        for trial in run["trials.jsonl"]:
            n = trial["api_requests"]
            for i in range(1, n + 1):
                key = (batch, run["inputs.json"]["requested_model"], i)
                hold = next(events)["reserved_nanos"]
                requests += 1
                if i == n and trial["stop"] == "transport_error":
                    gaps.append(key)
                    reserved += hold
                else:
                    cost = next(events)["cost_nanos"]
                    pools[key].append(cost)
                    known += cost
        assert next(events, None) is None
with (root / "daily-20261231/pairs.csv").open(encoding="utf-8") as f:
    for row in csv.DictReader(f):
        assert row["stop"] == "completed" and int(row["reserved_nanos"]) == 0
        requests += int(row["api_requests"])
        known += int(row["cost_nanos"])
extra = sum(median(pools[k]) for k in gaps)
assert (requests, len(gaps), reserved) == (1989, 6, 24850000000)
print(known / 1e9, extra / 1e9, (known + extra) / 1e9)
```

若每笔改用同组第 95 百分位（升序第 ⌈0.95 × 样本数⌉ 项），总额约 $2.17。中断可能没有计费，也可能比已知样本更贵。这些情景不能给出账单上下界，不改动预算预留。更早版本、新一轮 API 及 Codex CLI 额度均未计入。
