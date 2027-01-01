"""Run the MySQL endpoint controls against a disposable Linux loopback instance.

Only a trusted MySQL 8 installation directory is accepted. No external server,
credentials, configuration, certificate or data directory can be supplied.
"""
from __future__ import annotations

import argparse
import asyncio
from contextlib import contextmanager
from importlib.metadata import version
import json
from pathlib import Path
import secrets
import socket
import ssl
import subprocess
from tempfile import TemporaryDirectory
import time

import pymysql
from sqlalchemy import event
from sqlalchemy.engine import Engine

from sql_safety_executor import create_server, load_config
from .read_resources import mysql_server


HOST = "127.0.0.1"


def certificates(root):
    def openssl(*args):
        subprocess.run(["openssl", *args], cwd=root, check=True, capture_output=True, timeout=30)

    for name in ("trusted", "unrelated"):
        openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", f"/CN={name}",
                "-addext", "basicConstraints=critical,CA:TRUE", "-addext", "keyUsage=critical,keyCertSign,cRLSign",
                "-keyout", f"{name}.key", "-out", f"{name}.pem")
    openssl("req", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=fixture",
            "-keyout", "server.key", "-out", "server.csr")
    for serial, name, ip in [("1", "valid", HOST), ("2", "mismatch", "127.0.0.2")]:
        (root / "extensions").write_text(
            f"subjectAltName=IP:{ip}\nbasicConstraints=critical,CA:FALSE\nextendedKeyUsage=serverAuth\n")
        openssl("x509", "-req", "-in", "server.csr", "-CA", "trusted.pem", "-CAkey", "trusted.key",
                "-set_serial", serial, "-days", "1", "-extfile", "extensions", "-out", f"{name}.pem")


@contextmanager
def loopback(root, base, admin, certificate):
    with socket.socket() as listener:
        listener.bind((HOST, 0))
        port = listener.getsockname()[1]
    if port == 3306:
        raise RuntimeError("Expected a non-default ephemeral port")
    data, sock = root / "data", root / "mysql.sock"
    tls = ["--skip-ssl"] if certificate is None else [
        f"--ssl-ca={root / 'trusted.pem'}", f"--ssl-cert={root / certificate}",
        f"--ssl-key={root / 'server.key'}", "--require-secure-transport=ON",
    ]
    args = [
        str(base / "sbin/mysqld"), "--no-defaults", f"--basedir={base}", f"--datadir={data}",
        f"--socket={sock}", f"--tmpdir={root}", f"--pid-file={root / 'mysql.pid'}",
        f"--bind-address={HOST}", f"--port={port}", "--skip-name-resolve", "--mysqlx=OFF",
        "--secure-file-priv=NULL", "--skip-log-bin", "--innodb-buffer-pool-size=64M", *tls,
    ]
    env = {"LD_LIBRARY_PATH": str(base / "lib/x86_64-linux-gnu"), "HOME": str(root)}
    with subprocess.Popen(args, cwd=root, env=env) as server:
        try:
            for _ in range(600):
                if server.poll() is not None:
                    raise RuntimeError("Temporary MySQL exited before startup")
                if sock.is_socket():
                    with pymysql.connect(unix_socket=str(sock), user="root", password=admin) as db, db.cursor() as cur:
                        cur.execute("SELECT @@datadir, @@bind_address, @@port, @@have_ssl")
                        location, address, actual, secure = cur.fetchone()
                        if (Path(location).resolve() != data or (address, actual) != (HOST, port)
                                or (secure == "YES") != bool(certificate)):
                            raise RuntimeError("Unexpected temporary instance or TLS state")
                    yield port
                    return
                time.sleep(0.05)
            raise TimeoutError("Temporary MySQL failed to start")
        finally:
            server.terminate()
            try:
                server.wait(timeout=30)
            except subprocess.TimeoutExpired:
                server.kill()
                raise


