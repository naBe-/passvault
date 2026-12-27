from passvault_gnome.forms import (TEMPLATES, TYPES, entry_to_form, form_to_body, is_unchanged,
                                   normalize_path, suggest_path, validate_extra_key, validate_path)


def names(t):
    return [f.name for f in TEMPLATES[t]]


def test_types_and_templates():
    assert TYPES == ["login", "token", "note", "key", "env", "config", "file"]
    assert names("login") == ["secret", "login", "url", "otp_uri", "body"]
    assert names("token") == ["secret", "service", "scope", "expires", "body"]
    assert names("note") == ["body"]
    for t in ("key", "env", "config"):
        assert names(t) == ["body"]


def test_login_round_trip_keeps_extra_fields_order_otp_and_body():
    E = {"type": "login", "secret": "pw", "fields": {"login": "me", "type": "ssh", "Q.1": "a"},
         "body": "n\n", "otp_uri": "otpauth://totp/x?secret=AA", "content": "…"}
    form = entry_to_form(E)
    assert form.extra_fields == [("type", "ssh"), ("Q.1", "a")]
    out = form_to_body(form)
    assert out["kind"] == "structured"
    assert list(out["body"]["fields"].items()) == list(E["fields"].items())
    b = out["body"]
    assert (b["otp_uri"], b["body"], b["secret"], b["type"]) == (E["otp_uri"], E["body"], "pw", "login")


def test_template_field_order_is_preserved_before_extras():
    E = {"type": "login", "secret": "pw", "fields": {"url": "u", "login": "me", "x": "1"}, "body": "", "otp_uri": None}
    assert list(form_to_body(entry_to_form(E))["body"]["fields"]) == ["url", "login", "x"]


def test_empty_template_fields_are_not_written():
    form = entry_to_form({"type": "login", "secret": "pw", "fields": {}, "body": "", "otp_uri": None})
    form.values["url"] = ""
    out = form_to_body(form)["body"]
    assert out["fields"] == {} and out["otp_uri"] is None


def test_token_round_trip():
    E = {"type": "token", "secret": "ghp", "fields": {"service": "github"}, "body": "", "otp_uri": None}
    assert form_to_body(entry_to_form(E))["body"] == {
        "type": "token", "secret": "ghp", "fields": {"service": "github"}, "body": "", "otp_uri": None}


def test_token_carries_otp_through():
    E = {"type": "token", "secret": "ghp", "fields": {}, "body": "", "otp_uri": "otpauth://totp/x?secret=AA"}
    assert form_to_body(entry_to_form(E))["body"]["otp_uri"] == E["otp_uri"]


def test_verbatim_types_use_content_exactly():
    pem = "-----BEGIN X-----\r\nAAAA\r\n-----END X-----"
    out = form_to_body(entry_to_form({"type": "key", "secret": None, "fields": {}, "body": pem,
                                      "otp_uri": None, "content": pem}))
    assert out == {"kind": "content", "content": pem}


def test_note_uses_structured_body():
    out = form_to_body(entry_to_form({"type": "note", "secret": None, "fields": {}, "body": "a : b\n", "otp_uri": None}))
    assert out == {"kind": "structured", "body": {"type": "note", "secret": None, "fields": {},
                                                  "body": "a : b\n", "otp_uri": None}}


def test_new_form_from_a_type():
    form = entry_to_form({"type": "login"})
    assert form.type == "login" and form.values["secret"] == ""


def test_validate_path():
    assert validate_path("web/a b") is None
    assert validate_path("notes/ПИН") is None
    for bad in ["", "/", "a//b", ".git/x", "a/.gpg-id", "a/\\b", "a\x00b"]:
        assert isinstance(validate_path(bad), str), bad


def test_suggest_path():
    assert suggest_path("login", {"url": "https://github.com/login", "login": "pavel"}) == "web/github.com/pavel"
    assert suggest_path("login", {"url": "github.com"}) == "web/github.com/login"
    assert suggest_path("login", {"url": ""}) == ""
    assert suggest_path("token", {"service": "x"}) == ""


def test_verbatim_crlf_survives_a_text_view_round_trip():
    pem = "-----BEGIN X-----\r\nAAAA\r\n-----END X-----"
    form = entry_to_form({"type": "key", "secret": None, "fields": {}, "body": pem, "otp_uri": None, "content": pem})
    form.values["body"] = pem.replace("\r\n", "\n")
    assert form_to_body(form) == {"kind": "content", "content": pem}
    form.values["body"] = "-----BEGIN X-----\nBBBB\n-----END X-----"
    assert form_to_body(form)["content"] == "-----BEGIN X-----\r\nBBBB\r\n-----END X-----"


def test_verbatim_lf_content_stays_lf():
    env = "A=1\nB=2\n"
    form = entry_to_form({"type": "env", "secret": None, "fields": {}, "body": env, "otp_uri": None, "content": env})
    form.values["body"] = "A=1\nB=3\n"
    assert form_to_body(form)["content"] == "A=1\nB=3\n"


def test_normalize_path_strips_slashes_and_gpg():
    assert normalize_path("/web/foo.gpg/") == "web/foo"
    assert normalize_path("web/foo") == "web/foo"


def test_validate_extra_key():
    assert validate_extra_key("api.key-1", "login", []) is None
    for k, others in [("API key", []), ("2fa", []), ("", []), ("login", []), ("url", []),
                      ("type", []), ("x", ["x"]), ("secret", []), ("body", [])]:
        assert isinstance(validate_extra_key(k, "login", others), str), k


def test_is_unchanged_detects_untouched_forms():
    for entry in [
        {"type": "login", "secret": "pw", "fields": {"login": "bob"}, "body": "", "otp_uri": "otpauth://totp/x?secret=AA",
         "content": "pw\notpauth://totp/x?secret=AA\nlogin: bob\n"},
        {"type": "login", "secret": "pw", "fields": {}, "body": "", "otp_uri": None, "content": "pw"},
        {"type": "note", "secret": None, "fields": {}, "body": "a\r\nb\r\n", "otp_uri": None,
         "content": "type: note\r\na\r\nb\r\n"},
    ]:
        form = entry_to_form(entry)
        assert is_unchanged(entry, form) is True
        form.values["secret"] = "changed"
        form.values["body"] = form.values["body"] + "x"
        assert is_unchanged(entry, form) is False


def test_is_unchanged_tolerates_lf_normalisation():
    entry = {"type": "note", "secret": None, "fields": {}, "body": "a\r\nb\r\n", "otp_uri": None,
             "content": "type: note\r\na\r\nb\r\n"}
    form = entry_to_form(entry)
    form.values["body"] = "a\nb\n"
    assert is_unchanged(entry, form) is True
