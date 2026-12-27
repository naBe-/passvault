from passvault.importer.classify import classify, propose_path, render, render_accounts

PEM = "-----BEGIN OPENSSH PRIVATE KEY-----\nAAAA\n-----END OPENSSH PRIVATE KEY-----\n"
KUBE = "apiVersion: v1\nkind: Config\nclusters: []\n"


# -- classify ------------------------------------------------------------------
def test_single_line_token_by_name():
    p = classify("hetzner_cluster_api_token", "abcDEF123456\n")
    assert (p.kind, p.type) == ("token", "token")


def test_single_line_password_by_name():
    for name in ("mail_support_dev_pwd", "obs_argocd_pass", "viva_password"):
        p = classify(name, "s3cr3t!\n")
        assert (p.kind, p.type) == ("password", "login"), name


def test_misspelt_api_key_name_is_token():
    assert classify("voyage_ai_dev_api_keu", "pa-xyz\n").kind == "token"


def test_single_line_without_hint_is_unknown():
    p = classify("gitea_ci_user", "someone\n")
    assert (p.kind, p.type) == ("unknown", "note")


def test_pem_kubeconfig_env():
    assert (classify("x.pem", PEM).kind, classify("x.pem", PEM).type) == ("pem", "key")
    assert (classify("kubeconfig", KUBE).kind, classify("kubeconfig", KUBE).type) == ("kubeconfig", "config")
    env = classify("nonprod.env", "# c\nA=1\nB=two\n")
    assert (env.kind, env.type) == ("env", "env")


def test_single_env_line_with_env_name_is_env():
    assert classify(".gateway.env", "TOKEN=abc\n").kind == "env"


def test_labelled_login_block():
    p = classify("grafana_admin", "url: https://g.example\nusername: admin\npassword: pw1\n")
    assert (p.kind, p.type) == ("labelled", "login")
    assert len(p.accounts) == 1
    a = p.accounts[0]
    assert a.secret == "pw1" and a.fields == {"login": "admin", "url": "https://g.example"}


def test_labelled_s3_prefers_secret_key_and_keeps_others():
    p = classify("hetzner_obs_s3", "access_key: AK\nsecret_key: SK\nendpoint: https://s3.example\n")
    assert p.type == "token"
    a = p.accounts[0]
    assert a.secret == "SK" and a.fields == {"access_key": "AK", "url": "https://s3.example"}


def test_url_line_alone_is_not_a_field():
    assert classify("notes", "https://example.com\nsome text\n").kind == "unknown"


def test_multi_account_blank_line_blocks_with_shared_header():
    text = "host: https://m.example\n\nuser: a@x\npassword: pa\n\nuser: b@x\npassword: pb\n"
    p = classify("mail_accounts", text)
    assert p.kind == "multi" and p.type == "note"
    assert [(a.secret, a.fields) for a in p.accounts] == [
        ("pa", {"login": "a@x", "url": "https://m.example"}),
        ("pb", {"login": "b@x", "url": "https://m.example"}),
    ]


def test_multi_account_repeated_keys_without_blank_lines():
    p = classify("creds", "user: a\npass: 1\nuser: b\npass: 2\n")
    assert p.kind == "multi" and [a.secret for a in p.accounts] == ["1", "2"]


def test_free_text_is_unknown():
    assert classify("README_creds", "log in as admin\nthen change it\n").kind == "unknown"


# -- render ----------------------------------------------------------------------
def test_render_verbatim_types_are_exact():
    for t in ("key", "env", "config"):
        assert render("anything\r\nexact", t) == "anything\r\nexact"


def test_render_single_line_token_and_login():
    assert render("  tok123 \n", "token") == "tok123\ntype: token\n"
    assert render("pw\n", "login") == "pw\n"


def test_render_note_keeps_text():
    assert render("free\ntext\n", "note") == "type: note\nfree\ntext\n"


def test_render_labelled_login():
    out = render("username: admin\npassword: pw1\nurl: https://g\n", "login")
    assert out == "pw1\nlogin: admin\nurl: https://g\n"


def test_render_labelled_as_token():
    out = render("access_key: AK\nsecret_key: SK\n", "token")
    assert out == "SK\ntype: token\naccess_key: AK\n"


