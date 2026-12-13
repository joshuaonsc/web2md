"""The publication date printed with the headline, when the metadata has none.

An archive.is copy keeps the article's markup and drops the publisher's
metadata tags and scripts; what it adds describes the copy. The date printed
under the headline survives in a <time> tag. Every page here is made up; the
layout follows two real copies.
"""

import socket

import pytest

import article2md_extract

lxml_html = pytest.importorskip("lxml.html")

URL = "https://news.example.com/2026/a-story"
COPY = "https://archive.is/20261108164843/https://news.example.com/2026/a-story"
SAVED = "2026-11-08T16:48:43Z"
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


def _copy(byline_time, *, rail=True, copy=COPY):
    """A page laid out as an archive.is copy of an article."""
    rail_markup = (
        "<aside><a href=\"https://archive.is/o/AbCd1/https://news.example.com/2026/other\">"
        '<div><div><time datetime="2026-11-08T05:00:16.077-05:00">5:00 a.m.</time>'
        "</div><div>Another story on the site</div></div></a></aside>"
        if rail else ""
    )
    return (
        '<!doctype html><html><head><meta charset="utf-8">'
        f'<meta property="article:published_time" content="{SAVED}">'
        f'<meta itemprop="dateCreated" content="{SAVED}">'
        "<title>A Story</title></head><body>"
        f'<center><div><table><tr><td><time itemprop="pubdate" datetime="{SAVED}">'
        "8 Nov 2026 16:48:43 UTC</time></td></tr></table></div></center>"
        '<div class="html1"><div class="html"><div class="body">'
        "<section><section><article><header><div><div><h1>A Story</h1>"
        "<h2>A standfirst for the story.</h2><div><span>By</span> "
        '<a href="https://archive.is/o/AbCd1/https://news.example.com/author/a-writer/">'
        "A Writer</a></div></div>"
        f"<div><div>{byline_time}</div></div></div></header>"
        f"<section><div><div>{FIRST}</div><div>{SECOND}</div></div></section>"
        f"</article></section>{rail_markup}</section></div></div></div></body></html>"
    ).encode("utf-8")


BYLINE = (
    '<time datetime="2025-10-10T07:00:27.255-04:00"><span>Oct. 10, 2025</span></time>'
)


def test_a_copy_s_date_comes_from_the_time_under_the_headline():
    result = article2md_extract._extract(
        _copy(BYLINE), COPY, URL, "text/html; charset=utf-8"
    )

    assert result["status"] == "ok"
    assert result["metadata_verified"] is True
    assert result["metadata"]["published"] == "2025-10-10"
    assert result["copy_date"] == "2026-11-08 16:48:43 UTC"


def test_without_a_time_under_the_headline_there_is_no_date():
    # The copy's own time and the rail's are all the page has.
    result = article2md_extract._extract(
        _copy("<span>Oct. 10, 2025</span>"), COPY, URL, "text/html; charset=utf-8"
    )

    assert result["status"] == "ok"
    assert result["metadata"]["published"] is None


def test_details_not_tied_to_the_article_carry_no_date():
    other_copy = "https://archive.is/AbCd1"
    result = article2md_extract._extract(
        _copy(BYLINE, copy=other_copy), other_copy, URL, "text/html; charset=utf-8"
    )

    assert result["metadata_verified"] is False
    assert result["metadata"]["published"] is None


def _published(article, *, head="", before=""):
    tree = lxml_html.fromstring(
        f"<html><head>{head}</head><body>{before}{article}</body></html>"
    )
    return article2md_extract._article_published_date(tree, COPY, URL)


def _time(value, words="Oct. 10, 2025"):
    return f'<time datetime="{value}">{words}</time>'


def _article(top, rest=""):
    return f"<article><header>{top}<h1>A Story</h1></header><p>{FIRST}</p>{rest}</article>"


