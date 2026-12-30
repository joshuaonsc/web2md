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


# --- the day on the publisher's own clock ------------------------------------ #

NYT = "https://www.nytimes.com/2026/12/13/business/a-story.html"
WSJ = "https://www.wsj.com/business/a-story-0a1b2c3d"
WAPO = "https://www.washingtonpost.com/business/2026/12/13/a-story/"
FT = "https://www.ft.com/content/01234567-89ab-cdef-0123-456789abcdef"


@pytest.mark.parametrize("address, stamp, day", [
    # New York is five hours behind UTC in winter and four in summer.
    (NYT, "2026-12-14T01:30:00Z", "2026-12-13"),
    (NYT, "2026-12-14T04:59:59.999Z", "2026-12-13"),
    (NYT, "2026-12-14T05:00:00Z", "2026-12-14"),
    (NYT, "2026-07-14T03:59:59Z", "2026-07-13"),
    (NYT, "2026-07-14T04:00:00Z", "2026-07-14"),
    (WSJ, "2026-12-14T01:30:00+00:00", "2026-12-13"),
    (WAPO, "2026-12-14T01:30:00.123Z", "2026-12-13"),
    # London is on UTC in winter and an hour ahead in summer.
    (FT, "2026-12-13T23:30:00Z", "2026-12-13"),
    (FT, "2026-07-13T22:59:59Z", "2026-07-13"),
    (FT, "2026-07-13T23:00:00Z", "2026-07-14"),
    # A publisher's other hosts are the same publisher.
    ("https://cooking.nytimes.com/a-recipe", "2026-12-14T01:30:00Z", "2026-12-13"),
    ("https://app.ft.com/content/a-story", "2026-07-13T23:00:00Z", "2026-07-14"),
    # A new year and a leap day are crossed like any other midnight.
    (NYT, "2027-01-01T00:15:00Z", "2026-12-31"),
    (NYT, "2028-03-01T02:00:00Z", "2028-02-29"),
])
def test_a_utc_stamp_gives_the_day_on_the_publisher_s_clock(address, stamp, day):
    assert article2md_extract._normalise_publication_date(stamp, address) == day


@pytest.mark.parametrize("stamp, day", [
    ("2026-12-13T20:30:00-05:00", "2026-12-13"),
    ("2026-07-13T23:59:59-04:00", "2026-07-13"),
    ("2026-12-14T00:10:00+01:00", "2026-12-14"),
    ("2026-12-14", "2026-12-14"),
    ("2026/12/14", "2026-12-14"),
    ("2026-12-14T01:30:00", "2026-12-14"),
])
def test_a_local_stamp_and_a_bare_date_keep_the_day_they_say(stamp, day):
    for address in (NYT, WSJ, WAPO, FT, URL, None):
        assert article2md_extract._normalise_publication_date(stamp, address) == day


@pytest.mark.parametrize("address", [
    URL, None, "", "https://notnytimes.com/a-story", "https://nytimes.com.example.com/a-story",
    "https://archive.is/20261214020000/" + NYT,
])
def test_a_stamp_from_any_other_site_keeps_its_utc_day(address):
    stamp = "2026-12-14T01:30:00Z"
    assert article2md_extract._normalise_publication_date(stamp, address) == "2026-12-14"


@pytest.mark.parametrize("form", ["Z", ".000Z", "+00:00"])
@pytest.mark.parametrize("address", [NYT, WSJ, WAPO, FT, URL])
def test_exact_midnight_in_utc_is_a_date_without_a_time(address, form):
    # A bare date is often written out this way. One second later is a time.
    for day in ("2026-12-14", "2026-07-14"):
        assert article2md_extract._normalise_publication_date(
            f"{day}T00:00:00{form}", address
        ) == day


@pytest.mark.parametrize("stamp, day", [
    ("2026-12-14T00:00:01Z", "2026-12-13"),
    ("2026-12-14T00:00:00.001Z", "2026-12-13"),
    ("2026-07-14T00:00:01+00:00", "2026-07-13"),
])
def test_a_moment_past_midnight_in_utc_is_still_the_evening_in_new_york(stamp, day):
    assert article2md_extract._normalise_publication_date(stamp, NYT) == day


def test_a_stamp_with_no_day_before_it_is_no_date():
    # The first day there is has no evening before it to move to.
    assert article2md_extract._normalise_publication_date("0001-01-01T00:00:01Z", NYT) is None


def _evening_page(address, head="", stamp=""):
    return (
        '<!doctype html><html><head><meta charset="utf-8"><title>A Story</title>'
        f'<link rel="canonical" href="{address}">{head}</head><body>'
        + _article(stamp, f"<p>{SECOND}</p>") + "</body></html>"
    ).encode("utf-8")


def _story_data(address, stamp):
    return (
        '<script type="application/ld+json">{"@type": "NewsArticle", '
        f'"url": "{address}", "datePublished": "{stamp}"}}</script>'
    )


@pytest.mark.parametrize("head, stamp", [
    ('<meta property="article:published_time" content="2026-12-14T01:30:00Z">', ""),
    (_story_data(NYT, "2026-12-14T01:30:00Z"), ""),
    ("", _time("2026-12-14T01:30:00Z", "Dec. 13, 2026")),
    ("", _time("2026-12-13T20:30:00-05:00", "Dec. 13, 2026")),
], ids=["metadata", "structured-data", "printed-in-utc", "printed-with-its-offset"])
@pytest.mark.parametrize("copy", [NYT, "https://archive.is/20261214020000/" + NYT],
                         ids=["publisher-page", "archive-copy"])
def test_an_evening_story_has_one_date_wherever_it_is_read(head, stamp, copy):
    # The date is the one in the story's address, from every source.
    result = article2md_extract._extract(
        _evening_page(NYT, head, stamp), copy, NYT, "text/html; charset=utf-8"
    )
    assert result["metadata_verified"] is True
    assert result["metadata"]["published"] == "2026-12-13"


def test_story_data_that_agrees_on_the_local_day_does_not_conflict():
    # The same evening written two ways, which are two days in UTC.
    head = (_story_data(NYT, "2026-12-14T01:30:00Z")
            + _story_data(NYT, "2026-12-13T20:30:00-05:00"))
    tree = lxml_html.fromstring(_evening_page(NYT, head))
    assert article2md_extract._article_published_date(tree, NYT, NYT) == "2026-12-13"

    head = _story_data(NYT, "2026-12-14T01:30:00Z") + _story_data(NYT, "2026-12-14")
    tree = lxml_html.fromstring(_evening_page(NYT, head))
    assert article2md_extract._article_published_date(tree, NYT, NYT) is None


def test_an_ft_article_s_stamp_is_read_on_london_s_clock():
    result = article2md_extract._extract(
        _evening_page(FT), FT, FT, "text/html; charset=utf-8",
        ft_metadata={"title": "A Story", "author": "A Writer",
                     "published": "2026-07-13T23:15:00.000Z"},
    )
    assert result["metadata"]["published"] == "2026-07-14"
