"""A page that hangs, crashes or crawls costs that page and nothing more: the call
still answers in time, what was read before it is kept, and the next call finds
the browser free. Run for real in headless Chromium against the fake Reddit of
test_fake_reddit.py; no request leaves the machine.
"""

import asyncio
import contextlib
import io
import os
import signal
import time
from urllib.parse import urlparse

import pytest

import reddit2md
import reddit2md_settings as settings
from reddit2md_playwright import PlaywrightFetcher, _append_coverage_note, _failure_kind
from reddit2md_time import PageStuck, _ask, _cap_ms, _hard_left, _soft_ms
from test_fake_reddit import BASE, MAIN, comment, page, wide_site

TITLE = f"{BASE}/title/"
# A script that never yields, started once the page is there to be read.
HANGS = "<script>setTimeout(() => { while (true) {} }, 250)</script>"


@pytest.fixture(autouse=True)
def short_limits(monkeypatch):
    # No name resolves, so that even a browser started without the test's own
    # answers could not reach a real site.
    monkeypatch.setattr(settings, "LAUNCH_ARGS", [
        *settings.LAUNCH_ARGS, "--host-resolver-rules=MAP * ~NOTFOUND"])
    monkeypatch.setattr(settings, "SCRIPT_LIMIT_S", 1.5)
    monkeypatch.setattr(settings, "HARD_STOP_AFTER_BUDGET_S", 1.0)
    monkeypatch.setattr(settings, "MIN_BUDGET_TO_START_S", 1.0)


def scrape(pages, *, crash_on=(), quit_on=(), slow=None, status=None, calls=1,
           budget=30, delay=0, nav_delay=0, on_progress=None):
    """Scrape MAIN `calls` times with one browser: [(markdown or the error, seconds)], log.

    The tab crashes when it asks for a path in `crash_on`, each once, and the
    whole browser goes at a path in `quit_on`. A path in `slow` is answered
    after so many seconds, and one in `status` with that status in one call:
    the first of `calls`.
    """
    crash_on, slow, results = list(crash_on), slow or {}, []
    status = dict(status or {})

    async def run():
        fetcher = PlaywrightFetcher()

        async def answer(route):
            path = urlparse(route.request.url).path
            if path in crash_on:
                crash_on.remove(path)
                # End the process behind the tab, as a crash would.
                session = await fetcher._browser.new_browser_cdp_session()
                info = await session.send("SystemInfo.getProcessInfo")
                for process in info["processInfo"]:
                    if process["type"] == "renderer":
                        os.kill(process["id"], signal.SIGKILL)
                return
            if path in quit_on:
                await fetcher._browser.close()
                return
            await asyncio.sleep(slow.get(path, 0))
            with contextlib.suppress(Exception):  # the tab may have gone since
                await route.fulfill(status=status.get(path, 200 if path in pages else 404),
                                    content_type="text/html", body=pages.get(path, ""))
        try:
            try:
                await fetcher._ensure_context()
            except Exception as e:  # noqa: BLE001
                if "Executable doesn't exist" in str(e) or "playwright install" in str(e):
                    pytest.skip("Playwright's Chromium is not installed")
                raise
            await fetcher._context.route("**/*", answer)
            for _ in range(calls):
                began = time.monotonic()
                try:
                    data, notes = await fetcher.fetch(
                        MAIN, True, True, delay, 0, max_runtime=budget,
                        nav_delay=nav_delay, on_progress=on_progress)
                    got = reddit2md._append_notes(reddit2md.to_md(data)[1], notes)
                except reddit2md.Reddit2MdError as e:
                    got = e
                results.append((got, time.monotonic() - began))
                assert not fetcher._lock.locked()
                assert not (fetcher._context and fetcher._context.pages)  # its tab is shut
                status.clear()
        finally:
            await fetcher.close()

    log = io.StringIO()
    with contextlib.redirect_stderr(log):
        asyncio.run(asyncio.wait_for(run(), 60))
    return results, log.getvalue()


