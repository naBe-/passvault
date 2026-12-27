"""RFC 6238 TOTP from an otpauth:// URI (stdlib only)."""

import base64
import binascii
import hashlib
import hmac
import struct
from urllib.parse import parse_qs, urlsplit

_ALGOS = {"SHA1": hashlib.sha1, "SHA256": hashlib.sha256, "SHA512": hashlib.sha512}


def totp(uri: str, now: float) -> tuple[str, int]:
    parts = urlsplit(uri)
    if parts.scheme != "otpauth" or parts.netloc != "totp":
        raise ValueError("not an otpauth://totp URI")
    q = {k: v[0] for k, v in parse_qs(parts.query).items()}
    secret = q.get("secret", "").replace(" ", "").upper()
    if not secret:
        raise ValueError("missing secret")
    try:
        key = base64.b32decode(secret + "=" * (-len(secret) % 8))
        digits = int(q.get("digits", 6))
        period = int(q.get("period", 30))
    except (binascii.Error, ValueError) as e:
        raise ValueError("bad otpauth parameters") from e
    algo = _ALGOS.get(q.get("algorithm", "SHA1").upper())
    if algo is None or not 6 <= digits <= 10 or period <= 0:
        raise ValueError("unsupported otpauth parameters")
    counter = int(now // period)
    mac = hmac.new(key, struct.pack(">Q", counter), algo).digest()
    off = mac[-1] & 0x0F
    value = (struct.unpack(">I", mac[off:off + 4])[0] & 0x7FFFFFFF) % 10**digits
    return str(value).zfill(digits), period - int(now % period)
