"""The expansion passes: load everything one page will give.

A Reddit page renders a few comments and loads the rest as the reader scrolls
and clicks. ``ExpansionPasses`` holds the loop that does both until the page
has settled, a limit is reached or the time budget ends.
"""

import sys
import time

import reddit2md_settings as settings
from reddit2md_coverage import (
    _add_reason,
    _budget_reason,
    _loader_refusal,
    _log,
    _report,
)
from reddit2md_listing import _comment_in
from reddit2md_page_js import (
    _COUNT_JS,
    _EXPAND_JS,
    _NAMES_JS,
    _PROGRESS_JS,
    _SCROLL_JS,
)
from reddit2md_time import _ask, _soft_ms


async def _progress(page, state):
    """What _PROGRESS_JS reports, or {} if the page would not say."""
    from playwright.async_api import Error as PWError

    try:
        found = await _ask(page, state, _PROGRESS_JS)
    except PWError:
        return {}
    return found if isinstance(found, dict) else {}


def _all_here(progress):
    """True if a thread page shows every comment reported and has no loader left.

    Both have to hold. Without a loader more can still be on its way, and a
    count that is reached can include placeholders Reddit does not count.
    """
    reported = progress.get("reported")
    return (
        reported is not None
        and progress.get("loaders") == 0
        and progress.get("shown", 0) >= reported
    )


