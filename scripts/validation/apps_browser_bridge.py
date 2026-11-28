"""JSON-lines test bridge to a real stdio server over disposable SQLite.

This is a browser-test fixture, never a product transport or GUI compatibility
claim. Input is {id, name, arguments}; output is {id, result} or {id, error}.
``__init__`` returns tools, the actual packaged resource and an initial Skill
result. Other names execute MCP tools. EOF/``__close__`` closes the server and
removes the private fixture. No configured databases or credentials are used.
"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile


def initialize_fixture(root: Path) -> None:
    with sqlite3.connect(root / 'sales.sqlite') as db:
        db.execute('CREATE TABLE sales(month TEXT, revenue INTEGER)')
        db.executemany('INSERT INTO sales VALUES(?,?)', [
            ('2026-01', 10), ('2026-02', 20), ('2026-03', 30),
        ])
        db.execute('CREATE TABLE empty_column_labels("" TEXT, other TEXT)')
        db.executemany('INSERT INTO empty_column_labels VALUES (?, ?)', [
            ('match', 'alpha'), ('different', 'match'),
        ])
        db.execute('CREATE TABLE orders(order_date TEXT, total_amount INTEGER)')
        db.executemany('INSERT INTO orders VALUES(?,?)', [
            ('2026-01-05', 10), ('2026-01-05', 20), ('2026-01-12', 30),
            ('2026-02-03', 40), ('2026-02-15', 50),
        ])
    (root / 'server.toml').write_text(
        'schema_version=1\n[files]\nconnections="connections.toml"\nskills="skills.toml"\n'
        '[server]\ndefault_connection="browser"\n[apps]\nenabled=true\n', encoding='utf-8',
    )
    (root / 'connections.toml').write_text(
        'schema_version=1\n[connections.browser]\ntype="sqlite"\n'
        'sqlite.path="sales.sqlite"\nread.mode="all"\n', encoding='utf-8',
    )
    (root / 'skills.toml').write_text(
        'schema_version=1\n[skills]\nenabled=true\ndirectory="skills"\n'
        '[skills.audit]\npath="audit.jsonl"\n', encoding='utf-8',
    )
    skill = root / 'skills/browser-report'
    skill.mkdir(parents=True)
    (skill / 'skill_def.md').write_text(
        '---\nname: browser-report\nversion: "1.0"\ntype: query\nsource: query.sql\n'
        'risk: low\nparams:\n  minimum:\n    type: int\n    required: true\n'
        '    min: 0\n    max: 100\n    description: Minimum revenue\n'
        'ui:\n  title: Browser sales\n  chart:\n    type: line\n'
        '    x: month\n    y: revenue\n---\nPrivate browser fixture.\n', encoding='utf-8',
    )
    (skill / 'query.sql').write_text(
        'SELECT month,revenue,9007199254740993 AS big_integer FROM sales '
        'WHERE revenue >= :minimum ORDER BY month', encoding='utf-8',
    )
    bundled = Path(__file__).resolve().parents[2] / 'skills/sample-monthly-sales-report-sqlite'
    shutil.copytree(bundled, root / 'skills/sample-monthly-sales-report-sqlite')


def emit(value: dict) -> None:
    sys.stdout.write(json.dumps(value, ensure_ascii=False) + '\n')
    sys.stdout.flush()


async def run(root: Path) -> None:
    from sql_safety_executor.mcp.bootstrap import prepare_framework

    prepare_framework()
    from fastmcp import Client
    from fastmcp.client.transports import StdioTransport
    import sql_safety_executor

    environment = os.environ.copy()
    environment.pop('PYTHONPATH', None)
    transport = StdioTransport(
        command=sys.executable,
        args=['-m', 'sql_safety_executor', 'serve', '--config', str(root / 'server.toml')],
        cwd=str(root), env=environment,
    )
    async with Client(transport, mode='auto', timeout=30) as client:
        while line := await asyncio.to_thread(sys.stdin.readline):
            identifier = None
            try:
                request = json.loads(line)
                identifier = request['id']
                name = request['name']
                if name == '__close__':
                    emit({'id': identifier, 'result': {'closed': True}})
                    break
                if name == '__init__':
                    tools = await client.list_tools()
                    viewer_uri = next(tool.meta['ui']['resourceUri'] for tool in tools if tool.name == 'query')
                    resource = await client.read_resource_mcp(viewer_uri)
                    arguments = {'skill_name': 'browser-report', 'params': {'minimum': 0},
                                 'connection_id': 'browser'}
                    initial = await client.call_tool_mcp('execute_query_skill', arguments)
                    monthly_arguments = {
                        'skill_name': 'sample-monthly-sales-report-sqlite',
                        'params': {'year': 2026, 'month': 1}, 'connection_id': 'browser',
                    }
                    monthly = await client.call_tool_mcp('execute_query_skill', monthly_arguments)
                    # Native SQLite observations do not use product formatting,
                    # authorization, or query code as an oracle.
                    monthly_truth = {}
                    with sqlite3.connect(root / 'sales.sqlite') as db:
                        for month in (1, 2):
                            rows = db.execute(
                                'SELECT order_date,COUNT(*),SUM(total_amount),AVG(total_amount) '
                                'FROM orders WHERE order_date LIKE ? GROUP BY order_date ORDER BY order_date',
                                (f'2026-{month:02d}-%',),
                            ).fetchall()
                            monthly_truth[str(month)] = [dict(zip(
                                ('date', 'order_count', 'revenue', 'avg_order_value'), row,
                            )) for row in rows]
                    result = {
                        'tools': [tool.model_dump(by_alias=True, mode='json', exclude_none=True) for tool in tools],
                        'resource': resource.model_dump(by_alias=True, mode='json', exclude_none=True),
                        'initial': initial.model_dump(by_alias=True, mode='json', exclude_none=True),
                        'initialArguments': arguments,
                        'monthly_result': monthly.model_dump(by_alias=True, mode='json', exclude_none=True),
                        'monthly_arguments': monthly_arguments,
                        'monthly_truth': monthly_truth,
                        'package': str(Path(sql_safety_executor.__file__).resolve()),
                    }
                else:
                    value = await client.call_tool_mcp(name, request.get('arguments', {}))
                    result = value.model_dump(by_alias=True, mode='json', exclude_none=True)
                emit({'id': identifier, 'result': result})
            except Exception as error:
                emit({'id': identifier, 'error': {'message': type(error).__name__}})


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='apps-browser-') as directory:
        root = Path(directory)
        initialize_fixture(root)
        asyncio.run(run(root))
