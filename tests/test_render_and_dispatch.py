"""Shared converter (render multi-paragraph bodies) and the backend dispatcher."""

import pytest

import reddit2md

URL = "https://www.reddit.com/r/python/comments/abc123/title/"
POST = {"id": "x", "subreddit": "s", "title": "T", "author": "op",
        "score": 1, "num_comments": 1, "selftext": "", "permalink": "/r/s/comments/x/t/"}


def _node(author, body, replies=""):
    return {"kind": "t1", "data": {"author": author, "score": 1,
                                   "body": body, "replies": replies}}


def _listing(comment_children):
    return [
        {"data": {"children": [{"data": POST}]}},
        {"data": {"children": comment_children}},
    ]


def test_multiparagraph_indentation_and_clean_blank_lines():
    body = "First paragraph.\n\nSecond paragraph.\n\nThird with a [link](https://x.test)."
    # nested one level so the continuation indent is exercised
    data = _listing([_node("a", "parent",
                           replies={"data": {"children": [_node("b", body)]}})])
    seg = reddit2md.to_md(data)[1].split("## Comments")[1]
    # Continuation paragraphs indented to the content column (depth 1 -> 4 spaces).
    assert "\n    Second paragraph." in seg
    assert "\n    Third with a [link](https://x.test)." in seg
    # Blank separator lines must be truly empty (no ragged trailing whitespace).
    assert not any(line != "" and not line.strip() for line in seg.splitlines())


def test_single_line_body_unchanged():
    data = _listing([_node("a", "just one line")])
    seg = reddit2md.to_md(data)[1].split("## Comments")[1]
    assert "- **u/a** (1): just one line" in seg


def test_a_body_that_opens_on_its_own_line_leaves_no_space_after_the_colon():
    # The playwright backend sets a body below the author's line when it opens
    # with a list, a table, a quote or a code block.
    data = _listing([_node("a", "\n\n> quoted\n\nreply",
                           replies={"data": {"children": [_node("b", "\n\n1. one\n2. two")]}})])
    seg = reddit2md.to_md(data)[1].split("## Comments")[1]
    assert "- **u/a** (1):\n\n  > quoted\n\n  reply\n" in seg
    assert "  - **u/b** (1):\n\n    1. one\n    2. two\n" in seg
    assert not [line for line in seg.split("\n") if line != line.rstrip()]


def test_unknown_backend_raises():
    with pytest.raises(reddit2md.Reddit2MdError):
        reddit2md.build_markdown(URL, backend="bogus")


def test_build_markdown_has_no_fetcher_param():
    import inspect
    assert "fetcher" not in inspect.signature(reddit2md.build_markdown).parameters


def test_validate_url():
    reddit2md.validate_url(URL)  # valid -> no raise
    for bad in ("https://example.com/foo",
                "https://www.reddit.com/r/python/",
                "not a url"):
        with pytest.raises(reddit2md.Reddit2MdError):
            reddit2md.validate_url(bad)


def test_append_notes_noop_on_empty():
    assert reddit2md._append_notes("BODY", []) == "BODY"
    out = reddit2md._append_notes("BODY", ["note one"])
    assert "## Coverage Notes" in out and "- note one" in out