def test_a_thread_page_that_hangs_fails_soon_and_frees_the_browser():
    pages = {TITLE: page(comment("a", "t3_p1", 0, replies_link=None), count=1)}
    hung = {TITLE: pages[TITLE].replace("</body>", HANGS + "</body>")}
    results, log = scrape(hung, calls=2)
    for failure, seconds in results:  # the second call is not stuck behind the first
        assert "the page stopped answering" in str(failure)
        assert seconds < 20  # it would have been for ever


def test_a_continuation_page_that_hangs_costs_that_page_alone():
    pages = wide_site()
    path = f"{BASE}/comment/q/"
    pages[path] = pages[path].replace("</body>", HANGS + "</body>")
    ((md, _),), log = scrape(pages)
    assert "body of p1" in md and "body of r1" in md  # before it and after it
    assert f"{path} (failed to load: page stopped answering)" in md
    assert "going on in a new one" in log
    assert "all expansion controls exhausted" not in md


@pytest.mark.parametrize("hangs_from", ["DOMContentLoaded", "the first script"])
def test_a_page_that_hangs_before_its_post_is_found_does_not_spoil_the_tab(
        monkeypatch, hangs_from):
    monkeypatch.setattr(settings, "LIGHT_LOAD_TIMEOUT_MS", 2500)
    monkeypatch.setattr(settings, "EXPANSION_CLICK_TIMEOUT_MS", 2500)
    monkeypatch.setattr(settings, "PROBE_LIMIT_S", 1.0)
    start = "document.addEventListener('DOMContentLoaded', () => setTimeout(hang, 0))"
    if hangs_from == "the first script":
        start = "hang()"
    pages = wide_site()
    path = f"{BASE}/comment/q/"
    pages[path] = pages[path].replace(
        "<body>", f"<body><script>function hang() {{ while (true) {{}} }} {start}</script>")
    ((md, _),), log = scrape(pages)
    assert "body of p1" in md and "body of r1" in md
    assert f"{path} (failed to load: " in md
    assert "Pages not loaded (1)" in md


def test_a_slow_page_does_not_use_up_a_replacement(monkeypatch):
    monkeypatch.setattr(settings, "LIGHT_LOAD_TIMEOUT_MS", 1000)
    pages = wide_site()
    ((md, _),), log = scrape(pages, slow={f"{BASE}/comment/q/": 3})
    assert "body of r1" in md and "Pages not loaded (1)" in md
    assert "going on in a new one" not in log


@pytest.mark.parametrize("nav_delay", [0, 0.5])
def test_a_browser_that_goes_away_keeps_the_comments_already_read(nav_delay):
    path = f"{BASE}/comment/q/"
    ((md, _),), log = scrape(wide_site(), quit_on=[path], nav_delay=nav_delay)
    assert "body of p1" in md
    assert "the browser tab failed and was not replaced" in md
    assert f"  - https://www.reddit.com{BASE}/comment/r/" in md


def test_a_pause_does_not_run_on_past_the_budget(monkeypatch):
    # One that did left no time to read the comments that were already there.
    pages = {TITLE: page(*[comment(f"a{n}", "t3_p1", 0, replies_link=None)
                           for n in range(5)], count=9)}
    ((md, seconds),), log = scrape(pages, budget=4, delay=60)
    assert md.count("- **u/") == 5
    assert "expansion incomplete (hit the 4s time budget)" in md


def test_a_report_nobody_takes_does_not_hold_the_scrape_up(monkeypatch):
    monkeypatch.setattr(settings, "REPORT_LIMIT_S", 0.05)

    async def never(message):
        await asyncio.sleep(600)

    ((md, _),), log = scrape(wide_site(), on_progress=never)
    assert "all expansion controls exhausted" in md


def test_what_failed_in_one_call_is_not_held_against_the_next():
    asks = ('<faceplate-partial loading="action" src="/svc/shreddit/more-comments/x">'
            "<button>View more comments</button></faceplate-partial><script>"
            "document.addEventListener('click', (ev) => {"
            "  const box = ev.target.closest('faceplate-partial');"
            "  if (box) { fetch(box.getAttribute('src')); box.remove(); } });</script>")
    pages = {TITLE: page(comment("a", "t3_p1", 0, replies_link=None), asks, count=1),
             "/svc/shreddit/more-comments/x": ""}
    ((first, _), (second, _)), log = scrape(
        pages, status={"/svc/shreddit/more-comments/x": 503}, calls=2)
    assert "requests for more comments failed: HTTP 503 ×1" in first
    assert "all expansion controls exhausted" in second


