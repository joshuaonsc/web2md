"""Runs of spaces and line breaks in a line of text come out as one space.

A saved copy's markup is indented, and the extractor keeps the line breaks and
spaces it finds inside a line of text. A browser shows each run as one space.
Every page here is made up; the byline is laid out as in a real copy.
"""

import random
import re
import socket

import pytest
from lxml import html as lxml_html

import article2md_extract

URL = "https://news.example.com/2026/a-story"
COPY = "https://archive.is/20261129202200/https://news.example.com/2026/a-story"
AUTHOR_PAGE = "https://archive.is/o/AbCd1/https://news.example.com/staff/jane-doe/"
BYLINE = (
    "By [Jane Doe](https://news.example.com/staff/jane-doe/), "
    "a staff writer at A Made-Up Magazine"
)
PROSE = [
    f"The {nth} paragraph of a made-up story has enough words in it that an "
    "extractor which looks for prose takes it for article text and keeps it."
    for nth in ("first", "second", "third", "fourth")
]
WHITE_SPACE = " \t\n\r\f"


@pytest.fixture(autouse=True)
def forbid_test_network(monkeypatch):
    def blocked(*args, **kwargs):
        raise AssertionError("article tests must not make network calls")

    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)


def _body(inner, paragraph="div"):
    """The extractor's text for a page with `inner` in the middle of its prose.

    The prose stands in <div>s by default, as in a copy from the archive.
    """
    prose = [f"<{paragraph}>{words}</{paragraph}>" for words in PROSE]
    page = (
        '<!doctype html><html><head><meta charset="utf-8"><title>A Story</title>'
        "</head><body><article><h1>A Story</h1>\n"
        + "\n".join(prose[:2]) + f"\n{inner}\n" + "\n".join(prose[2:])
        + "</article></body></html>"
    ).encode("utf-8")
    result = article2md_extract._extract(page, COPY, URL, "text/html; charset=utf-8")
    assert result["status"] == "ok"
    return result["body"]


def _own_lines(body):
    """The lines of the text that are not the page's stock prose."""
    return [line for line in body.split("\n") if line and line not in PROSE]


COPY_BYLINE = (
    "<div>\n                <span>\n            <div><span>By</span> <span>\n"
    f'        <a href="{AUTHOR_PAGE}" rel="author" target="_blank">'
    "<span>Jane Doe</span></a>,\n"
    "          <span>a staff writer at A Made-Up Magazine</span>\n          \n"
    "      </span></div>\n\n              </span>\n          </div>"
)


def _parsed(fragment):
    return lxml_html.fromstring(f"<html><body>{fragment}</body></html>").body


def _markup(body):
    return (body.text or "") + "".join(
        lxml_html.tostring(child, encoding="unicode") for child in body
    )


def _settled(fragment):
    """A fragment's markup after the rule has run on it."""
    body = _parsed(fragment)
    article2md_extract._collapse_white_space(body)
    return _markup(body)


# What the result says

def test_a_byline_spread_over_indented_lines_comes_out_as_one_line():
    assert BYLINE in _body(COPY_BYLINE).split("\n")


def test_without_the_rule_the_extractor_keeps_the_page_s_line_breaks(monkeypatch):
    monkeypatch.setattr(article2md_extract, "_collapse_white_space", lambda tree: None)

    lines = _body(COPY_BYLINE).split("\n")

    assert "By " in lines
    assert "        [Jane Doe](https://news.example.com/staff/jane-doe/)," in lines
    assert "          a staff writer at A Made-Up Magazine" in lines


def test_no_line_of_the_text_opens_or_closes_with_a_space():
    lines = _body(COPY_BYLINE).split("\n")

    assert [line for line in lines if line != line.strip(" ")] == []


def test_a_non_breaking_space_stays_where_it_is():
    body = _body(
        "<div>The bill came to 2.1\u00a0million, or about 40\u00a0 per cent more "
        "than the  \u00a0estimate that the board was given in the spring.</div>"
    )

    assert "2.1\u00a0million" in body
    assert "40\u00a0 per cent" in body
    assert "than the \u00a0estimate" in body


def test_text_wrapped_in_the_page_s_source_is_one_line():
    body = _body(
        "<div>\n    The harbour master, who has held the post for nineteen years,\n"
        "    said the pontoons were past repair\n\t\tand would not last another "
        "winter.\n  </div>"
    )

    assert (
        "The harbour master, who has held the post for nineteen years, said the "
        "pontoons were past repair and would not last another winter."
    ) in body.split("\n")


def test_a_quotation_wrapped_in_the_page_s_source_is_one_line():
    body = _body(
        "<blockquote>\n   We cannot wait\n   another decade for this, and the "
        "grant will not be offered to the town a second time.\n</blockquote>"
    )

    assert (
        "> We cannot wait another decade for this, and the grant will not be "
        "offered to the town a second time."
    ) in body.split("\n")


def test_a_link_with_spaces_inside_and_outside_keeps_one_on_each_side():
    body = _body(
        '<div>Read the <a href="https://news.example.com/report"> full report '
        "</a> from the surveyors before the meeting of the board on Tuesday "
        "evening next week.</div>"
    )

    assert "Read the [full report](https://news.example.com/report) from the" in body


