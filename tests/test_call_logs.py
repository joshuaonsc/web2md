"""Each tool call's log holds its own lines, even when calls overlap, and the
server's own window gets a line when a call starts and when it ends. A log opens
with the version of the code. A finished result's closes with its outcome and
the length of that result, and the window's closing line gives the same number."""

import asyncio
import io
import re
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


SIZE_LINE = r"\[size\] this result: (\d+) characters, log included"
# The stand-in scrapes here write no Coverage Notes, so nothing vouches for them.
OUTCOME_LINE = "[outcome] incomplete"


def _server_line():
    """What this checkout says of itself; test_live_version.py tests the words."""
    return f"[server] {server._VERSION.line()}"


def _scrape_lines(text):
    """A finished result's log lines, less the one that opens it, with the
    version, and the two that close it, with its outcome and its size."""
    lines = _log_lines(text)
    assert re.fullmatch(SIZE_LINE, lines[-1])
    assert lines[-2] == OUTCOME_LINE
    assert lines[0] == _server_line()
    return lines[1:-2]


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
        assert _scrape_lines(text.split("## Processing Log")[1]) == [
            f"[{tag}] cycle {i}" for i in range(3)]


def test_a_failed_call_reports_its_own_log_and_leaves_the_other_alone(monkeypatch):
    bad, good = _overlapping(
        monkeypatch, _scraper(fail={"bad"}), [("bad", {}), ("good", {})])
    assert bad.isError is True
    bad_text = bad.content[0].text
    assert "FAILED: bad could not be read" in bad_text
    assert _log_lines(bad_text.split("Diagnostic log:")[1]) == [
        _server_line(), *(f"[bad] cycle {i}" for i in range(3))]
    assert good.isError is False
    assert _scrape_lines(good.content[0].text.split("## Processing Log")[1]) == [
        f"[good] cycle {i}" for i in range(3)]


