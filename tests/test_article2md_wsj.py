"""Offline tests for the direct WSJ source. No real article content is used."""

import socket
import threading
import pytest
import requests

import article2md as article
from test_article2md import _app_with_article_tool, _session
from test_article2md_fetch import FakeResponse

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


def page(body=STORY, *, canonical=URL, paid=False):
    return (
        "<!doctype html><html><head><meta charset='utf-8'>"
        f"<link rel='canonical' href='{canonical}'>"
        f"<meta property='og:url' content='{canonical}'>"
        "<meta property='og:title' content='A bridge for the town'>"
        "<meta property='og:site_name' content='The Wall Street Journal'>"
        "<meta name='author' content='A. Writer'>"
        "<meta property='article:published_time' content='2026-12-14T12:00:00Z'>"
        + ("<meta name='article.access' content='paid'>" if paid else "")
        + f"</head><body>{body}</body></html>"
    ).encode()


class FakeSession:
    def __init__(self, responses, calls):
        self.responses = list(responses)
        self.calls = calls

    def __enter__(self):
        return self

    def __exit__(self, *unused):
        return False

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def denied(*args, **kwargs):
        raise AssertionError("the WSJ tests must not access the network")

    monkeypatch.setattr(article, "_resolve", lambda host: {"1.1.1.1"})
    monkeypatch.setattr(requests.sessions.Session, "request", denied)
    monkeypatch.setattr(socket.socket, "connect", denied)
    monkeypatch.setattr(socket, "getaddrinfo", denied)


def responses(monkeypatch, *items):
    calls = []
    monkeypatch.setattr(article.requests, "Session", lambda: FakeSession(items, calls))
    return calls


def call_mcp():
    return _session(
        _app_with_article_tool(),
        lambda client: client.call_tool(
            "article_to_markdown", {"url": URL, "vault": "wsj_referrer"}
        ),
    )


def test_end_to_end_referrer_read_is_one_article_tool_and_uses_common_format(monkeypatch):
    response = FakeResponse(chunks=[page()])
    calls = responses(monkeypatch, response)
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
    assert "Archive copy date:" not in md
    assert md.endswith(f"[size] this result: {len(md)} characters, log included\n```")
    assert len(calls) == 1 and calls[0][0] == URL
    options = calls[0][1]
    assert options["headers"]["Referer"] == "https://www.drudgereport.com/"
    assert options["headers"]["User-Agent"] == article._WSJ_USER_AGENT
    assert options["allow_redirects"] is False and options["stream"] is True
    assert options["timeout"] == (5, 15)
    assert response.closed


@pytest.mark.parametrize("bad", [
    "https://example.com/business/example-story-1234abcd",
    "https://www.wsj.com.evil.example/business/example-story-1234abcd",
    "https://user@www.wsj.com/business/example-story-1234abcd",
    "https://www.wsj.com:8080/business/example-story-1234abcd",
    "https://www.wsj.com/", "https://www.wsj.com/business",
    "file://www.wsj.com/business/example-story-1234abcd",
    URL + "\n/fake",
])
def test_bad_urls_are_rejected_before_network_or_archive(monkeypatch, bad):
    monkeypatch.setattr(article, "_resolve", lambda host: pytest.fail("DNS"))
    monkeypatch.setattr(article.requests, "Session", lambda: pytest.fail("network"))
    with pytest.raises(article.Article2MdError, match="wsj_referrer requires"):
        article.build_markdown(bad, vault="wsj_referrer")


def test_canonical_redirect_must_stay_on_the_same_article(monkeypatch):
    redirected = URL.replace("www.", "")
    first = FakeResponse(302, {"Location": URL})
    second = FakeResponse(chunks=[page()])
    calls = responses(monkeypatch, first, second)
    result = article.fetch_article(redirected, vault="wsj_referrer")
    assert result["url"] == URL
    assert [call[0] for call in calls] == [redirected, URL]
    assert first.closed and second.closed


def test_direct_fetch_allows_publisher_section_aliases_for_the_same_story(monkeypatch):
    alias = URL.replace("/business/", "/articles/")
    calls = responses(monkeypatch, FakeResponse(308, {"Location": URL}),
                      FakeResponse(chunks=[page()]))
    result = article.fetch_article(alias, vault="wsj_referrer")
    assert result["url"] == URL
    assert [call[0] for call in calls] == [alias, URL]


def test_wsj_section_alias_needs_the_same_complete_slug_and_article_id():
    alias = URL.replace("/business/", "/articles/")
    assert article._same_wsj_page(URL, alias)
    assert not article._same_wsj_page(URL, alias.replace("example-story", "other-story"))
    assert not article._same_wsj_page(URL, alias.replace("1234abcd", "1234abce"))
    assert not article._same_wsj_page(URL + "?new=1", alias)
    assert article._same_wsj_page(URL, alias + "?old=1")


