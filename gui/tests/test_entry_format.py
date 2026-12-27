from passvault.entry_format import Entry, detect_verbatim, parse, serialize


def test_login_roundtrip():
    t = "s3cr3t\nlogin: pavel\nurl: https://github.com\notpauth://totp/x?secret=JBSWY3DPEHPK3PXP\nfree note\n"
    e = parse(t)
    assert (e.type, e.secret, e.fields) == ("login", "s3cr3t", {"login": "pavel", "url": "https://github.com"})
    assert e.otp_uri.startswith("otpauth://") and e.body == "free note\n"
    assert parse(serialize(e)) == e


def test_plain_password_only_is_login():
    assert parse("hunter2\n") == Entry("login", "hunter2", {}, "", None)


def test_token_type_line():
    e = parse("ghp_abc\ntype: token\nservice: github\n")
    assert (e.type, e.secret, e.fields) == ("token", "ghp_abc", {"service": "github"})
    assert serialize(e) == "ghp_abc\ntype: token\nservice: github\n"


def test_pem_is_verbatim_and_exact():
    pem = "-----BEGIN OPENSSH PRIVATE KEY-----\r\nAAAA\r\n-----END OPENSSH PRIVATE KEY-----"
    e = parse(pem)
    assert (e.type, e.secret, e.body) == ("key", None, pem)
    assert serialize(e) == pem


def test_kubeconfig_detected():
    assert detect_verbatim("apiVersion: v1\nclusters: []\nkind: Config\n") == "config"


def test_env_detected():
    assert detect_verbatim("# c\nAWS_KEY=abc\nAWS_SECRET=def\n") == "env"


def test_password_with_equals_not_env():
    assert parse("abc=def\nlogin: x\n").type == "login"


def test_note():
    e = parse("type: note\nsupport@x : pw1\nadmin@x : pw2\n")
    assert (e.type, e.secret) == ("note", None) and "admin@x" in e.body
    assert parse(serialize(e)) == e


def test_empty_entry():
    assert parse("") == Entry("login", "", {}, "", None)


def test_export_prefixed_env_file_is_env():
    assert detect_verbatim("export A=1\nexport B=2\n") == "env"