def test_the_json_backend_logs_to_its_own_call_from_its_worker_thread(monkeypatch):
    def fake_build_markdown(url, **kwargs):
        print(f"[{_tag(url)}] fetched over http", file=sys.stderr)
        return "T", f"# {_tag(url)}"

    monkeypatch.setattr(server, "build_markdown", fake_build_markdown)
    playwright_call, json_call = _overlapping(
        monkeypatch, _scraper(),
        [("browser", {}), ("legacy", {"backend": "json"})])
    assert _scrape_lines(json_call.content[0].text) == ["[legacy] fetched over http"]
    assert _scrape_lines(playwright_call.content[0].text.split("## Processing Log")[1]) == [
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


# --- the server's own record of each call ------------------------------------ #

def _window(capsys):
    """The lines the server wrote in its own window, clock times removed."""
    lines = [line for line in capsys.readouterr().err.splitlines()
             if line.startswith("[web2md] ")]
    assert all(re.match(r"\[web2md\] \d\d:\d\d:\d\d ", line) for line in lines)
    return [line[len("[web2md] 00:00:00 "):] for line in lines]


def _complete(n, reported):
    return [f"{n} comments captured of {reported} reported; all expansion controls "
            "exhausted (no deep-links remaining). Capture complete."]


def test_a_call_is_announced_when_it_starts_and_when_it_ends(monkeypatch, capsys):
    async def fake_fetch(url, **kwargs):
        print("[load] cycle 1", file=sys.stderr)
        return reddit2md_playwright._build_listing({"title": "T"}, [], url), _complete(267, 231)

    (result,) = _overlapping(monkeypatch, fake_fetch, [("title", {})])
    started, ended = _window(capsys)
    assert started == "reddit_to_markdown started: r/python/comments/abc123"
    closing = re.fullmatch(
        r"reddit_to_markdown finished in \d+\.\ds: r/python/comments/abc123, "
        r"267 comments captured of 231 reported, complete, (\d+) characters", ended)
    assert closing
    # The record is the server's: none of it travels back in the result.
    assert "[web2md]" not in result.content[0].text
    assert "[load] cycle 1" in result.content[0].text
    # The length it gives is the length of what the client received.
    assert int(closing.group(1)) == len(result.content[0].text)


@pytest.mark.parametrize("note, said", [
    ("51 comments captured of 80 reported; expansion incomplete (hit the 210s time "
     "budget). Renderable comments may be missing.", "51 comments captured of 80 reported, incomplete"),
    ("9 comments captured of 9 reported; depth expansion not requested (run with full).",
     "9 comments captured of 9 reported, depth not expanded"),
    ("7 comments captured; all expansion controls exhausted (...). Capture complete.",
     "7 comments captured, complete"),
])
def test_the_closing_line_says_how_the_scrape_came_out(note, said):
    assert server._outcome(["Followed 3 'continue this thread' deep-link(s).", note]) == said


def test_the_closing_line_copes_with_no_coverage_notes():
    assert server._outcome(None) == "" and server._outcome([]) == ""


def test_a_failed_call_is_announced_with_its_reason(monkeypatch, capsys):
    (bad,) = _overlapping(monkeypatch, _scraper(fail={"bad"}), [("bad", {})])
    started, ended = _window(capsys)
    assert re.fullmatch(
        r"reddit_to_markdown failed after \d+\.\ds: r/python/comments/abc123, "
        r"bad could not be read", ended)
    # A failure is not a result to be measured: no size, there or in its text.
    assert "[size]" not in bad.content[0].text


def test_a_call_cut_short_is_announced_as_cancelled(monkeypatch, capsys):
    async def slow_fetch(url, **kwargs):
        await asyncio.sleep(30)

    monkeypatch.setattr(server, "fetch_playwright_async", slow_fetch)

    async def run():
        call = asyncio.ensure_future(server.reddit_to_markdown(URL.format("title")))
        await asyncio.sleep(0.05)
        call.cancel()
        with pytest.raises(asyncio.CancelledError):
            await call

    asyncio.run(run())
    started, ended = _window(capsys)
    assert started == "reddit_to_markdown started: r/python/comments/abc123"
    assert re.fullmatch(
        r"reddit_to_markdown cancelled after \d+\.\ds: r/python/comments/abc123", ended)


def test_overlapping_calls_can_be_told_apart_in_the_window(monkeypatch, capsys):
    monkeypatch.setattr(server, "fetch_playwright_async", _scraper())

    async def run():
        async with connect(server.mcp._mcp_server) as client:
            await asyncio.gather(
                client.call_tool("reddit_to_markdown", {"url": URL.replace("abc123", "one").format("t")}),
                client.call_tool("reddit_to_markdown", {"url": URL.replace("abc123", "two").format("t")}),
            )

    asyncio.run(run())
    lines = _window(capsys)
    assert len(lines) == 4
    for thread in ("r/python/comments/one", "r/python/comments/two"):
        assert sum(thread in line for line in lines) == 2


@pytest.mark.parametrize("url, label", [
    ("https://www.reddit.com/r/python/comments/abc123/a_title/?utm=1", "r/python/comments/abc123"),
    ("https://www.reddit.com/r/python/comments/abc123/comment/def456/", "r/python/comments/abc123"),
    ("https://www.reddit.com/r/python/s/AbCdEf1234", "r/python/s/AbCdEf1234"),
    ("not a url", "not a url"),
])
def test_a_thread_is_named_by_what_identifies_it(url, label):
    assert server._thread_label(url) == label


# --- how large the result was ------------------------------------------------ #

def test_a_finished_result_closes_its_log_with_its_own_length(monkeypatch):
    # The project instructions lean on this line being the last thing in a
    # result: the reading model is told that a result without it did not
    # arrive whole.
    (result,) = _overlapping(monkeypatch, _scraper(), [("title", {})])
    text = result.content[0].text
    assert text.endswith(
        f"[title] cycle 2\n{OUTCOME_LINE}\n"
        f"[size] this result: {len(text)} characters, log included\n```")


def test_a_result_with_nothing_logged_still_gives_its_length(monkeypatch):
    monkeypatch.setattr(server, "build_markdown", lambda url, **kwargs: ("T", "# quiet"))
    (result,) = _overlapping(monkeypatch, _scraper(), [("quiet", {"backend": "json"})])
    text = result.content[0].text
    assert text == (
        f"# quiet\n\n---\n## Processing Log\n```\n{_server_line()}\n{OUTCOME_LINE}\n"
        f"[size] this result: {len(text)} characters, log included\n```")


@pytest.mark.parametrize("target", [100, 1_000, 10_000, 100_000])
def test_the_length_given_counts_its_own_digits(target):
    # Writing the number changes the length it reports. Results on either side
    # of each power of ten are where a count taken too early would be one out.
    sizes = []
    for body in range(max(0, target - 160), target + 3):
        result, size = server._with_log("x" * body, "[done] 1 comments\n", "complete")
        assert len(result) == size
        assert f"[size] this result: {size} characters, log included" in result
        sizes.append(size)
    # What stands around the body is itself longer than 100 characters.
    assert target == 100 or min(sizes) < target - 1 < target + 1 < max(sizes)


def test_the_size_line_stands_on_a_line_of_its_own():
    # A log that does not end its last line must not run into it.
    result, size = server._with_log("# T", "[load] cut short", "complete")
    assert _log_lines(result) == [
        "[load] cut short", "[outcome] complete", f"[size] this result: {size} characters, log included"]


def test_characters_are_counted_as_python_counts_them():
    result, size = server._with_log("caf\u00e9 \U0001F600", "", "complete")
    assert size == len(result) and "caf\u00e9 \U0001F600" in result
