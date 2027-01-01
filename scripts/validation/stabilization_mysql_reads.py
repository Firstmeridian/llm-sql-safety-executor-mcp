"""Bounded real-MySQL read contracts in disposable schemas owned by this harness.

Requires mysql_writes.py fixture permissions plus CREATE VIEW. Uses its
ownership/cleanup helper, not its assertions or a project value-encoding oracle.
No configured business tables, grants, global settings or private TOMLs change.
"""
import argparse
import asyncio
import base64
from contextlib import asynccontextmanager
import gzip
import json
import os
from pathlib import Path
import sys
import tempfile

if __package__:
    from .input_identity import runtime_identity
    from . import mysql_reports
    from .mysql_writes import Fixture, client_mysql_settings
else:
    from input_identity import runtime_identity
    import mysql_reports
    from mysql_writes import Fixture, client_mysql_settings


def native_value(value):
    if isinstance(value, bytes):
        return {'$type': 'binary', 'encoding': 'base64', 'data': base64.b64encode(value).decode('ascii')}
    return value


@asynccontextmanager
async def open_client(fixture, args, transport_kind, mode, *, aliases, queries=None):
    """Serve one set of reviewed queries through the specified client transport."""
    from fastmcp import Client
    from fastmcp.client.transports import StdioTransport
    from sql_safety_executor import create_server, load_config
    with tempfile.TemporaryDirectory(prefix="stabilization-mysql-read-") as directory:
        root = Path(directory)
        config = root / "server.toml"
        config.write_text(
            'schema_version=1\n[files]\nconnections="connections.toml"\nskills="skills.toml"\n'
            f'[server]\ndefault_connection="{next(iter(aliases))}"\n[tools]\ntable_summary=true\n'
        )
        mysql = fixture.config
        password = root / "fixture-secret"
        password.write_bytes(mysql.mysql_password.get_secret_value().encode())
        password.chmod(0o600)
        settings = client_mysql_settings(fixture)
        blocks = ["schema_version=1"]
        for alias, names in aliases.items():
            declarations = ",".join("{name=" + json.dumps(name) + "}" for name in names)
            blocks += [f'[connections.{alias}]', 'type="mysql"', 'read.mode="allowlist"',
                       f'read.relations=[{declarations}]', 'mysql.password={file="fixture-secret"}']
            blocks.extend(settings)
        (root / "connections.toml").write_text("\n".join(blocks) + "\n")
        (root / "skills.toml").write_text(
            'schema_version=1\n[skills]\nenabled=true\ndirectory="skills"\n'
            '[skills.readiness]\ncheck_schema=true\n[skills.audit]\npath="audit.jsonl"\n'
        )
        if queries is None:
            mysql_reports.install_report(root)
        else:
            for name, sql in queries.items():
                skill = root / "skills" / ("probe-" + name)
                skill.mkdir(parents=True)
                (skill / "skill_def.md").write_text(
                    f'---\nname: probe-{name}\ntype: query\nsource: query.sql\nrisk: low\n'
                    'description: Isolated read-contract fixture\nparams: {}\n---\n'
                )
                (skill / "query.sql").write_text(sql)
        server = None
        if transport_kind == "inprocess":
            server = create_server(load_config(config))
            transport = server
        else:
            environment = {k: os.environ[k] for k in ["LD_LIBRARY_PATH", "PATH"] if k in os.environ}
            if args.source:
                environment["PYTHONPATH"] = str(args.source.resolve())
            transport = StdioTransport(command=sys.executable, args=["-m", "sql_safety_executor", "serve",
                "--config", str(config)], cwd=str(root), env=environment)
        try:
            async with Client(transport, mode=mode, init_timeout=30, timeout=30) as client:
                yield client
        finally:
            if server is not None:
                server.gateway_runtime.close()


async def call_tool(client, alias, tool, arguments):
    reply = await client.call_tool(tool, {"connection_id": alias, **arguments}, raise_on_error=False)
    assert not reply.is_error, (tool, "unexpected generic tool error")
    value = reply.structured_content
    assert isinstance(value, dict)
    texts = [block.text for block in reply.content if getattr(block, "type", None) == "text"]
    assert texts, (tool, "missing text receipt")
    for text in texts:
        assert mysql_reports.canonical(json.loads(text)) == mysql_reports.canonical(value)
    return value


async def exercise_reports(fixture, args, output):
    output["report_server"] = mysql_reports.prepare_reports(fixture)
    before = mysql_reports.ledger_rows(fixture)
    runs = output["report_runs"] = []
    for transport in ("inprocess", "stdio"):
        for mode in ("auto", "legacy"):
            aliases = {"monthly": ["orders"], "restricted": ["other"]}
            async with open_client(fixture, args, transport, mode, aliases=aliases) as client:
                calls = []
                runs.append({"transport": transport, "mode": mode,
                             "protocol": client.protocol_version, "calls": calls})
                for case in mysql_reports.report_cases():
                    value = await call_tool(client, case.alias, case.tool, case.arguments)
                    calls.append({"connection_id": case.alias, "tool": case.tool,
                                  "arguments": case.arguments, "result": value})
    mysql_reports.check_report_runs(runs)
    assert mysql_reports.ledger_rows(fixture) == before
    output["report_ledger_unchanged"] = True


