"""Tree assembly is parentid-only (no DOM-depth fallback) and order-independent,
which is what makes the deep-link subtree merge correct."""

import pytest

from reddit2md_playwright import _around, _build_listing, _without

URL = "https://www.reddit.com/r/python/comments/abc/slug/"
POST = {"id": "abc", "subreddit": "python", "title": "T", "author": "op",
        "score": 1, "num_comments": 3, "selftext": ""}


def _flatten(children, depth=0):
    out = []
    for node in children:
        d = node["data"]
        out.append((depth, d["author"], d.get("name")))
        replies = d.get("replies")
        if isinstance(replies, dict):
            out += _flatten(replies["data"]["children"], depth + 1)
    return out


def _comment(name, parent, author, depth=0):
    return {"name": name, "parent_id": parent, "author": author,
            "score": 1, "body": "x", "depth": depth}


def test_parentid_nesting():
    comments = [
        _comment("t1_a", "t3_abc", "alice"),
        _comment("t1_b", "t1_a", "bob"),
        _comment("t1_c", "t3_abc", "carol"),
    ]
    flat = _flatten(_build_listing(POST, comments, URL)[1]["data"]["children"])
    assert (0, "alice", "t1_a") in flat
    assert (1, "bob", "t1_b") in flat
    assert (0, "carol", "t1_c") in flat


def test_order_independent_merge():
    # Child appears BEFORE its parent (a focused deep-link page merged in late).
    comments = [
        _comment("t1_b", "t1_a", "bob"),
        _comment("t1_a", "t3_abc", "alice"),
    ]
    roots = _build_listing(POST, comments, URL)[1]["data"]["children"]
    assert len(roots) == 1 and roots[0]["data"]["author"] == "alice"
    kids = roots[0]["data"]["replies"]["data"]["children"]
    assert len(kids) == 1 and kids[0]["data"]["author"] == "bob"


def test_depth_attribute_is_ignored_for_structure():
    # A focused page re-roots its target at depth 0; the WRONG (page-relative)
    # depth must NOT pull the node out of its true parentid position.
    comments = [
        _comment("t1_a", "t3_abc", "alice", depth=0),
        _comment("t1_b", "t1_a", "bob", depth=1),
        _comment("t1_c", "t1_b", "carol", depth=0),  # deep-link root, depth 0
    ]
    flat = _flatten(_build_listing(POST, comments, URL)[1]["data"]["children"])
    assert (2, "carol", "t1_c") in flat  # nested under bob via parentid, not rooted


def test_orphan_parent_becomes_root_not_misplaced():
    comments = [
        _comment("t1_a", "t3_abc", "alice"),
        _comment("t1_z", "t1_missing", "zoe"),  # parent not captured anywhere
    ]
    roots = [n["data"]["author"]
             for n in _build_listing(POST, comments, URL)[1]["data"]["children"]]
    assert roots == ["alice", "zoe"]  # zoe rooted, not hung under alice


def test_post_fields_fall_back_to_url():
    data = _build_listing({}, [], URL)
    p = data[0]["data"]["children"][0]["data"]
    assert p["subreddit"] == "python"
    assert p["id"] == "abc"
    assert p["permalink"] == "/r/python/comments/abc/slug/"


# --- a comment's own page that shows the whole thread -------------------------- #

def _on_page(*pairs):
    return [{"name": name, "parent_id": parent} for name, parent in pairs]


ONE_BRANCH = [
    # The comment and its replies, re-rooted on its own page.
    _on_page(("t1_c", "t1_b"), ("t1_d", "t1_c"), ("t1_e", "t1_d")),
    # A top-level comment's page. Reddit leaves `parentid` out for those.
    _on_page(("t1_c", ""), ("t1_d", "t1_c")),
    _on_page(("t1_c", "t3_p1"), ("t1_d", "t1_c")),
    # ?context=2 shows the comments above it as well.
    _on_page(("t1_a", ""), ("t1_b", "t1_a"), ("t1_c", "t1_b"), ("t1_d", "t1_c")),
    # Its replies alone, and nothing at all.
    _on_page(("t1_d", "t1_c"), ("t1_e", "t1_c")),
    [],
    # Where these belong is not known: one names no comment, one hangs on a
    # comment the page does not have, two name each other.
    _on_page(("t1_c", "t1_b"), ("", ""), (None, "t3_p1")),
    _on_page(("t1_c", "t1_b"), ("t1_x", "t1_gone")),
    _on_page(("t1_c", "t1_b"), ("t1_x", "t1_y"), ("t1_y", "t1_x")),
    _on_page(("t1_c", "t1_c")),
    # The comment itself came without its id, on a page with those above it.
    _on_page(("t1_a", ""), ("t1_b", "t1_a"), ("", "t1_b"), ("t1_d", "t1_c")),
]


@pytest.mark.parametrize("comments", ONE_BRANCH)
def test_a_page_with_only_what_belongs_to_the_comment_is_one_branch(comments):
    assert _around(comments, "c")[1] == set()
    assert _without(comments, _around(comments, "c")[1]) == comments


@pytest.mark.parametrize("comments, above, beside", [
    (_on_page(("t1_c", ""), ("t1_x", ""), ("t1_y", "t1_x")), set(), {"t1_x", "t1_y"}),
    (_on_page(("t1_x", "t3_p1"), ("t1_a", "t3_p1"), ("t1_c", "t1_a"), ("t1_d", "t1_c")),
     {"t1_a"}, {"t1_x"}),
    # One top-level comment, and a second reply beside the one asked for.
    (_on_page(("t1_a", ""), ("t1_c", "t1_a"), ("t1_x", "t1_a")), {"t1_a"}, {"t1_x"}),
    (_on_page(("T1_C", ""), ("t1_x", "")), set(), {"t1_x"}),
    # The comment is not there at all.
    (_on_page(("t1_x", ""), ("t1_y", "t1_x")), set(), {"t1_x", "t1_y"}),
])
def test_the_comments_beside_a_branch_are_told_apart(comments, above, beside):
    assert _around(comments, "c") == (above, beside)
    kept = {c["name"].lower() for c in _without(comments, beside)}
    assert kept == {c["name"].lower() for c in comments} - beside


def test_a_reply_without_an_id_goes_with_the_comment_it_hangs_under():
    comments = _on_page(("t1_c", ""), ("", "t1_c"), ("t1_x", ""), (None, "t1_x"))
    assert _without(comments, {"t1_x"}) == comments[:2]


def test_long_chains_and_loops_are_followed_once():
    chain = _on_page(*((f"t1_{i}", f"t1_{i - 1}" if i else "") for i in range(20000)))
    assert _around(chain, "19999") == ({f"t1_{i}" for i in range(19999)}, set())
    assert _around(_on_page(("t1_c", "t1_b"), ("t1_b", "t1_c")), "c")[1] == set()