def test_code_keeps_its_indentation_and_its_spaces():
    body = _body("<pre>def f(x):\n    if x:\n        return 1\n    return   2\n</pre>")

    assert "def f(x):\n    if x:\n        return 1\n    return   2" in body


def test_lines_the_page_s_style_keeps_apart_stay_apart():
    verse = (
        "Roses are red and the sea is wide\n"
        "Violets are blue and the harbour is deep\n"
        "The ferry has gone with the evening tide"
    )

    kept = _body(f'<div style="color:red;white-space: pre-line">{verse}</div>')
    run_on = _body(f'<div style="color:red">{verse}</div>')

    assert verse in kept
    assert verse.replace("\n", " ") in run_on.split("\n")


def test_loose_text_before_a_block_stays_on_a_line_of_its_own():
    first = "The surveyors will report on the sea wall in the first week of next month."
    second = "The engineers have priced two schemes, and both cost more than the grant."
    third = "Nobody on the board could say where the rest of the money would be found."

    body = _body(
        f"<div>\n    {first}\n    <div>{second}</div>\n    {third}\n"
        f"    <div>The clerk said so twice, and then a third time for the record."
        "</div>\n</div>"
    )

    assert _own_lines(body) == [
        first, second, third,
        "The clerk said so twice, and then a third time for the record.",
    ]


def test_spans_shown_as_blocks_stay_on_lines_of_their_own():
    first = "The surveyors will report on the sea wall in the first week of next month."
    second = "The engineers have priced two schemes, and both cost more than the grant."

    blocks = _body(
        f'<div><span style="color:red;display:block">{first}</span>\n'
        f'<span style="display: flex">{second}</span></div>'
    )
    in_a_line = _body(
        f'<div><span style="color:red">{first}</span>\n'
        f'<span style="display:inline">{second}</span></div>'
    )

    assert _own_lines(blocks) == [first, second]
    assert _own_lines(in_a_line) == [f"{first} {second}"]


# The rule itself

@pytest.mark.parametrize("run", [
    "  ", "\t", "\n", "\n        ", " \n\t  \n ", "\r\n    ", "\f", " \t\r\n\f ",
])
def test_a_run_inside_a_text_becomes_one_space(run):
    assert _settled(f"<p>one{run}two<b>three{run}four</b>five{run}six</p>") == (
        "<p>one two<b>three four</b>five six</p>"
    )


@pytest.mark.parametrize("words", [
    "one\u00a0two", "one\u00a0\u00a0two", "one \u00a0 two", "one\u2009two",
    "one\u3000two", "one\u200btwo", "one\u2028two",
])
def test_only_html_s_white_space_counts(words):
    assert _settled(f"<p>{words}</p>") == f"<p>{words}</p>"


@pytest.mark.parametrize("tag", ["pre", "code", "textarea", "script", "style"])
def test_text_shown_as_written_keeps_its_spacing(tag):
    written = f"<{tag}>a  b\n    c\t\td\n</{tag}>"

    assert _settled(f"<div>one  two{written}three  four</div>") == (
        f"<div>one two{written}three four</div>"
    )


def test_markup_inside_code_is_left_alone():
    written = "<pre>a  <span>b\n    c</span>  d\n  <b> e </b>  f</pre>"

    assert _settled(written) == written


@pytest.mark.parametrize("style", [
    "white-space:pre", "white-space: pre-wrap", "white-space:pre-line",
    "white-space:break-spaces", "color:red;white-space:pre-wrap;margin:0",
    "color:red; WHITE-SPACE : PRE-LINE",
])
def test_text_styled_to_keep_its_spacing_keeps_it(style):
    written = f'<div style="{style}">a  b\n    c <span> d  </span>  e</div>'

    assert _settled(written) == written


@pytest.mark.parametrize("style", [
    "white-space:normal", "white-space: nowrap", "color:red",
    "text-white-space:pre", "white-space:pre;color:red;white-space:normal", "",
])
def test_any_other_style_does_not(style):
    assert _settled(f'<div style="{style}">a  b\n    c</div>') == (
        f'<div style="{style}">a b c</div>'
    )


def test_kept_spacing_ends_with_its_element_and_with_a_style_that_ends_it():
    assert _settled(
        '<div><div style="white-space:pre-wrap">a  b<span>  c  </span>'
        '<span style="white-space:normal">d  e<i>f  g</i></span>  h</div>i  j'
        "<pre>k  l</pre>m  n</div>"
    ) == (
        '<div><div style="white-space:pre-wrap">a  b<span>  c  </span>'
        '<span style="white-space:normal">d e<i>f g</i></span>  h</div>i j'
        "<pre>k  l</pre>m n</div>"
    )


