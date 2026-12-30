"""What counts as Reddit turning the scraper away. The words of a block page are
looked for only where no post is shown, and a login wall is known by its
address: in a thread, either can be something a person wrote."""

import asyncio

import pytest

import reddit2md
import reddit2md_settings as settings
from reddit2md_playwright import PlaywrightFetcher, _is_login_address
from test_fake_reddit import BASE, comment, page, scrape

TITLE = f"{BASE}/title/"


@pytest.fixture(autouse=True)
def short_waits(monkeypatch):
    monkeypatch.setattr(settings, "COMMENT_WAIT_TIMEOUT_MS", 1500)


@pytest.mark.parametrize("phrase", settings.BLOCK_SIGNALS)
def test_a_thread_that_quotes_a_block_page_is_read(phrase):
    thread = page(comment("a", "t3_p1", 0, replies_link=None), count=1)
    md, log, requested = scrape({TITLE: thread.replace("body of a", f"It says: {phrase}.")})
    assert f"It says: {phrase}." in md
    assert "all expansion controls exhausted" in md


def test_a_thread_whose_address_holds_the_word_login_is_read():
    path = f"{BASE}/login_page_is_broken/"
    md, log, requested = scrape(
        {path: page(comment("a", "t3_p1", 0, replies_link=None), count=1)},
        start=f"https://www.reddit.com{path}")
    assert "body of a" in md


@pytest.mark.parametrize("phrase", settings.BLOCK_SIGNALS)
def test_a_block_page_is_still_recognised(phrase):
    blocked = f"<!doctype html><html><body><h1>{phrase.capitalize()}</h1></body></html>"
    with pytest.raises(reddit2md.Reddit2MdError, match="bot-detection / block interstitial"):
        scrape({TITLE: blocked})


def test_a_page_that_does_not_answer_is_not_waited_for(monkeypatch):
    monkeypatch.setattr(settings, "EXPANSION_CLICK_TIMEOUT_MS", 100)

    class HungPage:
        url = f"https://www.reddit.com{TITLE}"

        async def query_selector(self, selector):
            await asyncio.sleep(60)

    asyncio.run(asyncio.wait_for(
        PlaywrightFetcher()._assert_not_blocked(HungPage(), 200, HungPage.url), 5))


def test_a_login_wall_is_still_recognised():
    wall = "<!doctype html><html><body>Log in to continue</body></html>"
    moves = ('<!doctype html><html><body><script>location.replace("/login/?dest=x")'
             "</script></body></html>")
    with pytest.raises(reddit2md.Reddit2MdError, match="redirected to a login wall"):
        scrape({TITLE: moves, "/login/": wall})


@pytest.mark.parametrize("url, is_login", [
    ("https://www.reddit.com/login", True),
    ("https://www.reddit.com/login/?dest=https%3A%2F%2Fwww.reddit.com%2Fr%2Fx", True),
    ("https://www.reddit.com/account/login?dest=x", True),
    ("https://www.reddit.com/r/help/comments/abc/login_page_is_broken/", False),
    ("https://www.reddit.com/r/login/comments/abc/title/", False),
    ("https://www.reddit.com/r/x/comments/abc/title/?from=/login", False),
    ("", False),
])
def test_which_addresses_are_the_login_page(url, is_login):
    assert _is_login_address(url) is is_login
