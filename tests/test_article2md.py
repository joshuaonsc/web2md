"""article2md scaffold: the pieces around the placeholder fetch, and the tool's
connection to the MCP server (dormant until article2md.IMPLEMENTED is True).

No network: name lookups are stubbed, and the command-line runs use an address
written as a number, which needs no lookup."""

import asyncio
import socket
import subprocess
import sys
from pathlib import Path

import pytest

import article2md

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "article2md.py"
PUBLIC = "1.1.1.1"
URL = "https://news.example.com/2026/a-story"
NUMERIC_URL = f"https://{PUBLIC}/a-story"
_REAL_GETADDRINFO = socket.getaddrinfo
ARTICLE = {
    "title": "A Story",
    "body": "First paragraph.\n\nSecond paragraph.",
    "author": "A. Writer",
    "site": "Example News",
    "published": "2026-01-02",
}

# Tests of the placeholder itself step aside once the real fetch is written.
placeholder = pytest.mark.skipif(
    article2md.IMPLEMENTED, reason="fetch_article has been written")


@pytest.fixture(autouse=True)
def forbid_article_test_network(monkeypatch):
    def blocked(*args, **kwargs):
        raise AssertionError("article tests must not make network calls")

    def guarded_getaddrinfo(host, *args, **kwargs):
        if host == "localhost":
            return _REAL_GETADDRINFO(host, *args, **kwargs)
        return blocked(host, *args, **kwargs)

    monkeypatch.setattr(article2md.requests.sessions.Session, "request", blocked)
    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket.socket, "connect_ex", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", guarded_getaddrinfo)


def _points_to(monkeypatch, *addresses):
    monkeypatch.setattr(article2md, "_resolve", lambda host: set(addresses))


def _fetches(monkeypatch, article=None):
    monkeypatch.setattr(article2md, "fetch_article",
                        lambda url, vault, *, allow_local=False, snapshot="newest":
                        dict(article or ARTICLE))


def _run(*args):
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True, text=True, timeout=60,
    )


# --- the placeholder -------------------------------------------------------- #

@placeholder
def test_fetch_is_a_placeholder_that_says_so():
    with pytest.raises(article2md.Article2MdError, match="not implemented yet"):
        article2md.fetch_article(URL)


@placeholder
def test_command_line_reports_the_placeholder_cleanly(tmp_path):
    proc = _run(NUMERIC_URL, "-o", str(tmp_path))
    assert proc.returncode == 1
    assert proc.stderr.startswith("error: ")
    assert "Traceback" not in proc.stderr
    assert "not implemented yet" in proc.stderr
    assert list(tmp_path.iterdir()) == []


# --- which addresses are accepted ------------------------------------------ #

@pytest.mark.parametrize("url", [
    None, "", "not a url", "example.com/story", "ftp://example.com/story",
    "file:///etc/hosts", "javascript:alert(1)", "https://", "https:///story",
    "https://user:pw@example.com/story", "https://example.com@127.0.0.1/",
    "http://[::1", "http://a..b/story", "http://exa mple.com/story",
    "http://%31%32%37.0.0.1/",
])
def test_only_http_addresses_without_a_login_are_accepted(url, monkeypatch):
    _points_to(monkeypatch, PUBLIC)  # a public lookup must not rescue these
    with pytest.raises(article2md.Article2MdError, match="not a valid article URL"):
        article2md.validate_url(url)


@pytest.mark.parametrize("address", [
    "127.0.0.1", "10.0.0.5", "172.16.3.4", "192.168.1.1", "169.254.169.254",
    "100.64.0.1", "0.0.0.0", "::1", "fe80::1", "fd00::1", "::ffff:192.168.1.1",
    "::7f00:1", "64:ff9b::c0a8:101", "2002:c0a8:101::", "not-an-address",
])
def test_names_pointing_at_this_machine_or_its_network_are_refused(
        address, monkeypatch):
    _points_to(monkeypatch, address)
    with pytest.raises(article2md.Article2MdError, match="public internet address"):
        article2md.validate_url(URL)


