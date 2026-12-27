import pytest

from passvault.passgen import generate


def test_length():
    assert len(generate(32)) == 32
    assert len(generate()) == 24


def test_alnum():
    assert generate(64, symbols=False).isalnum()


def test_symbols_printable_ascii():
    assert all(33 <= ord(c) <= 126 for c in generate(256))


@pytest.mark.parametrize("n", [7, 257])
def test_bad_length(n):
    with pytest.raises(ValueError):
        generate(n)
