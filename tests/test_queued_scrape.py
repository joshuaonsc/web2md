"""One scrape runs at a time. A call that has to wait for the browser pays for
the wait out of its own time budget, so it still answers inside the limit its
caller is counting down (no browser here: the page work is faked)."""

import asyncio
import time

import pytest

import reddit2md
import reddit2md_playwright as backend
import reddit2md_settings as settings
from reddit2md_playwright import (
    PlaywrightFetcher, _append_coverage_note, _budget_reason,
)

URL = "https://www.reddit.com/r/python/comments/abc123/title/"
ARGS = (URL, True, True, 0, 0)  # url, expand_deep, expand_wide, delay, buffer


class FakePage:
    url = URL

    def set_default_timeout(self, ms):
        pass

    async def close(self):
        pass

    async def evaluate(self, script, *args):
        return []

    async def wait_for_timeout(self, ms):
        pass


class FakeContext:
    pages = ()

    async def new_page(self):
        return FakePage()


def _fetcher(seen):
    """A fetcher with no browser, whose page work only records how it was
    called."""
    fetcher = PlaywrightFetcher()

    async def ensure_context():
        seen["browser_used"] = True
        fetcher._context = FakeContext()

    async def fetch_on_page(page, url, deep, wide, delay, buffer, notes,
                            max_runtime=None, nav_delay=None, on_progress=None,
                            arrived=None, waited=0.0):
        seen.update(arrived=arrived, waited=waited, max_runtime=max_runtime)
        return "data", notes

    fetcher._ensure_context = ensure_context
    fetcher._fetch_on_page = fetch_on_page
    return fetcher


def _fetch_behind_another_scrape(fetcher, busy_for, **kwargs):
    """Call fetch() while the browser is taken for `busy_for` seconds."""
    async def run():
        await fetcher._lock.acquire()
        called_at = time.monotonic()
        call = asyncio.ensure_future(fetcher.fetch(*ARGS, **kwargs))
        await asyncio.sleep(busy_for)
        fetcher._lock.release()
        return called_at, await call

    return asyncio.run(run())


@pytest.fixture
def quick(monkeypatch):
    """Scale the thresholds down so the tests wait milliseconds, not seconds."""
    monkeypatch.setattr(settings, "QUEUE_WAIT_WORTH_REPORTING_S", 0.01)
    monkeypatch.setattr(settings, "MIN_BUDGET_TO_START_S", 0.15)


def test_a_call_with_the_browser_to_itself_starts_its_budget_at_once(quick):
    seen = {}
    before = time.monotonic()
    asyncio.run(_fetcher(seen).fetch(*ARGS, max_runtime=210))
    assert before <= seen["arrived"] <= time.monotonic()
    assert seen["waited"] < 0.01


def test_a_call_that_waits_has_the_wait_counted_from_its_arrival(quick):
    seen, progress = {}, []

    async def on_progress(message):
        progress.append(message)

    called_at, _ = _fetch_behind_another_scrape(
        _fetcher(seen), 0.05, max_runtime=210, on_progress=on_progress)
    assert seen["waited"] >= 0.04  # the two clocks do not start together
    # The clock handed on is the arrival time, not the time the browser came free.
    assert abs(seen["arrived"] - called_at) < 0.02
    assert progress == ["waiting for another scrape to finish"]


def test_nobody_is_told_about_a_wait_that_did_not_happen(quick):
    progress = []

    async def on_progress(message):
        progress.append(message)

    asyncio.run(_fetcher({}).fetch(*ARGS, max_runtime=210, on_progress=on_progress))
    assert progress == []


def test_a_call_that_waited_its_budget_away_fails_at_once_and_says_why(quick, capsys):
    seen = {}
    with pytest.raises(reddit2md.Reddit2MdError) as failure:
        # 0.25s budget, 0.15s wait: 0.10s left, under the 0.15s needed to start.
        _fetch_behind_another_scrape(_fetcher(seen), 0.15, max_runtime=0.25)
    message = str(failure.value)
    assert message.startswith("server busy: another scrape was running")
    assert "Nothing was fetched" in message
    assert seen == {}  # no browser, no page: nothing was started
    assert "for another scrape to finish" in capsys.readouterr().err


def test_a_call_with_enough_left_goes_ahead(quick):
    seen = {}
    _, (data, notes) = _fetch_behind_another_scrape(
        _fetcher(seen), 0.05, max_runtime=10)
    assert data == "data" and seen["browser_used"] is True