@pytest.mark.parametrize("target", [
    "https://archive.is/abc12",
    "https://evil.example/business/example-story-1234abcd",
    "https://www.wsj.com:8443/business/example-story-1234abcd",
    "https://www.wsj.com/business/different-story-1234abcd",
    "https://www.wsj.com/business/example-story-1234abcd?new=1",
])
def test_invalid_redirects_never_get_the_referrer(monkeypatch, target):
    redirect = FakeResponse(302, {"Location": target})
    calls = responses(monkeypatch, redirect)
    with pytest.raises(article.Article2MdError):
        article.fetch_article(URL, vault="wsj_referrer")
    assert len(calls) == 1 and redirect.closed


@pytest.mark.parametrize("canonical", [
    "https://example.com/business/example-story-1234abcd",
    "https://www.wsj.com/business/different-story-1234abcd",
    "http://www.wsj.com/business/example-story-1234abcd",
    "https://user@www.wsj.com/business/example-story-1234abcd",
])
def test_different_canonical_page_is_never_returned_as_requested_article(monkeypatch, canonical):
    responses(monkeypatch, FakeResponse(chunks=[page(canonical=canonical)]))
    with pytest.raises(article.Article2MdError, match="did not identify the requested article"):
        article.fetch_article(URL, vault="wsj_referrer")


def test_a_known_bot_check_is_a_failure_and_not_article_text(monkeypatch):
    check = b"<html><head><title>wsj.com</title></head><body>Please enable JS and disable any ad blocker</body></html>"
    calls = responses(monkeypatch, FakeResponse(chunks=[check]))
    run = article._run_worker
    monkeypatch.setattr(
        article, "_run_worker",
        lambda filename, *args: (
            {"status": "error", "error": "WSJ browser returned HTTP 401"}
            if filename == "article2md_wsj.py" else run(filename, *args)
        ),
    )
    with pytest.raises(article.Article2MdError, match="WSJ browser returned HTTP 401") as exc:
        article.fetch_article(URL, vault="wsj_referrer")
    assert "human-check page" in str(exc.value)
    assert len(calls) == 1


def test_http_401_is_reported_without_trying_archive(monkeypatch):
    calls = responses(monkeypatch, FakeResponse(401))
    monkeypatch.setattr(article, "_fetch_archive_html", lambda *a, **k: pytest.fail("archive used"))
    monkeypatch.setattr(
        article, "_run_worker",
        lambda filename, *args: {"status": "error", "error": "WSJ browser returned HTTP 401"},
    )
    result = call_mcp()
    assert result.isError
    assert "FAILED: WSJ browser returned HTTP 401" in result.content[0].text
    assert "initial request: the Wall Street Journal returned HTTP 401" in result.content[0].text
    assert len(calls) == 1


def test_http_401_can_render_the_same_source_and_keep_the_common_output(monkeypatch):
    calls = responses(monkeypatch, FakeResponse(401))
    monkeypatch.setattr(article, "_fetch_archive_html", lambda *a, **k: pytest.fail("archive used"))
    run = article._run_worker
    browser_calls = []

    def worker(filename, request, html, seconds, stage, cancel_event):
        if filename == "article2md_wsj.py":
            browser_calls.append((request, html, seconds, stage))
            return {"status": "ok", "url": URL, "html": page().decode()}
        return run(filename, request, html, seconds, stage, cancel_event)

    monkeypatch.setattr(article, "_run_worker", worker)
    result = call_mcp()
    assert not result.isError
    text = result.content[0].text
    assert "Next steps" in text and "planned for the river" in text
    assert "[image](https://images.example/bridge.jpg)" in text
    assert "Vault used: wsj_referrer." in text
    assert "rendered in a fresh Chromium session" in text
    assert len(calls) == len(browser_calls) == 1
    request, html, seconds, stage = browser_calls[0]
    assert request == {"url": URL} and html == b""
    assert 0 < seconds <= article._MAX_FETCH_SECONDS
    assert stage == "WSJ browser rendering"


def test_rate_limit_is_not_retried_in_a_browser(monkeypatch):
    calls = responses(monkeypatch, FakeResponse(429))
    monkeypatch.setattr(article, "_run_worker", lambda *a, **k: pytest.fail("browser used"))
    with pytest.raises(article.Article2MdError, match="HTTP 429"):
        article.fetch_article(URL, vault="wsj_referrer")
    assert len(calls) == 1


@pytest.mark.parametrize("result", [
    {"status": "ok", "url": "https://example.com/story", "html": page().decode()},
    {"status": "ok", "url": URL + "-other", "html": page().decode()},
    {"status": "ok", "url": URL, "html": ""},
    {"status": "ok", "url": URL, "html": None},
])
def test_browser_result_must_identify_the_requested_article(monkeypatch, result):
    responses(monkeypatch, FakeResponse(401))
    monkeypatch.setattr(article, "_run_worker", lambda *a, **k: result)
    with pytest.raises(article.Article2MdError, match="invalid article result"):
        article.fetch_article(URL, vault="wsj_referrer")