CRASHES = "<script>setTimeout(() => fetch('/crash'), 100)</script>"


@pytest.mark.parametrize("moment", ["loading", "waiting", "running a script"])
def test_a_tab_that_crashes_keeps_the_comments_already_read(monkeypatch, moment):
    pages = wide_site()
    path = f"{BASE}/comment/q/"
    if moment == "waiting":  # the post is there, the page's comment is not
        pages[path] = page(CRASHES, count=6)
    elif moment == "running a script":  # the first thing done there is a scroll
        pages[path] = pages[path].replace("</body>", CRASHES + "</body>")
        # Long enough that giving up on the script cannot be what ended it.
        monkeypatch.setattr(settings, "SCRIPT_LIMIT_S", 20)
    ((md, _),), log = scrape(pages, crash_on=[path if moment == "loading" else "/crash"])
    assert "body of p1" in md and "body of r1" in md
    assert f"{path} (failed to load: browser tab crashed)" in md
    assert "going on in a new one" in log


def test_a_thread_that_brings_down_every_tab_is_given_up_on(monkeypatch):
    monkeypatch.setattr(settings, "MAX_TAB_REPLACEMENTS", 1)
    pages = wide_site()
    ((md, _),), log = scrape(pages, crash_on=[f"{BASE}/comment/p/", f"{BASE}/comment/q/"])
    assert md.count("- **u/") == 3  # the thread page's own
    assert "the browser tab failed and was not replaced" in md
    assert f"  - https://www.reddit.com{BASE}/comment/r/" in md


def test_a_crawling_page_is_cut_short_soon_after_the_budget():
    # Begun inside the budget, and slower than the budget and its margin allow.
    pages = wide_site()
    ((md, seconds),), log = scrape(pages, slow={f"{BASE}/comment/q/": 20}, budget=6)
    assert seconds < 6 + 1 + 2  # the budget, the margin, and room for a busy machine
    assert "body of p1" in md
    assert "hit the 6s time budget" in md
    assert f"https://www.reddit.com{BASE}/comment/q/ (failed to load: " in md
    assert f"  - https://www.reddit.com{BASE}/comment/r/" in md


def test_a_call_waiting_behind_a_hung_one_is_told_the_server_is_busy():
    async def run():
        fetcher = PlaywrightFetcher()
        await fetcher._lock.acquire()  # held by a scrape that does not come back
        began = time.monotonic()
        with pytest.raises(reddit2md.Reddit2MdError, match="server busy"):
            await fetcher.fetch(MAIN, True, True, 0, 0, max_runtime=2)
        return time.monotonic() - began

    assert 0.9 < asyncio.run(run()) < 1.8  # its budget less what a scrape needs


def test_a_page_whose_pause_would_use_up_the_budget_is_not_begun():
    class Page:
        async def evaluate(self, script, *args):
            return {"cutoffs": [f"{MAIN.rsplit('/title', 1)[0]}/comment/x/"], "shown": []}

        async def wait_for_timeout(self, ms):
            raise AssertionError("paused for a page there is no time for")

    state = {"reasons": [], "deeplinks_followed": 0, "deeplink_failed": 0,
             "deadline": time.monotonic() + 5, "max_runtime": 210}
    asyncio.run(PlaywrightFetcher()._follow_deeplinks(
        Page(), MAIN, [], True, True, 60, 0, state))
    assert state["reasons"] == ["hit the 210s time budget"]
    assert state["deeplinks_followed"] == 0 and state["deeplink_unvisited"] == 1


