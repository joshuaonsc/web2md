"""A check page or a block page is reported as what it is, never as the article.

Every page here is made up. archive.is can answer with a page that asks for a
human check, and a copy it saved can itself be one, kept without the check's
scripts and forms. Either way the call fails as a human-check page. A page
saying the visitor was blocked fails as an error page. Only the phrases the
tool looks for are those pages' own words.
"""

import socket

import pytest
from lxml import html as lxml_html

import article2md
import article2md_extract

URL = "https://news.example.com/2026/a-story"
COPY = "https://archive.ph/20260829231657/https://news.example.com/2026/a-story"
MESSAGE = "archive.is returned a human-check page instead of an article copy"
BLOCKED = (
    "archive.is returned an error page instead of an article copy: "
    "a page saying access was blocked"
)
# The archive's own bar above a saved page.
BANNER = (
    '<div id="HEADER"><a href="https://archive.ph/">archive.today</a> webpage '
    f'capture | Saved from <a href="{URL}">{URL}</a> | 29 Aug 2026 23:16:57 UTC '
    "| All snapshots from host news.example.com | Webpage | Screenshot | share "
    "| download .zip | report bug or abuse</div>"
)


@pytest.fixture(autouse=True)
def forbid_test_network(monkeypatch):
    def blocked(*args, **kwargs):
        raise AssertionError("article tests must not make network calls")

    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)


def _page(title, content, banner=BANNER):
    return (
        '<!doctype html><html><head><meta charset="utf-8">'
        f"<title>{title}</title></head><body>{banner}"
        f'<div id="CONTENT">{content}</div></body></html>'
    ).encode("utf-8")


def _verdict(page):
    tree = article2md_extract._parse_html_tree(
        page, "text/html; charset=utf-8", lxml_html
    )
    return article2md_extract._archive_error(*article2md_extract._page_signals(tree))


CAPTCHA = (
    "<h1>One more step</h1>"
    "<h2>Please complete the security check to access news.example.com</h2>"
    "<h2>Why do I have to complete a CAPTCHA?</h2>"
    "<p>Completing the CAPTCHA proves you are a human and lets you in.</p>"
    "<h2>What can I do to prevent this in the future?</h2>"
    "<p>Scan your device for malware.</p>"
)
SAVED_CHECK_PAGES = {
    "captcha-page": _page("Attention Required! | Cloudflare", CAPTCHA),
    "captcha-page-titled-by-its-heading": _page("One more step", CAPTCHA),
    "connection-check": _page(
        "Just a moment...",
        "<h1>news.example.com</h1>"
        "<h2>Checking if the site connection is secure</h2>"
        "<p>Enable JavaScript and cookies to continue</p>"
        "<p>news.example.com needs to review the security of your connection "
        "before proceeding.</p>",
    ),
    "verify-you-are-human": _page(
        "Just a moment...",
        "<h1>news.example.com</h1>"
        "<p>Verify you are human by ticking the box.</p>"
        "<p>Verifying you are human. This may take a few seconds.</p>",
    ),
    "browser-check": _page(
        "Just a moment...",
        "<h1>Checking your browser before accessing news.example.com</h1>"
        "<p>This takes a few seconds.</p><p>DDoS protection by Cloudflare</p>",
    ),
}


@pytest.mark.parametrize(
    "page", SAVED_CHECK_PAGES.values(), ids=SAVED_CHECK_PAGES.keys()
)
def test_a_saved_check_page_is_reported_as_one(page):
    assert article2md_extract._extract(page, COPY, URL, "text/html; charset=utf-8") == {
        "status": "human_check", "error": MESSAGE,
    }


def test_a_check_page_with_its_markup_needs_one_phrase():
    page = _page(
        "archive.ph",
        '<form id="challenge-form"><p>Please complete the security check to '
        "access archive.ph</p></form>",
        banner="",
    )

    assert _verdict(page) == ("human_check", MESSAGE)


@pytest.mark.parametrize("content", [
    "<h1>One more step toward a cure</h1><p>What can I do to prevent this in "
    "the future? A made-up doctor answers.</p>",
    "<p>The bank's page asked customers to complete the security check.</p>",
], ids=["question-in-an-article", "phrase-in-an-article"])
def test_one_phrase_on_a_page_without_check_markup_is_not_enough(content):
    assert _verdict(_page("A Story", content)) == (None, None)


