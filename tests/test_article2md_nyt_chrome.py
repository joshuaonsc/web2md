"""Offline NYT tests with a simulated Chrome tab and invented article text."""

from io import BytesIO
from pathlib import Path
import quopri
import re
import subprocess
from types import SimpleNamespace

import pytest

import article2md as article
import article2md_nyt_chrome as chrome
from test_article2md import _app_with_article_tool, _session
from test_article2md_nyt_saved import (
    IMAGE, PARAGRAPHS, URL, _observed_shape_page, _short_page, saved_page,
)


OTHER = URL.replace("a-new-bridge", "a-different-story")
_command = chrome._chrome


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("WEB2MD_NYT_BROWSER", "chrome")
    monkeypatch.setattr(article, "_resolve", lambda host: {"1.1.1.1"})
    monkeypatch.setattr(chrome, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(chrome, "time", SimpleNamespace(sleep=lambda seconds: None))
    monkeypatch.setattr(chrome, "_chrome", lambda *args: pytest.fail("unexpected Chrome call"))
    monkeypatch.setattr(article, "_fetch_archive_html", lambda *a, **kw: pytest.fail("archive"))


def chrome_page():
    # Chrome saves the public byl field and a profile link, but drops JSON-LD.
    page = re.sub(b"<script.*?</script>", b"", _observed_shape_page(37))
    return (page.replace(b'<meta name="author" content="Jane Sample">',
                         b'<meta name="byl" content="By A. Writer">'
                         b'<meta property="article:author" content="https://www.nytimes.com/by/a-writer">'
                         b'<meta name="profile" content="private-account">')
            .replace(b"</header>", b'<p id="article-summary">A new link across the river.</p>'
                     b'<figure><img src="https://images.example.test/lead.jpg">'
                     b'<figcaption>View from the river.</figcaption></figure>'
                     b'<div>private-menu</div></header>')
            .replace(b"<main>", b"<nav>private-profile</nav><main>")
            .replace(b"<p>", b'<p data-user-id="private-id">', 1)
            .replace(b"</section>", b'<div hidden><p>private-hidden</p></div>'
                     b'<p style="color: red; display: none !important">private-hidden-style</p>'
                     b'<span style="visibility:hidden;">private-invisible</span>'
                     b'<aside>private-panel</aside><script>private-script</script>'
                     b'<!--private-comment--><form><input value="private-email"></form>'
                     b'<div data-testid="RelatedLinksBlock-19">private-recommendation</div>'
                     b'</section>private-tail'))


def snapshot(data, *, top=URL, source=URL):
    return (
        f"Snapshot-Content-Location: {top}\r\n"
        'Content-Type: multipart/related; boundary="boundary"\r\n\r\n\r\n--boundary\r\n'
        "Content-Type: text/html; charset=UTF-8\r\nContent-Transfer-Encoding: quoted-printable\r\n"
        f"Content-Location: {source}\r\n\r\n"
    ).encode() + quopri.encodestring(data) + (
        b"\r\n--boundary\r\nContent-Type: text/html\r\n\r\nprivate-frame\r\n--boundary--\r\n"
    )


def call_mcp():
    return _session(_app_with_article_tool(), lambda client: client.call_tool(
        "article_to_markdown", {"url": URL, "vault": "nyt_bpc"}
    ))


@pytest.mark.parametrize("url", [
    URL.replace("/business/", "/%62usiness/"), URL.replace("/business/", "/../"),
    URL + "?next=https://example.com", URL + "?redirect=%2Faccount", URL + "?a=" + "x" * 2048,
    URL.replace("www.nytimes.com", "www.nytimes.com.evil.example"),
    URL.replace("www.nytimes.com", "user@www.nytimes.com"),
    URL.replace("www.nytimes.com", "www.nytimes.com:443"),
    "https://www.nytimes.com/myaccount/sign-out",
])
def test_rejects_unsafe_urls_before_lookup_or_launch(monkeypatch, url):
    monkeypatch.setattr(article, "_resolve", lambda host: pytest.fail("unexpected DNS lookup"))
    monkeypatch.setattr(article, "_run_worker", lambda *a: pytest.fail("unexpected worker"))
    with pytest.raises(article.Article2MdError) as caught:
        article.fetch_article(url, vault="nyt_bpc")
    assert caught.value.kind == "bad_request"


def test_browser_setting_is_explicit_and_independent_of_wsj(monkeypatch):
    monkeypatch.setenv("WEB2MD_NYT_BROWSER", "bogus")
    with pytest.raises(article.Article2MdError, match="WEB2MD_NYT_BROWSER") as caught:
        article.fetch_article(URL, vault="nyt_bpc")
    assert caught.value.kind == "internal"
    monkeypatch.setenv("WEB2MD_WSJ_BROWSER", "chrome")
    monkeypatch.delenv("WEB2MD_NYT_BROWSER")
    assert article._nyt_browser() == "chromium"
    monkeypatch.setenv("WEB2MD_NYT_BROWSER", " Chrome ")
    monkeypatch.setenv("WEB2MD_WSJ_BROWSER", "chromium")
    assert article._nyt_browser() == "chrome" and article._wsj_browser() == "chromium"
    submitted = URL.replace("https://www.", "http://") + "?smid=nyt-share#section"
    assert article._nyt_chrome_url(submitted) == URL + "?smid=nyt-share"


def test_mcp_gets_one_verified_story_and_public_metadata(monkeypatch):
    calls = []
    run = article._run_worker

    def worker(filename, request, data, *args):
        calls.append(filename)
        if filename == "article2md_nyt_chrome.py":
            assert request == {"url": URL} and data == b""
            clean = chrome._article_html(chrome_page(), URL)
            assert "private-" not in clean and "/by/a-writer" not in clean
            return {"status": "ok", "url": URL, "html": clean}
        return run(filename, request, data, *args)

    monkeypatch.setattr(article, "_run_worker", worker)
    result = call_mcp()
    md = result.content[0].text
    assert not result.isError and "[outcome] ok" in md
    assert "regular Google Chrome" in md and "headless Chromium" not in md
    assert "A. Writer" in md and "2026-12-17" in md and "A bridge for the town" in md
    assert "A new link across the river." in md and "View from the river." in md
    assert md.count("[image") == 3 and IMAGE in md
    assert "The future bridge." in md and "Construction at the river." in md
    assert "private-" not in md and "Vault used: nyt_bpc." in md
    assert all(para in md for para in PARAGRAPHS)
    assert [int(n) for n in re.findall(r"Fixture paragraph (\d+)", md)] == list(range(1, 34))
    assert calls == ["article2md_nyt_chrome.py", "article2md_extract.py"]


def test_chrome_refusal_never_retries_or_switches_workers(monkeypatch):
    calls = []

    def refuse(filename, *args):
        calls.append(filename)
        return {"status": "error", "kind": "refused", "error": "publisher verification page"}

    monkeypatch.setattr(article, "_run_worker", refuse)
    result = call_mcp()
    assert result.isError and "Outcome: refused" in result.content[0].text
    assert calls == ["article2md_nyt_chrome.py"]


def test_worker_cannot_introduce_a_session_query_into_the_result(monkeypatch):
    monkeypatch.setattr(article, "_run_worker", lambda *args: {
        "status": "ok", "url": URL + "?private=token", "html": "<article>Text</article>",
    })
    monkeypatch.setattr(article, "_extract_content", lambda *a, **kw: pytest.fail("extractor"))
    with pytest.raises(article.Article2MdError, match="invalid article result") as caught:
        article.fetch_article(URL, vault="nyt_bpc")
    assert "private" not in str(caught.value)


@pytest.mark.parametrize("outcome", ["saving", "changed", "timeout", "missing", "cancelled", "bad"])
def test_tab_ownership_and_private_file_cleanup(monkeypatch, outcome):
    calls, paths = [], []

    def command(action, *args):
        calls.append(action)
        if action == "open":
            assert args == (URL + "?smid=share",)
            return "71 83"
        assert args[:3] == ("71", "83", URL)
        if action == "save":
            path = Path(args[-1])
            paths.append(path)
            assert path.parent.stat().st_mode & 0o077 == 0
            if outcome == "cancelled":
                chrome._cancel(15, None)
            if outcome == "missing":
                return "saving"
            path.write_bytes(b"bad" if outcome == "bad" else snapshot(chrome_page()))
            return "saving" if outcome == "bad" else outcome
        return "closed"

    monkeypatch.setattr(chrome, "_chrome", command)
    if outcome == "saving":
        result = chrome.render(URL + "?smid=share")
        assert result["url"] == URL and "private-" not in result["html"]
        assert "A. Writer" in result["html"]
    else:
        with pytest.raises(SystemExit if outcome == "cancelled" else article.Article2MdError):
            chrome.render(URL + "?smid=share")
    assert calls == ["open", "save", "close"]
    assert not paths[0].parent.exists()


@pytest.mark.parametrize("top, source", [
    (OTHER, URL), (URL, OTHER), (OTHER, OTHER), (URL, "https://example.com/private"),
    (URL + "?private=token", URL + "?private=token"),
])
def test_snapshot_addresses_must_agree_and_match_the_requested_page(top, source):
    with pytest.raises(article.Article2MdError, match="different page"):
        chrome._read_snapshot(BytesIO(snapshot(saved_page(), top=top, source=source)), URL)


def test_snapshot_is_bounded_and_only_the_first_part_is_read(monkeypatch):
    raw = snapshot(saved_page())
    stream = BytesIO(raw)
    source, data = chrome._read_snapshot(stream, URL)
    assert source == URL and data.strip() == saved_page()
    assert b"private-frame" in stream.read()
    for bad in (b"", b"x" * 17000, raw.split(b"\r\n--boundary\r\nContent-Type: text/html\r\n\r\n")[0],
                raw.replace(b"quoted-printable", b"binary")):
        with pytest.raises(ValueError):
            chrome._read_snapshot(BytesIO(bad), URL)
    monkeypatch.setattr(chrome, "MAX_ARCHIVE_HTML_BYTES", 100)
    with pytest.raises(article.Article2MdError, match="too large"):
        chrome._read_snapshot(BytesIO(raw), URL)


@pytest.mark.parametrize("data, reason", [
    (saved_page().replace(URL.encode(), OTHER.encode()), "did not identify"),
    (saved_page().replace(b"<h1 ", b"<h1>Other</h1><h1 "), "did not identify"),
    (saved_page().replace(b"</article>", b'<section name="articleBody"></section></article>'),
     "more than one"),
    (saved_page().replace(b"<section ", b'<section style="display:none" '), "did not display"),
    (_short_page(), "preview"),
    (_observed_shape_page(12, preview=True).replace(b'data-testid="optimistic-', b'hidden data-testid="optimistic-'),
     "preview"),
    (b"<p>nytimes.com Please enable JS and disable any ad blocker</p>", "verification"),
    (saved_page().replace(b"<body>", b'<body><iframe src="https://geo.captcha-delivery.com/captcha"></iframe>'),
     "verification"),
    (b'<form><input type="password"></form>', "sign-in"),
    (saved_page().replace(b"<body>", b'<body><div id="gateway-content">Sign in</div>'), "sign-in"),
    (b"", "unreadable"),
], ids=["wrong-story", "headings", "bodies", "hidden-body", "short", "truncated", "challenge", "iframe",
        "login", "subscription", "empty"])
def test_unverified_pages_are_not_returned(data, reason):
    with pytest.raises(article.Article2MdError, match=reason) as caught:
        chrome._article_html(data, URL)
    assert caught.value.kind == ("refused" if reason in ("verification", "sign-in") else "unreadable")


def test_unsupported_platform_never_opens_chrome(monkeypatch):
    monkeypatch.setattr(chrome, "sys", SimpleNamespace(platform="linux"))
    with pytest.raises(article.Article2MdError, match="requires macOS"):
        chrome.render(URL)


def test_mac_permission_error_is_actionable_and_redacted(monkeypatch):
    def denied(command, **kwargs):
        assert command == ["/usr/bin/osascript", "-", "open", URL]
        assert kwargs["input"] == chrome._CHROME and URL not in chrome._CHROME
        return subprocess.CompletedProcess(command, 1, "", "private-value (-1743)")

    monkeypatch.setattr(subprocess, "run", denied)
    with pytest.raises(article.Article2MdError, match="Automation") as caught:
        _command("open", URL)
    assert "private-value" not in str(caught.value)