def test_a_tab_that_will_not_close_takes_the_browser_with_it(monkeypatch):
    monkeypatch.setattr(settings, "CLOSE_LIMIT_S", 0.1)
    closed = []

    class Hangs:
        pages = ()

        async def close(self):
            await asyncio.sleep(30)

    class Browser:
        async def close(self):
            closed.append("browser")

    async def run():
        fetcher = PlaywrightFetcher()
        fetcher._page, fetcher._context, fetcher._browser = Hangs(), Hangs(), Browser()
        await fetcher._close_page()
        assert fetcher._context is None and fetcher._browser is None

    asyncio.run(asyncio.wait_for(run(), 5))
    assert closed == ["browser"]


def test_a_browser_that_does_not_start_is_given_up_on(monkeypatch):
    monkeypatch.setattr(settings, "START_LIMIT_S", 0.05)

    async def run():
        fetcher = PlaywrightFetcher()

        async def never():
            await asyncio.sleep(600)

        fetcher._ensure_context = never
        with pytest.raises(reddit2md.Reddit2MdError, match="the browser did not start") as told:
            await fetcher.fetch(MAIN, True, True, 0, 0, max_runtime=60)
        assert told.value.kind == "timeout"  # the next call starts from nothing
        assert not fetcher._lock.locked()

    asyncio.run(asyncio.wait_for(run(), 5))


def test_a_call_that_waited_in_line_does_not_wait_past_its_end_for_the_browser():
    async def run():
        fetcher = PlaywrightFetcher()

        async def never():
            await asyncio.sleep(600)

        fetcher._ensure_context = never
        await fetcher._lock.acquire()
        asyncio.get_running_loop().call_later(0.8, fetcher._lock.release)
        began = time.monotonic()
        with pytest.raises(reddit2md.Reddit2MdError, match="the browser did not start"):
            await fetcher.fetch(MAIN, True, True, 0, 0, max_runtime=2)
        # Two seconds of budget and one more to answer in, the wait included.
        assert time.monotonic() - began < 3.5

    asyncio.run(asyncio.wait_for(run(), 10))


@pytest.mark.parametrize("words, news_after", [
    ("Navigation failed because page crashed!", None),
    ("net::ERR_ABORTED; maybe frame was detached?", 0),
    ("net::ERR_ABORTED; maybe frame was detached?", 0.05),
], ids=["in-other-words", "after-the-news", "before-the-news"])
def test_a_crash_while_a_page_loads_is_known_however_playwright_words_it(words, news_after):
    from playwright.async_api import Error as PWError

    async def run():
        fetcher = PlaywrightFetcher()

        class Crashing:
            async def goto(self, url, **kwargs):
                if news_after is not None:
                    asyncio.get_running_loop().call_later(news_after, fetcher._crashed.set)
                    await asyncio.sleep(news_after and 0.01)
                raise PWError(f"Page.goto: {words}")

        with pytest.raises(reddit2md.Reddit2MdError, match="the browser tab crashed") as told:
            await fetcher._open_and_scrape(
                Crashing(), f"https://www.reddit.com{TITLE}", True, True, 0, 0, [], {})
        assert told.value.kind == "timeout" and fetcher._page_broken

    asyncio.run(asyncio.wait_for(run(), 5))


def test_an_address_that_holds_the_word_crashed_is_no_crash():
    from playwright.async_api import Error as PWError

    thread = f"{BASE}/my_laptop_crashed/"

    async def run():
        fetcher = PlaywrightFetcher()

        class Unreachable:
            async def goto(self, url, **kwargs):
                raise PWError(f"Page.goto: net::ERR_INTERNET_DISCONNECTED at {url}")

        with pytest.raises(reddit2md.Reddit2MdError, match="page navigation failed") as told:
            await fetcher._open_and_scrape(
                Unreachable(), f"https://www.reddit.com{thread}", True, True, 0, 0, [], {})
        assert told.value.kind == "unreachable"

    asyncio.run(asyncio.wait_for(run(), 5))


# --- a call that is withdrawn -------------------------------------------------- #

