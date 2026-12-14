"""Instance-owned, lazily created MongoDB/Redis clients for configured aliases."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Mapping
from typing import Any

from .models import NoSQLConfig

logger = logging.getLogger(__name__)
ClientFactory = Callable[[NoSQLConfig], Any]


def _default_factory(config: NoSQLConfig):
    if config.db_type == "mongodb":
        from . import mongodb_reader

        return mongodb_reader.create_client(config)
    from . import redis_reader

    return redis_reader.create_client(config)


class NoSQLRegistry:
    """No client is created until an authorized read needs one."""

    def __init__(self, configs: Mapping[str, NoSQLConfig], client_factory: ClientFactory | None = None):
        self._configs = dict(configs)
        self._factory = client_factory or _default_factory
        self._clients: dict[str, Any] = {}
        self._lock = threading.Lock()

    def get_config(self, connection_id: object) -> NoSQLConfig | None:
        """Match SQL alias normalization; return None for anything not a NoSQL alias."""
        if not isinstance(connection_id, str):
            return None
        return self._configs.get(connection_id.strip().lower())

    def is_alias(self, connection_id: object) -> bool:
        return self.get_config(connection_id) is not None

    def list_configs(self) -> list[NoSQLConfig]:
        return [self._configs[key] for key in sorted(self._configs)]

    def get_client(self, connection_id: str):
        with self._lock:
            client = self._clients.get(connection_id)
            if client is None:
                client = self._factory(self._configs[connection_id])
                self._clients[connection_id] = client
            return client

    def close(self) -> None:
        """Close created clients; like the SQL registry, a later lifespan may recreate them."""
        with self._lock:
            clients, self._clients = self._clients, {}
        for alias, client in clients.items():
            try:
                client.close()
            except Exception:
                logger.warning("Failed to close NoSQL client for connection '%s'", alias)
