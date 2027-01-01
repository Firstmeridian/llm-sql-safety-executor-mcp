"""Instance-owned, lazily constructed business adapters."""

from __future__ import annotations

import logging
import re
from threading import Event, RLock, Thread, current_thread
from typing import Mapping, cast

from .base import DatabaseAdapter
from .models import DatabaseConfig
from .mysql import MySQLAdapter

logger = logging.getLogger(__name__)
CONNECTION_ID_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


def create_adapter(
    *, config: DatabaseConfig, diagnostic: bool = False
) -> DatabaseAdapter:
    if config.db_type == "mysql":
        adapter = MySQLAdapter(config, diagnostic=diagnostic)
    elif config.db_type == "sqlite":
        from .sqlite import SQLiteAdapter

        adapter = SQLiteAdapter(config=config, diagnostic=diagnostic)
    else:
        raise ValueError("Unsupported database type")
    # Creating a registry entry must not perform I/O. Adapter operations connect
    # lazily; diagnostic workers retain ownership of their own connections.
    return adapter


class ConnectionRegistry:
    def __init__(self, configs: Mapping[str, DatabaseConfig], default: str):
        if default not in configs:
            raise ValueError("Default connection is not configured")
        self.configs = configs
        self.default = default
        self._adapters: dict[str, DatabaseAdapter] = {}
        self._lock = RLock()
        # Serialize complete start/close transitions. The worker never takes
        # this lock, so close can join it without blocking its registry access.
        self._lifecycle_lock = RLock()
        enabled = [config for config in configs.values()
                   if config.db_type == "mysql" and config.idle_reclaim_enabled]
        self._idle_interval = min(30.0, min(config.idle_timeout_seconds for config in enabled) / 4) if enabled else None
        self._idle_stop: Event | None = None
        self._idle_thread: Thread | None = None

    def get_config(self, connection_id: str | None = None) -> DatabaseConfig:
        alias = self.default if connection_id is None else connection_id
        if not isinstance(alias, str) or not CONNECTION_ID_PATTERN.fullmatch(
            alias.strip().lower()
        ):
            raise ValueError("Invalid connection_id")
        alias = alias.strip().lower()
        if alias not in self.configs:
            raise ValueError(f"Unknown connection_id '{alias}'. Call list_connections() to discover configured aliases.")
        return self.configs[alias]

    def list_configs(self) -> list[DatabaseConfig]:
        return list(self.configs.values())

    def get_adapter(self, connection_id: str | None = None) -> DatabaseAdapter:
        config = self.get_config(connection_id)
        with self._lock:
            if config.connection_id not in self._adapters:
                self._adapters[config.connection_id] = create_adapter(config=config)
            return self._adapters[config.connection_id]

    def start(self) -> None:
        """Start one instance-owned sweeper only when a MySQL alias opts in."""
        with self._lifecycle_lock:
            with self._lock:
                if self._idle_interval is None or self._idle_thread is not None:
                    return
                stop = Event()
                thread = Thread(
                    target=self._run_idle, args=(stop,),
                    name="sql-executor-idle-pools", daemon=True,
                )
                self._idle_stop = stop
                self._idle_thread = thread
                try:
                    thread.start()
                except Exception:
                    self._idle_stop = None
                    self._idle_thread = None
                    raise

    def _run_idle(self, stop: Event) -> None:
        assert self._idle_interval is not None
        while not stop.wait(self._idle_interval):
            self.sweep_idle()

    def sweep_idle(self) -> list[str]:
        """Inspect existing adapters without creating a connection or probing SQL."""
        with self._lock:
            candidates = [(alias, adapter) for alias, adapter in self._adapters.items()
                          if self.configs[alias].db_type == "mysql"
                          and self.configs[alias].idle_reclaim_enabled]
        reclaimed = []
        for alias, adapter in candidates:
            try:
                if cast(MySQLAdapter, adapter).reclaim_idle():
                    reclaimed.append(alias)
            except Exception as error:
                logger.warning("Idle pool cleanup failed (connection_id=%s): %s",
                               alias, type(error).__name__)
        return reclaimed

    def close(self) -> None:
        # Do not join while holding the registry lock: the worker snapshots
        # adapters under that lock before disposing each pool independently.
        with self._lifecycle_lock:
            with self._lock:
                stop, thread = self._idle_stop, self._idle_thread
                if stop is not None:
                    stop.set()
            if thread is not None and thread is not current_thread():
                thread.join()
            errors = []
            with self._lock:
                self._idle_stop = None
                self._idle_thread = None
                for adapter in self._adapters.values():
                    try:
                        adapter.close()
                    except Exception as exc:
                        errors.append(type(exc).__name__)
                self._adapters.clear()
        if errors:
            logger.warning("Adapter cleanup failures: %s", errors)