def test_render_multiline_unlabelled_login_uses_first_line():
    assert render("pw\nsome notes\n", "login") == "pw\nsome notes\n"


def test_render_accounts():
    accts = render_accounts("user: a\npass: 1\n\nuser: b\npass: 2\n")
    assert accts == [("a", "1\nlogin: a\n"), ("b", "2\nlogin: b\n")]


# -- naming ------------------------------------------------------------------------
def test_propose_path_groups_top_level_by_first_word():
    assert propose_path("devopsbot", "hetzner_cluster_api_token") == "devopsbot/hetzner/cluster-api-token"
    assert propose_path("devopsbot", "grafana_admin") == "devopsbot/grafana/admin"
    assert propose_path("devopsbot", "argocd-lab-pwd") == "devopsbot/argocd/lab-pwd"


def test_propose_path_drops_repeated_prefix_and_empty_words():
    assert propose_path("devopsbot", "devopsbot_grafana_api_token") == "devopsbot/grafana/api-token"
    assert propose_path("devopsbot", "hetzner__devopsbot_agent_token") == "devopsbot/hetzner/devopsbot-agent-token"


def test_propose_path_single_word_and_subdirs():
    assert propose_path("devopsbot", "kubeconfig") == "devopsbot/kubeconfig"
    assert propose_path("devopsbot", "nebius/private.pem") == "devopsbot/nebius/private.pem"
    assert propose_path("devopsbot", "rag compose/.keycloak.env") == "devopsbot/rag-compose/keycloak.env"


def test_propose_path_never_yields_dot_segments():
    assert propose_path(".hidden", ".env") == "hidden/env"


# -- formats found in real credential folders --------------------------------------
def test_kubernetes_manifest_is_not_a_kubeconfig():
    p = classify("deploy", "apiVersion: apps/v1\nkind: Deployment\nmetadata: {}\n")
    assert (p.kind, p.type) == ("config", "config")


def test_user_slash_password_line():
    p = classify("grafana_admin", "Grafana admin login: admin / s3cr3t\n")
    assert (p.kind, p.type) == ("labelled", "login")
    assert (p.accounts[0].secret, p.accounts[0].fields) == ("s3cr3t", {"login": "admin"})
    assert render("Grafana admin login: admin / s3cr3t\n", "login") == "s3cr3t\nlogin: admin\nGrafana admin login\n"


def test_prefixed_fields_with_prose_keep_prose_as_notes():
    text = "Created tenant 'obs'.\n  push username: bob\n  push password: pw9\n  (save it now)\n"
    p = classify("tenant.out", text)
    assert (p.kind, p.type) == ("labelled", "login")
    assert (p.accounts[0].secret, p.accounts[0].fields) == ("pw9", {"login": "bob"})
    assert render(text, "login") == "pw9\nlogin: bob\nCreated tenant 'obs'.\n(save it now)\n"


def test_mostly_prose_with_one_field_is_unknown():
    text = "step one do this\nstep two do that\nthen something else\npassword: x\n"
    assert classify("howto", text).kind == "unknown"


def test_two_line_user_and_password_needs_a_name_hint():
    p = classify("gitea_ci_user", "ci\n9#x&pw\n")
    assert (p.kind, p.type) == ("labelled", "login")
    assert (p.accounts[0].secret, p.accounts[0].fields) == ("9#x&pw", {"login": "ci"})
    assert render("ci\n9#x&pw\n", "login", "gitea_ci_user") == "9#x&pw\nlogin: ci\n"
    assert classify("notes", "ci\n9#x&pw\n").kind == "unknown"


def test_export_lines_are_env():
    p = classify("tf_state_bucket", "export AWS_ACCESS_KEY_ID=AK\nexport AWS_SECRET_ACCESS_KEY=SK\n")
    assert (p.kind, p.type) == ("env", "env")


def test_two_fields_among_three_prose_lines_is_labelled():
    text = "Created tenant 'obs'.\n  push username: bob\n  push password: pw9\n  (shown once)\n  Limits set to 10.\n"
    assert classify("tenant.out", text).kind == "labelled"
