"""What server.py shows an MCP client, checked over an in-memory connection
(no port, no network, no browser)."""

import asyncio
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("mcp")

from mcp.shared.memory import (  # noqa: E402
    create_connected_server_and_client_session as connect,
)

import reddit2md_playwright  # noqa: E402
import server  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
URL = "https://www.reddit.com/r/python/comments/abc123/title/"
# Claude's connector gives one tool call this long before discarding the result.
CLIENT_TOOL_TIMEOUT_S = 240


def _with_client(coro_fn):
    async def run():
        async with connect(server.mcp._mcp_server) as client:
            return await coro_fn(client)

    return asyncio.run(run())


def _fake_scrape(monkeypatch, messages=()):
    async def fake_fetch(url, **kwargs):
        on_progress = kwargs["on_progress"]
        for message in messages:
            await on_progress(message)
        listing = reddit2md_playwright._build_listing({"title": "T"}, [], url)
        return listing, ["a coverage note"]

    monkeypatch.setattr(server, "fetch_playwright_async", fake_fetch)


def test_server_introduces_itself_by_the_project_name():
    # The converters keep their own names (reddit2md, reddit_to_markdown); the
    # server that hosts them carries the project's.
    assert server.mcp.name == "web2md"


def test_tool_is_labelled_and_its_parameters_are_unchanged():
    async def check(client):
        tools = {t.name: t for t in (await client.list_tools()).tools}
        return tools["reddit_to_markdown"]

    tool = _with_client(check)
    assert tool.name == "reddit_to_markdown"
    assert tool.title == "Reddit thread to Markdown"
    assert tool.annotations.readOnlyHint is True
    assert tool.annotations.openWorldHint is True
    assert tool.outputSchema is None
    assert "raise to avoid bot detection" not in tool.description
    assert "neither" in tool.description and "HTTP 429" in tool.description
    # For clients that never see the project instructions: the description
    # itself says the server runs one scrape at a time, and what overlap costs.
    assert "one scrape at a time" in tool.description
    assert "server busy" in " ".join(tool.description.split())
    props = tool.inputSchema["properties"]
    assert list(props) == ["url", "expand_deep", "expand_wide", "full",
                           "delay", "buffer", "backend"]
    assert tool.inputSchema["required"] == ["url"]
    assert props["delay"]["default"] == 2.0
    assert props["buffer"]["default"] == 1.0
    assert props["backend"]["default"] == "playwright"
    assert all(props[k]["default"] is False
               for k in ("expand_deep", "expand_wide", "full"))


@pytest.mark.parametrize("arguments, reason", [
    ({"url": "https://example.com/not-reddit"}, "not a valid Reddit thread URL"),
    ({"url": URL + ".json?limit=500"}, "legacy JSON-endpoint"),
    ({"url": URL, "backend": "bogus"}, "unknown backend"),
])
def test_failure_is_flagged_as_an_error_and_keeps_its_text(arguments, reason):
    result = _with_client(
        lambda client: client.call_tool("reddit_to_markdown", arguments))
    assert result.isError is True
    text = result.content[0].text
    assert "FAILED: " in text and "Diagnostic log:" in text
    assert reason in text


def test_success_is_not_an_error(monkeypatch):
    _fake_scrape(monkeypatch)
    result = _with_client(
        lambda client: client.call_tool("reddit_to_markdown", {"url": URL}))
    assert result.isError is False
    # One copy of the document: a single text block, nothing mirrored into
    # structured content.
    assert len(result.content) == 1
    assert result.structuredContent is None
    text = result.content[0].text
    assert text.startswith("# T")
    assert "## Coverage Notes" in text and "- a coverage note" in text


def test_progress_reaches_a_client_that_asks_for_it(monkeypatch):
    _fake_scrape(monkeypatch, ["loading the thread page",
                               "main page, pass 1: 3 comments loaded"])
    events = []

    async def on_progress(progress, total, message):
        events.append((progress, total, message))

    result = _with_client(lambda client: client.call_tool(
        "reddit_to_markdown", {"url": URL}, progress_callback=on_progress))
    assert result.isError is False
    assert events == [
        (1.0, None, "loading the thread page"),
        (2.0, None, "main page, pass 1: 3 comments loaded"),
    ]


def test_a_client_that_does_not_ask_still_gets_its_result(monkeypatch):
    _fake_scrape(monkeypatch, ["loading the thread page"])
    result = _with_client(
        lambda client: client.call_tool("reddit_to_markdown", {"url": URL}))
    assert result.isError is False


def test_tool_function_still_callable_directly(monkeypatch):
    seen = {}

    async def fake_fetch(url, **kwargs):
        seen.update(kwargs)
        return reddit2md_playwright._build_listing({"title": "T"}, [], url), []

    monkeypatch.setattr(server, "fetch_playwright_async", fake_fetch)
    md = asyncio.run(server.reddit_to_markdown(URL, full=True))
    assert md.startswith("# T")
    assert seen["on_progress"] is None
    assert seen["expand_deep"] is True and seen["expand_wide"] is True


@pytest.mark.parametrize("value, expected", [
    (None, "210.0"), ("180", "180.0"), ("0", "None"),
])
def test_time_budget_default_and_override(value, expected):
    env = {k: v for k, v in os.environ.items() if k != "REDDIT2MD_MAX_RUNTIME"}
    if value is not None:
        env["REDDIT2MD_MAX_RUNTIME"] = value
    proc = subprocess.run(
        [sys.executable, "-c", "import server; print(server._MAX_RUNTIME)"],
        cwd=REPO, env=env, capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == expected
    if value is None:
        # The budget is checked between steps, so the default has to leave room
        # for the longest one before the client stops waiting.
        assert float(expected) <= CLIENT_TOOL_TIMEOUT_S - 25
