"""Playwright-based fetching backend for reddit2md.

As of 2026-05-31 Reddit returns HTTP 403 ("blocked by network security") for
all unauthenticated requests to the ``.json`` endpoints, and new OAuth app
registration is gated behind a manual approval process. The legacy HTTP/JSON
fetcher in ``reddit2md.py`` is therefore broken at the network layer and cannot
be fixed by tweaking headers.

This module renders the standard Reddit thread page in a headless Chromium
instance, clicks the interactive "more replies" / "more comments" stubs to
expand the tree, and scrapes the DOM. Crucially, it emits the *same*
intermediate data structure that the legacy ``fetch()`` produces -- a two-element
Reddit "listing" list -- so the downstream ``to_md()`` / ``render()`` markdown
conversion requires zero changes. Only the data *source* differs.

The legacy JSON fetcher is intentionally left untouched in ``reddit2md.py``:
it is faster and simpler if Reddit ever rolls back the lockdown, and it remains
the reference implementation for the data model this module reconstructs.

The backend is laid out over several modules. This one owns the browser session
and runs a scrape from start to finish. The others hold the settings
(``reddit2md_settings``), the scripts run inside the page
(``reddit2md_page_js``), the passes that load a page's comments
(``reddit2md_expand``), the walk over "continue this thread" pages
(``reddit2md_continuation``), the listing built from what was read
(``reddit2md_listing``), the record of a scrape with the notes written from it
(``reddit2md_coverage``) and the limits on how long each step may take
(``reddit2md_time``). A name that used to be defined here can still be
imported from here. The settings are the exception: they are read from
``reddit2md_settings`` and from nowhere else.
"""

import asyncio
import contextlib
import sys
import time
from collections import Counter
from urllib.parse import urlparse

import reddit2md_settings as settings
from reddit2md import Reddit2MdError, validate_url
from reddit2md_continuation import ContinuationWalk, _continuation_links
from reddit2md_coverage import (
    _add_reason,
    _append_coverage_note,
    _first_line,
    _log,
    _report,
)
from reddit2md_expand import ExpansionPasses, _progress
from reddit2md_listing import (
    _around,
    _build_listing,
    _comment_in,
    _thread_id,
    _without,
)
from reddit2md_page_js import _EXTRACT_JS
from reddit2md_time import PageStuck, _ask, _cap_ms, _hard_left, _soft_ms
from web2md_outcomes import kind_of_browser_error, kind_of_http_status, tab_crashed

# Kept importable from here for the code and the tests that take them from
# this module.
from reddit2md_coverage import (  # noqa: F401
    MAX_LEFT_OUT_LISTED,
    _append_completeness,
    _budget_reason,
    _failure_kind,
    _is_placeholder,
    _left_out_note,
)
from reddit2md_listing import (  # noqa: F401
    NO_POLL_LABEL,
    NO_POST_TEXT_LABEL,
    NO_TEXT_LABEL,
    _poll_block,
    _poll_missed,
    _post_body,
    _post_markers,
    _set_off,
)
from reddit2md_page_js import _COUNT_JS, _EXPAND_JS  # noqa: F401


# --------------------------------------------------------------------------- #
# Browser management
# --------------------------------------------------------------------------- #


