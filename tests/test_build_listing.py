"""Tree assembly is parentid-only (no DOM-depth fallback) and order-independent,
which is what makes the deep-link subtree merge correct."""

from reddit2md_playwright import _build_listing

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