class ExpansionPasses:
    """The part of PlaywrightFetcher that loads a page's comments."""

    async def _load_comments(self, page, deep, wide, delay, buffer, state,
                             light=False):
        """Scroll the lazy feed in and click expansion stubs until settled.

        Each cycle: (1) scroll to the bottom to pull in the next lazy-loaded
        batch of comments, (2) click any enabled "more replies"/"more comments"
        stubs, (3) wait for renders (a best-effort network-idle wait plus a
        settle pause), (4) count the comments now in the DOM. The loop stops
        once two consecutive cycles add no new comments (the tree has settled),
        the safety cap is hit, or the soft time budget is exhausted. The
        network-idle wait is given up for the rest of a page the first time it
        times out there (see `wait_for_quiet` below).

        `light=True` is for focused "continue this thread" permalink pages: they
        are small and load fast, so it uses a short network-idle timeout and a
        small fixed settle (instead of the full `delay + buffer`), which is what
        keeps deep-link-heavy threads from running for many minutes. One cycle
        that adds nothing ends such a page, where the main page needs two. The
        exception is a focused page that needed a second look: once a control
        has been clicked there (a loader may not have answered by the end of
        the cycle that clicked it), or a count could not be read, it too needs
        two.

        Scrolling runs regardless of the expand flags (it is what loads the
        top-level feed at all); only stub-clicking is gated. A click error, the
        cap, or the time budget records an incompleteness reason in `state` and
        returns a partial result rather than aborting. So does Reddit refusing
        one of the requests the loaders make, which `state` already records
        (see PlaywrightFetcher._note_answer).
        """
        from playwright.async_api import Error as PWError
        from playwright.async_api import TimeoutError as PWTimeout

        deadline = state.get("deadline")
        idle_timeout = settings.LIGHT_IDLE_TIMEOUT_MS if light else settings.EXPANSION_CLICK_TIMEOUT_MS
        wait_ms = (
            settings.LIGHT_SETTLE_MS if light
            else int((max(0.0, delay) + max(0.0, buffer)) * 1000)
        )
        max_count = -1          # high-water mark of comments seen in the DOM
        no_growth = 0           # consecutive cycles that added nothing new
        dead_clicks = 0         # clicks during the current no-growth streak
        # Whether a control was ever clicked on this page. The answer to one can
        # still be on its way when the loader itself is gone.
        asked_for_more = False
        # Quiet cycles in a row that end the loop. A focused page starts at
        # the lighter figure and goes back to the full one for good the moment
        # a control is clicked or a count is missed.
        quiet_needed = settings.LIGHT_QUIET_CYCLES_TO_STOP if light else settings.QUIET_CYCLES_TO_STOP
        # Whether to wait for the page's network to go quiet. That is signalled
        # once per page load, so normally the first cycle waits a moment and
        # every later wait returns at once. If some request never finishes it
        # is never signalled, and each cycle would sit out the whole timeout
        # for nothing: on 2026-12-08 that made an 18-second thread page take
        # 58. So the first time-out is the last: the wait is dropped for the
        # rest of the page, which leaves the settle pause, the same as any
        # later cycle of an ordinary run.
        wait_for_quiet = True
        failures = sum((state.get("loader_failures") or {}).values())
        for cycle in range(settings.MAX_EXPANSION_CYCLES):
            if deadline and time.monotonic() > deadline:
                _add_reason(state, _budget_reason(state))
                return
            try:
                await _ask(page, state, _SCROLL_JS)
            except PWError:
                pass  # scrolling is best-effort; keep going
            if not light and not cycle and _comment_in(state.get("landed_on")):
                # What a comment's own page shows by itself. After the first
                # click it can hold comments that only the click brought.
                try:
                    state["shown_at_first"] = set(await _ask(page, state, _NAMES_JS))
                except PWError:
                    pass

            clicked = 0
            if deep or wide:
                opts = {"deep": bool(deep), "wide": bool(wide)}
                if light:
                    opts.update(state.get("expand_scope") or {})
                try:
                    clicked = await _ask(page, state, _EXPAND_JS, opts)
                except PWError:
                    _add_reason(state, "an expansion click errored out")
                    return
                if clicked:
                    quiet_needed = settings.QUIET_CYCLES_TO_STOP
                    asked_for_more = True

            # Let newly-requested comments arrive.
            if wait_for_quiet:
                try:
                    await page.wait_for_load_state(
                        "networkidle", timeout=_soft_ms(state, idle_timeout)
                    )
                except PWTimeout:
                    if deadline and time.monotonic() > deadline:
                        continue  # cut short by the budget, which ends the loop
                    wait_for_quiet = False
                    _log(
                        f"[load] network still busy after {idle_timeout / 1000:g}s; "
                        "not waiting on it again for this page"
                    )
            if wait_ms:
                pause = wait_ms
                if not light and not asked_for_more and (
                    _all_here(await _progress(page, state))
                ):
                    # The pause is for comments that were asked for and have
                    # not arrived. Nothing was asked for, and none are due.
                    pause = min(wait_ms, settings.LIGHT_SETTLE_MS)
                await page.wait_for_timeout(_soft_ms(state, pause))

            try:
                count = await _ask(page, state, _COUNT_JS)
            except PWError:
                count = max_count
                quiet_needed = settings.QUIET_CYCLES_TO_STOP
            print(
                f"[load] cycle {cycle + 1}: {count} comments in DOM, "
                f"clicked {clicked} stub(s)",
                file=sys.stderr,
                flush=True,
            )
            if not light:
                await _report(
                    state, f"main page, pass {cycle + 1}: {count} comments loaded"
                )

            now_failed = sum((state.get("loader_failures") or {}).values())
            if now_failed > failures:
                _log(f"[load] {now_failed - failures} request(s) for more comments failed")
                failures = now_failed
            refusal = _loader_refusal(state)
            if refusal:
                _log(f"[load] Reddit refused a request for more comments "
                     f"({refusal}); not asking for any more")
                return

            # Progress is measured by comment growth, NOT by whether stubs were
            # clicked: a stub that loads nothing (unresponsive deep-link, stale
            # toggle) must not keep the loop alive. Stop once enough consecutive
            # cycles add no new comments (`quiet_needed`); if stubs were clicked
            # in that stretch without effect, record it so the coverage gap
            # isn't silent.
            if count > max_count:
                max_count = count
                no_growth = 0
                dead_clicks = 0
            else:
                no_growth += 1
                dead_clicks += clicked
            if no_growth >= quiet_needed:
                if dead_clicks:
                    _add_reason(
                        state,
                        "some expansion stubs were clicked but loaded no new "
                        "comments",
                    )
                return
        else:
            _add_reason(
                state,
                f"comment loading hit the {settings.MAX_EXPANSION_CYCLES}-cycle safety limit",
            )
