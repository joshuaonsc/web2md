"""Offline coverage for the Washington Post source and article fidelity."""

import json
import socket
import threading

import pytest
import requests

import article2md as article
import article2md_extract as extract
from test_article2md import _app_with_article_tool, _session
from test_article2md_fetch import FakeResponse

URL = "https://www.washingtonpost.com/business/2026/12/16/example-story/"
FIRST = "The council approved the bridge after a public meeting, and engineers will publish their plans next month."
SECOND = "The project will improve crossings for local residents and create a safer route to the town center."
THIRD = "Construction is expected to begin in the spring, with regular updates from the team throughout the year."


def elements():
    return [
        {"type": "image", "url": "https://images.example/lead.jpg", "alt_text": "The bridge",
         "credits_caption_display": "The bridge crosses the river. Example credit."},
        {"type": "text", "content": FIRST},
        {"type": "subscribe-cta"},
        {"type": "header", "level": 2, "content": "Next steps"},
        {"type": "text", "content": SECOND},
        {"type": "image", "url": "https://images.example/plan.jpg", "caption": "The planned route."},
        {"type": "custom_embed", "subtype": "magnet"},
        {"type": "text", "content": THIRD},
    ]


def page(*, restricted=False, canonical=URL, data_url=None, content=None):
    data = {"props": {"pageProps": {"globalContent": {
        "_id": "EXAMPLE123", "type": "story", "canonical_url": data_url if data_url is not None else URL,
        "restricted": restricted, "credits": {"by": [{"name": "A. Writer"}]},
        "first_publish_date": "2026-12-16T12:00:00Z",
        "content_elements": elements() if content is None else content,
    }}}}
    encoded = json.dumps(data).replace("</", "<\\/")
    return (
        "<!doctype html><html><head><meta charset='utf-8'>"
        f"<link rel='canonical' href='{canonical}'>"
        f"<meta property='og:url' content='{canonical}'>"
        "<meta property='og:title' content='A bridge for the town'>"
        "<meta property='og:site_name' content='The Washington Post'>"
        "<meta name='author' content='A. Writer'>"
        "<meta property='article:published_time' content='2026-12-16T12:00:00Z'>"
        f"<script id='__NEXT_DATA__' type='application/json'>{encoded}</script>"
        "</head><body><main><h1>A bridge for the town</h1>"
        "<p data-testid='subheadline'>The plan will connect two neighborhoods.</p>"
        "<article data-qa='main'><p>Only the first paragraph is in the rendered page.</p></article>"
        "</main></body></html>"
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
        result = self.responses.pop(0)
        if isinstance(result, BaseException):
            raise result
        return result


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def denied(*args, **kwargs):
        raise AssertionError("the Post tests must not access the network")

    monkeypatch.setattr(article, "_resolve", lambda host: {"1.1.1.1"})
    monkeypatch.setattr(requests.sessions.Session, "request", denied)
    monkeypatch.setattr(socket.socket, "connect", denied)
    monkeypatch.setattr(socket.socket, "connect_ex", denied)
    monkeypatch.setattr(socket, "getaddrinfo", denied)


def responses(monkeypatch, *items):
    calls = []
    monkeypatch.setattr(article.requests, "Session", lambda: FakeSession(items, calls))
    return calls


def call_mcp():
    return _session(
        _app_with_article_tool(),
        lambda client: client.call_tool(
            "article_to_markdown", {"url": URL, "vault": "wapo_crawler"}
        ),
    )


def test_mcp_reads_one_direct_source_and_preserves_ordered_text_and_figures(monkeypatch):
    response = FakeResponse(chunks=[page()])
    calls = responses(monkeypatch, response)
    monkeypatch.setattr(article, "_fetch_archive_html", lambda *a, **k: pytest.fail("archive used"))
    result = call_mcp()
    assert not result.isError
    md = result.content[0].text
    assert md.startswith(f"# A bridge for the town\n\n<{URL}>")
    assert "A. Writer" in md and "The Washington Post" in md and "2026-12-16" in md
    assert md.index("[image") < md.index(FIRST) < md.index("Next steps") < md.index(SECOND)
    assert md.index(SECOND) < md.index("https://images.example/plan.jpg") < md.index(THIRD)
    assert "The bridge crosses the river. Example credit." in md
    assert "The planned route." in md and "![image" not in md
    assert "Only the first paragraph is in the rendered page" not in md
    assert "Vault used: wapo_crawler." in md and "Archive copy date:" not in md
    assert md.endswith(f"[size] this result: {len(md)} characters, log included\n```")
    assert len(calls) == 1 and calls[0][0] == URL
    options = calls[0][1]
    assert options["headers"] == article._WAPO_HEADERS
    assert options["allow_redirects"] is False and options["stream"] is True
    assert options["timeout"] == (5, 15) and response.closed


@pytest.mark.parametrize("bad", [
    "https://example.com/business/2026/12/16/example-story/",
    "https://www.washingtonpost.com.evil.example/business/2026/12/16/example-story/",
    "https://user@www.washingtonpost.com/business/2026/12/16/example-story/",
    "https://www.washingtonpost.com:8443/business/2026/12/16/example-story/",
    "https://www.washingtonpost.com/", "https://www.washingtonpost.com/business",
    "file://www.washingtonpost.com/business/2026/12/16/example-story/", URL + "\n/fake",
    "https://www.washingtonpost.com/business/../other-story/",
    "https://www.washingtonpost.com/business/%2e%2e/other-story/",
    "https://www.washingtonpost.com/business/%252e%252e/other-story/",
    "https://www.washingtonpost.com/business/2026%2f12/other-story/",
    "https://www.washingtonpost.com/business/%xx/other-story/",
])
def test_bad_addresses_fail_before_dns_or_request(monkeypatch, bad):
    monkeypatch.setattr(article, "_resolve", lambda host: pytest.fail("DNS"))
    monkeypatch.setattr(article.requests, "Session", lambda: pytest.fail("network"))
    with pytest.raises(article.Article2MdError, match="wapo_crawler requires"):
        article.fetch_article(bad, vault="wapo_crawler")


def test_same_article_redirect_is_allowed_and_each_response_is_closed(monkeypatch):
    original = URL.replace("www.", "") + "?sharing=1"
    first = FakeResponse(302, {"Location": URL})
    second = FakeResponse(chunks=[page()])
    calls = responses(monkeypatch, first, second)
    result = article.fetch_article(original, vault="wapo_crawler")
    assert result["url"] == URL
    assert [call[0] for call in calls] == [original, URL]
    assert first.closed and second.closed


@pytest.mark.parametrize("target", [
    "https://archive.is/abc12", "https://evil.example/business/2026/12/16/example-story/",
    "https://user@www.washingtonpost.com/business/2026/12/16/example-story/",
    "https://www.washingtonpost.com:8443/business/2026/12/16/example-story/",
    "http://www.washingtonpost.com/business/2026/12/16/example-story/",
    "https://www.washingtonpost.com/business/2026/12/16/different-story/",
    URL + "?unrequested=1",
])
def test_redirects_never_send_crawler_headers_to_other_articles_or_hosts(monkeypatch, target):
    response = FakeResponse(302, {"Location": target})
    calls = responses(monkeypatch, response)
    with pytest.raises(article.Article2MdError):
        article.fetch_article(URL, vault="wapo_crawler")
    assert len(calls) == 1 and response.closed


@pytest.mark.parametrize("kwargs, reason", [
    ({"restricted": True}, "restricted article preview"),
    ({"restricted": None}, "did not say whether the article was restricted"),
    ({"canonical": "https://example.com/business/story/"}, "did not identify the requested article"),
    ({"data_url": "https://www.washingtonpost.com/business/2026/12/16/other/"}, "did not identify the requested article"),
    ({"data_url": ""}, "did not identify the requested article"),
    ({"content": []}, "contained no article content"),
])
def test_previews_and_unverified_article_data_are_errors(monkeypatch, kwargs, reason):
    response = FakeResponse(chunks=[page(**kwargs)])
    calls = responses(monkeypatch, response)
    monkeypatch.setattr(article, "_fetch_archive_html", lambda *a, **k: pytest.fail("archive used"))
    with pytest.raises(article.Article2MdError, match=reason):
        article.fetch_article(URL, vault="wapo_crawler")
    assert len(calls) == 1 and response.closed


def test_short_unrestricted_article_is_not_automatically_a_preview(monkeypatch):
    response = FakeResponse(chunks=[page(content=[{"type": "text", "content": FIRST}])])
    responses(monkeypatch, response)
    result = article.fetch_article(URL, vault="wapo_crawler")
    assert FIRST in result["body"]


def test_structured_publication_date_is_used_if_the_page_omits_it(monkeypatch):
    raw = page().replace(b"<meta property='article:published_time' content='2026-12-16T12:00:00Z'>", b"")
    responses(monkeypatch, FakeResponse(chunks=[raw]))
    result = article.fetch_article(URL, vault="wapo_crawler")
    assert result["published"] == "2026-12-16"


def test_an_evening_story_s_structured_date_is_the_day_in_new_york(monkeypatch):
    raw = page().replace(b"<meta property='article:published_time' content='2026-12-16T12:00:00Z'>", b"")
    raw = raw.replace(b"2026-12-16T12:00:00Z", b"2026-12-17T01:30:00Z")
    responses(monkeypatch, FakeResponse(chunks=[raw]))
    result = article.fetch_article(URL, vault="wapo_crawler")
    assert result["published"] == "2026-12-16"


def test_missing_image_and_unsupported_embed_are_reported(monkeypatch):
    content = [{"type": "text", "content": FIRST}, {"type": "image", "url": "file:///secret"},
               {"type": "video"}]
    responses(monkeypatch, FakeResponse(chunks=[page(content=content)]))
    result = article.fetch_article(URL, vault="wapo_crawler")
    assert any("without a usable image link" in note for note in result["notes"])
    assert any("embedded element(s)" in note for note in result["notes"])
    assert "file:///secret" not in result["body"]


@pytest.mark.parametrize("field", ["caption", "credits_caption_display"])
@pytest.mark.parametrize("position", ["lead", "middle", "end"])
def test_missing_image_keeps_its_caption_in_article_order(monkeypatch, field, position):
    caption = "A map of the planned crossing & its route. Example credit."
    picture = {"type": "image", "url": "file:///secret", field: caption}
    content = [{"type": "text", "content": FIRST}, {"type": "text", "content": SECOND}]
    content.insert({"lead": 0, "middle": 1, "end": 2}[position], picture)
    responses(monkeypatch, FakeResponse(chunks=[page(content=content)]))
    result = article.fetch_article(URL, vault="wapo_crawler")
    expected = [FIRST, SECOND]
    expected.insert({"lead": 0, "middle": 1, "end": 2}[position], caption)
    indices = [result["body"].index(text) for text in expected]
    assert indices == sorted(indices)
    assert "file:///secret" not in result["body"]
    assert any("without a usable image link" in note for note in result["notes"])


def test_caption_without_article_text_is_not_an_article(monkeypatch):
    content = [{"type": "image", "url": None, "caption": "A map of the planned crossing."}]
    responses(monkeypatch, FakeResponse(chunks=[page(content=content)]))
    with pytest.raises(article.Article2MdError, match="contained no article text"):
        article.fetch_article(URL, vault="wapo_crawler")


@pytest.mark.parametrize("bad_url", [None, 123, True, [], {"url": "https://images.example/pic.jpg"},
                                     "https://images.example/\npic.jpg", "https://user@images.example/pic.jpg",
                                     "https://images.example:invalid/pic.jpg"])
def test_malformed_image_link_keeps_caption_and_reports_missing_picture(monkeypatch, bad_url):
    caption = "A map of the planned crossing. Example credit."
    content = [{"type": "text", "content": FIRST},
               {"type": "image", "url": bad_url, "credits_caption_display": caption},
               {"type": "text", "content": SECOND}]
    responses(monkeypatch, FakeResponse(chunks=[page(content=content)]))
    result = article.fetch_article(URL, vault="wapo_crawler")
    assert caption in result["body"]
    assert any("without a usable image link" in note for note in result["notes"])


def test_embedded_post_keeps_its_words_and_link_without_running_scripts(monkeypatch):
    embed = {
        "type": "oembed_response", "raw_oembed": {"html": (
            '<blockquote><p>A public statement about the bridge project.</p>'
            '<a href="https://x.com/example/status/123">Read the statement</a></blockquote>'
            '<script>this must not appear</script>'
        )},
    }
    content = [{"type": "text", "content": FIRST}, embed, {"type": "text", "content": SECOND}]
    responses(monkeypatch, FakeResponse(chunks=[page(content=content)]))
    result = article.fetch_article(URL, vault="wapo_crawler")
    body = result["body"]
    assert FIRST in body and SECOND in body
    assert "A public statement about the bridge project." in body
    assert "https://x.com/example/status/123" in body
    assert "this must not appear" not in body


def test_article_links_cannot_emit_unsafe_destinations(monkeypatch):
    content = [{"type": "text", "content": (
        'The council has <a href="javascript:alert(1)">a plan</a>, '
        '<a href="file:///etc/passwd">a file</a>, and '
        '<a href="/business/2026/12/15/context/">more context</a> for local residents.'
    )}]
    responses(monkeypatch, FakeResponse(chunks=[page(content=content)]))
    result = article.fetch_article(URL, vault="wapo_crawler")
    assert "a plan" in result["body"] and "a file" in result["body"]
    assert "javascript:" not in result["body"] and "file:" not in result["body"]
    assert "https://www.washingtonpost.com/business/2026/12/15/context/" in result["body"]


def test_link_destinations_with_parentheses_do_not_look_like_missing_text(monkeypatch):
    linked = SECOND.replace("town center", '<a href="https://example.com/a_(west)/route">town center</a>')
    responses(monkeypatch, FakeResponse(chunks=[page(content=[{"type": "text", "content": linked}])]))
    result = article.fetch_article(URL, vault="wapo_crawler")
    assert "town center" in result["body"] and "https://example.com/" in result["body"]


def test_extractor_fails_if_it_drops_article_text(monkeypatch):
    import trafilatura
    monkeypatch.setattr(trafilatura, "extract", lambda *args, **kwargs: FIRST)
    result = extract._extract(page(), URL, URL, "text/html; charset=utf-8", wapo_direct=True)
    assert result["status"] == "error_page"
    assert "without dropping text" in result["error"]


@pytest.mark.parametrize("status", [401, 403, 429, 500])
def test_http_failure_is_reported_without_switching_sources(monkeypatch, status):
    calls = responses(monkeypatch, FakeResponse(status))
    monkeypatch.setattr(article, "_fetch_archive_html", lambda *a, **k: pytest.fail("archive used"))
    result = call_mcp()
    assert result.isError and f"FAILED: the Washington Post returned HTTP {status}" in result.content[0].text
    assert len(calls) == 1


def test_timeout_and_cancellation_release_the_lock(monkeypatch):
    responses(monkeypatch, requests.Timeout())
    with pytest.raises(article.Article2MdError, match="timed out"):
        article.fetch_article(URL, vault="wapo_crawler")
    assert not article._ARTICLE_LOCK.locked()
    event = threading.Event()
    event.set()
    with pytest.raises(article.Article2MdError, match="cancelled"):
        article.build_markdown(URL, vault="wapo_crawler", cancel_event=event)


def test_oversized_response_and_archive_snapshot_are_rejected(monkeypatch):
    response = FakeResponse(200, {"Content-Type": "text/html", "Content-Length": str(article._MAX_RESPONSE_BYTES + 1)})
    responses(monkeypatch, response)
    with pytest.raises(article.Article2MdError, match="too large"):
        article.fetch_article(URL, vault="wapo_crawler")
    assert response.closed
    with pytest.raises(article.Article2MdError, match="snapshot selection is only available"):
        article.fetch_article(URL, vault="wapo_crawler", snapshot="latest_readable")
