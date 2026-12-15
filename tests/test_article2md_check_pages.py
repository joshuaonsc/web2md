"""A check page or a block page is reported as what it is, never as the article.

Every page here is made up. archive.is can answer with a page that asks for a
human check, and a copy it saved can itself be one, kept without the check's
scripts and forms. Either way the call fails as a human-check page. A page
saying the visitor was blocked fails as an error page. The reason says which
of the two happened: inside the archive's frame the page is what the copy
holds, and without the frame the archive answered with it. Only the phrases
the tool looks for are those pages' own words.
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
# What the reason says when the page stands inside a copy. The copy's address
# gives the time it was made.
SAVED = "the copy saved in archive.is holds {} in place of the article"
COPY_DATE = " (archive copy date: 2026-08-29 23:16:57 UTC)"
SAVED_CHECK = SAVED.format("a human-check page") + COPY_DATE
SAVED_BLOCK = SAVED.format("a page saying access was blocked") + COPY_DATE
# A copy whose address has a code where the time usually stands.
CODED_COPY = "https://archive.ph/AbCd1"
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


def _page(title, content, banner=BANNER, frame='<div id="SOLID">{}</div>'):
    """A saved page inside the archive's frame. Without the banner it is a page
    the archive answered with itself."""
    saved = frame.format(f'<div id="CONTENT">{content}</div>')
    return (
        '<!doctype html><html><head><meta charset="utf-8">'
        f"<title>{title}</title></head><body><center>{banner}{saved}</center>"
        "</body></html>"
    ).encode("utf-8")


def _verdict(page, copy=COPY):
    """The rule's answer for a page, with what _extract() tells it of the copy."""
    tree = article2md_extract._parse_html_tree(
        page, "text/html; charset=utf-8", lxml_html
    )
    title, sample, challenge_markup = article2md_extract._page_signals(tree)
    return article2md_extract._archive_error(
        title, sample, challenge_markup,
        copy=article2md_extract._saved_page(tree, copy) is not None,
        copy_date=article2md_extract._copy_date(sample, copy),
    )


def _failure(page, copy=COPY):
    return article2md_extract._extract(page, copy, URL, "text/html; charset=utf-8")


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
    assert _failure(page) == {"status": "human_check", "error": SAVED_CHECK}


@pytest.mark.parametrize(
    "page", SAVED_CHECK_PAGES.values(), ids=SAVED_CHECK_PAGES.keys()
)
def test_the_rule_and_the_call_give_the_same_reason(page):
    assert _verdict(page) == ("human_check", SAVED_CHECK)


# The archive's own check, as it would answer with it: no banner and no saved
# page.
OWN_CHECK = (
    '<!doctype html><html><head><meta charset="utf-8"><title>archive.ph'
    "</title></head><body><h1>One more step</h1><h2>Please complete the "
    "security check to access archive.ph</h2><h2>Why do I have to complete a "
    "CAPTCHA?</h2><p>Completing the CAPTCHA proves you are a human.</p>"
    "</body></html>"
).encode("utf-8")


def test_a_check_page_of_the_archive_s_own_is_reported_as_its_answer():
    assert _failure(OWN_CHECK) == {"status": "human_check", "error": MESSAGE}


@pytest.mark.parametrize("page, copy", [
    (_page("One more step", CAPTCHA, banner=""), COPY),
    (_page("One more step", CAPTCHA, frame="{}"), COPY),
    (_page("One more step", CAPTCHA, frame='<div id="SOLID"><div>{}</div></div>'), COPY),
    (_page("One more step", CAPTCHA, frame='<div id="OTHER">{}</div>'), COPY),
    (_page("One more step", CAPTCHA), URL),
    (_page("One more step", CAPTCHA), "https://archive.example.com/20260829231657/" + URL),
], ids=[
    "no-banner", "no-outer-block", "page-not-directly-inside", "another-block",
    "not-the-archive-s-address", "another-archive-s-address",
])
def test_only_the_archive_s_whole_frame_makes_a_page_a_copy_s(page, copy):
    assert _failure(page, copy) == {"status": "human_check", "error": MESSAGE}


