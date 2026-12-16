"""How many passes the load loop makes over a page before it calls the page
settled (no browser: the page is faked).

The main page stops after two passes in a row that add no comments. A
"continue this thread" page stops after one, unless something on it needed a
second look: a control was clicked, or a count could not be read.

And how long a pass may wait for the page's network to go quiet: once that wait
has timed out on a page it is not made again there.
"""

import asyncio
import contextlib
import io

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeout

import reddit2md_playwright as backend
import reddit2md_settings as settings
from reddit2md_playwright import PlaywrightFetcher

CLICKED_FOR_NOTHING = "some expansion stubs were clicked but loaded no new comments"


class ScriptedPage:
    """Fakes the calls _load_comments makes. Each pass takes the next entry of
    `counts` as the number of comments on the page (an exception there is
    raised instead, as when the count cannot be read) and the next entry of
    `clicks` as the number of controls it clicked (none once that runs out).
    Scripts are longer than the loop should need, so `passes` says where it
    stopped."""

    def __init__(self, counts, clicks=(), never_quiet=False):
        self._counts = list(counts)
        self._clicks = list(clicks)
        self._never_quiet = never_quiet
        self.passes = 0
        self.quiet_waits = []  # the timeout each wait for a quiet network was given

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

    async def wait_for_load_state(self, state, timeout=None):
        assert state == "networkidle"
        self.quiet_waits.append(timeout)
        if self._never_quiet:
            raise PlaywrightTimeout(f"Timeout {timeout}ms exceeded.")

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
    assert 1 <= settings.LIGHT_QUIET_CYCLES_TO_STOP < settings.QUIET_CYCLES_TO_STOP


# --- waiting for the page's network to go quiet ------------------------------ #

BUSY = "network still busy after"


def load_logged(page, light):
    """Run the loop over `page`; returns what it wrote to the log."""
    log = io.StringIO()
    with contextlib.redirect_stderr(log):
        load(page, light)
    return log.getvalue()


def test_a_page_whose_network_goes_quiet_is_waited_on_every_pass():
    # Playwright answers at once after the first time, so this costs nothing.
    page = ScriptedPage([5, 9, 9, 9, 9])
    log = load_logged(page, light=False)
    assert page.passes == 4
    assert page.quiet_waits == [settings.EXPANSION_CLICK_TIMEOUT_MS] * 4
    assert BUSY not in log


def test_a_page_that_never_goes_quiet_is_waited_on_once():
    # Ten passes of ten seconds each was a hundred seconds of nothing.
    page = ScriptedPage([5, 9, 12, 14, 15, 16, 17, 18, 18, 18, 18], never_quiet=True)
    log = load_logged(page, light=False)
    assert page.passes == 10
    assert page.quiet_waits == [settings.EXPANSION_CLICK_TIMEOUT_MS]
    assert log.count(BUSY) == 1
    assert "[load] network still busy after 10s; not waiting on it again for this page" in log


def test_the_same_holds_on_a_continuation_page_with_its_shorter_wait():
    page = ScriptedPage([3, 3, 3, 3], clicks=[1], never_quiet=True)
    log = load_logged(page, light=True)
    assert page.passes == 3
    assert page.quiet_waits == [settings.LIGHT_IDLE_TIMEOUT_MS]
    assert "[load] network still busy after 2.5s; not waiting on it again for this page" in log


def test_giving_up_the_wait_changes_nothing_about_when_the_page_is_settled():
    quiet = ScriptedPage([5, 9, 9, 9, 9])
    busy = ScriptedPage([5, 9, 9, 9, 9], never_quiet=True)
    assert load(quiet, light=False) == load(busy, light=False) == []
    assert quiet.passes == busy.passes == 4


def test_each_page_gets_its_own_first_wait():
    # The decision belongs to one page load: the next page starts afresh.
    first = ScriptedPage([2, 2, 2], never_quiet=True)
    second = ScriptedPage([2, 2, 2], never_quiet=True)
    load(first, light=True)
    load(second, light=True)
    assert first.quiet_waits == second.quiet_waits == [settings.LIGHT_IDLE_TIMEOUT_MS]