@pytest.mark.parametrize("article, published", [
    (_article(_time("2025-10-10T07:00:27-04:00")), "2025-10-10"),
    (_article("", _time("2025-10-10")), "2025-10-10"),
    (_article(f"<aside>{_time('2026-11-01')}</aside>{_time('2025-10-10')}"),
     "2025-10-10"),
    (_article(f"<nav>{_time('2026-11-01')}</nav>{_time('2025-10-10')}"),
     "2025-10-10"),
    (_article(f"<figure>{_time('2026-11-01')}</figure>{_time('2025-10-10')}"),
     "2025-10-10"),
    (_article(f"<blockquote>{_time('2026-11-01')}</blockquote>{_time('2025-10-10')}"),
     "2025-10-10"),
    (_article(f"<article>{_time('2026-11-01')}</article>{_time('2025-10-10')}"),
     "2025-10-10"),
    (_article(f'<a href="https://news.example.com/2026/other">{_time("2026-11-01")}'
              f"</a>{_time('2025-10-10')}"), "2025-10-10"),
    (_article(f'<a href="{URL}/">{_time("2025-10-10")}</a>'), "2025-10-10"),
    (_article(f'<a href="https://archive.is/AbCd1">{_time("2025-10-10")}</a>'), None),
    (_article(f"<span>Updated</span> {_time('2025-10-12')} "
              f"<span>Published</span> {_time('2025-10-10')}"), "2025-10-10"),
    (_article(f"Last modified: {_time('2025-10-12')}"), None),
    (_article(_time("2025-10-12", "Updated Oct. 12, 2025")), None),
    (_article(f"{_time(SAVED)}{_time('2025-10-10')}"), "2025-10-10"),
    (_article(f"{_time('PT4M', '4 min read')}{_time('2025-10-10')}"), "2025-10-10"),
    (_article(_time("")), None),
    ("<article><p>A Story</p>" + _time("2025-10-10") + "</article>", None),
], ids=["in-the-header", "below-the-text", "after-a-sidebar", "after-a-menu",
        "after-a-picture", "after-a-quoted-post", "after-a-story-card",
        "after-a-link-to-another-page", "in-a-link-to-the-article",
        "in-a-link-elsewhere", "after-an-update", "an-update-only",
        "an-update-in-its-words", "after-the-copy-s-time", "after-a-duration",
        "no-datetime", "no-headline"])
def test_the_first_time_in_the_headline_s_article_counts(article, published):
    assert _published(article) == published


def test_a_time_elsewhere_on_the_page_does_not_count():
    # A site's header can show the day of the visit.
    masthead = '<div><div><time datetime="2026-11-08">Sunday, November 8</time></div></div>'
    assert _published(_article(""), before=masthead) is None
    assert _published(_article(_time("2025-10-10")), before=masthead) == "2025-10-10"


def test_a_link_to_the_address_asked_for_is_the_article_s_own():
    # The copy's address need not carry the article's: here the page's
    # canonical link ties the details to it.
    short_copy = "https://archive.is/AbCd1"
    page = (
        '<!doctype html><html><head><meta charset="utf-8"><title>A Story</title>'
        f'<link rel="canonical" href="{URL}"></head><body>'
        + _article(f'<a href="{URL}">{_time("2025-10-10")}</a>', f"<p>{SECOND}</p>")
        + "</body></html>"
    ).encode("utf-8")

    result = article2md_extract._extract(page, short_copy, URL, "text/html; charset=utf-8")

    assert result["metadata_verified"] is True
    assert result["metadata"]["published"] == "2025-10-10"


def test_a_headline_outside_the_article_gives_no_date():
    assert _published(
        f"<article><p>{FIRST}</p>{_time('2025-10-10')}</article>",
        before="<header><h1>A Story</h1></header>",
    ) is None


def test_only_the_article_that_holds_the_headline_counts():
    card = f"<article><h2>Another Story</h2>{_time('2026-11-01')}</article>"
    assert _published(
        _article(_time("2025-10-10")), before=card
    ) == "2025-10-10"
    assert _published(
        f"<article><p>{FIRST}</p></article>", before=card
    ) is None


def test_the_article_s_metadata_wins_over_the_printed_date():
    head = '<meta property="article:published_time" content="2026-01-02T09:00:00Z">'
    assert _published(_article(_time("2025-10-10")), head=head) == "2026-01-02"


def test_metadata_that_only_holds_the_copy_s_time_leaves_the_printed_date():
    head = f'<meta property="article:published_time" content="{SAVED}">'
    assert _published(_article(_time("2025-10-10")), head=head) == "2025-10-10"
