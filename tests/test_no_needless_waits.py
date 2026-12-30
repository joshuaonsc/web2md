"""A thread page that has shown everything it reports is not waited on for more.
The pauses are there for comments that were asked for, so they stay wherever
one could still be on its way."""

import asyncio
import time

import pytest

import reddit2md_page_js as page_js
import reddit2md_settings as settings
from reddit2md_expand import _all_here
from reddit2md_playwright import PlaywrightFetcher
from test_fake_reddit import BASE, comment, page, scrape

FULL_PAUSE = 3000  # delay 2 + buffer 1, the defaults


class Page:
    """A page with `shown` comments that answers the passes' scripts, and keeps
    the pauses made on it."""

    def __init__(self, shown, reported, loaders=0, clicks=()):
        self._progress = {"shown": shown, "reported": reported, "loaders": loaders}
        self._clicks = list(clicks)
        self.pauses = []

    async def evaluate(self, script, *args):
        if script == page_js._PROGRESS_JS:
            return self._progress
        if script == page_js._EXPAND_JS:
            return self._clicks.pop(0) if self._clicks else 0
        return self._progress["shown"] if script == page_js._COUNT_JS else None

    async def wait_for_load_state(self, state, timeout=None):
        pass

    async def wait_for_timeout(self, ms):
        self.pauses.append(ms)


def pauses(page, delay=2.0, buffer=1.0, light=False):
    asyncio.run(PlaywrightFetcher()._load_comments(
        page, True, True, delay, buffer, {"reasons": []}, light=light))
    return page.pauses


def test_a_small_thread_with_everything_on_the_page_is_not_paused_for():
    # The passes are all still made.
    assert pauses(Page(shown=7, reported=7)) == [settings.LIGHT_SETTLE_MS] * 3


@pytest.mark.parametrize("why, page_with", [
    ("fewer comments than reported", dict(shown=178, reported=179)),
    ("a loader is still there", dict(shown=9, reported=7, loaders=1)),
    ("the page gives no count", dict(shown=7, reported=None)),
])
def test_the_full_pause_stays_where_more_could_come(why, page_with):
    assert pauses(Page(**page_with)) == [FULL_PAUSE] * 3, why


def test_once_something_was_clicked_every_pass_waits_in_full():
    # The loader may leave the page before its answer arrives, and removed
    # comments can make the count look reached: only the click tells.
    assert set(pauses(Page(shown=7, reported=7, clicks=[1]))) == {FULL_PAUSE}


def test_a_shorter_pause_than_that_is_kept():
    assert pauses(Page(shown=7, reported=7), delay=0.1, buffer=0) == [100] * 3


def test_a_page_that_would_not_say_is_not_taken_for_finished():
    assert not _all_here({})


def test_a_thread_without_comments_does_not_wait_a_minute_for_one(monkeypatch):
    monkeypatch.setattr(settings, "NO_COMMENTS_WAIT_MS", 500)
    began = time.monotonic()
    md, log, requested = scrape({f"{BASE}/title/": page(count=0)})
    assert time.monotonic() - began < 30  # the wait alone was 60 seconds
    assert "no comments rendered (thread may have none)" in md
    assert "all expansion controls exhausted" in md


def test_a_first_comment_the_count_does_not_know_yet_is_still_read():
    late = ('<script>setTimeout(() => document.body.insertAdjacentHTML("beforeend", `'
            + comment("new", "t3_p1", 0, replies_link=None) + "`), 700)</script>")
    md, log, requested = scrape({f"{BASE}/title/": page(late, count=0)})
    assert "body of new" in md