def test_one_private_address_among_public_ones_is_enough_to_refuse(monkeypatch):
    _points_to(monkeypatch, PUBLIC, "192.168.1.1")
    with pytest.raises(article2md.Article2MdError, match="public internet address"):
        article2md.validate_url(URL)


def test_a_name_with_no_addresses_is_refused(monkeypatch):
    _points_to(monkeypatch)
    with pytest.raises(article2md.Article2MdError, match="public internet address"):
        article2md.validate_url(URL)


@pytest.mark.parametrize("url", [
    "http://127.0.0.1:3000/mcp", "http://192.168.1.1/", "http://[::1]/",
    "http://[fe80::1%25en0]/", "http://[::7f00:1]/", "http://[64:ff9b::7f00:1]/",
    "http://[::ffff:1.1.1.1]/", "http://localhost:3000/",
    # Look-alike spellings a browser would turn into 127.0.0.1.
    "http://１２７.０.０.１/", "http://127。0。0。1/",
])
def test_local_addresses_are_refused_without_stubbing_anything(url):
    with pytest.raises(article2md.Article2MdError, match="public internet address"):
        article2md.validate_url(url)


@pytest.mark.parametrize("url", [
    "http://2130706433/", "http://0x7f.1/", "http://0177.0.0.1/",
    "http://127.1/", "http://0x7f000001/", "http://017700000001/",
    "http://127.0.0.1./", "http://0x/",
])
def test_numeric_addresses_in_any_other_spelling_are_refused(url, monkeypatch):
    # Decimal, hex, octal and shortened spellings of 127.0.0.1. A browser reads
    # all of them as loopback; the system lookup reads some of them otherwise
    # (macOS takes 0177.0.0.1 for the public 177.0.0.1), so it is never asked.
    def must_not_resolve(host):
        raise AssertionError("asked the system to interpret a numeric address")

    monkeypatch.setattr(article2md, "_resolve", must_not_resolve)
    with pytest.raises(article2md.Article2MdError, match="plain a.b.c.d form"):
        article2md.validate_url(url)


def test_public_addresses_are_accepted(monkeypatch):
    _points_to(monkeypatch, PUBLIC, "2606:4700:4700::1111")
    article2md.validate_url(URL)  # must not raise
    article2md.validate_url("HTTPS://News.Example.COM./2026/a-story")


def test_plain_numeric_public_addresses_need_no_lookup(monkeypatch):
    def must_not_resolve(host):
        raise AssertionError("looked up an address that was already a number")

    monkeypatch.setattr(article2md, "_resolve", must_not_resolve)
    article2md.validate_url(NUMERIC_URL)
    article2md.validate_url("http://[2606:4700:4700::1111]/a-story")


def test_international_names_are_looked_up_in_their_ascii_form(monkeypatch):
    asked = []

    def record(host):
        asked.append(host)
        return {PUBLIC}

    monkeypatch.setattr(article2md, "_resolve", record)
    article2md.validate_url("https://bücher.example/a-story")
    assert asked == ["xn--bcher-kva.example"]


def test_a_failed_lookup_is_a_clean_error(monkeypatch):
    def fail(host):
        raise socket.gaierror(8, "nodename nor servname provided, or not known")

    monkeypatch.setattr(article2md, "_resolve", fail)
    with pytest.raises(article2md.Article2MdError, match="cannot look up"):
        article2md.validate_url(URL)


def test_allow_local_skips_the_address_check_but_not_the_shape_check(monkeypatch):
    def must_not_resolve(host):
        raise AssertionError("looked the name up despite allow_local")

    monkeypatch.setattr(article2md, "_resolve", must_not_resolve)
    article2md.validate_url("http://localhost:8000/fixture.html", allow_local=True)
    with pytest.raises(article2md.Article2MdError, match="not a valid article URL"):
        article2md.validate_url("file:///etc/hosts", allow_local=True)


