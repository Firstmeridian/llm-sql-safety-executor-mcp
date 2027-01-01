"""Exercise the public quick start and write example on separate disposable files."""
from contextlib import closing
import json
from pathlib import Path
import re
import shutil
import sqlite3

from fastmcp import Client
from fastmcp.client.elicitation import ElicitResult
import pytest

from scripts.setup_sqlite_demo import create
from sql_safety_executor import create_server, load_config


ROOT = Path(__file__).resolve().parents[1]
UPDATE = "sample-update-order-status"


def example(root: Path, name: str, *, mrtr: bool = False):
    directory = Path("config/examples") / name
    target = root / directory
    target.mkdir(parents=True)
    for filename in ("server.toml", "skills.toml", "connections.toml"):
        shutil.copyfile(ROOT / directory / filename, target / filename)
    if mrtr:
        skills = target / "skills.toml"
        text = skills.read_text(encoding="utf-8")
        before, header, section = text.partition("[skills.mutation.mrtr]")
        assert header and "enabled = false" in section.split("[", 1)[0]
        skills.write_text(before + header + section.replace("enabled = false", "enabled = true", 1),
                          encoding="utf-8")
    return load_config(target / "server.toml")


def json_examples(filename, phrase):
    text = (ROOT / filename).read_text(encoding="utf-8")
    blocks = re.findall(r"^`{3}json\n(.*?)\n`{3}$", text, re.MULTILINE | re.DOTALL)
    return [json.loads(block) for block in blocks if phrase in block]


@pytest.mark.parametrize("filename", ["README.md", "README_ZH.md"])
def test_installed_demo_stops_before_exporting_a_stale_host_entry(filename):
    # The init command refuses even an empty existing directory. A separate
    # config host command can still load a valid deployment at that path.
    text = (ROOT / filename).read_text(encoding="utf-8")
    blocks = re.findall(r"^`{3}sh\n(.*?)\n`{3}$", text, re.MULTILINE | re.DOTALL)
    block, = [chunk for chunk in blocks if "sql-safety-executor init demo --dir my-demo" in chunk]
    commands = [step.strip() for step in block.split("&&")]
    assert commands == [
        "sql-safety-executor doctor sqlite",
        "sql-safety-executor init demo --dir my-demo",
        "sql-safety-executor doctor demo --dir my-demo",
        "sql-safety-executor config host --config my-demo/server.toml --format codex",
    ]
    assert commands[-1].removesuffix("codex") + "vscode" in text


@pytest.mark.parametrize("filename", ["README.md", "README_ZH.md"])
def test_documented_query_reports_the_bundled_order_count(filename):
    sql = "SELECT COUNT(*) as total FROM orders"
    request, reply = json_examples(filename, sql)
    assert request["connection_id"] == reply["connection_id"] == "analytics_demo_sqlite"
    assert request["sql"] == reply["query"] == sql
    with closing(sqlite3.connect((ROOT / "sample_data/demo.db").as_uri() + "?mode=ro", uri=True)) as db:
        assert reply["data"] == [{"total": db.execute(sql).fetchone()[0]}] == [{"total": 5}]


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["sqlite", "reference"])
async def test_read_demo_exposes_existing_grants_only(tmp_path, name):
    database = tmp_path / "sample_data/demo.db"
    database.parent.mkdir()
    shutil.copyfile(ROOT / "sample_data/demo.db", database)
    original = database.read_bytes()
    config = example(tmp_path, name)
    connection = config.connections["demo"]
    assert Path(connection.sqlite_database_path) == database
    assert not config.skills.enabled and not connection.policy.allow_mutations
    assert connection.policy.allowed_tables == {"orders", "products", "users"}
    server = create_server(config)
    try:
        async with Client(server) as client:
            listing = await client.call_tool("list_tables", {"connection_id": "demo"})
            assert sorted(row["table_name"] for row in listing.structured_content["tables"]) == [
                "orders", "products",
            ]
            result = await client.call_tool("query", {
                "connection_id": "demo",
                "sql": "SELECT sqlite_version() AS runtime, COUNT(*) AS n FROM orders",
            })
            assert result.structured_content["data"] == [{"runtime": sqlite3.sqlite_version, "n": 5}]
    finally:
        server.gateway_runtime.close()
    assert database.read_bytes() == original


@pytest.mark.asyncio
@pytest.mark.parametrize("mrtr", [False, True])
async def test_documented_update_uses_only_the_disposable_database(tmp_path, mrtr):
    destination = tmp_path / "local_data/mutation-demo.db"
    create(destination)
    with pytest.raises(FileExistsError):
        create(destination)
    skill = Path("skills") / UPDATE
    (tmp_path / skill).mkdir(parents=True)
    for filename in ("skill_def.md", "mutation.py"):
        shutil.copyfile(ROOT / skill / filename, tmp_path / skill / filename)
    config = example(tmp_path, "mutation", mrtr=mrtr)
    assert config.skills.mutation.mrtr.enabled is mrtr
    assert set(config.connections) == {"demo_write"}
    target = config.connections["demo_write"]
    assert Path(target.sqlite_database_path) == destination
    assert set(config.skills.mutation.allowed_connections) == {"demo_write"}
    assert target.policy.mutation_skills == {UPDATE}
    assert Path(config.skills.audit.path).is_relative_to(tmp_path)
    requests = [json_examples(filename, UPDATE) for filename in ("README.md", "README_ZH.md")]
    for first, approval, preview, commit in requests:
        assert approval == {"connection_id": "demo_write", "skill_name": UPDATE,
                            "params": {"order_id": 1, "new_status": "confirmed"}}
        assert first == preview == {**approval, "confirm": False}
        assert commit.pop("preview_token").startswith("<")
        assert commit == {**approval, "confirm": True}
    assert requests[0] == requests[1]
    _, approval, preview, commit = requests[0]

    def orders():
        with closing(sqlite3.connect(destination)) as db:
            return db.execute("SELECT id, status FROM orders").fetchall()

    prompts = []

    async def approve(message, response_type, params, context):
        assert orders() == [(1, "pending")]
        prompts.append(message)
        return ElicitResult(action="accept", content={"approve": True})

    server = create_server(config)
    try:
        async with Client(server, elicitation_handler=approve) as client:
            if mrtr:
                assert client.protocol_version == "2026-07-28"
                result = await client.call_tool("request_mutation_approval", approval)
            else:
                prepared = (await client.call_tool("execute_mutation_skill", preview)).structured_content
                assert prepared["success"] and prepared["execution_outcome"] == "not_executed"
                assert orders() == [(1, "pending")]
                result = await client.call_tool("execute_mutation_skill", {
                    **commit, "preview_token": prepared["preview_token"],
                })
            assert len(prompts) == int(mrtr)
            assert result.structured_content["execution_outcome"] == "committed"
            assert result.meta["audit_logged"] is True
            assert orders() == [(1, "confirmed")]
    finally:
        server.gateway_runtime.close()


def test_host_template_selects_read_only_quickstart():
    host = json.loads((ROOT / "mcp_config.json").read_text(encoding="utf-8"))
    template = host["mcpServers"]["sql-safety-executor-mcp"]
    assert template["type"] == "stdio"
    assert template["command"].endswith("/.venv-mcp/bin/python")
    assert template["args"][:4] == ["-m", "sql_safety_executor", "serve", "--config"]
    assert template["args"][4].endswith("/config/examples/sqlite/server.toml")