class PlaywrightFetcher(ExpansionPasses, ContinuationWalk):
    """Owns a warm Chromium browser + context, reused across fetch calls.

    The MCP server keeps one instance alive for its whole session so each
    scrape avoids Chromium cold-start (req. §6). The CLI creates a throwaway
    instance per invocation. All async, so a single instance must be driven
    from one event loop (which is how both callers use it).
    """

    def __init__(self):
        self._pw = None
        self._browser = None
        self._context = None
        self._lock = asyncio.Lock()
        # HTTP status -> how often a loader's own request for comments came
        # back with it, for the scrape that is running.
        self._loader_failures = Counter()
        # The tab of the scrape that is running, and whether it has crashed or
        # hangs. A tab like that does not come back; a new one does.
        self._page = None
        self._page_broken = False
        self._crashed = asyncio.Event()

    def _watch_tab(self, page):
        """Note it when a tab crashes, whatever the scrape is doing then."""
        def crashed(_):
            if page is self._page:
                self._page_broken = True
                self._crashed.set()
        page.on("crash", crashed)

    async def _new_page(self):
        """Open the tab for a scrape."""
        page = await self._context.new_page()
        page.set_default_timeout(settings.EXPANSION_CLICK_TIMEOUT_MS)
        self._page, self._page_broken = page, False
        self._crashed.clear()
        return page

    async def _close_page(self):
        """Close the scrape's tab, and the browser too if the tab will not close.

        One scrape runs at a time, in one tab, so any other tab was left behind
        by a call that was withdrawn while its tab was being opened or closed.
        Those are closed as well.

        A withdrawn call is cancelled again at each wait. The shield keeps that
        from the closing, which would otherwise end before it had begun and
        leave the page's scripts running.
        """
        page, self._page = self._page, None
        if page is None:
            return
        others = [other for other in self._context.pages if other is not page]
        try:
            await asyncio.wait_for(
                asyncio.shield(asyncio.gather(
                    *(tab.close() for tab in (page, *others)),
                    return_exceptions=True,
                )),
                settings.CLOSE_LIMIT_S,
            )
        except asyncio.TimeoutError:
            print("warning: a browser tab would not close; closing Chromium",
                  file=sys.stderr, flush=True)
            await self.close()  # the next call starts a new one
        except Exception:  # noqa: BLE001 - it is gone either way
            pass

    async def _tab_has_crashed(self, error):
        """Whether a failed page load was the tab crashing.

        How Playwright words that depends on its version and on the system, and
        the news of the crash can come just after the error.
        """
        if tab_crashed(str(error)):
            return True
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(self._crashed.wait(), 0.25)
        return self._crashed.is_set()

    async def _unless_it_crashes(self, work, limit):
        """The result of `work` on the tab, given up on after `limit` seconds.

        Also given up on as soon as the tab crashes. Playwright ends a page
        load or a wait when that happens, and leaves a script that was running
        in the page unanswered.
        """
        work = asyncio.ensure_future(work)
        crash = asyncio.ensure_future(self._crashed.wait())
        try:
            done, _ = await asyncio.wait(
                {work, crash}, timeout=limit, return_when=asyncio.FIRST_COMPLETED)
            if crash in done and work not in done:
                # A load or a wait is about to end by itself; let it.
                done |= (await asyncio.wait({work}, timeout=0.5))[0]
            if work in done:
                return work.result()
            if crash in done:
                raise Reddit2MdError("the browser tab crashed", kind="timeout")
            raise asyncio.TimeoutError
        finally:
            # Also when this call itself is cancelled: nothing may go on
            # driving the tab after it.
            for task in (work, crash):
                task.cancel()
            await asyncio.gather(work, crash, return_exceptions=True)

    async def _fresh_page(self, state):
        """A new tab in place of one that crashed or hangs, or None.

        None once a scrape has used up its replacements, so that a thread that
        brings down every tab cannot go on for ever, and if the browser itself
        is what failed.
        """
        replaced = state.get("tabs_replaced", 0)
        if replaced >= settings.MAX_TAB_REPLACEMENTS:
            return None
        state["tabs_replaced"] = replaced + 1
        await self._close_page()
        if self._context is None:
            return None
        try:
            page = await asyncio.wait_for(self._new_page(), 2 * settings.CLOSE_LIMIT_S)
        except Exception as e:  # noqa: BLE001 - no tab, whatever the cause
            _log("[deeplink] no new browser tab to be had: "
                 + (_first_line(e) if str(e) else type(e).__name__))
            return None
        _log("[deeplink] the browser tab crashed or hung; going on in a new one")
        return page

    async def _still_answers(self, page):
        """Whether anything still loads in the tab, after a page that failed in it.

        A page load that timed out can mean a slow page, after which the tab is
        as good as ever, or a page that hangs, after which nothing loads in it.
        An empty page tells the two apart, and ends a load still under way,
        behind which a script would have to wait.
        """
        try:
            await asyncio.wait_for(page.goto("about:blank"), settings.PROBE_LIMIT_S)
        except Exception:  # noqa: BLE001 - hung, crashed or closed
            return False
        return True

    def _note_answer(self, response):
        """Count the requests for more comments that Reddit turned down.

        A loader fetches its comments with a request of its own. The page shows
        nothing when that fails, so it is taken from the browser. Nothing is
        logged here: this runs outside the call it belongs to, and its line
        would be filed under another one. The next pass logs it.
        """
        if response.status >= 400 and "/more-comments/" in urlparse(response.url).path:
            self._loader_failures[response.status] += 1

    async def _ensure_context(self):
        if self._context is not None:
            # Self-heal: a long-lived server's warm Chromium can die out from
            # under us (crash, OOM kill, manual quit). Without this check the
            # stale handles would poison every subsequent scrape until the
            # whole server was restarted; instead, detect the dead browser and
            # relaunch a fresh one.
            try:
                alive = self._browser is not None and self._browser.is_connected()
            except Exception:  # noqa: BLE001 - any probe failure means dead
                alive = False
            if alive:
                return
            print(
                "warning: warm browser connection lost; relaunching Chromium",
                file=sys.stderr,
                flush=True,
            )
            await self.close()  # best-effort teardown; resets all handles
        # Imported lazily so the module imports fine even before
        # `playwright install chromium` has been run; the error only surfaces
        # when someone actually selects the playwright backend.
        try:
            from playwright.async_api import async_playwright
        except ImportError as e:
            raise Reddit2MdError(
                "the 'playwright' package is not installed. Install it with "
                "`pip install playwright` and `playwright install chromium`.",
                kind="internal",
            ) from e

        driver = async_playwright()
        try:
            self._pw = await driver.start()
            self._browser = await self._pw.chromium.launch(
                headless=True, args=settings.LAUNCH_ARGS
            )
            self._context = await self._browser.new_context(
                viewport=settings.VIEWPORT,
                locale=settings.LOCALE,
                timezone_id=settings.TIMEZONE,
                user_agent=settings.USER_AGENT,
                extra_http_headers={"Accept-Language": settings.ACCEPT_LANGUAGE},
            )
            await self._context.add_init_script(settings._STEALTH_JS)
            self._context.on("response", self._note_answer)
            self._context.on("page", self._watch_tab)
        except BaseException:  # a withdrawn call included
            # The driver is a process of its own. The next call starts another,
            # so one left here would run until the server stops. It takes its
            # browser along when it goes. __aexit__ is what stop() calls, and
            # it is there before start() has returned. (In the first few
            # milliseconds of a start it has nothing to stop yet, and a call
            # withdrawn just then still leaves the driver behind.) A withdrawn
            # call is cancelled again at each wait, which the shield keeps out.
            self._context = self._browser = self._pw = None
            try:
                await asyncio.wait_for(
                    asyncio.shield(driver.__aexit__(None, None, None)),
                    settings.CLOSE_LIMIT_S,
                )
            except Exception:  # noqa: BLE001 - the first error is the one to report
                pass
            raise

    async def close(self):
        # Best-effort teardown; ignore errors so shutdown never raises. All of
        # it together has the time that one part has. The handles are let go of
        # first, and a call withdrawn meanwhile does not end the closing: a
        # browser that is half closed and kept would fail every later call.
        parts = (
            getattr(self._context, "close", None),
            getattr(self._browser, "close", None),
            getattr(self._pw, "stop", None),
        )
        self._context = self._browser = self._pw = None

        async def shut():
            until = time.monotonic() + settings.CLOSE_LIMIT_S
            for closer in parts:
                if closer is None:
                    continue
                try:
                    await asyncio.wait_for(closer(), max(0.5, until - time.monotonic()))
                except Exception:  # noqa: BLE001 - teardown must not raise
                    pass

        await asyncio.shield(shut())

    async def _open_browser(self, answer_by=None):
        """The tab for a scrape, in the warm browser or in one started for it.

        A browser that does not start is given up on after START_LIMIT_S, or
        when the call has to have answered (`answer_by`) if that is sooner: a
        call that waited in line has less time left than that.
        """
        limit = settings.START_LIMIT_S
        if answer_by is not None:
            limit = min(limit, max(0.05, answer_by - time.monotonic()))

        async def start():
            await self._ensure_context()
            return await self._new_page()

        try:
            return await asyncio.wait_for(start(), limit)
        except asyncio.TimeoutError:
            await self.close()  # the next call starts from nothing
            raise Reddit2MdError(
                f"the browser did not start within {limit:.0f}s",
                kind="timeout",
            ) from None

    async def fetch(self, url, expand_deep, expand_wide, delay, buffer,
                    max_runtime=None, nav_delay=None, on_progress=None):
        """Render `url`, expand stubs, scrape -> (listing_data, notes).

        `notes` is a list of human-readable warnings about partial expansion;
        the caller appends them to the markdown so gaps are never silent.
        `max_runtime` (seconds) is a soft deadline: when exceeded the scrape
        stops expanding and returns whatever it has with an "expansion
        incomplete" marker, instead of running until an upstream request timeout
        kills it and discards everything. None/0 means no limit. It is counted
        from the moment this call is made, including any time spent waiting
        for another scrape to finish; a call left with too little of it to
        load the thread fails at once with a "server busy" error. A step that
        is under way when it runs out is cut short soon after
        (HARD_STOP_AFTER_BUDGET_S).
        `nav_delay` (seconds) is the pause before each "continue this thread"
        page navigation; None means "use `delay`".
        `on_progress` is an optional async callable that is handed a short
        status line as the scrape advances.
        Raises Reddit2MdError on hard failures (load error, bot wall).
        """
        notes = []
        arrived = time.monotonic()
        if self._lock.locked():
            await _report({"on_progress": on_progress},
                          "waiting for another scrape to finish")
        # Serialise concurrent calls onto the shared context: one page at a
        # time keeps memory bounded and avoids cross-talk between scrapes. The
        # lock also guards _ensure_context, so a first-use race between two
        # concurrent calls can't launch (and leak) two browsers. A call does not
        # wait for it longer than it can afford: past that it would have too
        # little of its budget left to start on.
        patience = None
        if max_runtime:
            patience = max(0.05, max_runtime - settings.MIN_BUDGET_TO_START_S)
        try:
            await asyncio.wait_for(self._lock.acquire(), patience)
        except asyncio.TimeoutError:
            waited = time.monotonic() - arrived
            _log(f"waited {waited:.0f}s for another scrape to finish")
            raise _server_busy(waited, max_runtime) from None
        try:
            # The time budget runs from the moment the call arrived, not from
            # the moment it got the browser. Whoever made the call has been
            # counting since then (Claude drops a tool call at 240s), so a call
            # that queued for most of its budget must not take a full budget
            # more once its turn comes.
            waited = time.monotonic() - arrived
            if waited >= settings.QUEUE_WAIT_WORTH_REPORTING_S:
                print(
                    f"waited {waited:.0f}s for another scrape to finish",
                    file=sys.stderr,
                    flush=True,
                )
                if max_runtime and max_runtime - waited < settings.MIN_BUDGET_TO_START_S:
                    # Too little left to load the thread at all: say so now
                    # rather than answer after the caller has stopped listening.
                    raise _server_busy(waited, max_runtime)
            page = await self._open_browser(
                arrived + max_runtime + settings.HARD_STOP_AFTER_BUDGET_S
                if max_runtime else None
            )
            try:
                return await self._fetch_on_page(
                    page, url, expand_deep, expand_wide, delay, buffer, notes,
                    max_runtime, nav_delay, on_progress,
                    arrived=arrived, waited=waited,
                )
            finally:
                await self._close_page()
        finally:
            self._lock.release()

    async def _fetch_on_page(
        self, page, url, expand_deep, expand_wide, delay, buffer, notes,
        max_runtime=None, nav_delay=None, on_progress=None,
        arrived=None, waited=0.0,
    ):
        # `state` accumulates completeness signals across the main page and every
        # deep-link page, so the coverage note can distinguish "we exhausted
        # every expansion control" (residual gap is Reddit-side ghosts) from "we
        # hit a limit and may have missed real content". The soft deadline lives
        # here too so the load/deeplink loops can bail gracefully. It is counted
        # from `arrived` (when the call came in, before any wait for the
        # browser); `waited` is how long that wait was, for the coverage note.
        deadline = hard_stop = None
        if max_runtime and max_runtime > 0:
            started = time.monotonic() if arrived is None else arrived
            deadline = started + max_runtime
            hard_stop = deadline + settings.HARD_STOP_AFTER_BUDGET_S
        self._loader_failures.clear()
        state = {
            "reasons": [],          # distinct incompleteness reasons, if any
            "deeplinks_followed": 0,
            "deeplink_failed": 0,
            "deeplink_capped": False,
            "deadline": deadline,
            "hard_stop": hard_stop,
            "max_runtime": max_runtime,
            "waited": waited,
            "on_progress": on_progress,
            "expand_wide": bool(expand_wide),
            "loader_failures": self._loader_failures,
        }

        # 1. Load + scrape the main thread page (heavy settle; not "light").
        await _report(state, "loading the thread page")
        began = time.monotonic()
        scraped = await self._open_and_scrape(
            page, url, expand_deep, expand_wide, delay, buffer, notes, state
        )
        post = scraped.get("post", {})
        comments = list(scraped.get("comments", []))
        _log(
            f"[main] thread page: {len(comments)} comments "
            f"({time.monotonic() - began:.1f}s)"
        )

        # A share link (/r/<sub>/s/<code>) redirects to the canonical thread;
        # use the RESOLVED url for tree-building and deep-link dedup. This also
        # keeps the permalink/subreddit accurate for any redirected URL. It is
        # the address the page had when it had loaded, noted before anything on
        # it was clicked: what the address is by now is not to be relied on.
        resolved_url = state.get("landed_on") or page.url or url
        if "/comments/" not in urlparse(resolved_url).path:
            raise Reddit2MdError(
                f"URL did not resolve to a thread (landed on {resolved_url})",
                kind="not_found",
            )
        # An address that is one comment's own page gives that comment and the
        # replies under it: one branch, to be reported as one, not as a thread
        # that came back nearly empty. Unless the page showed the whole thread,
        # which is then what the result has to be called and counted against.
        branch = _comment_in(resolved_url)
        if branch and state.get("whole_thread"):
            _log("[main] the address is one comment's own page, and it shows "
                 "the whole thread")
        elif branch:
            state["branch"] = branch
            post["branch"] = branch
            # A click there can bring other parts of the thread as well. They
            # were not asked for, and nor are the pages their links lead to.
            above, beside = _around(comments, branch)
            comments = _without(comments, beside)
            state["outside"] = above | beside

        # 2. Follow "continue this thread" deep-links (depth expansion). Once a
        # reply chain passes Reddit's depth cutoff, the rest of the subtree lives
        # on a focused permalink page rather than behind an in-page click, so we
        # visit each, scrape its subtree, and merge. The merge is purely by
        # thingid/parentid (see _build_listing), so a focused page's re-rooted
        # comments slot back into the main tree at their true position.
        if expand_deep:
            await self._follow_deeplinks(
                page, resolved_url, comments, expand_deep, expand_wide,
                delay, buffer, state, nav_delay,
            )
        elif expand_wide:
            # No link is followed, but a loader that was clicked and brought
            # nothing still has to be told. Those for replies were left alone.
            await _continuation_links(page, state)
            state["loaders_left"] = 0

        # 3. Report coverage in terms the caller can trust without recounting.
        _append_coverage_note(notes, post, comments, state, expand_deep)
        _log(
            f"[done] {len(comments)} comments, "
            f"{state['deeplinks_followed']} continuation page(s), "
            f"{time.monotonic() - began:.1f}s"
            + (f" after waiting {waited:.0f}s for another scrape"
               if waited >= settings.QUEUE_WAIT_WORTH_REPORTING_S else "")
        )

        data = _build_listing(post, comments, resolved_url)
        return data, notes

    async def _open_and_scrape(
        self, page, url, deep, wide, delay, buffer, notes, state, light=False
    ):
        """Read one page (see _read_page) inside the time the scrape has left.

        Whatever goes wrong comes out as a Reddit2MdError. On a continuation
        page that is what lets the walk list the page as not loaded and keep
        the comments it already has; a browser error that got through used to
        lose all of them.
        """
        from playwright.async_api import Error as PWError

        try:
            return await self._unless_it_crashes(
                self._read_page(page, url, deep, wide, delay, buffer, notes,
                                state, light),
                _hard_left(state),
            )
        except asyncio.TimeoutError as e:
            self._page_broken = True  # cut off in the middle of something
            raise Reddit2MdError(f"ran out of time on the page: {url}", kind="timeout") from e
        except PageStuck as e:
            self._page_broken = True
            raise PageStuck(f"{e}: {url}", kind=e.kind) from e
        except PWError as e:
            self._page_broken = True
            what = ("the browser tab crashed"
                    if self._crashed.is_set() or tab_crashed(str(e))
                    else "browser error on the page")
            raise Reddit2MdError(f"{what}: {_first_line(e)} ({url})", kind="timeout") from e
        except Reddit2MdError as e:
            if light and not await self._still_answers(page):
                self._page_broken = True
            if str(e) == "the browser tab crashed":
                raise Reddit2MdError(f"{e}: {url}", kind=e.kind) from e
            raise

    async def _read_page(
        self, page, url, deep, wide, delay, buffer, notes, state, light=False
    ):
        """Navigate to `url`, load/expand the comment feed, and extract it.

        Shared by the main thread page and every "continue this thread" focused
        permalink page. `light=True` (used for focused pages, which are small
        and load fast) uses shorter render-settle waits so deep-link-heavy
        threads don't blow past a request timeout. Raises Reddit2MdError on hard
        failures (load error, bot wall, post never rendered); returns the raw
        scraped dict on success.
        """
        from playwright.async_api import Error as PWError
        from playwright.async_api import TimeoutError as PWTimeout

        load_ms = settings.LIGHT_LOAD_TIMEOUT_MS if light else settings.INITIAL_LOAD_TIMEOUT_MS
        post_ms = settings.LIGHT_LOAD_TIMEOUT_MS if light else settings.COMMENT_WAIT_TIMEOUT_MS
        comment_ms = settings.LIGHT_COMMENT_WAIT_MS if light else settings.COMMENT_WAIT_TIMEOUT_MS

        # --- Navigate -------------------------------------------------------
        load_ms = _cap_ms(state, load_ms)
        try:
            resp = await page.goto(
                url, wait_until="domcontentloaded", timeout=load_ms
            )
        except PWTimeout as e:
            raise Reddit2MdError(f"page load timed out after "
                                 f"{load_ms // 1000}s: {url}", kind="timeout") from e
        except PWError as e:
            if await self._tab_has_crashed(e):
                raise
            raise Reddit2MdError(f"page navigation failed: {e} ({url})",
                                 kind=kind_of_browser_error(str(e))) from e

        status = resp.status if resp is not None else None
        if status is not None and status >= 400:
            raise Reddit2MdError(f"HTTP {status} loading {url}", kind=kind_of_http_status(status))

        # --- Bot-wall / login / captcha detection (req. §5) -----------------
        await self._assert_not_blocked(page, status, url)

        # --- Wait for the comment section (req. §1) -------------------------
        post_ms = _cap_ms(state, post_ms)
        try:
            await page.wait_for_selector(settings.POST_SELECTOR, timeout=post_ms)
        except PWTimeout:
            # Re-check for a bot wall that rendered late, else report cleanly.
            await self._assert_not_blocked(page, status, url)
            raise Reddit2MdError(
                f"post content never rendered within "
                f"{post_ms // 1000}s (possible bot wall or removed thread): {url}",
                kind="unreadable",
            )
        if not light and (await _progress(page, state)).get("reported") == 0:
            # The thread says it has none. Waiting the full minute for one
            # used to be most of the time such a call took.
            comment_ms = min(comment_ms, settings.NO_COMMENTS_WAIT_MS)
        try:
            await page.wait_for_selector(
                settings.COMMENT_SELECTOR, timeout=_soft_ms(state, comment_ms)
            )
        except PWTimeout:
            # A thread legitimately can have zero comments; proceed empty. What
            # it means is settled below, once the post has been read.
            pass

        # Where the page landed, before anything on it is touched. Reddit moves
        # between its pages without loading a new one, so a click on the wrong
        # thing can change the address while the thread stays on screen.
        if not light:
            state["landed_on"] = page.url
            state["thread_id"] = _thread_id(page.url)

        # --- Load + expand the comment tree (req. §1, §2) -------------------
        # Always run: scrolling is what pulls Reddit's lazy-loaded comment feed
        # into the DOM (the initial render only contains a few comments), so it
        # is needed even without expansion. The expand_* flags only gate the
        # clicking of "more replies" / "more comments" stubs inside the loop.
        await self._load_comments(page, deep, wide, delay, buffer, state, light)

        # --- Scrape ---------------------------------------------------------
        try:
            scraped = await _ask(page, state, _EXTRACT_JS)
        except PWError as e:
            if "has been closed" in str(e) or await self._tab_has_crashed(e):
                raise
            raise Reddit2MdError(f"DOM extraction failed: {e} ({url})", kind="unreadable") from e

        # What was read has to be the thread that was opened. If the page was
        # replaced by another thread's while it was being read, its post and
        # comments are that thread's, and returning them under this one's name
        # would be wrong in a way nothing downstream could notice.
        opened = state.get("thread_id")
        read = ((scraped.get("post") or {}).get("id") or "").lower()
        if opened and read and read != opened:
            raise Reddit2MdError(
                f"the page changed to another thread while it was being read "
                f"(opened {opened}, ended on {read}); nothing from it is kept: {url}",
                kind="unreadable",
            )

        # A comment's own page has to show that comment. If it does not, the
        # comments on it are some others, and taking them for the replies asked
        # for would be a wrong result that reads as a complete one.
        shown = scraped.get("comments") or []
        names = [(c.get("name") or "").lower() for c in shown]
        wanted = _comment_in(url if light else state.get("landed_on") or url)
        if wanted and not light:
            # Reddit shows the whole thread at the address of a removed comment
            # (seen 2026-12-30). Told by a comment beside the one asked for that
            # was there before anything was clicked.
            beside = _around(shown, wanted)[1]
            first = state.get("shown_at_first")
            if beside and (not first or beside & first):
                state["whole_thread"] = wanted
        # Replies to it are what a continuation page is opened for, and enough.
        replies = light and any(
            (c.get("parent_id") or "").lower() == f"t1_{wanted}"
            for c in shown
        )
        others = not light and state.get("whole_thread")
        # A stand-in that stands inside no comment may be the one asked for.
        others = others or not light and "t1_deleted" in names
        if wanted and "t1_" + wanted not in names and "" not in names and not (
            replies or others
        ):
            if not names and "t1_" + wanted in (scraped.get("feeds") or []):
                # Not a page that fell short: its feed came, and it is empty.
                raise Reddit2MdError(
                    f"Reddit shows nothing at this comment's own page; the "
                    f"comment may have been removed: {url}",
                    kind="not_found",
                )
            raise Reddit2MdError(
                f"the page does not show the comment it is for (it shows "
                f"{len(names)} other comment(s)); that comment may have been "
                f"removed: {url}",
                kind="not_found",
            )
        if not light:
            if not read:
                _add_reason(state, "the post could not be read from the page")
            if not names and not (scraped.get("post") or {}).get("num_comments"):
                notes.append("no comments rendered (thread may have none)")
        return scraped

    async def _assert_not_blocked(self, page, status, url):
        """Raise if the page is a login wall or a block page.

        A login wall is told by its address: /login itself, for a thread's own
        address can hold the word in its title ("login_page_is_broken"). A
        block page is told by its words, and only where no post is shown. On a
        thread the same words are somebody's: a comment that says "complete
        the captcha" used to fail the whole thread as blocked.
        """
        from playwright.async_api import Error as PWError

        try:
            current = page.url or ""
        except PWError:
            current = ""
        if _is_login_address(current):
            raise Reddit2MdError(f"redirected to a login wall: {current}", kind="refused")
        try:
            # Playwright puts a limit on the second of these and none on the
            # first, which a page with a hung script would never answer.
            if await asyncio.wait_for(
                page.query_selector(settings.POST_SELECTOR),
                settings.EXPANSION_CLICK_TIMEOUT_MS / 1000,
            ):
                return
            text = (await page.inner_text("body")).lower()
        except (PWError, asyncio.TimeoutError):
            text = ""
        for signal in settings.BLOCK_SIGNALS:
            if signal in text:
                raise Reddit2MdError(
                    f"bot-detection / block interstitial detected "
                    f"(matched {signal!r}, HTTP {status}): {url}. This is an "
                    "IP/session-level block upstream of the browser (not fixable "
                    "by delay/buffer or an immediate retry, which can escalate "
                    "it); it is typically intermittent -- retry later from a "
                    "different network, or use an authenticated/proxied egress.",
                    kind="refused",
                )


