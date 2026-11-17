"""How many passes the load loop makes over a page before it calls the page
settled (no browser: the page is faked).

The main page stops after two passes in a row that add no comments. A
"continue this thread" page stops after one, unless something on it needed a
second look: a control was clicked, or a count could not be read.
"""

import asyncio

from playwright.async_api import Error as PlaywrightError

import reddit2md_playwright as backend
from reddit2md_playwright import PlaywrightFetcher

CLICKED_FOR_NOTHING = "some expansion stubs were clicked but loaded no new comments"


class ScriptedPage:
    """Fakes the calls _load_comments makes. Each pass takes the next entry of
    `counts` as the number of comments on the page (an exception there is
    raised instead, as when the count cannot be read) and the next entry of
    `clicks` as the number of controls it clicked (none once that runs out).
    Scripts are longer than the loop should need, so `passes` says where it
    stopped."""

    def __init__(self, counts, clicks=()):
        self._counts = list(counts)
        self._clicks = list(clicks)
        self.passes = 0

    async def evaluate(self, script, *args):
        if script == backend._EXPAND_JS:
            return self._clicks.pop(0) if self._clicks else 0
        if script == backend._COUNT_JS:
            self.passes += 1
            count = self._counts.pop(0)
            if isinstance(count, Exception):
                raise count
            return count
        return None

    async def wait_for_load_state(self, *args, **kwargs):
        return None

    async def wait_for_timeout(self, ms):
        return None


def load(page, light):
    """Run the loop over `page`; returns the incompleteness reasons it recorded."""
    state = {"reasons": [], "deeplinks_followed": 0, "deeplink_failed": 0,
             "deeplink_capped": False, "deadline": None, "max_runtime": None,
             "on_progress": None}
    asyncio.run(PlaywrightFetcher()._load_comments(
        page, True, True, 0, 0, state, light=light))
    return state["reasons"]


def test_a_continuation_page_that_adds_nothing_is_checked_twice():
    page = ScriptedPage([2, 2, 2, 2])
    assert load(page, light=True) == []
    assert page.passes == 2


def test_a_continuation_page_with_no_comments_is_checked_twice():
    page = ScriptedPage([0, 0, 0, 0])
    assert load(page, light=True) == []
    assert page.passes == 2


def test_the_main_page_still_needs_two_quiet_passes():
    page = ScriptedPage([5, 5, 5, 5])
    assert load(page, light=False) == []
    assert page.passes == 3


def test_a_continuation_page_that_is_still_growing_gets_another_pass():
    page = ScriptedPage([2, 4, 4, 4])  # more arrived on the second pass
    assert load(page, light=True) == []
    assert page.passes == 3


def test_a_continuation_page_where_a_control_was_clicked_gets_the_full_check():
    page = ScriptedPage([14, 14, 14, 14], clicks=[2])
    assert load(page, light=True) == []
    assert page.passes == 3


def test_a_clicked_control_that_answers_late_is_not_given_up_on():
    # Clicked on the first pass, nothing new by the second, replies there by
    # the third. Stopping at the first quiet pass would have left them behind.
    page = ScriptedPage([2, 2, 4, 4, 4, 4], clicks=[1])
    assert load(page, light=True) == []
    assert page.passes == 5


def test_a_control_clicked_on_a_later_pass_gets_a_pass_to_load():
    page = ScriptedPage([3, 3, 5, 5, 5, 5], clicks=[0, 1])
    assert load(page, light=True) == []
    assert page.passes == 5


def test_a_click_that_loads_nothing_is_still_reported():
    page = ScriptedPage([3, 3, 3, 3], clicks=[0, 1])
    assert load(page, light=True) == [CLICKED_FOR_NOTHING]
    assert page.passes == 3


def test_a_count_that_cannot_be_read_is_not_taken_for_a_quiet_pass():
    page = ScriptedPage([PlaywrightError("execution context was destroyed"),
                         4, 4, 4, 4])
    assert load(page, light=True) == []
    assert page.passes == 4


def test_the_lighter_figure_is_below_the_full_one():
    assert 1 <= backend.LIGHT_QUIET_CYCLES_TO_STOP < backend.QUIET_CYCLES_TO_STOP
