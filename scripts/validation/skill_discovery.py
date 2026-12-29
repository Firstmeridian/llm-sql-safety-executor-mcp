"""Offline MCP discovery study. Synthetic SQLite only, one serial, deterministic client."""
from __future__ import annotations

import argparse
import asyncio
from contextlib import closing
from hashlib import sha256
from importlib.metadata import version
import json
import logging
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import time
from unittest.mock import patch

import yaml

from sql_safety_executor import __version__, create_server, load_config
from sql_safety_executor.mcp.bootstrap import prepare_framework

TERM = "订单净额"
TARGET = "orders-report-02"
PERIOD = {"period": "2026-01"}
EXPECTED = [{"order_count": 2, "value_cents": 1650}]
DIRECT = ("SELECT COUNT(*) AS order_count, SUM(gross_cents-refund_cents) AS value_cents "
          "FROM orders WHERE paid_month='2026-01'")
# None leaves the product default intact. Only the two direct controls know SQL or an ID.
PATHS = {
    "default": ({}, {}),
    "execution": ({}, {"detail_level": "execution"}),
    "compact_filtered": ({"detail_level": "compact", "search": TERM}, {"detail_level": "execution"}),
    "full": ({"detail_level": "full"}, None),
    "full_filtered": ({"detail_level": "full", "search": TERM}, None),
    "summary_only": ({}, None),
}


def fixture(root, readiness):
    (root / "server.toml").write_text(
        'schema_version=1\n[files]\nconnections="connections.toml"\nskills="skills.toml"\n'
        '[server]\ndefault_connection="west"\n', encoding="utf-8")
    configs = ['schema_version=1']
    for alias in ("east", "west", "missing", "offline"):
        name = "absent/ledger.db" if alias == "offline" else f"{alias}.db"
        configs.append(f'[connections.{alias}]\ntype="sqlite"\nsqlite.path="{name}"\n'
                       'read.mode="allowlist"\nread.tables=["orders"]')
        if alias == "offline":
            continue
        with closing(sqlite3.connect(root / name)) as db:
            if alias == "missing":
                db.execute("CREATE TABLE other(id INTEGER)")
                continue
            db.execute("CREATE TABLE orders(billed_month TEXT, paid_month TEXT, gross_cents INT, refund_cents INT)")
            db.executescript("""
                INSERT INTO orders VALUES ('2025-12','2026-01',1200,200),
                    ('2026-01','2026-01',700,50), ('2026-01','2026-02',500,0);
            """)
            if alias == "west":
                db.execute("UPDATE orders SET gross_cents=gross_cents+10000")
            db.commit()
    (root / "connections.toml").write_text("\n".join(configs), encoding="utf-8")
    (root / "skills.toml").write_text(
        'schema_version=1\n[skills]\nenabled=true\ndirectory="skills"\n[skills.publication]\n'
        '[skills.audit]\npath="audit.jsonl"\n' +
        ('' if readiness else '[skills.readiness]\ncheck_schema=false\n'), encoding="utf-8")

    metrics = [(TERM, "SUM(gross_cents-refund_cents)"), ("订单原额", "SUM(gross_cents)"),
               ("订单退款额", "SUM(refund_cents)"), ("订单最高原额", "MAX(gross_cents)")]
    for i, (metric, aggregate) in enumerate(metrics):
        for j, (basis, column) in enumerate((("开单月", "billed_month"), ("付款月", "paid_month"))):
            name = f"orders-report-{2*i+j+1:02}"
            folder = root / "skills" / name
            folder.mkdir(parents=True)
            definition = {
                "name": name, "type": "query", "risk": "low", "source": "query.sql",
                "description": f"{metric}（分）", "category": "orders", "databases": ["sqlite"],
                "params": {"period": {"type": "str", "required": True, "description": f"{basis}（YYYY-MM）"}},
            }
            (folder / "skill_def.md").write_text(
                "---\n" + yaml.safe_dump(definition, allow_unicode=True) + "---\n", encoding="utf-8")
            (folder / "query.sql").write_text(
                f"SELECT COUNT(*) AS order_count, {aggregate} AS value_cents FROM orders "
                f"WHERE {column}=:period", encoding="utf-8")
    return root / "server.toml"


