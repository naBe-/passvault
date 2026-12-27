"""Password generator using the same character classes as `pass generate`."""

import secrets
import string

_GRAPH = "".join(chr(c) for c in range(33, 127))   # [:graph:]
_ALNUM = string.ascii_letters + string.digits       # [:alnum:]


def generate(length: int = 24, symbols: bool = True) -> str:
    if not 8 <= length <= 256:
        raise ValueError("length must be between 8 and 256")
    alphabet = _GRAPH if symbols else _ALNUM
    return "".join(secrets.choice(alphabet) for _ in range(length))