@pytest.mark.parametrize("turns", [1, 2, 3])
def test_a_browser_whose_closing_is_cut_short_is_not_used_again(turns):
    closed = []

    class Part:
        def __init__(self, name):
            self.name = name

        async def close(self):
            await asyncio.sleep(0.02)
            closed.append(self.name)

        stop = close

    async def run():
        fetcher = PlaywrightFetcher()
        fetcher._context, fetcher._browser, fetcher._pw = map(Part, ("tabs", "browser", "driver"))
        closing = asyncio.ensure_future(fetcher.close())
        for _ in range(turns):
            await asyncio.sleep(0.005)
        closing.cancel()
        with pytest.raises(asyncio.CancelledError):
            await closing
        assert fetcher._context is fetcher._browser is fetcher._pw is None
        await asyncio.sleep(0.2)

    asyncio.run(run())
    assert closed == ["tabs", "browser", "driver"]


@pytest.mark.parametrize("after", [0, 0.01, 0.3, 1.5])
def test_a_withdrawn_call_leaves_nothing_behind(after):
    pages = wide_site()

    async def run():
        fetcher = PlaywrightFetcher()

        async def answer(route):
            path = urlparse(route.request.url).path
            with contextlib.suppress(Exception):
                await route.fulfill(status=200 if path in pages else 404,
                                    content_type="text/html", body=pages.get(path, ""))
        try:
            try:
                await fetcher._ensure_context()
            except Exception as e:  # noqa: BLE001
                if "Executable doesn't exist" in str(e) or "playwright install" in str(e):
                    pytest.skip("Playwright's Chromium is not installed")
                raise
            await fetcher._context.route("**/*", answer)
            call = asyncio.ensure_future(
                fetcher.fetch(MAIN, True, True, 0, 0, max_runtime=30, nav_delay=0.2))
            await asyncio.sleep(after)
            call.cancel()
            with pytest.raises(asyncio.CancelledError):
                await call
            assert not fetcher._lock.locked()
            data, notes = await fetcher.fetch(
                MAIN, True, True, 0, 0, max_runtime=30, nav_delay=0)
            assert "all expansion controls exhausted" in " ".join(notes)
            assert not fetcher._context.pages  # nor a tab of the first call's
        finally:
            await fetcher.close()

    with contextlib.redirect_stderr(io.StringIO()):
        asyncio.run(asyncio.wait_for(run(), 60))


def test_a_call_the_client_cancels_closes_its_tab():
    """MCP cancels a call through a cancel scope, which cancels again at each wait."""
    anyio = pytest.importorskip("anyio")
    pages = wide_site()

    async def run():
        fetcher = PlaywrightFetcher()

        async def answer(route):
            path = urlparse(route.request.url).path
            with contextlib.suppress(Exception):
                await route.fulfill(status=200 if path in pages else 404,
                                    content_type="text/html", body=pages.get(path, ""))
        try:
            try:
                await fetcher._ensure_context()
            except Exception as e:  # noqa: BLE001
                if "Executable doesn't exist" in str(e) or "playwright install" in str(e):
                    pytest.skip("Playwright's Chromium is not installed")
                raise
            await fetcher._context.route("**/*", answer)
            for after in (0.1, 0.4, 0.8):
                with anyio.move_on_after(after) as scope:
                    await fetcher.fetch(MAIN, True, True, 0, 0, max_runtime=30, nav_delay=5)
                assert scope.cancelled_caught
                assert not fetcher._lock.locked()
                for _ in range(40):
                    if not fetcher._context.pages:
                        break
                    await asyncio.sleep(0.05)
                assert not fetcher._context.pages
        finally:
            await fetcher.close()

    with contextlib.redirect_stderr(io.StringIO()):
        asyncio.run(asyncio.wait_for(run(), 60))


def test_a_step_ends_with_the_call_it_belongs_to():
    ended = []

    async def step():
        try:
            await asyncio.sleep(600)
        finally:
            ended.append(True)

    async def run():
        call = asyncio.ensure_future(PlaywrightFetcher()._unless_it_crashes(step(), None))
        await asyncio.sleep(0.01)
        call.cancel()
        with pytest.raises(asyncio.CancelledError):
            await call
        assert ended

    asyncio.run(run())


# --- which tab is no longer to be used ----------------------------------------- #

