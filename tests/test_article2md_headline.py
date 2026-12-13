"""The page's headline is not repeated under the title that heads the result.

Every page here is made up. The headline goes only when the title is tied to
the article, because only then does the result's header show it.
"""

import socket

import pytest

pytest.importorskip("trafilatura")

import article2md_extract  # noqa: E402

URL = "https://news.example.com/2026/a-story"
COPY = "https://archive.ph/20261208221930/https://news.example.com/2026/a-story"
FIRST, SECOND = (
    f"The {nth} paragraph of a made-up story has enough words in it that an "
    "extractor which looks for prose takes it for article text and keeps it."
    for nth in ("first", "second")
)


@pytest.fixture(autouse=True)
def forbid_test_network(monkeypatch):
    def blocked(*args, **kwargs):
        raise AssertionError("article tests must not make network calls")

    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)


def _result(top, *, canonical=True, copy=COPY):
    link = f'<link rel="canonical" href="{URL}">' if canonical else ""
    page = (
        '<!doctype html><html><head><meta charset="utf-8">'
        f"<title>A Story Title</title>{link}</head><body><article>{top}"
        f"<p>{FIRST}</p><p>{SECOND}</p></article></body></html>"
    ).encode("utf-8")
    result = article2md_extract._extract(page, copy, URL, "text/html; charset=utf-8")
    assert result["status"] == "ok"
    return result


@pytest.mark.parametrize("top, kept", [
    ("<h1>A Story Title</h1>", []),
    ("<h2>A Story Title</h2>", []),
    ('<p class="headline">A Story Title</p>', []),
    ("<div>Relationships</div><h1>A Story Title</h1>", ["Relationships"]),
    (
        "<div>Relationships</div><h1>A Story Title</h1>"
        "<p>A short standfirst under the headline.</p>",
        ["Relationships", "A short standfirst under the headline."],
    ),
], ids=["heading", "second-level-heading", "paragraph", "section-name-above",
        "section-name-and-standfirst"])
def test_the_headline_is_not_repeated_under_the_title(top, kept):
    result = _result(top)
    assert result["metadata"]["title"] == "A Story Title"
    assert result["body"].split("\n\n")[:len(kept) + 1] == kept + [FIRST]


def test_the_headline_stays_when_the_title_is_not_tied_to_the_article():
    # No canonical address, and a copy address that does not carry the
    # article's: the header will read "Untitled article".
    result = _result(
        "<h1>A Story Title</h1>", canonical=False, copy="https://archive.ph/abc123"
    )
    assert result["metadata_verified"] is False
    assert result["body"].split("\n\n")[:2] == ["# A Story Title", FIRST]


@pytest.mark.parametrize("body, title, expected", [
    ("# A Story's Title - Part Two\n\nText.", "A Story’s Title — Part Two",
     "Text."),
    ("## **A Story Title**\n\nText.", "A Story Title", "Text."),
    ("Relationships\n\n# A Story Title\n\nText.", "A Story Title",
     "Relationships\n\nText."),
    ("# Another Headline\n\nText.", "A Story Title", "# Another Headline\n\nText."),
    ("# A Story Title", "A Story Title", "# A Story Title"),
    ("One\n\nTwo\n\nThree\n\n# A Story Title\n\nText.", "A Story Title",
     "One\n\nTwo\n\nThree\n\n# A Story Title\n\nText."),
    ("# A Story Title\n\nText.", None, "# A Story Title\n\nText."),
], ids=["quotes-and-dashes", "emphasis", "below-a-section-name", "another-headline",
        "nothing-else", "below-the-third-block", "no-title"])
def test_which_opening_block_counts_as_the_headline(body, title, expected):
    assert article2md_extract._drop_repeated_headline(body, title) == expected
