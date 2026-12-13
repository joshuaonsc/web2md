"""A page that asks for a human check is reported as one, never as the article.

Every page here is made up. archive.is can answer with a check page, and a copy
it saved can itself be one, kept without the check's scripts and forms. Either
way the call fails as a human-check page. Only the phrases the tool looks for
are the check pages' own words.
"""

import socket

import pytest
from lxml import html as lxml_html

import article2md
import article2md_extract

URL = "https://news.example.com/2026/a-story"
COPY = "https://archive.ph/20260829231657/https://news.example.com/2026/a-story"
MESSAGE = "archive.is returned a human-check page instead of an article copy"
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


def test_the_call_fails_with_the_human_check_reason():
    with pytest.raises(article2md.Article2MdError, match="human-check page"):
        article2md._extract_archive_content(
            SAVED_CHECK_PAGES["captcha-page"], COPY, URL
        )


def test_the_phrases_are_lower_case_and_none_holds_another():
    phrases = article2md_extract._HUMAN_CHECK_PHRASES
    assert all(phrase == phrase.lower() for phrase in phrases)
    assert not [
        (inner, outer)
        for inner in phrases for outer in phrases
        if inner != outer and inner in outer
    ]
