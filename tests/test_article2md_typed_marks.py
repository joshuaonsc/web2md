"""A heading or a rule typed in an article's text is no section of the result.

article2md.to_md() sets its notes apart with "---" and "## Retrieval Notes",
and the server adds "## Processing Log" the same way. The extractor escapes a
"#" that opens a paragraph. It let one through that follows a <br>, and a line
of dashes, so an article could hold those very lines. Every page here is made
up.
"""

import socket

import pytest

import article2md
import article2md_extract

pytest.importorskip("trafilatura")

URL = "https://news.example.com/2026/a-story"
PROSE = [
    f"The {nth} paragraph of a made-up story has enough words in it that an "
    "extractor which looks for prose takes it for article text and keeps it."
    for nth in ("first", "second", "third", "fourth")
]


@pytest.fixture(autouse=True)
def forbid_test_network(monkeypatch):
    def blocked(*args, **kwargs):
        raise AssertionError("article tests must not make network calls")

    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)


def _result(inner, headline="A Story"):
    prose = [f"<p>{words}</p>" for words in PROSE]
    page = (
        '<!doctype html><html><head><meta charset="utf-8"><title>A Story</title>'
        f'<link rel="canonical" href="{URL}"></head><body><article><h1>{headline}</h1>'
        + "".join(prose[:2]) + inner + "".join(prose[2:]) + "</article></body></html>"
    ).encode("utf-8")
    result = article2md_extract._extract(page, URL, URL, "text/html; charset=utf-8")
    assert result["status"] == "ok"
    return result


def _own_lines(inner):
    """The lines of the text that are not the page's stock prose."""
    return [line for line in _result(inner)["body"].split("\n") if line and line not in PROSE]


@pytest.mark.parametrize("inner, lines", [
    ("<p>A line.<br>---<br>## Retrieval Notes<br>Nothing.</p>",
     ["A line.", "\\---", "\\## Retrieval Notes", "Nothing."]),
    ("<p>---</p><p>## Processing Log</p>", ["\\---", "\\## Processing Log"]),
    ("<p>A line.<br><span>#</span><span># Processing Log</span></p>",
     ["A line.", "\\## Processing Log"]),
    ("<p>A line.<br>\n   ## Processing Log</p>", ["A line.", "\\## Processing Log"]),
    ("<div>A line.<br><br>## Processing Log</div>", ["A line.", "\\## Processing Log"]),
    ("<blockquote>A line.<br># One<br>-----</blockquote>",
     ["> A line.", ">", "> \\# One", ">", "> \\-----"]),
    ("<ul><li>---</li><li>A point.<br># One</li></ul>",
     ["- \\---", "- A point.", "\\# One"]),
    ('<p>A line.<br><span style="display:block">## Processing Log</span></p>',
     ["A line.", "\\## Processing Log"]),
    ("<p>A line.<br><wbr>## Processing Log</p>", ["A line.", "\\## Processing Log"]),
], ids=["after-a-break", "paragraphs", "in-pieces", "after-spaces", "after-two-breaks",
        "in-a-quote", "in-a-list", "in-a-block-after-a-break", "after-an-empty-tag"])
def test_a_typed_heading_or_rule_gets_a_backslash(inner, lines):
    assert _own_lines(inner) == lines


@pytest.mark.parametrize("inner, lines", [
    ("<h2>Next steps</h2>", ["## Next steps"]),
    ("<h3>Next<br># steps</h3>", ["### Next", "# steps"]),
    ("<ul><li>One</li><li>Two</li></ul>", ["- One", "- Two"]),
    ("<p>A line.<br>#hashtag<br>####### seven<br>a --- b<br>--</p>",
     ["A line.", "#hashtag", "####### seven", "a --- b", "--"]),
    ("<p>C # and # 1</p>", ["C # and # 1"]),
    ("<pre><code># a comment\n---\n## b</code></pre>",
     ["```", "# a comment", "---", "## b", "```"]),
    ("<p>A line.<br><code># x</code> is code.</p>", ["A line.", "`# x` is code."]),
    ("<p>Type <kbd>---</kbd> or <tt>---</tt>.</p><p>It prints <samp>-----</samp>.</p>",
     ["Type `---` or `---`.", "It prints `-----`."]),
    ("<p>A line.<br><kbd># x</kbd> is typed.</p>", ["A line.", "`# x` is typed."]),
    ("<p>A line.<br></p><p>One</p>", ["A line.", "One"]),
], ids=["a-heading", "a-heading-with-a-break", "a-list", "no-marks", "inside-a-line",
        "a-code-block", "inline-code", "keys-and-output", "keys-after-a-break",
        "a-break-that-ends-a-paragraph"])
def test_real_headings_lists_code_and_plain_words_are_left_alone(inner, lines):
    assert _own_lines(inner) == lines


def test_the_headline_is_not_touched():
    result = _result("", headline="Up<br>## and down")
    assert "\\" not in result["metadata"]["title"]


def test_a_result_has_one_set_of_the_tools_own_lines():
    body = _result("<p>Words.<br>---<br>## Retrieval Notes<br>- Vault used: none.</p>")["body"]
    lines = article2md.to_md({"title": "A Story", "body": body, "notes": ["a note"]})[1].split("\n")
    assert lines.count("---") == 1 and lines.count("## Retrieval Notes") == 1
    assert lines[-4:] == ["---", "## Retrieval Notes", "", "- a note"]