def test_browser_timeout_releases_the_worker_and_article_lock(monkeypatch, tmp_path):
    responses(monkeypatch, FakeResponse(401))
    (tmp_path / "article2md_wsj.py").write_text("import time\ntime.sleep(10)\n")
    monkeypatch.setattr(article, "__file__", str(tmp_path / "article2md.py"))
    monkeypatch.setattr(article, "_MAX_FETCH_SECONDS", 0.25)
    with pytest.raises(article.Article2MdError, match="WSJ browser rendering exceeded"):
        article.fetch_article(URL, vault="wsj_referrer")
    assert not article._ACTIVE_EXTRACTORS
    assert not article._ARTICLE_LOCK.locked()


@pytest.mark.parametrize("failure, expected", [
    (requests.Timeout(), "timed out"),
    (requests.ConnectionError(), "could not contact"),
])
def test_network_errors_are_source_specific(monkeypatch, failure, expected):
    calls = responses(monkeypatch, failure)
    with pytest.raises(article.Article2MdError, match=expected):
        article.fetch_article(URL, vault="wsj_referrer")
    assert len(calls) == 1


def test_direct_fetch_obeys_the_budget_and_releases_the_lock(monkeypatch):
    calls = responses(monkeypatch)
    monkeypatch.setattr(article, "_MAX_FETCH_SECONDS", 0)
    with pytest.raises(article.Article2MdError, match="timed out"):
        article.fetch_article(URL, vault="wsj_referrer")
    assert not calls and not article._ARTICLE_LOCK.locked()


def test_redirect_count_is_bounded(monkeypatch):
    monkeypatch.setattr(article, "_MAX_REDIRECTS", 1)
    first = FakeResponse(302, {"Location": URL})
    second = FakeResponse(302, {"Location": URL})
    calls = responses(monkeypatch, first, second)
    with pytest.raises(article.Article2MdError, match="too many times"):
        article.fetch_article(URL, vault="wsj_referrer")
    assert len(calls) == 2 and first.closed and second.closed


@pytest.mark.parametrize("contents", [
    b"<html><head></head><body><article><p>Text.</p></article></body></html>",
    ("<html><head><link rel='canonical' href='" + URL + "'></head>"
     "<body><p>No article element.</p></body></html>").encode(),
])
def test_missing_canonical_or_article_is_an_error(monkeypatch, contents):
    responses(monkeypatch, FakeResponse(chunks=[contents]))
    with pytest.raises(article.Article2MdError, match="did not identify"):
        article.fetch_article(URL, vault="wsj_referrer")


def test_a_preview_retries_the_same_source_in_the_browser(monkeypatch):
    snippet = f"<article><h1>A bridge for the town</h1><p data-type='paragraph'>{SENTENCE}</p></article>"
    responses(monkeypatch, FakeResponse(chunks=[page(snippet, paid=True)]))
    run = article._run_worker
    calls = []

    def worker(filename, *args):
        calls.append(filename)
        if filename == "article2md_wsj.py":
            return {"status": "ok", "url": URL, "html": page().decode()}
        return run(filename, *args)

    monkeypatch.setattr(article, "_run_worker", worker)
    result = article.fetch_article(URL, vault="wsj_referrer")
    assert calls.count("article2md_wsj.py") == 1
    assert "Next steps" in result["body"]
    assert any("rendered in a fresh Chromium session" in line for line in result["notes"])
    assert not any(line.startswith("Possible article preview:") for line in result["notes"])


def test_an_exact_archive_snapshot_is_rejected_for_direct_wsj(monkeypatch):
    monkeypatch.setattr(article, "_resolve", lambda host: pytest.fail("DNS"))
    with pytest.raises(article.Article2MdError, match="snapshot selection is only available"):
        article.fetch_article(URL, vault="wsj_referrer", snapshot="latest_readable")


def test_cancellation_prevents_any_request(monkeypatch):
    event = threading.Event()
    event.set()
    monkeypatch.setattr(article.requests, "Session", lambda: pytest.fail("network"))
    with pytest.raises(article.Article2MdError, match="cancelled"):
        article.build_markdown(URL, vault="wsj_referrer", cancel_event=event)


def test_oversized_response_fails_and_closes(monkeypatch):
    response = FakeResponse(200, {"Content-Type": "text/html", "Content-Length": str(article._MAX_RESPONSE_BYTES + 1)})
    responses(monkeypatch, response)
    with pytest.raises(article.Article2MdError, match="too large"):
        article.fetch_article(URL, vault="wsj_referrer")
    assert response.closed