def test_a_copy_with_no_known_date_is_reported_without_one():
    # The banner here gives its time in a form the tool does not read.
    assert _failure(SAVED_CHECK_PAGES["captcha-page"], CODED_COPY) == {
        "status": "human_check", "error": SAVED.format("a human-check page"),
    }


def test_a_check_page_with_its_markup_needs_one_phrase():
    page = _page(
        "archive.ph",
        '<form id="challenge-form"><p>Please complete the security check to '
        "access archive.ph</p></form>",
        banner="",
    )

    assert _verdict(page) == ("human_check", MESSAGE)
    assert _failure(page) == {"status": "human_check", "error": MESSAGE}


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

    assert _verdict(page) == ("human_check", SAVED_CHECK)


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
    assert _failure(BOT_CHECK) == {"status": "human_check", "error": SAVED_CHECK}


def test_a_copy_s_date_is_read_from_its_banner_when_its_address_has_none():
    assert _failure(BOT_CHECK, CODED_COPY) == {
        "status": "human_check",
        "error": SAVED.format("a human-check page")
        + " (archive copy date: 2026-12-14 02:37:01 UTC)",
    }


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
    with pytest.raises(article2md.Article2MdError) as failure:
        article2md._extract_archive_content(
            SAVED_CHECK_PAGES["captcha-page"], COPY, URL
        )

    assert str(failure.value) == SAVED_CHECK


def test_the_call_fails_with_the_reason_for_the_archive_s_own_check():
    with pytest.raises(article2md.Article2MdError) as failure:
        article2md._extract_archive_content(OWN_CHECK, COPY, URL)

    assert str(failure.value) == MESSAGE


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
    assert _failure(page) == {"status": "error_page", "error": SAVED_BLOCK}


def test_a_block_page_of_the_archive_s_own_is_reported_as_its_answer():
    page = (
        '<!doctype html><html><head><meta charset="utf-8"><title>Attention '
        "Required! | Cloudflare</title></head><body><h1>Sorry, you have been "
        "blocked</h1><h2>You are unable to access archive.ph</h2><h2>Why have "
        "I been blocked?</h2></body></html>"
    ).encode("utf-8")

    assert _failure(page) == {"status": "error_page", "error": BLOCKED}


@pytest.mark.parametrize("title", ["404 Not Found", "Not Found", "Error"])
def test_an_error_page_is_reported_where_it_was_found(title):
    content = "<h1>Nothing here</h1><p>The page could not be found.</p>"
    own = (
        f"<!doctype html><html><head><title>{title}</title></head><body>"
        f"{content}</body></html>"
    ).encode("utf-8")

    assert _failure(_page(title, content)) == {
        "status": "error_page",
        "error": SAVED.format(f"an error page (title: {title})") + COPY_DATE,
    }
    assert _failure(own) == {
        "status": "error_page",
        "error": f"archive.is returned an error page (title: {title})",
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
    with pytest.raises(article2md.Article2MdError) as failure:
        article2md._extract_archive_content(
            SAVED_BLOCK_PAGES["blocked-page"], COPY, URL
        )

    assert str(failure.value) == SAVED_BLOCK


FAILING_PAGES = {
    **SAVED_CHECK_PAGES, **SAVED_BLOCK_PAGES, "bot-check": BOT_CHECK,
    "the-archive-s-own-check": OWN_CHECK,
    "saved-error-page": _page("404 Not Found", "<h1>Nothing here</h1>"),
}


@pytest.mark.parametrize("page", FAILING_PAGES.values(), ids=FAILING_PAGES.keys())
@pytest.mark.parametrize("copy", [COPY, CODED_COPY], ids=["dated", "coded"])
def test_a_reason_is_one_short_line_and_holds_no_address(page, copy):
    """server.py writes a reason's first 160 characters to its call log, which
    names an article by its host and never by its address."""
    reason = _failure(page, copy)["error"]

    assert "\n" not in reason and len(reason) <= 160
    assert "://" not in reason and "example.com" not in reason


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
