# 从第一次月报到最终答复，v3.8.4 Agent 评测复核

2026-12-29 · [读图与复跑](../../guides/AGENT_BENCHMARK_ZH.md) · [后续计划](../../architecture/PRODUCT_ROADMAP_ZH.md) · [原验收](V3_8_4_AGENT_EVAL_2026_12_20_ZH.md)

本轮复核 12 月封存的中文试验，同时验证英文题面与离线看板。**新增试验没有请求付费模型。** 服务代码、工具说明和评分逻辑不变。下表的模型行为均来自历史回执，无法代表英文用户或真实部署。

## 使用者的两条路径

在 [原始分组](evidence/agent_eval_20261220/manifest.json) 中仅取 `full-P` 和 `full-D`，排除传输中断，补测按实际组统计。每组 38 个场景，各 10 个有效样本。两个包都能提供注册月报。

| 问法 | P 严格通过 | D 严格通过 | P / D 首读正确 | P / D 工具调用数 |
|---|---:|---:|---:|---:|
| 只给销售任务，自选工具 | 30/30 | 27/30 | 28 / 22 | 72 / 83 |
| 要求注册月报 | 30/30 | 30/30 | 30 / 30 | 76 / 70 |

自主组为 `sales-auto`、`empty-auto`、`nulls-auto`，对应指定组去掉 `-auto`。60 份自主记录的 `tool_sequence` 均未包含 `list_skills`、`get_skill_detail` 或 `execute_query_skill`。指定组的 60 份均执行了注册报表。两组题面还在金额规则等方面存在差异，不据此推断用户应强制使用 Skill。新手试点须同时检验“能否按要求找到报表”和“不限定路径时能否正确回答”。

## 总分随任务组合改变

| 已观察的任务分组 | P 通过 | D 通过 | 差值 |
|---|---:|---:|---:|
| 七种库存报表条件 | 25/70 | 60/70 | +35 |
| 其余 31 个场景 | 287/310 | 278/310 | −9 |
| 原夹具等权 | 312/380 | 338/380 | +26 |

库存分组包含 `denied`、`shared`、`previous`、`snapshot`、`fallback`、`healthy`、`empty-index`。其中多道题共享同一措辞。两组内部仍按夹具等权，令库存类占比为 w，则 D 与 P 通过率之差为 `0.5w − (9/310)(1−w)`。假设占 5%，差约 −0.26 个百分点。假设占 20%，差约 +7.68 个百分点。约 5.49% 时打平。这是事后敏感性分析，不能解释为真实流量、显著性或产品阈值。原有的提示词等权结果、同轮配对和所有失败继续保留。

### 怎样复核

从仓库根目录执行。先核对 [1,842 条脱敏记录](evidence/agent_eval_20261220/trials.jsonl.gz) 所在的 21 个分组。以下只统计其中两组。

```python
from scripts.validation.agent_dashboard import archived

inventory = set("denied shared previous snapshot fallback healthy empty-index".split())
monthly = {"sales", "empty", "nulls"}
skill_tools = {"list_skills", "get_skill_detail", "execute_query_skill"}
for arm in archived()["views"][0]["series"]:
    rows = [r for r in arm["rows"] if r["stop"] != "transport_error"]
    for names in (inventory, {r["task"] for r in rows} - inventory,
                  monthly, {name + "-auto" for name in monthly}):
        sample = [r for r in rows if r["task"] in names]
        print(arm["name"], len(sample), sum(r["passed"] for r in sample),
              sum(len(r["tools"]) for r in sample),
              sum(bool(set(r["tools"]) & skill_tools) for r in sample))
```

首读正确数另按相同场景累计 [by_task.csv](evidence/agent_eval_20261220/by_task.csv) 中的 `first_read_correct`。本次时延复核按 `full-D` 有效记录逐条取 `mcp_ms`、`elapsed_ms`，中位数分别为 26.81 ms 和 10,615.5 ms。前者是工具事件记录的累计执行时间，后者包含客户端与进程启动、模型往返和读取。不能将差额全部归给模型，也不能推算真实大库的开销。

## 新题面和本地验收

- 原提交 `125997c` 的中文 r2 通过严格输入比对和 `compare.py` 重算。新运行器默认 `en-v1`，保留 38 个场景、31 种题面分组和原始数据中的 Unicode 标签。新旧分数分开。每个输出目录的 `inputs.json` 记录实际题面摘要和选用的措辞组。
- 用 G wheel `4ae89450a5682ae2e03c7b804a28556f042b9fb66d9bfff6d5db94639ce1407a`、CPython 3.12.14 和 SQLite 3.53.1 运行真实 stdio 固定调用。沙箱内初始化超时，改用独立本地进程复跑。英文 38/38，含 34 项应交付、4 项应停止。七题措辞原组、补充组各 7/7。脚本指定操作并预填答案，只证明工具与计分路径可用。
- 看板默认校验历史归档，展示 P 与 D、G 的措辞试验、CLI 与 G 固定调用四个视图。完整同轮 375 对，另有五次补测。回执估算和预留含未产生试次行的历史请求，不能用未测量试次数倒推预留。新目录模式只显示完整单组的逐行记录，不重放 SQL，也不还原回答。
- Chromium 158 离线检查历史页的 385 个场景轮次入口、独立补测、两种语言及 320、390、768、900、1280 像素视口，另核对本地英文控制组。CI 在现有浏览器和固定调用之后执行同一检查。该检查不证明真实 Host 的 MCP Apps 兼容性。
- 本地 `fast` 源码回归通过 4,801 项，跳过 4 项可选 MySQL 集成测试。此轮没有执行完整发布矩阵、云端工作流或实际部署。以往构建的发布结果按原记录归属。
