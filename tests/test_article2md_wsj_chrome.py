"""Mac Chrome WSJ worker tests. No real browser, profile, network or Apple Events."""

from io import BytesIO
from pathlib import Path
import quopri
import subprocess
from types import SimpleNamespace

import pytest

import article2md as article
import article2md_wsj_chrome as chrome
from test_article2md_wsj import URL, SENTENCE, call_mcp


OTHER = URL.replace("1234abcd", "4567abcd")
ALIAS = URL.replace("/business/", "/articles/")
_run_chrome_command = chrome._chrome


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("WEB2MD_WSJ_BROWSER", "chrome")
    monkeypatch.setattr(article, "_resolve", lambda host: {"1.1.1.1"})
    monkeypatch.setattr(chrome, "_chrome", lambda *args: pytest.fail("unexpected Chrome command"))


def page(*, canonical=URL, count=8, declared=200, extra=""):
    paras = "".join(
        f'<p data-type="paragraph">In district {n}, {SENTENCE}</p>' for n in range(count)
    )
    return (
        '<!doctype html><html><head><meta charset="utf-8">'
        f'<link rel="canonical" href="{canonical}">'
        f'<meta property="og:url" content="{canonical}">'
        '<meta name="article.access" content="paid">'
        f'<meta property="article:word_count" content="{declared}">'
        '<meta name="author" content="A. Writer">'
        '<meta property="article:published_time" content="2026-12-14T12:00:00Z">'
        '<meta property="og:title" content="The council meets">'
        '<meta name="profile" content="private-account"></head>'
        '<body><nav>private-account</nav><main><h1>The council meets</h1>'
        '<h2 class="css-styles-NormalDek">A bridge is planned for the old crossing</h2>'
        '<h2>private-panel</h2>'
        '<article><p>private-recommendation</p></article>'
        f'<article>{paras}<figure><img src="https://images.example/bridge.jpg">'
        '<figcaption>The bridge at dusk.</figcaption></figure>'
        '<form><input value="private-account"></form><script>private-account</script>'
        '<div data-testid="author-module-bio">private-bio</div>'
        '<div hidden><p data-type="paragraph">private-hidden</p></div>'
        f'</article>private-tail{extra}</main></body></html>'
    ).encode()


def saved(data, *, top=URL, source=URL):
    return (
        f'Snapshot-Content-Location: {top}\r\n'
        'Content-Type: multipart/related; boundary="web2md"\r\n\r\n\r\n--web2md\r\n'
        'Content-Type: text/html\r\nContent-Transfer-Encoding: quoted-printable\r\n'
        f'Content-Location: {source}\r\n\r\n'
    ).encode() + quopri.encodestring(data) + (
        b'\r\n--web2md\r\nContent-Type: text/html\r\n\r\nprivate-other-frame\r\n--web2md--\r\n'
    )


@pytest.mark.parametrize("url", [
    "https://www.wsj.com/account/sign-out", "https://www.wsj.com/foo/../example-story-1234abcd",
    "https://www.wsj.com/foo%2fbar/example-story-1234abcd",
    URL + "?next=https://another.example/", URL + "?a=" + "x" * 2048,
    URL.replace("www.wsj.com", "www.wsj.com.evil.example"),
    URL.replace("www.wsj.com", "user@www.wsj.com"),
    URL.replace("www.wsj.com", "www.wsj.com:443"),
])
def test_regular_profile_rejects_non_article_targets_before_lookup(monkeypatch, url):
    monkeypatch.setattr(article, "_resolve", lambda host: pytest.fail("DNS"))
    monkeypatch.setattr(article, "_run_worker", lambda *args: pytest.fail("browser"))
    with pytest.raises(article.Article2MdError) as caught:
        article.fetch_article(url, vault="wsj_referrer")
    assert caught.value.kind == "bad_request"


def test_operator_selects_chrome_for_wsj_only(monkeypatch):
    assert article._wsj_chrome_url(URL.replace("https://www.", "http://") +
                                   "?mod=article_inline#link") == URL + "?mod=article_inline"
    monkeypatch.setenv("WEB2MD_WSJ_BROWSER", "wrong")
    with pytest.raises(article.Article2MdError, match="WEB2MD_WSJ_BROWSER") as caught:
        article.fetch_article(URL, vault="wsj_referrer")
    assert caught.value.kind == "internal"
    monkeypatch.delenv("WEB2MD_WSJ_BROWSER")
    assert article._wsj_browser() == "chromium"


def test_chrome_worker_handoff_and_mcp_result(monkeypatch):
    calls = []
    run = article._run_worker

    def worker(filename, request, data, *args):
        calls.append(filename)
        if filename == "article2md_wsj_chrome.py":
            assert request == {"url": URL} and data == b""
            return {"status": "ok", "url": URL, "html": chrome._article_html(page(), URL)}
        return run(filename, request, data, *args)

    monkeypatch.setattr(article, "_run_worker", worker)
    result = call_mcp()
    assert not result.isError
    md = result.content[0].text
    assert "regular Google Chrome" in md and "headless Chromium" not in md
    assert "A. Writer" in md and "2026-12-14" in md and "The council" in md
    assert "A bridge is planned for the old crossing" in md
    assert "[image](https://images.example/bridge.jpg)" in md and "The bridge at dusk." in md
    assert "private-" not in md and "[outcome] ok" in md
    assert calls == ["article2md_wsj_chrome.py", "article2md_extract.py"]


