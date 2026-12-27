"""Copy a secret and clear it later, only if the clipboard still holds it."""

from collections.abc import Callable


class ClipboardGuard:
    def __init__(self, set_text: Callable[[str], None],
                 read_text: Callable[[Callable[[str | None], None]], None],
                 schedule: Callable[[float, Callable[[], None]], Callable[[], None]]):
        self._set, self._read, self._schedule = set_text, read_text, schedule
        self._value: str | None = None
        self._cancel: Callable[[], None] | None = None

    def copy(self, value: str, seconds: float) -> None:
        if self._cancel:
            self._cancel()
        self._set(value)
        self._value = value
        self._cancel = self._schedule(seconds, lambda: self._clear_if_ours(value))

    def _clear_if_ours(self, value: str) -> None:
        self._cancel = None

        def check(current):
            if current == value:
                self._set("")
            if self._value == value:
                self._value = None
        self._read(check)

    def flush(self) -> None:
        if self._cancel:
            self._cancel()
            self._cancel = None
        if self._value is not None:
            self._clear_if_ours(self._value)