def test_a_long_article_that_quotes_the_wording_comes_through():
    pytest.importorskip("trafilatura")
    paragraph = (
        "<p>This made-up paragraph adds enough ordinary words to the story "
        "that the page runs far past the length of any check page.</p>"
    )
    page = _page(
        "Why sites ask readers to prove they are human",
        "<article><h1>Why sites ask readers to prove they are human</h1>"
        "<p>The page read: \"Please complete the security check to access the "
        "site.\" Under it: \"Why do I have to complete a CAPTCHA?\"</p>"
        + paragraph * 40 + "</article>",
    )

    result = article2md_extract._extract(page, COPY, URL, "text/html; charset=utf-8")

    assert result["status"] == "ok"
    assert "Why do I have to complete a CAPTCHA?" in result["body"]


def test_check_markup_and_one_phrase_on_a_long_page_are_not_enough():
    """An article can be about such checks: its headline asks the question, and
    a form on the page can carry the word "challenge"."""
    pytest.importorskip("trafilatura")
    paragraph = (
        "<p>This made-up paragraph adds enough ordinary words to the story "
        "that the page runs far past the length of any check page.</p>"
    )
    page = _page(
        "Are you a robot? Probably not",
        "<article><h1>Are you a robot? Probably not</h1>" + paragraph * 40
        + '<form id="reader-challenge"><input name="answer"></form></article>',
    )

    result = article2md_extract._extract(page, COPY, URL, "text/html; charset=utf-8")

    assert result["status"] == "ok"
    assert "runs far past the length" in result["body"]


@pytest.mark.parametrize("address", [
    "https://archive.ph/o/AbCd1/https://news.example.com/2026/the-challenge-ahead",
    "https://news.example.com/2026/captcha-fatigue",
], ids=["challenge", "captcha"])
def test_a_link_s_address_is_not_check_markup(address):
    page = _page(
        "Are you a robot? Probably not",
        "<h1>Are you a robot? Probably not</h1><p>A short made-up story. "
        f'<a href="{address}">An earlier story</a> has more.</p>',
    )

    assert _verdict(page) == (None, None)


def test_the_same_word_in_a_form_is_check_markup():
    page = _page(
        "Are you a robot? Probably not",
        "<h1>Are you a robot? Probably not</h1>"
        '<form id="challenge-form" action="/the-challenge"></form>',
    )

    assert _verdict(page) == ("human_check", MESSAGE)


# A copy the archive made of a publisher's bot check: the page's title is the
# publisher's host, and its one line is the check's own.
BOT_CHECK = (
    '<!doctype html><html><head><meta charset="utf-8"><title>news.example.com'
    "</title></head><body><div><h2>news.example.com</h2>archived 14 Dec 2026 "
    f'02:37:01 UTC</div><center>{BANNER}<div id="DIVSHARE">Reddit VKontakte '
    "Twitter Pinboard Livejournal short link long link markdown html code wiki "
    'code</div><div id="SOLID"><div id="CONTENT"><div><p id="cmsg">Please '
    "enable JS and disable any ad blocker</p></div><div>0% 10% 20% 30% 40% 50% "
    "60% 70% 80% 90% 100%</div></div></div></center></body></html>"
).encode("utf-8")


def test_a_saved_bot_check_is_reported_as_a_check_page():
    assert article2md_extract._extract(
        BOT_CHECK, COPY, URL, "text/html; charset=utf-8"
    ) == {"status": "human_check", "error": MESSAGE}


def test_a_long_article_that_quotes_the_bot_check_comes_through():
    pytest.importorskip("trafilatura")
    paragraph = (
        "<p>This made-up paragraph adds enough ordinary words to the story "
        "that the page runs far past the length of any check page.</p>"
    )
    page = _page(
        "What a blocked reader sees",
        "<article><h1>What a blocked reader sees</h1><p>The page said only: "
        '"Please enable JS and disable any ad blocker."</p>' + paragraph * 40
        + "</article>",
    )

    result = article2md_extract._extract(page, COPY, URL, "text/html; charset=utf-8")

    assert result["status"] == "ok"
    assert "Please enable JS and disable any ad blocker" in result["body"]