def test_chrome_refusal_is_final(monkeypatch):
    calls = []

    def refuse(filename, *args):
        calls.append(filename)
        return {"status": "error", "kind": "refused", "error": "publisher verification page"}

    monkeypatch.setattr(article, "_run_worker", refuse)
    result = call_mcp()
    assert result.isError and "Outcome: refused" in result.content[0].text
    assert calls == ["article2md_wsj_chrome.py"]


@pytest.mark.parametrize("outcome", ["saved", "changed", "timeout", "cancelled", "broken"])
def test_tab_ownership_cleanup_and_private_files(monkeypatch, outcome):
    calls, paths = [], []

    def command(action, *args):
        calls.append(action)
        if action == "open":
            assert args == (URL,)
            return "71 83"
        assert args[:3] == ("71", "83", "/example-story-1234abcd")
        if action == "save":
            path = Path(args[-1])
            paths.append(path)
            assert path.parent.stat().st_mode & 0o077 == 0
            path.write_bytes(saved(page()) if outcome != "broken" else b"bad")
            if outcome == "cancelled":
                chrome._cancel(15, None)
            return "saved" if outcome == "broken" else outcome
        return "closed"

    monkeypatch.setattr(chrome, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(chrome, "_chrome", command)
    if outcome == "saved":
        result = chrome.render(URL)
        assert result["url"] == URL and "private-" not in result["html"]
        assert result["html"].count('data-type="paragraph"') == 8
        assert "The bridge at dusk." in result["html"]
    else:
        with pytest.raises(SystemExit if outcome == "cancelled" else article.Article2MdError):
            chrome.render(URL)
    assert calls == ["open", "save", "close"]
    assert not paths[0].parent.exists()


@pytest.mark.parametrize("top, source", [(OTHER, URL), (URL, OTHER), (OTHER, OTHER),
                                          (URL, "https://evil.example/secret")])
def test_both_snapshot_addresses_must_match(top, source):
    with pytest.raises(article.Article2MdError, match="different page"):
        chrome._read_snapshot(BytesIO(saved(page(), top=top, source=source)), URL)


def test_section_redirect_and_first_mime_part_only():
    stream = BytesIO(saved(page()))
    source, data = chrome._read_snapshot(stream, ALIAS)
    assert source == URL and data.strip() == page()
    assert b"private-other-frame" in stream.read()


def test_invalid_or_overlarge_snapshot_is_rejected(monkeypatch):
    raw = saved(page())
    for bad in (b"", b"x" * 17000, raw.split(b"--web2md\r\nContent-Type: text/html\r\n\r\n")[0],
                raw.replace(b"quoted-printable", b"binary")):
        with pytest.raises(ValueError):
            chrome._read_snapshot(BytesIO(bad), URL)
    monkeypatch.setattr(chrome, "MAX_ARCHIVE_HTML_BYTES", 100)
    with pytest.raises(article.Article2MdError, match="too large"):
        chrome._read_snapshot(BytesIO(raw), URL)


@pytest.mark.parametrize("data, reason", [
    (page(canonical=OTHER), "did not identify"),
    (page(canonical="https://evil.example/secret"), "did not identify"),
    (page(count=2), "preview"),
    (page(count=1, declared="unknown"), "preview"),
    (page(extra='<article><p data-type="paragraph">Other story</p></article>'), "more than one"),
    (b"<p>Please enable JS and disable any ad blocker</p>", "verification"),
    (b'<form><input type="password"></form>', "sign-in"),
    (b"", "unreadable"),
])
def test_only_one_identified_story_is_returned(data, reason):
    with pytest.raises(article.Article2MdError, match=reason) as caught:
        chrome._article_html(data, URL)
    assert caught.value.kind == ("refused" if reason in ("verification", "sign-in") else "unreadable")


def test_unsupported_platform_does_not_launch_chrome(monkeypatch):
    monkeypatch.setattr(chrome, "sys", SimpleNamespace(platform="linux"))
    with pytest.raises(article.Article2MdError, match="requires macOS"):
        chrome.render(URL)


def test_automation_permission_error_is_actionable_and_redacted(monkeypatch):
    def denied(command, **kwargs):
        assert command == ["/usr/bin/osascript", "-", "open", URL]
        assert kwargs["input"] == chrome._SAVE and URL not in chrome._SAVE
        return subprocess.CompletedProcess(command, 1, "", "private-value (-1743)")

    monkeypatch.setattr(subprocess, "run", denied)
    with pytest.raises(article.Article2MdError, match="Automation") as caught:
        _run_chrome_command("open", URL)
    assert "private-value" not in str(caught.value)
