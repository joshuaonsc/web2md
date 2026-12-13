"""A list of links headed "Related" that closes the text is left out.

Some publishers put links to their other stories at the end of the article's
own markup, where the extractor keeps them. Every page here is made up; the
markup follows a real copy's.
"""

import socket

import pytest

import article2md_extract

URL = "https://news.example.com/2026/a-story"
COPY = "https://archive.is/20261129202200/https://news.example.com/2026/a-story"
FIRST, SECOND, LAST = (
    f"The {nth} paragraph of a made-up story has enough words in it that an "
    "extractor which looks for prose takes it for article text and keeps it."
    for nth in ("first", "second", "last")
)


@pytest.fixture(autouse=True)
def forbid_test_network(monkeypatch):
    def blocked(*args, **kwargs):
        raise AssertionError("article tests must not make network calls")

    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)


def _related_box(heading="Related"):
    # Laid out as in the copy. The extractor keeps a list of links like this
    # one when its words run past about a hundred characters, as three real
    # headlines do; a shorter list it drops by itself.
    items = "".join(
        "\n        <li>\n          <span>\n            "
        '<svg viewBox="0 0 7 12"><path d="M0 0h7"></path></svg>\n          </span>\n'
        f'          <a href="https://archive.is/o/AbCd1/https://news.example.com/2026/{slug}">'
        f"\n            <span>\n              {words}\n            </span>\n          </a>"
        "\n        </li>"
        for slug, words in (
            ("other-one", "Another Story About Something Else Entirely"),
            ("other-two", "‘A Quoted Headline on Another Matter of Note’"),
            ("other-three", "A Third Story With <em>Emphasis in the Title</em>?"),
        )
    )
    return (
        f"<section>\n  <div>\n    <h2>{heading}</h2>\n  </div>\n    <ul>{items}\n    </ul>"
        '\n      <a href="https://archive.is/o/AbCd1/https://news.example.com/tags/stories">'
        "\n        <span>See All</span>\n      </a>\n</section>"
    )


def _body(tail):
    page = (
        '<!doctype html><html><head><meta charset="utf-8"><title>A Story</title>'
        "</head><body><section><article><header><h1>A Story</h1></header>"
        f"<div><p>{FIRST}</p><p>{SECOND}</p><p>{LAST}</p>{tail}</div>"
        "</article></section></body></html>"
    ).encode("utf-8")
    result = article2md_extract._extract(page, COPY, URL, "text/html; charset=utf-8")
    assert result["status"] == "ok"
    return result["body"]


def test_a_closing_related_list_is_left_out_of_the_text():
    body = _body(_related_box())

    assert body.endswith(LAST)
    for words in ("Related", "Another Story", "Quoted Headline", "Third Story",
                  "See All", "other-one"):
        assert words not in body


def test_a_list_under_another_heading_stays():
    body = _body(_related_box("More From This Site"))

    assert "## More From This Site" in body
    assert (
        "[Another Story About Something Else Entirely]"
        "(https://news.example.com/2026/other-one)"
    ) in body
    assert body.endswith("[See All](https://news.example.com/tags/stories)")


CLOSING_LIST = (
    "## Related\n"
    "- \n"
    "                 [Another Story](https://news.example.com/2026/other-one)\n"
    "- \n"
    "                 [A Story With *Emphasis*?](https://news.example.com/2026/other-two)\n"
    "[See All](https://news.example.com/tags/stories)"
)


@pytest.mark.parametrize("tail", [
    CLOSING_LIST,
    CLOSING_LIST + "\n\n",
    "**Related**\n\n- [Another Story](https://news.example.com/a)",
    "Related:\n\n- [Another Story](https://news.example.com/a)",
    "### RELATED\n\n1. [Another Story](https://news.example.com/a)\n"
    "2. [A Second Story](https://news.example.com/b)",
    "## Related\n\n[Another Story](https://news.example.com/a) | "
    "[A Second Story](https://news.example.com/b)",
    "## Related\n\n- [image: A picture of a pier \\[detail\\]]"
    "(https://archive.is/AbCd1/0123.jpg) [Another Story](https://news.example.com/a)",
    "## Related\n\n- [A Disambiguated Story](https://en.example.org/wiki/Story_(2026))",
], ids=["as-extracted", "blank-lines-after", "bold", "colon", "numbered",
        "one-line", "pictures", "brackets-in-address"])
def test_the_closing_list_goes(tail):
    body = f"{FIRST}\n\n{LAST}\n\n{tail}"

    assert article2md_extract._drop_closing_related_links(body) == f"{FIRST}\n\n{LAST}"


@pytest.mark.parametrize("body", [
    f"{FIRST}\n\n## Related Stories\n\n- [Another Story](https://news.example.com/a)",
    f"{FIRST}\n\n## Related\n\n- [Another Story](https://news.example.com/a), "
    "a story about something else",
    f"{FIRST}\n\n## Related\n\n- [Another Story](https://news.example.com/a)\n\n"
    "Tags: stories",
    f"{FIRST}\n\n## Related\n\nA paragraph after the heading.\n\n{LAST}",
    f"{FIRST}\n\n## Related",
    f"{FIRST}\n\n[Another Story](https://news.example.com/a)\n"
    "[A Second Story](https://news.example.com/b)",
    "## Related\n\n- [Another Story](https://news.example.com/a)",
], ids=["other-heading", "words-beside-a-link", "words-after-the-list",
        "text-after-the-heading", "heading-alone", "no-heading",
        "nothing-above"])
def test_anything_else_stays(body):
    assert article2md_extract._drop_closing_related_links(body) == body
