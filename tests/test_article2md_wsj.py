"""Offline tests for the direct WSJ source, using made-up article content."""

import socket
import threading

import pytest
import requests

import article2md as article
from test_article2md import _app_with_article_tool, _session

URL = "https://www.wsj.com/business/example-story-1234abcd"
SENTENCE = (
    "The council approved the new bridge after a meeting held on Monday. "
    "Engineers will begin construction next month and report on their progress. "
)
STORY = (
    f"<article><h1>A bridge for the town</h1>"
    f"<p>{SENTENCE * 2}</p><p>{SENTENCE * 2}</p>"
    "<figure><img src='https://images.example/bridge.jpg' alt='The bridge'>"
    "<figcaption>The bridge is planned for the river.</figcaption></figure>"
    f"<h2>Next steps</h2><p>{SENTENCE * 2}</p></article>"
)


def page(body=STORY, *, canonical=URL):
    return (
        "<!doctype html><html><head><meta charset='utf-8'>"
        f"<link rel='canonical' href='{canonical}'>"
        f"<meta property='og:url' content='{canonical}'>"
        "<meta property='og:title' content='A bridge for the town'>"
        "<meta property='og:site_name' content='The Wall Street Journal'>"
        "<meta name='author' content='A. Writer'>"
        "<meta property='article:published_time' content='2026-12-14T12:00:00Z'>"
        + f"</head><body>{body}</body></html>"
    )


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.delenv("WEB2MD_WSJ_BROWSER", raising=False)

    def denied(*args, **kwargs):
        raise AssertionError("the WSJ tests must not access the network")

    monkeypatch.setattr(article, "_resolve", lambda host: {"1.1.1.1"})
    monkeypatch.setattr(requests.sessions.Session, "request", denied)
    monkeypatch.setattr(socket.socket, "connect", denied)
    monkeypatch.setattr(socket, "getaddrinfo", denied)


def browser_result(monkeypatch, result=None):
    monkeypatch.delenv("WEB2MD_WSJ_BROWSER", raising=False)
    calls = []
    run = article._run_worker
    if result is None:
        result = {"status": "ok", "url": URL, "html": page()}

    def worker(filename, request, html, seconds, stage, cancel_event):
        if filename == "article2md_wsj.py":
            calls.append((request, html, seconds, stage))
            return result
        return run(filename, request, html, seconds, stage, cancel_event)

    monkeypatch.setattr(article, "_run_worker", worker)
    return calls


def call_mcp():
    return _session(
        _app_with_article_tool(),
        lambda client: client.call_tool(
            "article_to_markdown", {"url": URL, "vault": "wsj_referrer"}
        ),
    )


def test_wsj_uses_one_browser_call_and_the_common_markdown_format(monkeypatch):
    calls = browser_result(monkeypatch)
    monkeypatch.setattr(article.requests, "Session", lambda: pytest.fail("HTTP request used"))
    monkeypatch.setattr(article, "_fetch_archive_html", lambda *a, **k: pytest.fail("archive used"))
    result = call_mcp()
    assert not result.isError
    md = result.content[0].text
    assert md.startswith(f"# A bridge for the town\n\n<{URL}>")
    assert "The Wall Street Journal" in md and "2026-12-14" in md
    assert "Next steps" in md and "planned for the river" in md
    assert "[image](https://images.example/bridge.jpg)" in md
    assert "![image" not in md
    assert "Vault used: wsj_referrer." in md and "## Processing Log" in md
    assert "fresh headless Chromium session" in md
    assert "Chrome-compatible browser identity" in md
    assert "Archive copy date:" not in md
    assert md.endswith(f"[size] this result: {len(md)} characters, log included\n```")
    assert calls == [({"url": URL}, b"", article._MAX_FETCH_SECONDS, "WSJ browser rendering")]


@pytest.mark.parametrize("bad", [
    "https://example.com/business/example-story-1234abcd",
    "https://www.wsj.com.evil.example/business/example-story-1234abcd",
    "https://user@www.wsj.com/business/example-story-1234abcd",
    "https://www.wsj.com:8080/business/example-story-1234abcd",
    "https://www.wsj.com/", "https://www.wsj.com/business",
    "file://www.wsj.com/business/example-story-1234abcd", URL + "\n/fake",
])
def test_bad_urls_are_rejected_before_browser_or_archive(monkeypatch, bad):
    monkeypatch.setattr(article, "_resolve", lambda host: pytest.fail("DNS"))
    monkeypatch.setattr(article, "_run_worker", lambda *a, **k: pytest.fail("browser used"))
    with pytest.raises(article.Article2MdError, match="wsj_referrer requires"):
        article.build_markdown(bad, vault="wsj_referrer")


def test_wsj_section_alias_needs_the_same_complete_slug_and_article_id():
    alias = URL.replace("/business/", "/articles/")
    assert article._same_wsj_page(URL, alias)
    assert not article._same_wsj_page(URL, alias.replace("example-story", "other-story"))
    assert not article._same_wsj_page(URL, alias.replace("1234abcd", "1234abce"))
    assert not article._same_wsj_page(URL + "?new=1", alias)
    assert article._same_wsj_page(URL, alias + "?old=1")


