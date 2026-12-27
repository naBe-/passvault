import time

from passvault_gnome.model import build_tree, filter_items, fuzzy_score


def it(path, kind="entry"):
    return {"path": path, "kind": kind}


def test_fuzzy_score_matches_subsequences_case_insensitively():
    assert fuzzy_score("ghp", "web/github.com/pavel") is not None
    assert fuzzy_score("GIT", "web/github.com") is not None
    assert fuzzy_score("zz", "web/github.com") is None


def test_all_tokens_must_match_tighter_matches_score_better():
    a = fuzzy_score("git pav", "web/github.com/pavel")
    b = fuzzy_score("git pav", "git/hub/xpaxvx")
    assert a is not None and b is not None and a < b
    assert fuzzy_score("git nope", "web/github.com/pavel") is None


def test_filter_items_empty_query_returns_all_sorted():
    items = [it("b"), it("a/c"), it("a/b")]
    assert [i["path"] for i in filter_items(items, "  ")] == ["a/b", "a/c", "b"]


def test_filter_items_ranks_by_score_then_path():
    items = [it("x/github"), it("web/github.com/pavel"), it("other")]
    assert [i["path"] for i in filter_items(items, "github")] == ["x/github", "web/github.com/pavel"]


def test_filter_items_fast_on_2000():
    items = [it(f"dev{i % 50}/service-{i}/token-{(i * 7919) % 1000}") for i in range(2000)]
    t0 = time.perf_counter()
    filter_items(items, "dev tok")
    assert time.perf_counter() - t0 < 0.05, "too slow"


def test_build_tree_nests_by_path_segments():
    root = build_tree([it("a/b"), it("a/c"), it("d")])
    assert list(root.children) == ["a", "d"]
    a = root.children["a"]
    assert len(a.children) == 2 and a.item is None and a.path == "a"
    assert root.children["d"].item == it("d")
    assert a.children["b"].path == "a/b"


def test_build_tree_folder_that_is_also_an_entry():
    root = build_tree([it("a"), it("a/b")])
    a = root.children["a"]
    assert a.item == it("a") and len(a.children) == 1
