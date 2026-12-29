"""Paired SQLite handler runs from two trusted source trees differing only in core/results.py."""
import argparse
from base64 import b64encode
from hashlib import sha256
import json
from multiprocessing import get_context
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory

CASES = ("small", "narrow", "wide", "binary", "long")
WIDTH = 1536


def inputs(source):
    package = source / "sql_safety_executor"
    return {str(path.relative_to(package)): sha256(path.read_bytes()).hexdigest()
            for path in package.rglob("*.py")}


def measure(job):
    # Each worker measures exactly one call with the unmodified adapter's fetchall.
    source, side, root, tool, case, count = job
    sys.path.insert(0, str(source))
    if __package__:
        from . import read_resources as bench
    else:
        import read_resources as bench
    from sql_safety_executor.core import results
    assert Path(results.__file__).resolve() == source / "sql_safety_executor/core/results.py"
    record = bench.trial(root, None, tool, case, "all")
    if case == "binary":
        body = record.pop("body")
        raw = ('发票"\\\n' + "x" * WIDTH).encode()
        expected = []
        for i in range(1, 101):
            amount = {"$type": "integer", "value": "9007199254740993"} if i == 1 else (
                -i if i % 3 else None)
            line = {"order_id": i, "amount": amount, "memo": {
                "$type": "binary", "encoding": "base64", "data": b64encode(raw).decode()}}
            if len(json.dumps([*expected, line], separators=(",", ":"))) > 16000:
                break
            expected.append(line)
        assert bench.to_json(body["data"]) == bench.to_json(expected)
        assert body["total_rows"] == record["fetched"] == count and body["row_count"] == len(expected)
        assert body["truncated"] and body["truncation_reason"] == "row_limit+char_limit"
        record.update(row_count=len(expected), total_rows=count, reason=body["truncation_reason"],
                      receipt_sha256=sha256(bench.to_json(body)).hexdigest())
    else:
        bench.verify(record, 5 if case == "small" else count, WIDTH)
    return dict(record, side=side)


def compare(args, root):
    if __package__:
        from . import read_resources as bench
    else:
        import read_resources as bench
    sources = [args.before.resolve(), args.after.resolve()]
    baseline, candidate = map(inputs, sources)
    files = [tree.pop("core/results.py") for tree in (baseline, candidate)]
    assert baseline == candidate and files[0] != files[1], "Only core/results.py should differ"
    bench.seed(root, None, args.rows, WIDTH)
    for case, template in (("small", "narrow"), ("binary", "wide")):
        source, target = root / "skills" / template, root / "skills" / case
        target.mkdir()
        declaration = (source / "skill_def.md").read_text().replace(f"name: {template}", f"name: {case}")
        (target / "skill_def.md").write_text(declaration)
        sql = (source / "query.sql").read_text()
        (target / "query.sql").write_text(sql + " LIMIT 5" if case == "small" else
                                          sql.replace(", memo FROM", ", CAST(memo AS BLOB) AS memo FROM"))
    jobs = [(sources[i], ("before", "after")[i], root, tool, case, args.rows)
            for n in range(args.repeats) for case in CASES for tool in bench.TOOLS
            for i in (n % 2, 1 - n % 2)]
    with get_context("spawn").Pool(1, maxtasksperchild=1) as pool:
        records = list(pool.imap(measure, jobs))
    receipts = {}
    for row in records:
        key = row["case"], row["tool"]
        assert receipts.setdefault(key, row["receipt_sha256"]) == row["receipt_sha256"]
    return {"python": sys.version.split()[0], "sqlite": sqlite3.sqlite_version,
            "sqlalchemy": bench.version("SQLAlchemy"), "rows": args.rows, "width": WIDTH,
            "repeats": args.repeats, "results_sha256": dict(zip(("before", "after"), files)),
            "scripts_sha256": {p.name: sha256(p.read_bytes()).hexdigest()
                               for p in (Path(__file__), Path(bench.__file__))},
            "records": records}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", type=Path, required=True)
    parser.add_argument("--after", type=Path, required=True)
    parser.add_argument("--rows", type=int, default=20000)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not __debug__ or args.rows < 102 or args.repeats < 1 or args.output.exists():
        parser.error("Require assertions, >=102 rows, positive repeats and a new output file")
    with TemporaryDirectory(prefix="read-prefix-") as tmp:
        report = compare(args, Path(tmp))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x") as stream:
        json.dump(report, stream, indent=2)
        stream.write("\n")
    print(f"{len(report['records'])} calls matched")
