"""How long a scrape may take, step by step.

The time budget is soft: it is looked at between steps, and a scrape that has
used it up stops there and returns what it has. A step that is under way when
the budget ends needs a limit of its own, and so does a script inside a page,
which Playwright runs without any. Both are here.
"""

import asyncio
import time

import reddit2md_settings as settings
from reddit2md import Reddit2MdError


class PageStuck(Reddit2MdError):
    """A page whose script does not come back. The tab is of no more use."""


def _hard_left(state):
    """Seconds until the scrape has to have answered; None without a budget.

    Never quite zero: Playwright takes a time-out of 0 to mean no time-out.
    """
    stop = state.get("hard_stop")
    return None if stop is None else max(0.05, stop - time.monotonic())


def _cap_ms(state, ms):
    """`ms`, or what is left until the hard stop if that is less."""
    left = _hard_left(state)
    return ms if left is None else min(ms, max(1, int(left * 1000)))


def _soft_ms(state, ms):
    """`ms`, or what is left of the budget itself if that is less.

    For the pauses in which more comments may arrive. One that ran on past the
    budget would use up the time in which what has arrived is read.
    """
    end = state.get("deadline")
    return ms if end is None else min(ms, max(1, int((end - time.monotonic()) * 1000)))


async def _ask(page, state, script, *args):
    """Run a script inside the page, and give up on a page that hangs.

    Playwright puts no limit on this. A page whose own script never yields, or
    whose tab has crashed, would hold the scrape for good, and with it the
    browser that every later call waits for.
    """
    limit = settings.SCRIPT_LIMIT_S
    left = _hard_left(state)
    if left is not None:
        limit = min(limit, left)
    try:
        return await asyncio.wait_for(page.evaluate(script, *args), limit)
    except asyncio.TimeoutError as e:
        raise PageStuck(
            f"the page stopped answering: a script in it had not come back "
            f"after {limit:.0f}s",
            kind="timeout",
        ) from e
