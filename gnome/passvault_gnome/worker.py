"""Run blocking calls off the GTK main thread and deliver results back to it."""

import threading
from collections.abc import Callable
from typing import TypeVar

from gi.repository import GLib

T = TypeVar("T")


def run_async(fn: Callable[[], T], on_ok: Callable[[T], None],
              on_err: Callable[[Exception], None]) -> None:
    def work():
        try:
            result = fn()
        except Exception as e:  # delivered to the UI, never swallowed
            GLib.idle_add(_once, on_err, e)
        else:
            GLib.idle_add(_once, on_ok, result)

    threading.Thread(target=work, daemon=True).start()


def _once(cb, value):
    cb(value)
    return GLib.SOURCE_REMOVE


class Latest:
    """Sequence numbers to drop replies for requests that were superseded."""

    def __init__(self):
        self._n = 0

    def next(self) -> int:
        self._n += 1
        return self._n

    def is_current(self, n: int) -> bool:
        return n == self._n