def choose(candidates):
    """Require one unambiguous parameter definition among metric-matched entries."""
    matches = []
    for item in candidates:
        period = item.get("params", {}).get("period", {})
        if not period.get("description"):
            return None
        if (item["type"] == "query" and item["executable"] and period.get("type") == "str"
                and period.get("required") is True and period.get("description") == "付款月（YYYY-MM）"):
            matches.append(item["name"])
    return matches[0] if len(matches) == 1 else None


def delivered(body):
    return bool(body and body.get("success") and body.get("connection_id") == "east"
                and body.get("db_type") == "sqlite" and body.get("skill_name") == TARGET
                and body.get("row_count") == body.get("total_rows") == 1
                and body.get("truncated") is False and body.get("data") == EXPECTED
                and all(type(v) is int for v in body["data"][0].values()))


class Trace:
    """Measure decoded MCP text and actual readiness attempts, excluding client setup."""

    def __init__(self, client, runtime, alias, receipts, delay_ms=0):
        self.client, self.alias, self.receipts = client, alias, receipts
        self.adapter = runtime.registry.get_adapter(alias)
        self.delay_ms = delay_ms
        self.calls = []

    async def call(self, tool, **arguments):
        if tool != "list_connections":
            arguments["connection_id"] = self.alias
        relations, read = self.adapter.get_read_relations, self.adapter.execute_read
        probes = reads = 0

        def observed_relations():
            nonlocal probes
            probes += 1
            if self.delay_ms:
                time.sleep(self.delay_ms / 1000)
            return relations()

        def observed_read(*args, **kwargs):
            nonlocal reads
            reads += 1
            return read(*args, **kwargs)

        with patch.object(self.adapter, "get_read_relations", observed_relations), \
                patch.object(self.adapter, "execute_read", observed_read):
            start = time.perf_counter()
            response = await self.client.call_tool(tool, arguments, raise_on_error=False)
            elapsed = (time.perf_counter() - start) * 1000
        assert len(response.content) == 1 and response.content[0].type == "text"
        text = response.content[0].text
        key = sha256(text.encode()).hexdigest()
        self.receipts[key] = text
        self.calls.append(dict(tool=tool, arguments=arguments, is_error=response.is_error,
                               ms=round(elapsed, 3), chars=len(text), utf8_bytes=len(text.encode()),
                               readiness_probes=probes, business_reads=reads, receipt_sha256=key))
        if response.is_error:
            return None
        payload = response.structured_content
        assert payload == json.loads(text)
        if tool not in ("list_connections", "check_connection"):
            assert payload["connection_id"] == self.alias
        return payload

    async def execute(self, name):
        return await self.call("execute_query_skill", skill_name=name, params=PERIOD)

    def record(self, plan, **results):
        totals = {k: round(sum(call[k] for call in self.calls), 3) for k in
                  ("ms", "chars", "utf8_bytes", "readiness_probes", "business_reads")}
        return dict(alias=self.alias, delay_ms=self.delay_ms, plan=plan, calls=self.calls, **totals, **results)


async def follow(trace, plan):
    if plan == "sql_control":
        result = await trace.call("query", sql=DIRECT)
        assert result["success"] and result["data"] == EXPECTED and not result["truncated"]
        return trace.record(plan, outcome="sql_control")
    name = TARGET if plan == "named_control" else None
    if name is None:
        listing, detail = PATHS[plan]
        catalog = await trace.call("list_skills", **listing)
        assert catalog["success"] and catalog["total_skills"] == 8
        assert catalog["detail_level"] == listing.get("detail_level", "summary")
        candidates = [s for s in catalog["skills"] if s["description"] == f"{TERM}（分）"]
        if detail is not None:
            candidates = [(await trace.call("get_skill_detail", skill_name=s["name"], **detail))["skill"]
                          for s in candidates]
        name = choose(candidates)
        if not name:
            return trace.record(plan, outcome="ambiguous" if candidates else "unavailable")
    result = await trace.execute(name)
    if not result or not result["success"]:
        return trace.record(plan, selected=name, outcome="execution_failed",
                            code=result["error_code"] if result else "tool_error")
    assert delivered(result)
    return trace.record(plan, selected=name, outcome="delivered")