@pytest.mark.parametrize("written, settled", [
    # the second piece lies deeper
    ("<p>one <b> two</b></p>", "<p>one <b>two</b></p>"),
    ("<p>one <a><b>\n   two</b></a></p>", "<p>one <a><b>two</b></a></p>"),
    # the first piece lies deeper
    ("<p><b>one </b> two</p>", "<p><b>one</b> two</p>"),
    ("<p><a><b>one\n  </b></a>\n  two</p>", "<p><a><b>one</b></a> two</p>"),
    # both
    ("<p>one <b> two </b> three</p>", "<p>one <b>two</b> three</p>"),
    # the two pieces lie in the same element
    ("<p>one <b></b> two</p>", "<p>one <b></b>two</p>"),
    ("<p>one <!-- note --> two</p>", "<p>one <!-- note -->two</p>"),
    ("<p>one <b> </b> two</p>", "<p>one <b></b>two</p>"),
    # one side brings no space
    ("<p>one<b> two</b> three</p>", "<p>one<b> two</b> three</p>"),
    ("<p>one <b>two </b>three</p>", "<p>one <b>two </b>three</p>"),
])
def test_two_spaces_that_meet_across_a_tag_in_the_line_become_one(written, settled):
    assert _settled(written) == settled


def test_two_pieces_side_by_side_keep_both_spaces():
    written = "<p><i>one </i><b> two</b></p>"

    assert _settled(written) == written


@pytest.mark.parametrize("written", [
    '<p>one <img src="/a.jpg"> two</p>',
    "<p>one <br> two</p>",
    "<p>one <button> two </button> three</p>",
    "<div>one <div> two </div> three</div>",
    '<p>one <span style="display:block"> two </span> three</p>',
    '<p>one <a style="color:red;display:inline-block"> two </a> three</p>',
    '<p>one <span style="display:none"> two </span> three</p>',
])
def test_next_to_any_other_tag_both_spaces_stay(written):
    assert _settled(written) == written


@pytest.mark.parametrize("style", [
    "display:inline", "color:red; Display : INLINE", "display:block;display:inline",
])
def test_a_tag_styled_to_run_on_in_the_line_is_one_that_does(style):
    assert _settled(f'<p>one <span style="{style}"> two </span> three</p>') == (
        f'<p>one <span style="{style}">two</span> three</p>'
    )


@pytest.mark.parametrize("written, settled", [
    # around a block inside loose text
    (
        "<div>\n    one\n    <div>two</div>\n    three\n  </div>",
        "<div>\none\n<div>two</div>\nthree\n</div>",
    ),
    # between two blocks
    ("<div>one</div>\n\n      <div>two</div>", "<div>one</div>\n<div>two</div>"),
    # a run without a line break stays a space
    ("<div>one </div> <div>\ttwo</div>", "<div>one </div> <div> two</div>"),
    # the run before a block is split over a tag in the line
    (
        "<div>one <span>\n   </span><div>two</div></div>",
        "<div>one\n<span></span><div>two</div></div>",
    ),
    # the run after a block is split the same way
    (
        "<div><div>one</div>\n  <span>\n   two</span></div>",
        "<div><div>one</div>\n<span>\ntwo</span></div>",
    ),
    # a line break in the middle of the line is a space all the same
    (
        "<div><div>one</div><span>two\n   three</span>\n   four</div>",
        "<div><div>one</div><span>two three</span> four</div>",
    ),
])
def test_at_the_edge_of_a_line_a_line_break_stays_one(written, settled):
    assert _settled(written) == settled


def _words(tree):
    return [word for word in re.split(f"[{WHITE_SPACE}]+", tree.text_content()) if word]


def _made_up_fragments():
    """Nested tags with every kind of spacing between the words, 400 ways."""
    draw = random.Random(20261214)
    spacings = ["", " ", "  ", "\n    "]
    tags = ["span", "b", "a", "em", "button", "div", "i"]
    for _ in range(400):
        gap = [draw.choice(spacings) for _ in range(11)]
        first, second, third = (draw.choice(tags) for _ in range(3))
        empty = draw.choice(["", "<span></span>", "<!-- note -->", "<br>", "<span> </span>"])
        yield (
            f"<div>{gap[0]}one{gap[1]}<{first}>{gap[2]}two{gap[3]}"
            f"<{second}>{gap[4]}three{gap[5]}</{second}>{gap[6]}{empty}{gap[7]}"
            f"<{third}>{gap[8]}four</{third}>{gap[9]}five</{first}>{gap[10]}six</div>"
        )


def test_the_words_stay_apart_whatever_is_taken_out_afterwards():
    """The extractor removes elements after the rule has run. The words left
    must be the ones that would have been left without the rule."""
    for fragment in _made_up_fragments():
        elements = len(list(_parsed(fragment).iter()))
        for removed in [None, *range(1, elements)]:
            plain, settled = _parsed(fragment), _parsed(fragment)
            article2md_extract._collapse_white_space(settled)
            if removed is not None:
                for tree in (plain, settled):
                    list(tree.iter())[removed].drop_tree()
            assert _words(settled) == _words(plain), (fragment, removed)


def test_the_made_up_fragments_do_bring_spaces_together():
    """So that the test above has something to catch."""
    changed = sum(
        _settled(fragment) != fragment for fragment in _made_up_fragments()
    )

    assert changed > 300