# --------------------------------------------------------------------------- #
# Public entry points
# --------------------------------------------------------------------------- #


def _server_busy(waited, max_runtime):
    """The error of a call that spent its budget waiting for another scrape."""
    return Reddit2MdError(
        f"server busy: another scrape was running and this "
        f"call spent {waited:.0f}s of its {max_runtime:.0f}s "
        f"time budget waiting for it. Nothing was fetched; run "
        f"this thread again once the other scrape has finished.",
        kind="busy",
    )


def _is_login_address(url):
    """True for Reddit's login pages (/login, /account/login), whatever follows."""
    parts = [part for part in urlparse(url).path.lower().split("/") if part]
    return parts[:1] == ["login"] or parts[:2] == ["account", "login"]


def _reject_json_endpoint_url(url):
    """Reject a legacy ``.json`` endpoint URL before any navigation.

    This backend renders the normal thread page, so a ``.json`` path can only
    fail -- and Reddit's HTTP 403 for it reads like a bot block rather than a
    wrong-URL mistake. The URL is never rewritten here; the caller must pass
    the plain thread URL.
    """
    if urlparse(url).path.rstrip("/").lower().endswith(".json"):
        raise Reddit2MdError(
            f"{url!r} looks like the legacy JSON-endpoint URL (its path ends in "
            "'.json'). Reddit blocks that endpoint and the playwright backend "
            "renders the normal thread page instead -- pass the plain thread "
            "URL: drop the '.json' suffix and its query string, e.g. "
            "https://www.reddit.com/r/<sub>/comments/<id>/<slug>/",
            kind="bad_request",
        )