async def exercise(fixture, args, output):
    names = mysql_reports.TABLES
    with fixture.connect(autocommit=True) as db:
        with db.cursor() as cur:
            cur.execute('CREATE TABLE facts(b INT,a INT,n INT,doubled INT GENERATED ALWAYS AS(n*2) STORED,shifted INT GENERATED ALWAYS AS(n+3) VIRTUAL,PRIMARY KEY(a,b)) ENGINE=InnoDB')
            cur.execute('INSERT INTO facts(b,a,n) VALUES(2,1,7)')
            cur.execute('CREATE TABLE blobs(id INT PRIMARY KEY,payload BLOB) ENGINE=InnoDB')
            cur.execute("INSERT INTO blobs VALUES(1,X'00FF')")
            cur.execute('CREATE TABLE wide(payload LONGTEXT) ENGINE=InnoDB')
            cur.execute("INSERT INTO wide VALUES(REPEAT('x',20000))")
            for name, value in [('order.data', 13), ('order data', 17)]:
                cur.execute('CREATE TABLE `' + name + '`(n INT) ENGINE=InnoDB')
                cur.execute('INSERT INTO `' + name + '` VALUES(%s)', (value,))

    sqls = mysql_reports.QUERIES
    oracle = {}
    with fixture.connect(autocommit=True) as db:
        with db.cursor() as cur:
            for name, sql in sqls.items():
                cur.execute(sql)
                labels = [c[0] for c in cur.description]
                rows = cur.fetchall()
                if name == 'duplicate':
                    assert labels == ['n', 'n'] and rows == ((7, 99),)
                    oracle[name] = {'error_code': 'duplicate_result_columns'}
                elif name == 'oversize':
                    assert len(rows) == 1 and len(rows[0][0]) == 20000
                    oracle[name] = {'data': [], 'row_count': 0, 'total_rows': 1, 'truncated': True, 'truncation_reason': 'char_limit'}
                else:
                    assert len(set(labels)) == len(labels)
                    oracle[name] = {'data': [dict(zip(labels, map(native_value, row))) for row in rows]}
            cur.execute('SELECT COLUMN_NAME,DATA_TYPE,IS_NULLABLE FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s ORDER BY ORDINAL_POSITION', (fixture.schema, 'facts'))
            columns = [list(r) for r in cur.fetchall()]
            cur.execute("SELECT COLUMN_NAME,ORDINAL_POSITION FROM INFORMATION_SCHEMA.KEY_COLUMN_USAGE WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s AND CONSTRAINT_NAME='PRIMARY' ORDER BY ORDINAL_POSITION", (fixture.schema, 'facts'))
            positions = dict(cur.fetchall())
            assert positions == {'a': 1, 'b': 2}
    output['oracle'] = {'queries': oracle, 'columns': columns, 'primary_positions': positions}
    before = fixture.observe()
    for transport_kind in ('inprocess', 'stdio'):
        for mode in ('auto', 'legacy'):
            async with open_client(fixture, args, transport_kind, mode, aliases={"fixture": names}, queries=sqls) as client:
                for tool, arguments in mysql_reports.read_cases():
                    value = await call_tool(client, "fixture", tool, arguments)
                    output["calls"].append({
                        "transport": transport_kind, "mode": mode, "tool": tool,
                        "arguments": arguments, "result": value, "text_structured_agree": True,
                    })
    mysql_reports.check_read_calls(output["calls"], output["oracle"])
    assert fixture.observe() == before
    output['transactional_business_truth_unchanged'] = True


def run(args):
    if args.source: sys.path.insert(0, str(args.source.resolve()))
    import sql_safety_executor
    from sql_safety_executor import load_config
    from sql_safety_executor.mcp.bootstrap import prepare_framework
    if __package__:
        from . import mysql_sessions
    else:
        import mysql_sessions
    prepare_framework()
    package = Path(sql_safety_executor.__file__).resolve().parent
    assert package == args.source.resolve()/'sql_safety_executor' if args.source else package.is_relative_to(Path(sys.prefix))
    assert not args.output.exists()
    output = {'passed':False, 'scope':'owned disposable MySQL schemas only; real Client application packets, not full wire frames/model usage', 'calls':[]}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    try:
        config = load_config(args.config).connections[args.alias]
        with Fixture(config) as fixture:
            asyncio.run(exercise(fixture, args, output))
            sessions = mysql_sessions.run(fixture.config)
            output["native_inherited_mode"] = sessions["native_inherited_mode"]
            output["sessions"] = sessions["records"]
        with Fixture(config, empty_schema=True) as fixture:
            asyncio.run(exercise_reports(fixture, args, output))
        output["report_schema_removed"] = True
        output['disposable_schema_removed'] = True
        output['passed'] = True
    except BaseException as error:
        output['failure_class'] = type(error).__name__
        raise
    finally:
        output['resources'] = runtime_identity(package)
        args.output.write_bytes(gzip.compress(json.dumps(output, ensure_ascii=False, indent=2).encode(), mtime=0))
    print(json.dumps({"passed": True, "calls": len(output["calls"]), "schemas_removed": 2,
                      "report_calls": sum(len(r["calls"]) for r in output["report_runs"]),
                      "session_profiles": len(output["sessions"])}))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--alias', required=True)
    parser.add_argument('--source', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    try:
        run(args)
    except BaseException as error:
        print(json.dumps({'passed':False,'failure_class':type(error).__name__,'note':'sanitized evidence retained; no automatic retry'}))
        raise SystemExit(1) from None