async def check(root, port, case):
    from fastmcp import Client

    ca = "unrelated.pem" if case == "wrong_ca" else "trusted.pem"
    (root / "connections.toml").write_text(
        f'schema_version=1\n[connections.reports]\ntype="mysql"\nmysql.host="{HOST}"\nmysql.port={port}\n'
        f'mysql.tls_ca="{ca}"\nmysql.database="bench"\nmysql.user="reader"\nmysql.password.file="reader.secret"\n'
        'read.mode="allowlist"\nread.tables=["orders"]\n')
    server = create_server(load_config(root / "server.toml"))
    attempts, errors, sessions = [], [], []

    @event.listens_for(Engine, "do_connect")
    def guard(dialect, record, args, options):
        if (options.get("host"), options.get("port")) != (HOST, port) or "unix_socket" in options:
            raise RuntimeError("Unexpected address")
        attempts.append(options["ssl"])

    @event.listens_for(Engine, "handle_error")
    def failure(context):
        driver = context.original_exception
        cause = getattr(driver, "original_exception", driver)
        if isinstance(cause, ssl.SSLCertVerificationError):
            errors.append(cause.verify_code)
        else:
            errors.append(driver.args[0] if driver.args and type(driver.args[0]) is int else None)

    @event.listens_for(Engine, "connect")
    def observe(db, record):
        with db.cursor() as cur:
            cur.execute("SHOW SESSION STATUS LIKE 'Ssl_version'")
            sessions.append(cur.fetchone()[1])

    try:
        async with Client(server) as client:
            probe = (await client.call_tool("check_connection", {})).structured_content
            query = (await client.call_tool("query", {"sql": "SELECT n FROM orders"})).structured_content
        assert len(attempts) == 2 and all(ctx.check_hostname and ctx.verify_mode == ssl.CERT_REQUIRED
                                          for ctx in attempts)
        assert probe["complete"] and not probe["cleanup_failed"]
        assert probe["all_connected"] is query["success"] is (case == "trusted")
        if case == "trusted":
            assert query["data"] == [{"n": 17}] and not errors
            assert len(sessions) == 2 and all(v.startswith("TLS") for v in sessions)
        else:
            allowed = {"wrong_ca": {19, 20, 21}, "wrong_ip": {64}, "no_tls": {2026}}
            assert not sessions and len(errors) == 2 and set(errors) <= allowed[case], (case, errors)
            assert not query.get("data")
        payload = json.dumps([probe, query])
        assert all(s not in payload for s in (str(root), ca, HOST, (root / "reader.secret").read_text()))
        return dict(case=case, connected=probe["all_connected"], query=query["success"],
                    tls=sessions, driver_codes=errors)
    finally:
        for name, handler in [("do_connect", guard), ("handle_error", failure), ("connect", observe)]:
            event.remove(Engine, name, handler)
        server.gateway_runtime.close()


async def main(base: Path):
    if not __debug__:
        raise RuntimeError("Validation requires Python assertions")
    with TemporaryDirectory(dir="/tmp", prefix="mysql-endpoint-") as directory:
        root = Path(directory)
        admin, reader = secrets.token_hex(24), secrets.token_hex(24)
        # Bootstrap over a private Unix socket. Set credentials before opening TCP.
        with mysql_server(root, base) as sock:
            with pymysql.connect(unix_socket=str(sock), user="root", autocommit=True) as db, db.cursor() as cur:
                cur.execute("ALTER USER 'root'@'localhost' IDENTIFIED BY %s", (admin,))
                cur.execute("CREATE DATABASE bench")
                cur.execute("CREATE TABLE bench.orders(n INTEGER)")
                cur.execute("INSERT INTO bench.orders VALUES (17)")
                cur.execute("CREATE USER 'reader'@'127.0.0.1' IDENTIFIED BY %s", (reader,))
                cur.execute("GRANT SELECT ON bench.orders TO 'reader'@'127.0.0.1'")
                cur.execute("SELECT VERSION()")
                mysql = cur.fetchone()[0]
        certificates(root)
        (root / "reader.secret").write_text(reader)
        (root / "server.toml").write_text(
            'schema_version=1\n[files]\nconnections="connections.toml"\n[server]\ndefault_connection="reports"\n')
        results = []
        for cert, cases in [("valid.pem", ["trusted", "wrong_ca"]), ("mismatch.pem", ["wrong_ip"]),
                            (None, ["no_tls"])]:
            with loopback(root, base, admin, cert) as port:
                for case in cases:
                    results.append(await check(root, port, case))
    assert not root.exists()
    print(json.dumps(dict(mysql=mysql, pymysql=version("PyMySQL"), sqlalchemy=version("SQLAlchemy"),
                          cleaned_up=True, results=results)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mysql-basedir", required=True, type=Path)
    asyncio.run(main(parser.parse_args().mysql_basedir.resolve()))
