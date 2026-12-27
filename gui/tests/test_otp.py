import pytest

from passvault.otp import totp

SHA1 = "otpauth://totp/x?secret=GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ&digits=8"


def test_rfc6238_vectors():
    assert totp(SHA1, 59) == ("94287082", 1)
    assert totp(SHA1, 1111111109)[0] == "07081804"


def test_defaults_six_digits_lowercase_padding():
    code, rem = totp("otpauth://totp/Iss:me?secret=jbswy3dpehpk3pxp&issuer=Iss", 0)
    assert len(code) == 6 and rem == 30


def test_sha256_vector():
    uri = ("otpauth://totp/x?secret=GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQGEZA"
           "&digits=8&algorithm=SHA256")
    assert totp(uri, 59)[0] == "46119246"


@pytest.mark.parametrize("bad", ["otpauth://totp/x", "otpauth://hotp/x?secret=GEZDGNBV",
                                 "https://x?secret=GEZDGNBV", "otpauth://totp/x?secret=!!!"])
def test_bad_uri(bad):
    with pytest.raises(ValueError):
        totp(bad, 0)