# --- the Markdown layout ---------------------------------------------------- #

def test_layout_of_a_full_article():
    title, md = article2md.to_md(
        {**ARTICLE, "url": URL, "notes": ["read from the page itself"]})
    assert title == "A Story"
    lines = md.split("\n")
    assert lines[:6] == [
        "# A Story", "",
        f"<{URL}>", "",
        "*By A. Writer — Example News — 2026-01-02*", "",
    ]
    assert lines[6].startswith("*Recorded: ") and lines[7] == ""
    assert "First paragraph.\n\nSecond paragraph." in md
    assert md.endswith("---\n## Retrieval Notes\n\n- read from the page itself")


def test_optional_parts_are_left_out_when_missing():
    _, md = article2md.to_md({"title": "T", "body": "text"}, requested_url=URL)
    assert f"<{URL}>" in md  # falls back to the address that was asked for
    assert "By " not in md and "Retrieval Notes" not in md
    assert md.endswith("\n\ntext")


def test_the_address_actually_read_wins_over_the_one_asked_for():
    _, md = article2md.to_md(
        {"title": "T", "body": "text", "url": "https://other.example/x"},
        requested_url=URL)
    assert "<https://other.example/x>" in md and URL not in md


def test_a_missing_title_gets_a_stand_in():
    title, md = article2md.to_md({"body": "text"})
    assert title == "Untitled article"
    assert md.startswith("# Untitled article\n")


@pytest.mark.parametrize("body", [None, "", "   \n "])
def test_an_article_with_no_text_is_a_failure_not_an_empty_document(body):
    with pytest.raises(article2md.Article2MdError, match="no article text"):
        article2md.to_md({"title": "T", "body": body})


def test_slug_for_the_file_name():
    assert article2md.slugify("Hello, World!") == "hello-world"
    assert article2md.slugify("???") == "article"


# --- validate, fetch, write ------------------------------------------------- #

def test_the_address_is_checked_before_anything_is_fetched(monkeypatch):
    def must_not_fetch(url, vault, *, allow_local=False):
        raise AssertionError("fetched an address that should have been refused")

    monkeypatch.setattr(article2md, "fetch_article", must_not_fetch)
    _points_to(monkeypatch, "192.168.1.1")
    with pytest.raises(article2md.Article2MdError, match="public internet address"):
        article2md.build_markdown(URL)


def test_command_line_writes_the_file_and_prints_its_path(
        monkeypatch, tmp_path, capsys):
    _points_to(monkeypatch, PUBLIC)
    _fetches(monkeypatch)
    monkeypatch.setattr(sys, "argv", ["article2md.py", URL, "-o", str(tmp_path)])
    article2md.main()
    saved = tmp_path / "a-story.md"
    assert capsys.readouterr().out.strip() == str(saved)
    text = saved.read_text(encoding="utf-8")
    assert text.startswith("# A Story\n") and f"<{URL}>" in text


def test_command_line_rejects_a_bad_address_cleanly(tmp_path):
    proc = _run("file:///etc/hosts", "-o", str(tmp_path))
    assert proc.returncode == 1
    assert proc.stderr.startswith("error: ")
    assert "Traceback" not in proc.stderr
    assert list(tmp_path.iterdir()) == []


def test_help_exits_zero():
    proc = _run("--help")
    assert proc.returncode == 0
    assert "--output-dir" in proc.stdout


# --- the connection to the MCP server -------------------------------------- #

def _server():
    pytest.importorskip("mcp")
    import server
    return server


def _session(app, coro_fn):
    from mcp.shared.memory import (
        create_connected_server_and_client_session as connect,
    )

    async def run():
        async with connect(app._mcp_server) as client:
            return await coro_fn(client)

    return asyncio.run(run())


def _app_with_article_tool():
    server = _server()
    from mcp.server.fastmcp import FastMCP

    app = FastMCP("test")
    server.register_article_tool(app)
    return app


def _call(url):
    return _session(_app_with_article_tool(), lambda client: client.call_tool(
        "article_to_markdown", {"url": url}))