async def fetch_playwright_async(
    url,
    expand_deep=False,
    expand_wide=False,
    delay=2.0,
    buffer=1.0,
    fetcher=None,
    max_runtime=None,
    nav_delay=None,
    on_progress=None,
):
    """Async backend: returns (listing_data, notes). See PlaywrightFetcher.fetch.

    Pass a long-lived `fetcher` (e.g. from an MCP server) to reuse a warm
    browser; omit it for a one-shot fetch that tears the browser down after.
    `max_runtime` is the soft time budget in seconds (None = no limit).
    `nav_delay` is the pause in seconds before each "continue this thread" page
    navigation (None = use `delay`).
    `on_progress` is an optional async callable handed a short status line as
    the scrape advances.
    """
    validate_url(url, allow_share=True)  # /s/ links resolve via the browser
    _reject_json_endpoint_url(url)
    own = fetcher is None
    f = fetcher or PlaywrightFetcher()
    try:
        return await f.fetch(
            url, expand_deep, expand_wide, delay, buffer, max_runtime, nav_delay,
            on_progress,
        )
    finally:
        if own:
            await f.close()


def fetch_playwright(
    url, expand_deep=False, expand_wide=False, delay=2.0, buffer=1.0,
    max_runtime=None, nav_delay=None,
):
    """Synchronous wrapper for the CLI. Returns (listing_data, notes).

    Spins up its own event loop and a throwaway browser for one fetch.
    """
    return asyncio.run(
        fetch_playwright_async(
            url,
            expand_deep=expand_deep,
            expand_wide=expand_wide,
            delay=delay,
            buffer=buffer,
            max_runtime=max_runtime,
            nav_delay=nav_delay,
        )
    )
