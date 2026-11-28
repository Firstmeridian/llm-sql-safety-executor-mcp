"""Optional synchronous ownership for reclaiming an idle connection pool."""

from contextlib import contextmanager
from functools import wraps
from threading import RLock
import time
from typing import Callable


class IdleConnectionGuard:
    """Keep reclamation outside complete adapter operations, including cleanup.

    The lock protects activity admission and pool disposal, not database work.
    An abandoned async caller cannot release a synchronous worker's ownership.
    """

    def __init__(self, timeout_seconds: float, *, clock: Callable[[], float] = time.monotonic):
        self.timeout_seconds = timeout_seconds
        self.clock = clock
        self.lock = RLock()
        self.active = 0
        self.last_finished: float | None = None

    @contextmanager
    def operation(self):
        with self.lock:
            self.active += 1
        try:
            yield
        finally:
            with self.lock:
                self.active -= 1
                self.last_finished = self.clock()

    def reclaim(self, action: Callable[[], bool]) -> bool:
        """Check and dispose under the same admission lock; never run SQL here."""
        with self.lock:
            if (
                self.active
                or self.last_finished is None
                or self.clock() - self.last_finished < self.timeout_seconds
            ):
                return False
            return action()


def idle_operation(method):
    """Track actual synchronous completion only for opted-in business adapters."""
    @wraps(method)
    def invoke(self, *args, **kwargs):
        guard = getattr(self, "_idle_guard", None)
        if guard is None:
            return method(self, *args, **kwargs)
        with guard.operation():
            return method(self, *args, **kwargs)
    return invoke