def test_only_a_crash_of_the_scrapes_own_tab_counts():
    class Tab:
        def on(self, event, told):
            self.crash = told

    async def run():
        fetcher = PlaywrightFetcher()
        own, other = Tab(), Tab()
        fetcher._page = own
        for tab in (own, other):
            fetcher._watch_tab(tab)
        other.crash(other)
        assert not fetcher._page_broken and not fetcher._crashed.is_set()
        own.crash(own)
        assert fetcher._page_broken and fetcher._crashed.is_set()

    asyncio.run(run())


def test_a_tab_cut_off_in_the_middle_is_not_used_again():
    async def run():
        fetcher = PlaywrightFetcher()

        async def slow(*args):
            await asyncio.sleep(600)

        fetcher._read_page = slow
        with pytest.raises(reddit2md.Reddit2MdError, match="ran out of time on the page"):
            await fetcher._open_and_scrape(
                None, MAIN, True, True, 0, 0, [], {"hard_stop": time.monotonic()})
        assert fetcher._page_broken

    asyncio.run(run())


def test_a_tab_that_could_not_give_its_links_is_not_used_again():
    class Tab:
        async def evaluate(self, script, *args):
            raise RuntimeError("no answer")

    async def run():
        fetcher = PlaywrightFetcher()
        with contextlib.redirect_stderr(io.StringIO()):
            assert await fetcher._links_on(Tab(), {}) == ([], [], 0)
        assert fetcher._page_broken

    asyncio.run(run())


# --- the limits themselves ---------------------------------------------------- #

def test_a_wait_is_cut_to_what_is_left_and_is_never_unlimited():
    assert _cap_ms({}, 60_000) == 60_000 and _hard_left({}) is None
    assert 4_000 < _cap_ms({"hard_stop": time.monotonic() + 5}, 60_000) <= 5_000
    # Playwright reads a time-out of 0 as "no time-out".
    assert _cap_ms({"hard_stop": time.monotonic() - 5}, 60_000) >= 1
    assert _soft_ms({}, 60_000) == 60_000
    assert 4_000 < _soft_ms({"deadline": time.monotonic() + 5}, 60_000) <= 5_000
    assert _soft_ms({"deadline": time.monotonic() - 5}, 60_000) == 1


def test_a_script_that_does_not_come_back_is_given_up_on(monkeypatch):
    monkeypatch.setattr(settings, "SCRIPT_LIMIT_S", 0.05)

    class Page:
        async def evaluate(self, script, *args):
            await asyncio.sleep(30)

    with pytest.raises(PageStuck, match="the page stopped answering"):
        asyncio.run(_ask(Page(), {}, "() => 1"))


def test_the_servers_budget_and_its_margins_stay_inside_the_clients_limit():
    # Claude drops a tool call at 240 s. Read from the file, not from the
    # fixture above, which shortens the margin.
    import server
    margin = float(next(
        line.split("=")[1] for line in open(settings.__file__, encoding="utf-8")
        if line.startswith("HARD_STOP_AFTER_BUDGET_S")))
    # The tab is closed first, then all of the browser if the tab will not go.
    closing = 2 * settings.CLOSE_LIMIT_S + 1
    assert server._MAX_RUNTIME + margin + closing <= 235


@pytest.mark.parametrize("message, kind", [
    ("the browser tab crashed: Page.goto: Page crashed (https://x)", "browser tab crashed"),
    ("the page stopped answering: a script in it had not come back after 30s: https://x",
     "page stopped answering"),
    ("ran out of time on the page: https://x", "ran out of time"),
    ("browser error on the page: Target closed (https://x)", "browser error"),
])
def test_each_of_these_failures_has_a_name(message, kind):
    assert _failure_kind(message) == kind


def test_a_tab_that_was_not_replaced_leaves_one_marker():
    notes = []
    _append_coverage_note(
        notes, {"num_comments": 9}, [{"author": "a", "body": "x"}] * 3,
        {"reasons": ["the browser tab failed and was not replaced"], "deeplink_unvisited": 2},
        True)
    assert len([n for n in notes if "expansion incomplete" in n]) == 1