def test_the_call_fails_with_the_human_check_reason():
    with pytest.raises(article2md.Article2MdError, match="human-check page"):
        article2md._extract_archive_content(
            SAVED_CHECK_PAGES["captcha-page"], COPY, URL
        )


RESTRICTED = "Access denied | news.example.com used Cloudflare to restrict access"
SAVED_BLOCK_PAGES = {
    "blocked-page": _page(
        "Attention Required! | Cloudflare",
        "<h1>Sorry, you have been blocked</h1>"
        "<h2>You are unable to access news.example.com</h2>"
        "<h2>Why have I been blocked?</h2>"
        "<p>This website is using a security service to protect itself from "
        "online attacks.</p>"
        "<h2>What can I do to resolve this?</h2>"
        "<p>Write to the site's owner.</p>",
    ),
    "access-denied": _page(
        RESTRICTED,
        "<h1>Error 1020</h1><h2>Access denied</h2><h2>What happened?</h2>"
        "<p>This website is using a security service to protect itself from "
        "online attacks.</p>",
    ),
    "rate-limited": _page(
        RESTRICTED,
        "<h1>Error 1015</h1><h2>You are being rate limited</h2>"
        "<p>The owner of this website (news.example.com) has banned you "
        "temporarily from accessing this website.</p>",
    ),
    "address-banned": _page(
        RESTRICTED,
        "<h1>Error 1006</h1><h2>Access denied</h2>"
        "<p>The owner of this website (news.example.com) has banned your IP "
        "address (192.0.2.1).</p>",
    ),
}


@pytest.mark.parametrize(
    "page", SAVED_BLOCK_PAGES.values(), ids=SAVED_BLOCK_PAGES.keys()
)
def test_a_saved_block_page_is_reported_as_an_error_page(page):
    assert article2md_extract._extract(page, COPY, URL, "text/html; charset=utf-8") == {
        "status": "error_page", "error": BLOCKED,
    }


def test_one_block_phrase_is_not_enough():
    page = _page(
        "A Story",
        "<h1>Why have I been blocked?</h1><p>A made-up columnist answers a "
        "reader who was blocked by a friend.</p>",
    )

    assert _verdict(page) == (None, None)


def test_a_long_article_that_quotes_a_block_page_comes_through():
    pytest.importorskip("trafilatura")
    paragraph = (
        "<p>This made-up paragraph adds enough ordinary words to the story "
        "that the page runs far past the length of any block page.</p>"
    )
    page = _page(
        "What a blocked reader sees",
        "<article><h1>What a blocked reader sees</h1>"
        "<p>The page said \"Sorry, you have been blocked\" and asked \"Why have "
        "I been blocked?\"</p>" + paragraph * 40 + "</article>",
    )

    result = article2md_extract._extract(page, COPY, URL, "text/html; charset=utf-8")

    assert result["status"] == "ok"
    assert "Why have I been blocked?" in result["body"]


def test_the_call_fails_with_the_error_page_reason():
    with pytest.raises(article2md.Article2MdError, match="error page"):
        article2md._extract_archive_content(
            SAVED_BLOCK_PAGES["blocked-page"], COPY, URL
        )


@pytest.mark.parametrize("phrases", [
    article2md_extract._HUMAN_CHECK_PHRASES,
    article2md_extract._BLOCK_PAGE_PHRASES,
    article2md_extract._BOT_CHECK_PHRASES,
], ids=["check-pages", "block-pages", "bot-checks"])
def test_the_phrases_are_lower_case_and_none_holds_another(phrases):
    assert all(phrase == phrase.lower() for phrase in phrases)
    assert not [
        (inner, outer)
        for inner in phrases for outer in phrases
        if inner != outer and inner in outer
    ]


def test_the_lists_share_no_phrase():
    lists = (
        article2md_extract._HUMAN_CHECK_PHRASES,
        article2md_extract._BLOCK_PAGE_PHRASES,
        article2md_extract._BOT_CHECK_PHRASES,
    )

    assert len(set().union(*lists)) == sum(map(len, lists))


def test_the_title_both_cloudflare_pages_share_counts_for_neither():
    # Cloudflare's check page and its block page have the same title, so the
    # title cannot tell them apart.
    assert "attention required! | cloudflare" not in (
        article2md_extract._HUMAN_CHECK_PHRASES
        + article2md_extract._BLOCK_PAGE_PHRASES
    )
