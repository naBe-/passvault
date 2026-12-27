import pytest

from passvault.importer.chrome import chrome_content, chrome_path, parse_chrome_csv

CSV = (
    "﻿name,url,username,password,note\r\n"
    "example.com,https://www.example.com/login,me@x.io,pw1,\r\n"
    'shop,https://shop.example.org/,bob,"p,w""2","line1\nline2"\r\n'
    "app,android://AbC==@com.example.app/,carol,pw3,\r\n"
    "nouser,https://n.example,,pw4,\r\n"
    "local,,dave,pw5,\r\n"
)


def test_parse_handles_bom_quotes_and_multiline_notes():
    rows = parse_chrome_csv(CSV)
    assert len(rows) == 5
    assert rows[1].password == 'p,w"2' and rows[1].note == "line1\nline2"


def test_parse_without_note_column_and_firefox_columns():
    rows = parse_chrome_csv("url,username,password,httpRealm\nhttps://a.io,u,p,\n")
    assert (rows[0].url, rows[0].username, rows[0].password, rows[0].note) == ("https://a.io", "u", "p", "")


def test_parse_rejects_non_password_csv():
    with pytest.raises(ValueError):
        parse_chrome_csv("a,b,c\n1,2,3\n")


def test_paths():
    rows = parse_chrome_csv(CSV)
    assert [chrome_path(r) for r in rows] == [
        "web/example.com/me@x.io",
        "web/shop.example.org/bob",
        "android/com.example.app/carol",
        "web/n.example/no-username",
        "web/local/dave",
    ]


def test_path_segments_are_safe():
    r = parse_chrome_csv("name,url,username,password\nx,https://a.io,../.evil/u,p\n")[0]
    assert chrome_path(r) == "web/a.io/-.evil-u"
    for seg in chrome_path(r).split("/"):
        assert seg and not seg.startswith(".") and "/" not in seg


def test_content_is_login_entry():
    rows = parse_chrome_csv(CSV)
    assert chrome_content(rows[0]) == "pw1\nlogin: me@x.io\nurl: https://www.example.com/login\n"
    assert chrome_content(rows[1]) == 'p,w"2\nlogin: bob\nurl: https://shop.example.org/\nline1\nline2\n'
    assert chrome_content(rows[3]) == "pw4\nurl: https://n.example\n"
