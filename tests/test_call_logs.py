"""Each tool call's log holds its own lines, even when calls overlap."""

import asyncio
import io
import sys

import pytest

pytest.importorskip("mcp")

from mcp.shared.memory import (  # noqa: E402
    create_connected_server_and_client_session as connect,
)

import reddit2md  # noqa: E402
import reddit2md_playwright  # noqa: E402
import server  # noqa: E402

URL = "https://www.reddit.com/r/python/comments/abc123/{}/"


def _tag(url):
    return url.rstrip("/").rsplit("/", 1)[-1]


def _log_lines(text):
    return [line for line in text.splitlines() if line.startswith("[")]


def _overlapping(monkeypatch, fake_fetch, calls):
    """Start the given (tag, arguments) calls a moment apart, so that every one
    is in flight while the first is still running; return their result texts."""
    monkeypatch.setattr(server, "fetch_playwright_async", fake_fetch)

    async def run():
        async with connect(server.mcp._mcp_server) as client:
            async def call(position, tag, arguments):
                await asyncio.sleep(0.01 * position)
                result = await client.call_tool(
                    "reddit_to_markdown", {"url": URL.format(tag), **arguments})
                return result
            return await asyncio.gather(*(
                call(i, tag, arguments) for i, (tag, arguments) in enumerate(calls)))

    return asyncio.run(run())


def _scraper(fail=()):
    """A stand-in scrape that logs three lines, one browser at a time like the
    real fetcher, and fails for the tags listed in `fail`."""
    browser = None

    async def fake_fetch(url, **kwargs):
        nonlocal browser
        browser = browser or asyncio.Lock()
        tag = _tag(url)
        async with browser:
            for i in range(3):
                print(f"[{tag}] cycle {i}", file=sys.stderr)
                await asyncio.sleep(0.02)
        if tag in fail:
            raise reddit2md.Reddit2MdError(f"{tag} could not be read")
        return reddit2md_playwright._build_listing({"title": tag}, [], url), []

    return fake_fetch


def test_overlapping_calls_each_get_their_own_log(monkeypatch):
    first, second, third = _overlapping(
        monkeypatch, _scraper(), [("first", {}), ("second", {}), ("third", {})])
    for tag, result in (("first", first), ("second", second), ("third", third)):
        assert result.isError is False
        text = result.content[0].text
        assert text.startswith(f"# {tag}")
        assert _log_lines(text.split("## Processing Log")[1]) == [
            f"[{tag}] cycle {i}" for i in range(3)]


def test_a_failed_call_reports_its_own_log_and_leaves_the_other_alone(monkeypatch):
    bad, good = _overlapping(
        monkeypatch, _scraper(fail={"bad"}), [("bad", {}), ("good", {})])
    assert bad.isError is True
    bad_text = bad.content[0].text
    assert "FAILED: bad could not be read" in bad_text
    assert _log_lines(bad_text.split("Diagnostic log:")[1]) == [
        f"[bad] cycle {i}" for i in range(3)]
    assert good.isError is False
    assert _log_lines(good.content[0].text.split("## Processing Log")[1]) == [
        f"[good] cycle {i}" for i in range(3)]


def test_the_json_backend_logs_to_its_own_call_from_its_worker_thread(monkeypatch):
    def fake_build_markdown(url, **kwargs):
        print(f"[{_tag(url)}] fetched over http", file=sys.stderr)
        return "T", f"# {_tag(url)}"

    monkeypatch.setattr(server, "build_markdown", fake_build_markdown)
    playwright_call, json_call = _overlapping(
        monkeypatch, _scraper(),
        [("browser", {}), ("legacy", {"backend": "json"})])
    assert _log_lines(json_call.content[0].text) == ["[legacy] fetched over http"]
    assert _log_lines(playwright_call.content[0].text) == [
        f"[browser] cycle {i}" for i in range(3)]


def test_stderr_is_left_working_and_empty_handed_after_calls(monkeypatch):
    _overlapping(monkeypatch, _scraper(), [("first", {}), ("second", {})])
    assert server._call_log.get() is None
    print("still writable", file=sys.stderr)  # must not raise


def test_writes_outside_a_call_reach_the_real_stream():
    real, log = io.StringIO(), io.StringIO()
    proxy = server._PerCallStderr(real)
    proxy.write("before\n")
    with server._capture_log(log):
        proxy.write("during\n")
        proxy.flush()
    proxy.write("after\n")
    assert real.getvalue() == "before\nafter\n"
    assert log.getvalue() == "during\n"


def test_everything_else_asked_of_stderr_is_answered_by_the_real_stream():
    class Real(io.StringIO):
        def isatty(self):
            return True

    proxy = server._PerCallStderr(Real())
    assert proxy.isatty() is True
    assert proxy.encoding is None  # StringIO's own answer, passed through
