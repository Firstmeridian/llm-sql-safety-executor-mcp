"""Inspect at least three independently sealed, comparable held-out campaigns offline."""
from __future__ import annotations

import argparse
from datetime import date
import gzip
from html import escape
import json
from pathlib import Path

from .. import agent_archive, agent_compare
from ..verify_agent_evidence import check


def point(label, directory):
    report = agent_archive.verify(directory)
    with gzip.open(directory / "batches.json.gz", "rb") as stream:
        first = json.load(stream)["runs"][0][1]["inputs.json"]
    return {"date": date.fromisoformat(label).isoformat(), "report": report, "inputs": first["inputs"]}


def series(points, *, models=()):
    """Allow product and sample wording to vary. Reject changes to grading or missing task slots."""
    check(len(points) >= 3, "at least three campaigns")
    check([p["date"] for p in points] == sorted(p["date"] for p in points), "date order")
    common = set.intersection(*(set(p["report"]["models"]) for p in points))
    check(common, "no common model")
    if models:
        check(set(models) <= common, "model absent from campaign")
        common = set(models)
    identities = set()
    targets = set()
    versions = []
    first = None
    for p in points:
        report = p["report"]
        batch_ids = {batch["sha256"] for batch in report["batches"]}
        check(not identities.intersection(batch_ids), "a run cannot count as a new campaign")
        identities.update(batch_ids)
        check(report["rounds"] == list(range(1, max(report["rounds"]) + 1)), "nonconsecutive rounds")
        contract = {key: report[key] for key in (
            "protocol", "reviewed", "prompt_set", "python", "sqlite", "packages", "tasks")}
        contract["inputs"] = {k: v for k, v in p["inputs"].items() if not k.endswith("/skill_def.md")}
        if first is None:
            first = contract
        check(contract == first, "different tasks, protocol, dependencies or evaluator")
        skill, = (v for k, v in p["inputs"].items() if k.endswith("/skill_def.md"))
        by_model = {}
        for model in sorted(common):
            rows = [r for r in report["rows"][model] if not r["extra"]]
            expected = len(report["tasks"]) * len(report["rounds"])
            stats = agent_compare._stats(rows, expected)
            check(stats["missing"] == 0, "incomplete campaign")
            by_model[model] = {k: stats[k] for k in ("n", "answered", "answers", "stopped", "stops",
                               "first_read_correct", "unbacked", "calls", "interrupted", "known", "pending")}
        targets.add(p["date"])
        versions.append(dict(date=p["date"], server=report["server"], wheel=report["wheel"],
                             skill=skill, rounds=len(report["rounds"]), results=by_model))
    return dict(dates=len(targets), points=versions, common_models=sorted(common),
                excluded=sorted({m for p in points for m in p["report"]["models"]} - common),
                reviewed=first["reviewed"], protocol=first["protocol"], prompt_set=first["prompt_set"])


def page(data):
    html = ["""<!doctype html>
<html lang="zh-Hans"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none';style-src 'unsafe-inline'">
<title>交付记录 · Delivery history</title>
<style>
body{font:16px/1.65 system-ui;margin:3vw auto;padding:1rem;max-width:69rem;color:#143747;background:#f6f9f8}
h1{font-size:clamp(1.8rem,4.3vw,3rem);line-height:1.25;margin-bottom:.3em}
h2,small{color:#136658}article{overflow:auto}table{width:100%;border-collapse:collapse;background:white}
td,th{padding:.8em;text-align:left;border-bottom:1px solid #ceddd9;white-space:nowrap;font-variant-numeric:tabular-nums}
th,small{font-size:.86rem}meter{display:block;width:100%;accent-color:#147969}
p{max-width:60em}code{overflow-wrap:anywhere}a{color:#105687}
</style><header><small>EN-HELDOUT-V1 &nbsp; / &nbsp; LOW &nbsp; / &nbsp; OFFLINE</small>
<h1>同题交付记录 · Delivery history</h1></header>"""]
    html.append(f"<p>{len(data['points'])} 批，覆盖 {data['dates']} 个日期。相同评测题、运行库和评分规则。"
                "同日复测衡量波动。版本与报表说明可能同时变化，差值无法单独归因。</p>"
                "<p>Same questions, runtime and grader. Same-day repeats show variability. "
                "Both server and report definition may change. These samples do not establish a causal trend.</p>")
    if data["excluded"]:
        others = ", ".join(escape(m) for m in data["excluded"])
        html.append(f"<p>本表未比较的模型 / Models outside this comparison · {others}</p>")
    for model in data["common_models"]:
        html.append(f"<h2>{escape(model)}</h2><article><table><thead><tr>"
                    "<th>试验 / Batch</th><th>首次读取 / First</th><th>成功交付 / Delivery</th>"
                    "<th>正确停止 / Stop</th><th>中断 / Lost</th><th>调用 / Calls</th>"
                    "<th>用量估算 / USD</th><th>未决预留 / Hold</th></tr></thead><tbody>")
        for i, p in enumerate(data["points"], 1):
            r = p["results"][model]
            html.append(f"<tr><td>{i} · {p['date']}<br>{escape(p['server'])} × {p['rounds']}</td>")
            for n, total in (("first_read_correct", "answers"), ("answered", "answers"), ("stopped", "stops")):
                if not r[total]:
                    html.append("<td>—</td>")
                else:
                    html.append(f"<td>{r[n]} / {r[total]} · {100*r[n]/r[total]:.1f}%"
                                f'<meter aria-label="{n}" max="{r[total]}" value="{r[n]}"></meter></td>')
            html.append(f"<td>{r['interrupted']}</td><td>{r['calls']}</td><td>{r['known']/1e9:.5f}</td>"
                        f"<td>{r['pending']/1e9:.2f}</td></tr>")
        html.append("</tbody></table></article>")
    html.append("<p>只比较所有批次都有全套任务记录的指定模型。只计原始轮次，缺测不进入成功率。用量估算包含失败尝试，预留单列。"
                "分母分别是可交付题和应停止题。</p>"
                "<p>Shared models and original runs only. Missing observations are excluded from rates. "
                "Delivery and stop use separate denominators. Estimates include failed attempts. "
                "Holds are separate from estimated charges.</p><h2>输入版本 / Identities</h2>")
    for i, p in enumerate(data["points"], 1):
        html.append(f"<p>{i} · wheel<br><code>{escape(p['wheel'])}</code><br>Skill<br>"
                    f"<code>{escape(p['skill'])}</code></p>")
    return ("\n".join(html) + "</html>\n").encode()


def main():
    command = argparse.ArgumentParser(description=__doc__)
    command.add_argument("--batch", nargs=2, action="append", metavar=("YYYY-MM-DD", "ARCHIVE"), required=True)
    command.add_argument("--model", action="append", default=[], help="Explicit model scope across every batch")
    command.add_argument("--reader", type=Path)
    command.add_argument("--check", action="store_true")
    args = command.parse_args()
    data = series([point(d, Path(path)) for d, path in args.batch], models=args.model)
    print(json.dumps(data, sort_keys=True, indent=2))
    if args.reader:
        if args.check:
            check(args.reader.read_bytes() == page(data), "stale trend page")
        else:
            with args.reader.open("xb") as stream:
                stream.write(page(data))


if __name__ == "__main__":
    main()