def test_a_wait_never_fails_a_call_that_has_no_time_budget(quick):
    seen = {}
    _fetch_behind_another_scrape(_fetcher(seen), 0.2, max_runtime=None)
    assert seen["max_runtime"] is None and seen["waited"] >= 0.19


def test_a_small_budget_alone_is_not_mistaken_for_a_busy_server(quick):
    # Under the start threshold, but nothing was waited for: go ahead.
    seen = {}
    asyncio.run(_fetcher(seen).fetch(*ARGS, max_runtime=0.05))
    assert seen["browser_used"] is True


def test_the_deadline_is_measured_from_arrival():
    captured = {}
    fetcher = PlaywrightFetcher()

    async def fake_open_and_scrape(page, url, deep, wide, delay, buffer, notes,
                                   state, light=False):
        captured.update(state)
        return {"post": {"title": "T", "num_comments": 0}, "comments": []}

    fetcher._open_and_scrape = fake_open_and_scrape
    arrived = time.monotonic() - 40  # the call came in 40 seconds ago
    asyncio.run(fetcher._fetch_on_page(
        FakePage(), URL, True, True, 0, 0, [], 100, None, None,
        arrived=arrived, waited=40))
    assert captured["deadline"] == pytest.approx(arrived + 100)
    assert captured["waited"] == 40


def test_the_deadline_still_starts_now_for_callers_that_pass_no_arrival_time():
    captured = {}
    fetcher = PlaywrightFetcher()

    async def fake_open_and_scrape(page, url, deep, wide, delay, buffer, notes,
                                   state, light=False):
        captured.update(state)
        return {"post": {"title": "T", "num_comments": 0}, "comments": []}

    fetcher._open_and_scrape = fake_open_and_scrape
    before = time.monotonic()
    asyncio.run(fetcher._fetch_on_page(
        FakePage(), URL, True, True, 0, 0, [], 100, None, None))
    assert before + 100 <= captured["deadline"] <= time.monotonic() + 100
    assert captured["waited"] == 0


def test_the_coverage_note_says_when_the_budget_went_on_waiting():
    assert _budget_reason({"max_runtime": 210, "waited": 95.4}) == (
        "hit the 210s time budget, 95s of it spent waiting for another scrape "
        "to finish")
    assert _budget_reason({"max_runtime": 210, "waited": 0.2}) == (
        "hit the 210s time budget")
    assert _budget_reason({"max_runtime": 210}) == "hit the 210s time budget"


def test_a_last_page_cut_off_after_a_wait_in_line_names_the_wait():
    # The hard stop ends the walk inside a page, before any step looks at the budget.
    notes = []
    _append_coverage_note(
        notes, {"num_comments": 50}, [{"author": "a", "body": "x"}] * 40,
        {"reasons": [], "max_runtime": 210, "waited": 95, "deeplink_failed": 1,
         "deeplink_failures": {"ran out of time": 1}}, True)
    (marker,) = [n for n in notes if "expansion incomplete" in n]
    assert "95s of it spent waiting for another scrape to finish" in marker


def test_through_the_server_the_second_of_two_calls_is_told_the_server_was_busy(
        quick, monkeypatch):
    pytest.importorskip("mcp")
    from mcp.shared.memory import (
        create_connected_server_and_client_session as connect,
    )
    import server

    fetcher = PlaywrightFetcher()

    async def ensure_context():
        fetcher._context = FakeContext()

    async def slow_fetch_on_page(page, url, *args, **kwargs):
        await asyncio.sleep(0.2)  # the first scrape keeps the browser this long
        return backend._build_listing({"title": "T"}, [], url), []

    fetcher._ensure_context = ensure_context
    fetcher._fetch_on_page = slow_fetch_on_page
    monkeypatch.setattr(server, "_fetcher", fetcher)
    monkeypatch.setattr(server, "_MAX_RUNTIME", 0.3)  # 0.1s left after the wait

    async def run():
        async with connect(server.mcp._mcp_server) as client:
            async def call(wait):
                await asyncio.sleep(wait)
                return await client.call_tool("reddit_to_markdown", {"url": URL})
            return await asyncio.gather(call(0), call(0.02))

    first, second = asyncio.run(run())
    assert first.isError is False
    assert first.content[0].text.startswith("# T")
    assert second.isError is True
    text = second.content[0].text
    assert "FAILED: server busy: another scrape was running" in text
    # The diagnostic log is this call's own, and shows the wait.
    assert "for another scrape to finish" in text.split("Diagnostic log:")[1]