def test_browser_can_return_the_same_article_at_its_section_address(monkeypatch):
    calls = browser_result(monkeypatch)
    alias = URL.replace("/business/", "/articles/")
    result = article.fetch_article(alias, vault="wsj_referrer")
    assert result["url"] == URL
    assert calls[0][0] == {"url": alias}


@pytest.mark.parametrize("canonical", [
    "https://example.com/business/example-story-1234abcd",
    "https://www.wsj.com/business/different-story-1234abcd",
    "http://www.wsj.com/business/example-story-1234abcd",
    "https://user@www.wsj.com/business/example-story-1234abcd",
])
def test_different_canonical_page_is_never_returned_as_requested_article(monkeypatch, canonical):
    browser_result(monkeypatch, {"status": "ok", "url": URL, "html": page(canonical=canonical)})
    with pytest.raises(article.Article2MdError, match="did not identify the requested article"):
        article.fetch_article(URL, vault="wsj_referrer")


def test_a_known_bot_check_is_an_error_not_article_text(monkeypatch):
    check = "<html><head><title>wsj.com</title></head><body>Please enable JS and disable any ad blocker</body></html>"
    calls = browser_result(monkeypatch, {"status": "ok", "url": URL, "html": check})
    with pytest.raises(article.Article2MdError, match="Wall Street Journal returned a human-check page"):
        article.fetch_article(URL, vault="wsj_referrer")
    assert len(calls) == 1


@pytest.mark.parametrize("status", [401, 403, 429])
def test_browser_http_failure_is_reported_without_trying_archive(monkeypatch, status):
    calls = browser_result(monkeypatch, {"status": "error", "error": f"WSJ browser returned HTTP {status}"})
    monkeypatch.setattr(article, "_fetch_archive_html", lambda *a, **k: pytest.fail("archive used"))
    result = call_mcp()
    assert result.isError
    assert f"FAILED: WSJ browser returned HTTP {status}" in result.content[0].text
    assert len(calls) == 1


@pytest.mark.parametrize("result", [
    {"status": "ok", "url": "https://example.com/story", "html": page()},
    {"status": "ok", "url": URL + "-other", "html": page()},
    {"status": "ok", "url": URL, "html": ""},
    {"status": "ok", "url": URL, "html": None},
])
def test_browser_result_must_identify_the_requested_article(monkeypatch, result):
    browser_result(monkeypatch, result)
    with pytest.raises(article.Article2MdError, match="invalid article result"):
        article.fetch_article(URL, vault="wsj_referrer")


def test_browser_timeout_releases_the_worker_and_article_lock(monkeypatch, tmp_path):
    (tmp_path / "article2md_wsj.py").write_text("import time\ntime.sleep(10)\n")
    monkeypatch.setattr(article, "__file__", str(tmp_path / "article2md.py"))
    monkeypatch.setattr(article, "_MAX_FETCH_SECONDS", 0.25)
    with pytest.raises(article.Article2MdError, match="WSJ browser rendering exceeded"):
        article.fetch_article(URL, vault="wsj_referrer")
    assert not article._ACTIVE_EXTRACTORS
    assert not article._ARTICLE_LOCK.locked()


@pytest.mark.parametrize("contents", [
    "<html><head></head><body><article><p>Text.</p></article></body></html>",
    f"<html><head><link rel='canonical' href='{URL}'></head><body><p>No article.</p></body></html>",
])
def test_missing_canonical_or_article_is_an_error(monkeypatch, contents):
    browser_result(monkeypatch, {"status": "ok", "url": URL, "html": contents})
    with pytest.raises(article.Article2MdError, match="did not identify"):
        article.fetch_article(URL, vault="wsj_referrer")


def test_an_exact_archive_snapshot_is_rejected_for_direct_wsj(monkeypatch):
    monkeypatch.setattr(article, "_resolve", lambda host: pytest.fail("DNS"))
    with pytest.raises(article.Article2MdError, match="snapshot selection is only available"):
        article.fetch_article(URL, vault="wsj_referrer", snapshot="latest_readable")


def test_cancellation_prevents_the_browser_from_starting(monkeypatch):
    event = threading.Event()
    event.set()
    monkeypatch.setattr(article, "_run_worker", lambda *a, **k: pytest.fail("browser used"))
    with pytest.raises(article.Article2MdError, match="cancelled"):
        article.build_markdown(URL, vault="wsj_referrer", cancel_event=event)


def test_oversized_browser_result_fails(monkeypatch):
    browser_result(monkeypatch, {"status": "ok", "url": URL, "html": "x" * (article._MAX_RESPONSE_BYTES + 1)})
    with pytest.raises(article.Article2MdError, match="too large"):
        article.fetch_article(URL, vault="wsj_referrer")