def test_server_offers_the_tool_exactly_when_the_module_is_implemented():
    listed = _session(_server().mcp, lambda client: client.list_tools()).tools
    expected = ["reddit_to_markdown"]
    if article2md.IMPLEMENTED:
        expected.insert(0, "article_to_markdown")
    assert sorted(tool.name for tool in listed) == expected


def test_setting_implemented_is_all_it_takes_to_offer_the_tool():
    pytest.importorskip("mcp")
    code = (
        "import asyncio, article2md; article2md.IMPLEMENTED = True; "
        "import server; "
        "print(sorted(t.name for t in asyncio.run(server.mcp.list_tools())))"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        cwd=REPO, capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "['article_to_markdown', 'reddit_to_markdown']"


def test_tool_is_labelled_like_the_reddit_tool():
    (tool,) = _session(_app_with_article_tool(),
                       lambda client: client.list_tools()).tools
    assert tool.name == "article_to_markdown"
    assert tool.title == "Article to Markdown"
    assert tool.annotations.readOnlyHint is True
    assert tool.annotations.openWorldHint is True
    assert tool.outputSchema is None
    assert list(tool.inputSchema["properties"]) == ["url", "vault", "snapshot"]
    assert tool.inputSchema["required"] == ["url"]
    vault = tool.inputSchema["properties"]["vault"]
    assert vault["anyOf"][0]["enum"] == list(article2md.SUPPORTED_VAULTS)
    assert {
        "archive.is", "ft_app", "wsj_referrer", "wapo_crawler", "nyt_bpc",
    } <= set(article2md.SUPPORTED_VAULTS)
    assert vault["default"] is None
    snapshot = tool.inputSchema["properties"]["snapshot"]
    assert snapshot["type"] == "string"
    assert snapshot["default"] == "newest"


@pytest.mark.parametrize("snapshot", ["latest_readable", "20260201123045"])
def test_mcp_and_cli_pass_the_selected_copy_to_the_same_reader(monkeypatch, tmp_path, snapshot):
    calls = []

    def fetch(url, vault, *, allow_local, snapshot):
        calls.append((url, vault, allow_local, snapshot))
        return dict(ARTICLE)

    _points_to(monkeypatch, PUBLIC)
    monkeypatch.setattr(article2md, "fetch_article", fetch)
    result = _session(
        _app_with_article_tool(),
        lambda client: client.call_tool("article_to_markdown", {"url": URL, "snapshot": snapshot}),
    )
    assert not result.isError
    monkeypatch.setattr(sys, "argv", ["article2md.py", URL, "--snapshot", snapshot, "-o", str(tmp_path)])
    article2md.main()
    assert calls == [(URL, "archive.is", False, snapshot)] * 2


def test_snapshot_selection_is_refused_for_ft_app_before_any_browser_or_lookup():
    result = _session(
        _app_with_article_tool(),
        lambda client: client.call_tool("article_to_markdown", {
            "url": URL, "vault": "ft_app", "snapshot": "latest_readable",
        }),
    )
    assert result.isError
    assert "FAILED: snapshot selection is only available for archive.is" in result.content[0].text


def test_tool_schema_rejects_an_unlisted_vault_before_calling_the_handler():
    result = _session(
        _app_with_article_tool(),
        lambda client: client.call_tool(
            "article_to_markdown", {"url": URL, "vault": "smry.ai"}
        ),
    )
    assert result.isError is True
    assert "archive.is" in result.content[0].text


def test_ft_app_uses_the_same_mcp_tool_and_output(monkeypatch):
    url = "https://www.ft.com/content/12345678-90ab-4cde-8f01-234567890abc"
    _points_to(monkeypatch, PUBLIC)
    app_url = url.replace("www.", "app.")

    def read(submitted, target, cancel):
        assert (submitted, target) == (url, app_url)
        assert not cancel.is_set()
        return "The story.", {
            "title": "FT headline", "author": "A. Writer",
            "site": "Financial Times", "published": "2026-12-13",
        }, target, ["Vault used: ft_app."]

    monkeypatch.setattr(article2md, "_read_ft_app", read)
    result = _session(
        _app_with_article_tool(),
        lambda client: client.call_tool("article_to_markdown", {"url": url, "vault": "ft_app"}),
    )
    assert not result.isError
    text = result.content[0].text
    assert text.startswith(f"# FT headline\n\n<{app_url}>\n\n*By A. Writer — Financial Times — 2026-12-13*")
    assert "*Recorded: " in text
    assert "The story.\n\n---\n## Retrieval Notes\n\n- Vault used: ft_app." in text
    assert "## Processing Log" in text
    assert text.endswith(f"[size] this result: {len(text)} characters, log included\n```")
    assert "archive.is" not in text


def test_ft_app_rejects_other_publishers_as_a_tool_error():
    result = _session(
        _app_with_article_tool(),
        lambda client: client.call_tool("article_to_markdown", {"url": URL, "vault": "ft_app"}),
    )
    assert result.isError
    assert "FAILED: ft_app requires a Financial Times article" in result.content[0].text


def test_tool_returns_one_copy_of_the_markdown(monkeypatch):
    _points_to(monkeypatch, PUBLIC)
    _fetches(monkeypatch)
    result = _call(URL)
    assert result.isError is False
    assert len(result.content) == 1 and result.structuredContent is None
    assert result.content[0].text.startswith("# A Story\n")


@pytest.mark.parametrize("url, points_to, reason", [
    ("file:///etc/hosts", PUBLIC, "not a valid article URL"),
    (URL, "127.0.0.1", "public internet address"),
])
def test_tool_failures_are_flagged_and_keep_their_reason(
        monkeypatch, url, points_to, reason):
    _points_to(monkeypatch, points_to)
    result = _call(url)
    assert result.isError is True
    text = result.content[0].text
    assert "FAILED: " in text and reason in text


def test_a_fetch_failure_reaches_the_client_as_a_flagged_error(monkeypatch):
    def fail(url, vault, *, allow_local=False, snapshot="newest"):
        raise article2md.Article2MdError("the page could not be read")

    _points_to(monkeypatch, PUBLIC)
    monkeypatch.setattr(article2md, "fetch_article", fail)
    result = _call(URL)
    assert result.isError is True
    assert "FAILED: the page could not be read" in result.content[0].text


def test_server_success_uses_reddit_log_format_and_reports_window_and_result_size(
        monkeypatch, capsys):
    server = _server()

    def build(url, allow_local=False, vault=article2md.DEFAULT_VAULT, cancel_event=None,
              snapshot=None):
        assert vault is None
        assert snapshot == "newest"
        assert cancel_event is not None
        print("[article2md] archive request host=archive.is status=200", file=sys.stderr)
        return "A Story", "# A Story\n\nA fixture article."

    monkeypatch.setattr(article2md, "build_markdown", build)
    result = _call(URL)

    assert result.isError is False
    assert len(result.content) == 1 and result.structuredContent is None
    text = result.content[0].text
    assert (f"## Processing Log\n```\n[server] {server._VERSION.line()}\n"
            "[article2md] archive request") in text
    assert text.endswith(f"[size] this result: {len(text)} characters, log included\n```")
    out, err = capsys.readouterr()
    assert out == ""
    assert "article_to_markdown started: news.example.com" in err
    assert "article_to_markdown finished in" in err
    assert "news.example.com," in err and "characters" in err


def test_server_failure_is_flagged_and_written_to_the_window_log(monkeypatch, capsys):
    server = _server()

    def fail(url, allow_local=False, vault=article2md.DEFAULT_VAULT, cancel_event=None,
             snapshot=None):
        print("[article2md] archive request host=archive.is status=503", file=sys.stderr)
        raise article2md.Article2MdError("archive.is returned HTTP 503")

    monkeypatch.setattr(article2md, "build_markdown", fail)
    result = _call(URL)

    assert result.isError is True
    assert "FAILED: archive.is returned HTTP 503" in result.content[0].text
    assert "[article2md] archive request host=archive.is status=503" in result.content[0].text
    assert "[size]" not in result.content[0].text
    out, err = capsys.readouterr()
    assert out == ""
    assert "article_to_markdown started: news.example.com" in err
    assert "article_to_markdown failed after" in err
    assert "news.example.com, archive.is returned HTTP 503" in err


@pytest.mark.parametrize("fails", [False, True])
def test_extractor_diagnostics_keep_local_paths_out_of_client_results(
        monkeypatch, capsys, fails):
    local_path = "/private/tmp/article2md-fixture/lib.py"

    def build(url, **kwargs):
        article2md._log_worker_output(
            f"Traceback (most recent call last):\n  File \"{local_path}\", line 1",
            "article extraction",
        )
        if fails:
            raise article2md.Article2MdError("could not inspect the archive.is response")
        return "A Story", "# A Story\n\nA fixture article."

    monkeypatch.setattr(article2md, "build_markdown", build)
    result = _call(URL)
    text = result.content[0].text

    assert result.isError is fails
    assert "article extraction emitted 2 stderr lines" in text
    assert local_path not in text
    assert "Traceback" not in text
    out, err = capsys.readouterr()
    assert out == ""
    assert local_path in err


@pytest.mark.parametrize("lines, reason", [
    (["raise SystemExit(3)"], r"^article extraction stopped without a result \(exit 3\)$"),
    (["print('no result here')"], "^article extraction returned an invalid result$"),
    (["print('[1, 2]')"], "^article extraction returned an invalid result$"),
    (["import json", "print(json.dumps({'status': 'odd'}))"],
     "^article extraction returned an invalid result$"),
])
def test_an_extractor_that_stops_is_reported_as_the_extraction(
        monkeypatch, tmp_path, lines, reason):
    """The same function runs the FT browser, and each failure names the work
    that stopped."""
    (tmp_path / "article2md_extract.py").write_text(
        "".join(line + chr(10) for line in lines))
    monkeypatch.setattr(article2md, "__file__", str(tmp_path / "article2md.py"))
    with pytest.raises(article2md.Article2MdError, match=reason):
        article2md._extract_archive_content(
            b"<html></html>", f"https://archive.is/20260302080000/{URL}", URL)
    assert not article2md._ACTIVE_EXTRACTORS


def test_an_extractor_that_cannot_start_is_reported_as_the_extraction(monkeypatch):
    def refuse(*args, **kwargs):
        raise OSError("no such program")

    monkeypatch.setattr(article2md.subprocess, "Popen", refuse)
    with pytest.raises(
            article2md.Article2MdError, match="^could not start article extraction$"):
        article2md._extract_archive_content(
            b"<html></html>", f"https://archive.is/20260302080000/{URL}", URL)


def test_server_trims_to_the_configured_result_cap(monkeypatch):
    server = _server()
    monkeypatch.setattr(server, "_ARTICLE_MAX_RESULT_CHARS", 800)
    monkeypatch.setattr(
        article2md,
        "build_markdown",
        lambda url, **kwargs: (
            "A Story",
            "# A Story\n\n*Recorded: 2026-01-02T00:00:00+00:00*\n\n"
            + ("Article paragraph.\n\n" * 200)
            + "\n\n---\n## Retrieval Notes\n\n- Original URL retained.",
        ),
    )

    result = _call(URL)
    text = result.content[0].text
    assert result.isError is False
    assert len(text) <= 800
    assert "Article text was further truncated" in text
    assert text.endswith(f"[size] this result: {len(text)} characters, log included\n```")


@placeholder
def test_tool_reports_the_placeholder_as_a_failure(monkeypatch):
    _points_to(monkeypatch, PUBLIC)
    result = _call(URL)
    assert result.isError is True
    text = result.content[0].text
    assert "FAILED: " in text and "not implemented yet" in text