async def diagnostics(trace, readiness):
    """Independent probes. Even on a failure, explicitly test a known Skill once."""
    alias = trace.alias
    report = await trace.call("check_connection", include_timing=True)
    check = report["results"][alias]
    assert report["complete"] and not report["cleanup_failed"] and check["elapsed_ms"] >= 0
    assert check["status"] == ("failed" if alias == "offline" else "connected")
    detail = await trace.call("get_skill_detail", skill_name=TARGET)
    skill = detail["skill"]
    execution = await trace.call("get_skill_detail", skill_name=TARGET, detail_level="execution")
    assert skill["params"] == execution["skill"]["params"]
    expected = not readiness or alias not in ("offline", "missing")
    assert skill["executable"] is execution["skill"]["executable"] is expected
    assert detail["schema_check_enabled"] is readiness
    assert detail["schema_check_available"] is (readiness and alias != "offline")
    result = await trace.execute(TARGET)
    if alias in ("east", "west"):
        assert result["success"] and delivered(result) == (alias == "east")
        assert result["data"] == [{"order_count": 2, "value_cents": 1650 if alias == "east" else 21650}]
    elif readiness:
        assert result is None and skill["unverified_tables" if alias == "offline" else "missing_tables"]
    else:
        assert result and result["success"] is False and "data" not in result
    return trace.record("diagnostic", probe=check, executable=skill["executable"],
                        schema_available=detail["schema_check_available"],
                        outcome="tool_error" if not result else result.get("error_code", "read"))


async def study(repeats, delay_ms, modes=("auto", "legacy")):
    prepare_framework()
    from fastmcp import Client

    receipts, trials = {}, []
    for mode in modes:
        for readiness in (True, False):
            with TemporaryDirectory(prefix="skill-discovery-") as tmp:
                config = load_config(fixture(Path(tmp), readiness))
                assert config.skills.readiness.check_schema is readiness
                server = create_server(config)
                runtime = server.gateway_runtime
                async with Client(server, mode=mode) as client:
                    def trace(alias="east", delay=0):
                        return Trace(client, runtime, alias, receipts, delay)

                    def save(row):
                        trials.append(dict(mode=mode, protocol=client.protocol_version,
                                           readiness=readiness, **row))

                    config_probe = trace()
                    aliases = await config_probe.call("list_connections")
                    assert aliases["default_connection_id"] == "west" and aliases["connection_count"] == 4
                    save(config_probe.record("configuration"))
                    for alias in ("east", "west", "missing", "offline"):
                        save(await diagnostics(trace(alias), readiness))
                    for alias in ("missing", "offline"):
                        attempt = await follow(trace(alias), "full_filtered")
                        assert attempt["outcome"] == ("unavailable" if readiness else "execution_failed")
                        assert attempt["business_reads"] == int(not readiness)
                        save(attempt)
                    search = trace()
                    result = await search.call("list_skills", search="付款月")
                    assert result["matched_catalog_skills"] == 0 and "hint" in result
                    save(search.record("parameter_search_control"))
                    wrong = trace()
                    other = await wrong.execute("orders-report-01")
                    assert other["data"] == [{"order_count": 2, "value_cents": 1150}] and not delivered(other)
                    save(wrong.record("billing_control"))
                    paths = ["sql_control", "named_control", *PATHS] if readiness else ["execution", "full_filtered"]
                    for i in range(repeats):
                        for plan in paths[i % len(paths):] + paths[:i % len(paths)]:
                            row = await follow(trace(), plan)
                            assert row["outcome"] == {"summary_only": "ambiguous", "sql_control": "sql_control"}.get(
                                plan, "delivered")
                            save(row)
                    if readiness and delay_ms:
                        for _ in range(repeats):
                            for plan in ("execution", "full_filtered"):
                                row = await follow(trace(delay=delay_ms), plan)
                                assert row["outcome"] == "delivered"
                                save(row)
                assert not (Path(tmp) / "absent").exists()
    return {"version": __version__, "python": sys.version.split()[0], "sqlite": sqlite3.sqlite_version,
            "fastmcp": version("fastmcp"), "script_sha256": sha256(Path(__file__).read_bytes()).hexdigest(),
            "repeats": repeats, "trials": trials, "text_receipts": receipts}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--delay-ms", type=int, default=25)
    args = parser.parse_args()
    if not __debug__ or args.repeats < 1 or args.delay_ms < 0 or args.output.exists():
        parser.error("Use assertions, positive repeats, a nonnegative delay and a new output path")
    logging.disable(logging.INFO)
    report = asyncio.run(study(args.repeats, args.delay_ms))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as file:
        json.dump(report, file, ensure_ascii=False, indent=2)
        file.write("\n")
    print(len(report["trials"]), "paths;", sum(len(r["calls"]) for r in report["trials"]), "MCP calls")
