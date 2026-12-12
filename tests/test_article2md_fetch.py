"""Offline coverage for the article archive fetch and isolated extractor."""

import json
import os
import socket
import subprocess
import sys
import threading
import time
import warnings
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest
import requests

import article2md
import article2md_extract


URL = "https://news.example.com/2026/a-story"
ARCHIVE_COPY = "https://archive.ph/abc123"
HTML = (
    b"<!doctype html><html><head><title>A Story</title>"
    b"<meta property='article:published_time' content='2026-01-02T00:00:00Z'>"
    b"</head><body>"
    b"Saved from https://news.example.com/2026/a-story on "
    b"2026-03-02 08:00:00 UTC"
    b"<article><p>Fixture story.</p></article></body></html>"
)
BODY = "First paragraph.\n\n[image](https://images.example/pic.jpg)\n\nValley at dawn."
LOCAL_PATH = "/private/tmp/article2md-fixture/lib.py"
_REAL_GETADDRINFO = socket.getaddrinfo


@pytest.fixture(autouse=True)
def forbid_test_network(monkeypatch):
    def blocked(*args, **kwargs):
        raise AssertionError("article tests must not make network calls")

    def guarded_getaddrinfo(host, *args, **kwargs):
        if host == "localhost":
            return _REAL_GETADDRINFO(host, *args, **kwargs)
        return blocked(host, *args, **kwargs)

    monkeypatch.setattr(requests.sessions.Session, "request", blocked)
    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket.socket, "connect_ex", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", guarded_getaddrinfo)


class FakeResponse:
    def __init__(self, status_code=200, headers=None, chunks=(b"<html>fixture</html>",)):
        self.status_code = status_code
        self.headers = dict(headers or {"Content-Type": "text/html; charset=utf-8"})
        self.chunks = chunks
        self.closed = False

    def iter_content(self, chunk_size):
        assert chunk_size == article2md._READ_CHUNK_BYTES
        for chunk in self.chunks:
            if isinstance(chunk, BaseException):
                raise chunk
            yield chunk

    def close(self):
        self.closed = True


def _archive_validation(monkeypatch, validated=None):
    validated = validated if validated is not None else []

    def validate(url):
        validated.append(url)
        parts = urlsplit(url)
        if parts.scheme != "https" or parts.hostname not in article2md._ARCHIVE_HOSTS:
            raise article2md.Article2MdError(
                "archive.is redirected to an address outside its supported domains"
            )

    monkeypatch.setattr(article2md, "_validate_archive_address", validate)
    return validated


def _queue_responses(monkeypatch, *responses):
    calls = []
    queue = list(responses)

    def get(url, **kwargs):
        calls.append((url, kwargs))
        response = queue.pop(0)
        if isinstance(response, BaseException):
            raise response
        return response

    monkeypatch.setattr(article2md.requests, "get", get)
    return calls


def _install_fake_trafilatura(monkeypatch, tmp_path, *, source_url=URL, body=BODY, delay=0):
    module = tmp_path / "trafilatura.py"
    module.write_text(
        "import json, os, sys, time, warnings\n"
        "from types import SimpleNamespace\n"
        f"SOURCE_URL = {source_url!r}\n"
        f"BODY = {body!r}\n"
        f"DELAY = {delay!r}\n"
        "def extract(html, **kwargs):\n"
        "    with open(os.environ['ARTICLE_EXTRACT_CALLS'], 'w') as out:\n"
        "        json.dump({'parsed_tree': hasattr(html, 'xpath'), 'kwargs': kwargs}, out)\n"
        "    print('fixture extractor stdout')\n"
        f"    print({(LOCAL_PATH + ':1: fixture extractor diagnostic')!r}, file=sys.stderr)\n"
        "    warnings.warn('fixture warning from ' + __file__, UserWarning)\n"
        "    if DELAY:\n"
        "        time.sleep(DELAY)\n"
        "    return BODY\n"
        "def extract_metadata(html, default_url=None):\n"
        "    return SimpleNamespace(url=SOURCE_URL, title='A Story', author='A. Writer', "
        "sitename='Example News', date='2026-01-02')\n",
        encoding="utf-8",
    )
    current = os.environ.get("PYTHONPATH", "")
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(filter(None, [str(tmp_path), current])))
    marker = tmp_path / "extract-call.json"
    monkeypatch.setenv("ARTICLE_EXTRACT_CALLS", str(marker))
    return marker


def _block_trafilatura(monkeypatch, tmp_path):
    (tmp_path / "trafilatura.py").write_text(
        "raise ImportError('fixture says extractor is absent')\n", encoding="utf-8"
    )
    current = os.environ.get("PYTHONPATH", "")
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(filter(None, [str(tmp_path), current])))


def test_vault_defaults_and_normalization_are_explicit():
    assert article2md._normalise_vault(None) == "archive.is"
    assert article2md._normalise_vault("") == "archive.is"
    assert article2md._normalise_vault(" ARCHIVE.IS ") == "archive.is"
    with pytest.raises(article2md.Article2MdError, match="unsupported vault"):
        article2md._normalise_vault("smry.ai")


def test_unsupported_vault_fails_before_any_archive_request(monkeypatch):
    monkeypatch.setattr(article2md, "validate_url", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        article2md.requests,
        "get",
        lambda *args, **kwargs: pytest.fail("unsupported vault made a request"),
    )
    with pytest.raises(article2md.Article2MdError, match="unsupported vault"):
        article2md.fetch_article(URL, "smry.ai")


def test_archive_lookup_manual_redirects_and_never_fetches_the_article(monkeypatch):
    _archive_validation(monkeypatch)
    first = FakeResponse(302, {"Location": ARCHIVE_COPY})
    final = FakeResponse(200, {"Content-Type": "text/html"}, [b"<html>ok</html>"])
    calls = _queue_responses(monkeypatch, first, final)

    body, final_url, _, content_type = article2md._fetch_archive_html(URL)

    assert body == b"<html>ok</html>"
    assert final_url == ARCHIVE_COPY
    assert content_type == "text/html"
    assert [url for url, _ in calls] == [
        article2md._archive_lookup_url(URL), ARCHIVE_COPY
    ]
    assert URL not in [url for url, _ in calls]
    assert all(kwargs["allow_redirects"] is False for _, kwargs in calls)
    assert all(kwargs["stream"] is True for _, kwargs in calls)
    assert first.closed and final.closed


def test_fetch_passes_response_content_type_to_the_extractor(monkeypatch):
    monkeypatch.setattr(article2md, "validate_url", lambda *args, **kwargs: None)
    _archive_validation(monkeypatch)
    content_type = "text/html; charset=windows-1252"
    _queue_responses(
        monkeypatch,
        FakeResponse(200, {"Content-Type": content_type}, [HTML]),
    )
    observed = {}

    def extract(
        html, archived_url, requested_url, cancel_event=None, *, content_type=None
    ):
        observed["content_type"] = content_type
        return "Fixture story.", {
            "title": None, "author": None, "site": None, "published": None,
        }, None, False, False

    monkeypatch.setattr(article2md, "_extract_archive_content", extract)

    article2md.fetch_article(URL)

    assert observed["content_type"] == content_type


@pytest.mark.parametrize("status", [201, 204, 206, 304, 401, 404, 429, 500, 503])
def test_only_final_http_200_is_accepted(monkeypatch, status):
    _archive_validation(monkeypatch)
    response = FakeResponse(status)
    _queue_responses(monkeypatch, response)
    with pytest.raises(article2md.Article2MdError, match=f"HTTP {status}"):
        article2md._fetch_archive_html(URL)
    assert response.closed


def test_redirect_without_location_fails_and_closes_response(monkeypatch):
    _archive_validation(monkeypatch)
    response = FakeResponse(302, {})
    _queue_responses(monkeypatch, response)
    with pytest.raises(article2md.Article2MdError, match="without a redirect destination"):
        article2md._fetch_archive_html(URL)
    assert response.closed


@pytest.mark.parametrize("location", [
    "http://archive.is/insecure",
    "https://outside.example/copy",
])
def test_each_redirect_target_is_validated_before_it_is_requested(monkeypatch, location):
    checked = _archive_validation(monkeypatch)
    response = FakeResponse(302, {"Location": location})
    calls = _queue_responses(monkeypatch, response)

    with pytest.raises(article2md.Article2MdError, match="outside its supported domains"):
        article2md._fetch_archive_html(URL)

    assert location in checked
    assert len(calls) == 1
    assert response.closed


def test_redirect_limit_is_enforced_with_auto_redirects_disabled(monkeypatch):
    _archive_validation(monkeypatch)
    monkeypatch.setattr(article2md, "_MAX_REDIRECTS", 2)
    responses = [FakeResponse(302, {"Location": f"https://archive.is/{i}"}) for i in range(3)]
    calls = _queue_responses(monkeypatch, *responses)

    with pytest.raises(article2md.Article2MdError, match="redirected too many times"):
        article2md._fetch_archive_html(URL)

    assert len(calls) == 3
    assert all(response.closed for response in responses)
    assert all(kwargs["allow_redirects"] is False for _, kwargs in calls)


@pytest.mark.parametrize("headers", [
    {"Content-Type": "application/pdf"},
    {"Content-Type": "image/jpeg"},
])
def test_non_html_response_is_rejected(monkeypatch, headers):
    _archive_validation(monkeypatch)
    response = FakeResponse(200, headers)
    _queue_responses(monkeypatch, response)
    with pytest.raises(article2md.Article2MdError, match="did not return an HTML"):
        article2md._fetch_archive_html(URL)
    assert response.closed


def test_declared_response_size_cap_is_enforced(monkeypatch):
    _archive_validation(monkeypatch)
    monkeypatch.setattr(article2md, "_MAX_RESPONSE_BYTES", 8)
    response = FakeResponse(200, {"Content-Type": "text/html", "Content-Length": "9"})
    _queue_responses(monkeypatch, response)
    with pytest.raises(article2md.Article2MdError, match="too large to read"):
        article2md._fetch_archive_html(URL)
    assert response.closed


def test_streamed_response_size_cap_is_enforced(monkeypatch):
    _archive_validation(monkeypatch)
    monkeypatch.setattr(article2md, "_MAX_RESPONSE_BYTES", 8)
    response = FakeResponse(200, {"Content-Type": "text/html"}, [b"123456", b"789"])
    _queue_responses(monkeypatch, response)
    with pytest.raises(article2md.Article2MdError, match="too large to read"):
        article2md._fetch_archive_html(URL)
    assert response.closed


def test_empty_http_200_fails(monkeypatch):
    _archive_validation(monkeypatch)
    response = FakeResponse(200, {"Content-Type": "text/html"}, [])
    _queue_responses(monkeypatch, response)
    with pytest.raises(article2md.Article2MdError, match="empty HTTP 200"):
        article2md._fetch_archive_html(URL)
    assert response.closed


def test_request_timeout_and_connection_errors_are_user_facing(monkeypatch):
    _archive_validation(monkeypatch)
    _queue_responses(monkeypatch, requests.Timeout("fixture timeout"))
    with pytest.raises(article2md.Article2MdError, match="timed out while contacting"):
        article2md._fetch_archive_html(URL)

    _queue_responses(monkeypatch, requests.ConnectionError("fixture connection error"))
    with pytest.raises(article2md.Article2MdError, match="could not contact archive.is"):
        article2md._fetch_archive_html(URL)


def test_stream_timeout_and_read_error_are_user_facing(monkeypatch):
    _archive_validation(monkeypatch)
    response = FakeResponse(200, {"Content-Type": "text/html"}, [requests.Timeout("read")])
    _queue_responses(monkeypatch, response)
    with pytest.raises(article2md.Article2MdError, match="timed out while reading"):
        article2md._fetch_archive_html(URL)
    assert response.closed

    response = FakeResponse(200, {"Content-Type": "text/html"}, [requests.ConnectionError("read")])
    _queue_responses(monkeypatch, response)
    with pytest.raises(article2md.Article2MdError, match="could not read the archive"):
        article2md._fetch_archive_html(URL)
    assert response.closed


def test_network_deadline_is_checked_while_reading(monkeypatch):
    _archive_validation(monkeypatch)
    monkeypatch.setattr(article2md, "_MAX_FETCH_SECONDS", 1)
    response = FakeResponse(200, {"Content-Type": "text/html"}, [b"fixture"])
    _queue_responses(monkeypatch, response)
    ticks = iter([0.0, 0.0, 2.0])
    monkeypatch.setattr(article2md.time, "monotonic", lambda: next(ticks))
    with pytest.raises(article2md.Article2MdError, match="timed out while reading"):
        article2md._fetch_archive_html(URL)
    assert response.closed


def test_slow_stream_checks_network_deadline_and_cancellation_between_small_chunks(
        monkeypatch):
    _archive_validation(monkeypatch)

    class SlowResponse(FakeResponse):
        def iter_content(self, chunk_size):
            assert chunk_size == article2md._READ_CHUNK_BYTES
            for _ in range(20):
                time.sleep(0.05)
                yield b"x" * chunk_size

    monkeypatch.setattr(article2md, "_MAX_FETCH_SECONDS", 0.13)
    response = SlowResponse(200, {"Content-Type": "text/html"})
    _queue_responses(monkeypatch, response)
    began = time.monotonic()
    with pytest.raises(article2md.Article2MdError, match="timed out while reading"):
        article2md._fetch_archive_html(URL)
    assert 0.1 <= time.monotonic() - began < 0.6
    assert response.closed

    event = threading.Event()
    response = SlowResponse(200, {"Content-Type": "text/html"})
    _queue_responses(monkeypatch, response)
    timer = threading.Timer(0.08, event.set)
    began = time.monotonic()
    try:
        timer.start()
        with pytest.raises(article2md.Article2MdError, match="cancelled"):
            article2md._fetch_archive_html(URL, event)
        assert time.monotonic() - began < 0.5
    finally:
        timer.cancel()
    assert response.closed


def test_cancelled_fetch_stops_before_request_and_during_body_read(monkeypatch):
    _archive_validation(monkeypatch)
    event = threading.Event()
    event.set()
    calls = _queue_responses(monkeypatch, FakeResponse())
    with pytest.raises(article2md.Article2MdError, match="cancelled"):
        article2md._fetch_archive_html(URL, event)
    assert calls == []

    event.clear()
    response = FakeResponse(
        200, {"Content-Type": "text/html"},
        [lambda: None],
    )

    def cancel_then_yield(*, chunk_size):
        assert chunk_size == article2md._READ_CHUNK_BYTES
        event.set()
        yield b"fixture"

    response.iter_content = cancel_then_yield
    _queue_responses(monkeypatch, response)
    with pytest.raises(article2md.Article2MdError, match="cancelled"):
        article2md._fetch_archive_html(URL, event)
    assert response.closed


def test_request_options_diagnostics_are_offline_and_do_not_print_to_stdout(
        monkeypatch, capsys):
    _archive_validation(monkeypatch)
    response = FakeResponse(200, {"Content-Type": "text/html"})
    calls = _queue_responses(monkeypatch, response)

    article2md._fetch_archive_html(URL)

    out, err = capsys.readouterr()
    assert out == ""
    assert "host=archive.is status=200" in err
    assert "/newest/" not in err
    request_url, options = calls[0]
    assert urlsplit(request_url).hostname == "archive.is"
    assert options["allow_redirects"] is False
    assert options["stream"] is True
    assert options["timeout"][0] <= article2md._CONNECT_TIMEOUT_SECONDS
    assert options["timeout"][1] <= article2md._READ_TIMEOUT_SECONDS


def test_metadata_is_kept_only_when_archive_names_the_submitted_source_host():
    metadata = SimpleNamespace(
        url="https://www.news.example.com/a-story", title="A Story",
        author="A. Writer", sitename="Example News", date="2026-01-02",
    )
    fields, verified = article2md_extract._metadata(metadata, URL)
    assert verified is True
    assert fields == {
        "title": "A Story", "author": "A. Writer", "site": "Example News",
        "published": None,
    }

    wrapper_fields, wrapper_verified = article2md_extract._metadata(
        SimpleNamespace(**{**metadata.__dict__, "url": ARCHIVE_COPY}), URL
    )
    assert wrapper_verified is False
    assert wrapper_fields == {"title": None, "author": None, "site": None, "published": None}


def test_archive_snapshot_address_verifies_metadata_and_filters_archive_site():
    snapshot = (
        "https://archive.is/20261208221930/"
        "https://news.example.com/2026/a-story"
    )
    metadata = SimpleNamespace(
        url="https://archive.is/20261208221930/https://news.example.com/2026/a-story",
        title="A Story", author="A. Writer", sitename="archive.is",
        date="2026-12-08",
    )

    fields, verified = article2md_extract._metadata(metadata, URL, snapshot)

    assert verified is True
    assert fields == {
        "title": "A Story", "author": "A. Writer", "site": None,
        "published": None,
    }


def test_the_copy_address_is_enough_when_the_page_names_the_main_site():
    # A link copied from a phone: the page it leads to names the desktop address.
    asked = "https://amp.news.example.com/2026/a-story"
    metadata = SimpleNamespace(
        url=URL, title="A Story", author="A. Writer", sitename="Example News",
    )

    fields, verified = article2md_extract._metadata(
        metadata, asked, f"https://archive.is/20261208221930/{asked}"
    )

    assert verified is True
    assert fields["title"] == "A Story"
    assert article2md_extract._metadata(metadata, asked, ARCHIVE_COPY)[1] is False


def test_archive_snapshot_on_another_host_does_not_verify_metadata():
    snapshot = (
        "https://archive.is/20261208221930/"
        "https://other.example.net/story"
    )
    metadata = SimpleNamespace(
        url="https://archive.is/20261208221930/https://other.example.net/story",
        title="Other Story", author="A. Writer", sitename="Other News",
    )

    fields, verified = article2md_extract._metadata(metadata, URL, snapshot)

    assert verified is False
    assert fields == {"title": None, "author": None, "site": None, "published": None}


def test_archive_copy_date_requires_a_saved_from_banner_not_a_publication_date():
    assert article2md_extract._copy_date(
        "A Story Saved from https://news.example.com/a on 2026-03-02 08:00:00 UTC"
    ) == "2026-03-02 08:00:00 UTC"
    assert article2md_extract._copy_date(
        "A Story Published 2026-01-02; article text mentions an old date"
    ) is None


def test_archive_copy_date_prefers_snapshot_timestamp_and_uses_banner_as_fallback():
    timestamped = (
        "https://archive.is/20261208221930/"
        "https://news.example.com/2026/a-story"
    )
    assert article2md_extract._copy_date(
        "archived 8 Dec 2026 22:19:30 UTC", timestamped
    ) == "2026-12-08 22:19:30"
    assert article2md_extract._copy_date(
        "archived 8 Dec 2026 22:19:30 UTC", ARCHIVE_COPY
    ) == "2026-12-08 22:19:30 UTC"
    assert article2md_extract._copy_date(
        "Saved from https://news.example.com/story on 2026-03-02 08:00:00 UTC",
        ARCHIVE_COPY,
    ) == "2026-03-02 08:00:00 UTC"


@pytest.mark.parametrize(
    "copy_banner, article_date, expected_published, expected_copy_date",
    [
        (None, None, None, None),
        (
            "Saved from https://news.example.com/2026/a-story on 2026-11-30 12:00:00 UTC",
            None,
            None,
            "2026-11-30 12:00:00 UTC",
        ),
        (
            "Saved from https://news.example.com/2026/a-story on 2026-10-05 08:00:00 UTC",
            None,
            None,
            "2026-10-05 08:00:00 UTC",
        ),
        (
            "Saved from https://news.example.com/2026/a-story on 2026-11-30 12:00:00 UTC",
            "2026-09-01T00:00:00Z",
            "2026-09-01",
            "2026-11-30 12:00:00 UTC",
        ),
    ],
)
def test_published_date_comes_only_from_article_metadata(
        copy_banner, article_date, expected_published, expected_copy_date):
    pytest.importorskip("trafilatura")
    article_date_meta = (
        f'<meta property="article:published_time" content="{article_date}">'
        if article_date else ""
    )
    banner = f"<div>{copy_banner}</div>" if copy_banner else ""
    page = f"""<!doctype html><html><head>
      <title>A Story</title><link rel="canonical" href="{URL}">
      <meta property="og:url" content="{URL}">
      {article_date_meta}
    </head><body>{banner}<article><h1>A Story</h1>
      <p>This fixture contains enough article text to exercise metadata extraction without a live request.</p>
    </article></body></html>""".encode("utf-8")

    result = article2md_extract._extract(page, ARCHIVE_COPY, URL)

    assert result["status"] == "ok"
    assert result["metadata_verified"] is True
    assert result["metadata"]["published"] == expected_published
    assert result["copy_date"] == expected_copy_date


@pytest.mark.parametrize(
    "site_name, expected_site",
    [("Example News", "Example News"), ("archive.is", None)],
)
def test_real_extractor_keeps_metadata_with_archive_canonical_url(
        site_name, expected_site):
    pytest.importorskip("trafilatura")
    snapshot = (
        "https://archive.is/20261208221930/"
        "https://news.example.com/2026/a-story"
    )
    paragraph = "This fixture has enough article text to exercise metadata extraction. " * 6
    page = f"""<!doctype html><html><head>
      <title>A Story</title><link rel="canonical" href="{snapshot}">
      <meta property="og:title" content="A Story">
      <meta property="og:url" content="{snapshot}">
      <meta property="og:site_name" content="{site_name}">
      <meta name="author" content="A Writer">
      <meta property="article:published_time" content="2026-10-07T12:00:00Z">
    </head><body><article><h1>A Story</h1><p>{paragraph}</p></article></body></html>
    """.encode("utf-8")

    result = article2md_extract._extract(page, snapshot, URL)

    assert result["status"] == "ok"
    assert result["metadata_verified"] is True
    assert result["metadata"] == {
        "title": "A Story", "author": "A Writer", "site": expected_site,
        "published": "2026-10-07",
    }
    assert result["copy_date"] == "2026-12-08 22:19:30"


def test_archive_wrapper_checks_cover_captcha_error_and_non_error_article_pages():
    assert article2md_extract._archive_error(
        "Checking your browser", "", False
    ) == (None, None)
    assert article2md_extract._archive_error(
        "Are you a robot? A made-up story about machines", "", False
    ) == (None, None)
    assert article2md_extract._archive_error(
        "Archive", "Please verify you are human", True
    )[0] == "human_check"
    assert article2md_extract._archive_error("404 Not Found", "", False)[0] == "error_page"
    assert article2md_extract._archive_error(
        "A Story", "The article text asks: are you a robot?", False
    ) == (None, None)


def test_relative_and_absolute_image_links_are_resolved_and_deduplicated():
    lxml_html = pytest.importorskip("lxml.html")
    tree = lxml_html.fromstring("""
      <article>
        <figure><img src="/pic.jpg" alt="A valley"><figcaption>Valley.</figcaption></figure>
        <figure><img src="https://images.example/absolute.jpg"></figure>
      </article>
    """)
    body = (
        "![A valley](/pic.jpg)\n\n"
        "[image](https://images.example/absolute.jpg)\n\nValley."
    )

    result = article2md_extract._preserve_article_images(body, tree, ARCHIVE_COPY)

    assert result.count("[image](") == 2
    assert result.count("[image](https://archive.ph/pic.jpg)") == 1
    assert result.count("[image](https://images.example/absolute.jpg)") == 1
    assert "![" not in result
    assert "Valley." in result


@pytest.mark.parametrize(
    "attributes, extracted_url, unused_url",
    [
        (
            'data-src="/abc/pic" src="https://img-a.example.test/pic.gif"',
            "https://img-a.example.test/pic.gif",
            "https://archive.ph/abc/pic",
        ),
        (
            'data-original="https://img-b.example.test/render?id=7" '
            'src="https://img-a.example.test/pic.gif"',
            "https://img-a.example.test/pic.gif",
            "https://img-b.example.test/render?id=7",
        ),
        (
            'src="https://img-b.example.test/render?id=7" '
            'data-src-large="https://img-a.example.test/pic.gif"',
            "https://img-a.example.test/pic.gif",
            "https://img-b.example.test/render?id=7",
        ),
    ],
)
def test_image_address_variants_match_escaped_extractor_token_in_place(
        attributes, extracted_url, unused_url):
    lxml_html = pytest.importorskip("lxml.html")
    tree = lxml_html.fromstring(
        f"<article><figure><img {attributes}><figcaption>Photo credit.</figcaption>"
        "</figure></article>"
    )
    body = f"\\![]({extracted_url})"

    result = article2md_extract._preserve_article_images(body, tree, ARCHIVE_COPY)

    assert result == f"[image]({extracted_url})\n\nPhoto credit."
    assert result.count("[image](") == 1
    assert unused_url not in result
    assert r"\![]" not in result


def test_picture_source_and_all_srcset_candidates_identify_one_image():
    lxml_html = pytest.importorskip("lxml.html")
    selected = "https://img.example.test/large.jpg"
    tree = lxml_html.fromstring("""
      <article><figure><picture>
        <source srcset="https://img.example.test/small.jpg 1x, https://img.example.test/large.jpg 2x">
        <img src="/fallback.jpg" srcset="https://img.example.test/fallback-small.jpg 1x">
      </picture><figcaption>Responsive image.</figcaption></figure></article>
    """)

    result = article2md_extract._preserve_article_images(
        f"\\![]({selected})", tree, ARCHIVE_COPY
    )

    assert result == f"[image]({selected})\n\nResponsive image."
    assert result.count("[image](") == 1


def test_image_parser_handles_parentheses_bracketed_alt_and_ordinary_image_links():
    lxml_html = pytest.importorskip("lxml.html")
    image_url = "https://img.example.test/valley_(dawn).jpg"
    tree = lxml_html.fromstring(f"""
      <article><figure><img src="{image_url}" alt="A valley [at dawn]">
        <figcaption>The valley at dawn.</figcaption></figure></article>
    """)
    body = (
        r"![A valley \[at dawn\]](<https://img.example.test/valley_(dawn).jpg>)"
        "\n\n[Image](https://images.example/ordinary-link.jpg)"
    )

    result = article2md_extract._preserve_article_images(body, tree, ARCHIVE_COPY)

    assert result.startswith(
        "[image](https://img.example.test/valley_%28dawn%29.jpg)"
        "\n\nThe valley at dawn."
    )
    assert "[Image](https://images.example/ordinary-link.jpg)" in result
    assert result.count("[image](") == 1
    assert "![" not in result


def test_exclamation_before_ordinary_link_is_not_rewritten_as_an_image():
    lxml_html = pytest.importorskip("lxml.html")
    tree = lxml_html.fromstring("""
      <article>
        <p>everyone in it!<a href="https://example.test/more">Read more</a> about the story.</p>
        <figure><img src="https://images.example/picture.jpg"></figure>
      </article>
    """)
    body = (
        "everyone in it![Read more](https://example.test/more) about the story."
        "\n\n![The picture](https://images.example/picture.jpg)"
    )

    result = article2md_extract._preserve_article_images(body, tree, ARCHIVE_COPY)

    assert r"everyone in it\![Read more](https://example.test/more)" in result
    assert "[image](https://example.test/more)" not in result
    assert "[image](https://images.example/picture.jpg)" in result


def test_image_supplement_skips_pages_without_an_article_region():
    lxml_html = pytest.importorskip("lxml.html")
    tree = lxml_html.fromstring("""
      <html><body>
        <header><img src="/logo.png" alt="Site logo"></header>
        <div class="analytics"><img src="https://tracker.example.test/p.gif?id=1"></div>
        <footer><img src="/badge.png" alt="Award badge"></footer>
      </body></html>
    """)
    body = "Text extracted from this page."

    assert article2md_extract._preserve_article_images(
        body, tree, ARCHIVE_COPY
    ) == body


def test_missing_image_with_credit_caption_does_not_split_a_sentence():
    lxml_html = pytest.importorskip("lxml.html")
    tree = lxml_html.fromstring("""
      <article><figure><img src="https://images.example/valley.jpg" alt="A valley">
        <figcaption>Reuters</figcaption></figure></article>
    """)
    sentence = "Officials told Reuters on Monday that the valley would stay closed."

    result = article2md_extract._preserve_article_images(
        sentence, tree, ARCHIVE_COPY
    )

    assert result.startswith(sentence)
    assert result.endswith("[image](https://images.example/valley.jpg)\n\nReuters")
    assert result.count("Reuters") == 2


def test_missing_image_precedes_only_a_standalone_caption_paragraph():
    lxml_html = pytest.importorskip("lxml.html")
    tree = lxml_html.fromstring("""
      <article><figure><img src="https://images.example/valley.jpg">
        <figcaption>Reuters</figcaption></figure></article>
    """)
    body = "Lead paragraph.\n\nReuters\n\nClosing paragraph."

    result = article2md_extract._preserve_article_images(body, tree, ARCHIVE_COPY)

    assert result == (
        "Lead paragraph.\n\n[image](https://images.example/valley.jpg)"
        "\n\nReuters\n\nClosing paragraph."
    )


def test_duplicate_captions_stay_with_each_figure_image():
    lxml_html = pytest.importorskip("lxml.html")
    tree = lxml_html.fromstring("""
      <article>
        <figure><img src="https://images.example/first.jpg"><figcaption>Reuters</figcaption></figure>
        <figure><img src="https://images.example/second.jpg"><figcaption>Reuters</figcaption></figure>
      </article>
    """)
    body = (
        "[image](https://images.example/first.jpg)\n\nReuters\n\n"
        "[image](https://images.example/second.jpg)"
    )

    result = article2md_extract._preserve_article_images(body, tree, ARCHIVE_COPY)

    assert result.split("\n\n") == [
        "[image](https://images.example/first.jpg)", "Reuters",
        "[image](https://images.example/second.jpg)", "Reuters",
    ]


def test_caption_follows_the_last_picture_in_its_figure():
    lxml_html = pytest.importorskip("lxml.html")
    tree = lxml_html.fromstring("""
      <article><figure>
        <img src="https://images.example/first.jpg">
        <img src="https://images.example/second.jpg">
        <figcaption>A two-picture figure.</figcaption>
      </figure></article>
    """)
    body = (
        "[image](https://images.example/first.jpg)\n\n"
        "A two-picture figure.\n\n"
        "[image](https://images.example/second.jpg)"
    )

    result = article2md_extract._preserve_article_images(body, tree, ARCHIVE_COPY)

    assert result.split("\n\n") == [
        "[image](https://images.example/first.jpg)",
        "[image](https://images.example/second.jpg)",
        "A two-picture figure.",
    ]


@pytest.mark.parametrize("html, reason", [
    (b"<html><head><title>404 Not Found</title></head><body>missing</body></html>", "error page"),
    (b"<html><head><title>Archive</title></head><body><div id='captcha'>Please verify you are human</div></body></html>", "human-check"),
])
def test_archive_interstitials_are_flagged_before_extraction(monkeypatch, tmp_path, html, reason):
    _block_trafilatura(monkeypatch, tmp_path)
    with pytest.raises(article2md.Article2MdError, match=reason):
        article2md._extract_archive_content(html, ARCHIVE_COPY, URL)


def test_extractor_child_uses_fixture_html_without_importing_server(
        monkeypatch, tmp_path, capsys):
    calls_file = _install_fake_trafilatura(monkeypatch, tmp_path)
    server_import_marker = tmp_path / "server-imported"
    (tmp_path / "sitecustomize.py").write_text(
        "import importlib.abc, os, sys\n"
        "class Guard(importlib.abc.MetaPathFinder):\n"
        "    def find_spec(self, fullname, path=None, target=None):\n"
        "        if fullname == 'server':\n"
        "            open(os.environ['ARTICLE_SERVER_IMPORT_MARKER'], 'w').write('bad')\n"
        "        return None\n"
        "sys.meta_path.insert(0, Guard())\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("ARTICLE_SERVER_IMPORT_MARKER", str(server_import_marker))

    body, fields, copy_date, verified, source_mismatch = article2md._extract_archive_content(
        HTML, ARCHIVE_COPY, URL
    )

    assert body == BODY
    assert fields == {
        "title": "A Story", "author": "A. Writer", "site": "Example News",
        "published": "2026-01-02",
    }
    assert copy_date == "2026-03-02 08:00:00 UTC"
    assert verified is True
    assert source_mismatch is False
    assert not server_import_marker.exists()
    extraction_call = json.loads(calls_file.read_text(encoding="utf-8"))
    assert extraction_call["parsed_tree"] is True
    assert extraction_call["kwargs"]["output_format"] == "markdown"
    assert extraction_call["kwargs"]["include_images"] is True
    out, err = capsys.readouterr()
    assert out == ""
    assert "emitted 1 stderr lines" in err
    assert "suppressed" in err
    assert "fixture extractor diagnostic" in err
    assert "fixture extractor stdout" not in err


def _real_article_fixture(article_html):
    return f"""<!doctype html>
    <html><head>
      <title>A Story</title>
      <link rel="canonical" href="{URL}">
      <meta property="og:title" content="A Story">
      <meta property="og:url" content="{URL}">
      <meta property="og:site_name" content="Example News">
      <meta name="author" content="A. Writer">
      <meta property="article:published_time" content="2026-01-02T00:00:00Z">
    </head><body>
      <div>Saved from {URL} on 2026-03-02 08:00:00 UTC</div>
      <article><h1>A Story</h1>{article_html}</article>
    </body></html>""".encode("utf-8")


def _real_trafilatura_extract(page):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        import trafilatura
    from lxml import html as lxml_html

    return trafilatura.extract(
        lxml_html.fromstring(page),
        url=ARCHIVE_COPY,
        output_format="markdown",
        include_comments=False,
        include_tables=True,
        include_images=True,
        include_formatting=True,
        include_links=True,
    )


@pytest.mark.parametrize(
    "encoding, page_charset, xml_encoding, content_type, bom",
    [
        ("utf-8", "utf-8", None, "text/html", b""),
        ("utf-8", None, None, "text/html; charset=utf-8", b""),
        ("utf-8", None, None, None, b""),
        ("cp1252", "windows-1252", None, "text/html", b""),
        ("utf-8", "windows-1252", None, "text/html; charset=utf-8", b""),
        ("utf-8", None, "windows-1252", "text/html; charset=utf-8", b""),
        ("cp1252", None, None, "text/html; charset=windows-1252", b""),
        ("cp1252", None, None, None, b""),
        (
            "utf-8", "windows-1252", None,
            "text/html; charset=windows-1252", b"\xef\xbb\xbf",
        ),
        ("utf-8", None, None, "text/html; charset=does-not-exist", b""),
    ],
    ids=[
        "page-meta", "http-header", "utf8-detected", "windows-1252-meta",
        "http-over-stale-meta", "http-over-xml", "windows-1252-header",
        "windows-1252-detected", "bom-over-header-and-meta", "invalid-header",
    ],
)
def test_real_trafilatura_extracts_declared_and_detected_html_charsets(
        encoding, page_charset, xml_encoding, content_type, bom):
    pytest.importorskip("trafilatura")
    title = "Café story"
    author = "Zoë Müller"
    paragraph = (
        "It’s the café’s busiest week, said Zoë Müller — a made-up story "
        "about the people who keep the market running each morning. "
    ) * 5
    charset_meta = (
        f'<meta charset="{page_charset}">' if page_charset else ""
    )
    xml_meta = (
        f'<?xml version="1.0" encoding="{xml_encoding}"?>' if xml_encoding else ""
    )
    page = (xml_meta + f"""<!doctype html><html><head>
      {charset_meta}<title>{title}</title>
      <link rel="canonical" href="{URL}">
      <meta property="og:url" content="{URL}">
      <meta name="author" content="{author}">
    </head><body><article><h1>{title}</h1><p>{paragraph}</p></article></body></html>
    """).encode(encoding)
    page = bom + page

    result = article2md_extract._extract(page, ARCHIVE_COPY, URL, content_type)

    assert result["status"] == "ok"
    assert "It’s the café’s busiest week, said Zoë Müller" in result["body"]
    assert result["metadata"]["title"] == title
    assert result["metadata"]["author"] == author


@pytest.mark.parametrize("head, published", [
    ('<meta property="article:published_time" content="2026-12-08T22:19:30Z">', None),
    ('<meta itemprop="datePublished" content="2026-12-08 22:19:30">', None),
    ('<meta property="article:published_time" content="2026-12-08T21:05:00Z">', "2026-12-08"),
    ('<meta property="article:published_time" content="2026-12-08">', "2026-12-08"),
    ('<meta property="article:published_time" content="2026-12-08T22:19:30Z">'
     '<script type="application/ld+json">{"datePublished": "2026-12-01T09:00:00Z"}</script>',
     "2026-12-01"),
], ids=["copy-moment", "copy-moment-microdata", "same-day", "date-only", "both"])
def test_the_copy_s_time_of_saving_is_not_the_publication_date(head, published):
    lxml_html = pytest.importorskip("lxml.html")
    tree = lxml_html.fromstring(f"<html><head>{head}</head><body><p>Text.</p></body></html>")
    copy = f"https://archive.is/20261208221930/{URL}"

    assert article2md_extract._article_published_date(tree, copy) == published


@pytest.mark.parametrize(
    "label, codec, target",
    [
        ("euc-jp", "euc_jp", "日本語の記事です"),
        ("iso-2022-jp", "iso2022_jp", "日本語の記事です"),
        ("euc-kr", "euc_kr", "한국어 기사입니다"),
        ("ks_c_5601-1987", "euc_kr", "한국어 기사입니다"),
        ("macintosh", "mac_roman", "Café au lait et déjà vu"),
        ("utf-16le", "utf-16-le", "Café au lait et déjà vu"),
        ("utf-16be", "utf-16-be", "Café au lait et déjà vu"),
        ("windows-1252", "cp1252", "Café au lait et déjà vu"),
    ],
)
@pytest.mark.parametrize("xml_declaration", [False, True], ids=["no-xml", "xml"])
def test_worker_decodes_legacy_charsets_before_lxml_parsing(
        label, codec, target, xml_declaration):
    pytest.importorskip("trafilatura")
    declaration = (
        f'<?xml version="1.0" encoding="{label}"?>' if xml_declaration else ""
    )
    paragraph = (target + " This made-up article has enough words for extraction. ") * 5
    page = (declaration + f"""<!doctype html><html><head>
      <title>Encoding fixture</title><link rel="canonical" href="{URL}">
      <meta property="og:url" content="{URL}"><meta name="author" content="A Writer">
    </head><body><article><h1>Encoding fixture</h1><p>{paragraph}</p></article></body></html>
    """).encode(codec)

    body, metadata, _, verified, _ = article2md._extract_archive_content(
        page, ARCHIVE_COPY, URL, content_type=f"text/html; charset={label}"
    )

    assert target in body
    assert "Encoding fixture" == metadata["title"]
    assert verified is True


@pytest.mark.parametrize("content_type", ["text/html; charset=utf-8", None])
def test_an_undecodable_byte_costs_one_character_and_not_the_article(content_type):
    pytest.importorskip("trafilatura")
    sentence = "The café stayed open all week, said the made-up owner of the place. " * 5
    page = f"""<!doctype html><html><head><meta charset="utf-8"><title>A Story</title>
      <link rel="canonical" href="{URL}"></head><body><article><h1>A Story</h1>
      <p>{sentence}</p><p>It@s a second paragraph. {sentence}</p>
    </article></body></html>""".encode("utf-8").replace(b"It@s", b"It\x92s")

    body, metadata, *_ = article2md._extract_archive_content(
        page, ARCHIVE_COPY, URL, content_type=content_type
    )

    assert "The café stayed open all week" in body
    assert "It\ufffds a second paragraph." in body
    assert metadata["title"] == "A Story"


def test_real_trafilatura_fixture_preserves_picture_and_caption_on_normal_path():
    pytest.importorskip("trafilatura")
    image_url = "https://images.example/pic_(dawn).jpg"
    paragraph = " ".join([
        "Fixture article text follows the valley rescue and the work of local responders.",
    ] * 7)
    article_html = (
        "".join(f"<p>{paragraph} Paragraph {index}.</p>" for index in range(5))
        + f'<figure><img src="{image_url}" alt="The valley [at dawn]">'
        + "<figcaption>Valley at dawn.</figcaption></figure>"
        + "".join(f"<p>{paragraph} Closing paragraph {index}.</p>" for index in range(5))
    )
    page = _real_article_fixture(article_html)
    extracted_body = _real_trafilatura_extract(page)
    # Tripwire: a Trafilatura 2.x output change should prompt review of whether
    # caption supplementation remains needed for this long-page path.
    assert extracted_body and "![" in extracted_body
    assert "Valley at dawn." not in extracted_body

    result = article2md_extract._extract(page, ARCHIVE_COPY, URL)

    assert result["status"] == "ok"
    image_link = "[image](https://images.example/pic_%28dawn%29.jpg)"
    assert result["body"].count(image_link) == 1
    blocks = result["body"].split("\n\n")
    image_position = blocks.index(image_link)
    assert blocks[image_position + 1] == "Valley at dawn."
    assert "![" not in result["body"]
    assert result["metadata"] == {
        "title": "A Story", "author": "A Writer", "site": "Example News",
        "published": "2026-01-02",
    }
    assert result["metadata_verified"] is True
    assert result["copy_date"] == "2026-03-02 08:00:00 UTC"


def test_short_real_trafilatura_fixture_uses_the_image_supplement():
    pytest.importorskip("trafilatura")
    article_html = """<p>Fixture article with enough text to identify its main content.</p>
      <figure><img src="https://images.example/pic.jpg" alt="The valley">
        <figcaption>Valley at dawn.</figcaption></figure>
      <p>A second fixture paragraph.</p>"""
    page = _real_article_fixture(article_html)
    extracted_body = _real_trafilatura_extract(page)
    # Tripwire: a Trafilatura 2.x output change should prompt review of whether
    # image supplementation remains needed for this short-page path.
    assert extracted_body and "![" not in extracted_body

    result = article2md_extract._extract(page, ARCHIVE_COPY, URL)

    assert result["status"] == "ok"
    image_link = "[image](https://images.example/pic.jpg)"
    assert result["body"].count(image_link) == 1
    blocks = result["body"].split("\n\n")
    image_position = blocks.index(image_link)
    assert blocks[image_position + 1] == "Valley at dawn."


def test_real_trafilatura_kept_picture_outside_article_region_keeps_caption():
    pytest.importorskip("trafilatura")
    image_url = "https://images.example/valley.jpg"
    paragraph = " ".join([
        "This fixture keeps the article-like text in a plain div without an article or main element.",
    ] * 6)
    page = (f"""<!doctype html><html><head><title>A Story</title></head><body>
      <div class="story"><h1>A Story</h1>
      {''.join(f'<p>{paragraph} Paragraph {index}.</p>' for index in range(5))}
      <figure><img src="{image_url}" alt="A valley">
        <figcaption>The valley at dawn.</figcaption></figure>
      {''.join(f'<p>{paragraph} Closing paragraph {index}.</p>' for index in range(5))}
      </div>
    </body></html>""").encode("utf-8")
    extracted_body = _real_trafilatura_extract(page)
    assert extracted_body and "![" in extracted_body
    assert "The valley at dawn." not in extracted_body

    result = article2md_extract._extract(page, ARCHIVE_COPY, URL)

    assert result["status"] == "ok"
    image_link = "[image](https://images.example/valley.jpg)"
    assert result["body"].count(image_link) == 1
    blocks = result["body"].split("\n\n")
    image_position = next(
        index for index, block in enumerate(blocks) if image_link in block
    )
    assert blocks[image_position + 1] == "The valley at dawn."


def test_extractor_missing_dependency_is_a_clean_article_error(monkeypatch, tmp_path):
    _block_trafilatura(monkeypatch, tmp_path)
    with pytest.raises(article2md.Article2MdError, match="install dependencies"):
        article2md._extract_archive_content(HTML, ARCHIVE_COPY, URL)


def test_blank_archive_page_is_reported_as_a_clean_parser_error():
    pytest.importorskip("lxml")
    with pytest.raises(article2md.Article2MdError, match="could not inspect") as error:
        article2md._extract_archive_content(b"  \n<!-- blank -->", ARCHIVE_COPY, URL)
    assert "Traceback" not in str(error.value)


def test_importing_mcp_server_does_not_import_trafilatura(tmp_path):
    pytest.importorskip("mcp")
    code = (
        "import importlib.abc, sys\n"
        "class Block(importlib.abc.MetaPathFinder):\n"
        "    def find_spec(self, fullname, path=None, target=None):\n"
        "        if fullname == 'trafilatura': raise RuntimeError('eager import')\n"
        "        return None\n"
        "sys.meta_path.insert(0, Block())\n"
        "import server\n"
        "print('server-ready')\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code], cwd=Path(__file__).resolve().parents[1],
        capture_output=True, text=True, timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "server-ready"


def test_extractor_times_out_and_reaps_its_child(monkeypatch, tmp_path):
    _install_fake_trafilatura(monkeypatch, tmp_path, delay=5)
    monkeypatch.setattr(article2md, "_MAX_EXTRACTION_SECONDS", 0.2)
    began = time.monotonic()
    with pytest.raises(article2md.Article2MdError, match="time budget"):
        article2md._extract_archive_content(HTML, ARCHIVE_COPY, URL)
    assert time.monotonic() - began < 3
    assert not article2md._ACTIVE_EXTRACTORS


def test_shutdown_signals_active_call_and_stops_the_extractor(monkeypatch, tmp_path):
    _install_fake_trafilatura(monkeypatch, tmp_path, delay=10)
    event = threading.Event()
    with article2md._CALLS_LOCK:
        article2md._ACTIVE_CALLS.add(event)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(
                article2md._extract_archive_content, HTML, ARCHIVE_COPY, URL, event
            )
            deadline = time.monotonic() + 5
            while not article2md._ACTIVE_EXTRACTORS and time.monotonic() < deadline:
                time.sleep(0.02)
            assert article2md._ACTIVE_EXTRACTORS
            article2md.stop_active_extractors()
            with pytest.raises(article2md.Article2MdError, match="cancelled"):
                future.result(timeout=3)
        assert event.is_set()
        assert not article2md._ACTIVE_EXTRACTORS
    finally:
        with article2md._CALLS_LOCK:
            article2md._ACTIVE_CALLS.discard(event)


def test_end_to_end_fetch_returns_fixture_article_notes_and_image_links(
        monkeypatch, tmp_path):
    _install_fake_trafilatura(monkeypatch, tmp_path)
    monkeypatch.setattr(article2md, "validate_url", lambda *args, **kwargs: None)
    _archive_validation(monkeypatch)
    response = FakeResponse(200, {"Content-Type": "text/html"}, [HTML])
    calls = _queue_responses(monkeypatch, response)

    article = article2md.fetch_article(URL)

    assert article == {
        "title": "A Story", "body": BODY, "url": article2md._archive_lookup_url(URL),
        "author": "A. Writer", "site": "Example News", "published": "2026-01-02",
        "notes": [
            "Vault used: archive.is.",
            f"Original article URL: {URL}",
            "Archive copy date: 2026-03-02 08:00:00 UTC.",
            "Link and image URLs are extracted from the archived HTML; the archive copy URL is used to resolve relative destinations.",
        ],
    }
    assert "[image](https://images.example/pic.jpg)" in article["body"]
    assert all(urlsplit(url).hostname in article2md._ARCHIVE_HOSTS for url, _ in calls)
    assert response.closed


def test_end_to_end_fetch_omits_wrapper_metadata_and_unknown_copy_date(
        monkeypatch, tmp_path):
    _install_fake_trafilatura(monkeypatch, tmp_path, source_url=ARCHIVE_COPY)
    monkeypatch.setattr(article2md, "validate_url", lambda *args, **kwargs: None)
    _archive_validation(monkeypatch)
    response = FakeResponse(200, {"Content-Type": "text/html"}, [
        b"<html><head><title>A Story</title></head><body>Published 2026-01-02</body></html>"
    ])
    _queue_responses(monkeypatch, response)

    article = article2md.fetch_article(URL)

    assert article["title"] is None
    assert article["author"] is None and article["site"] is None
    assert article["published"] is None
    assert "Archive copy date: unknown." in article["notes"]
    assert any("metadata was omitted" in note for note in article["notes"])


def test_end_to_end_fetch_notes_when_archive_address_identifies_a_different_page(
        monkeypatch, tmp_path):
    _install_fake_trafilatura(monkeypatch, tmp_path, source_url=ARCHIVE_COPY)
    monkeypatch.setattr(article2md, "validate_url", lambda *args, **kwargs: None)
    _archive_validation(monkeypatch)
    final_url = (
        "https://archive.is/20261208221930/"
        "https://news.example.com/2026/a-different-story"
    )
    _queue_responses(
        monkeypatch,
        FakeResponse(302, {"Location": final_url}),
        FakeResponse(200, {"Content-Type": "text/html"}, [HTML]),
    )

    article = article2md.fetch_article(URL)

    assert article["title"] == "A Story"
    assert article["site"] == "Example News"
    assert "Archive copy date: 2026-12-08 22:19:30." in article["notes"]
    assert any(
        "different from the submitted URL" in note for note in article["notes"]
    ), article["notes"]


def test_fetch_body_truncation_is_bounded_and_explained(monkeypatch, tmp_path):
    body = "First paragraph.\n\n" + "Second paragraph. " * 20
    _install_fake_trafilatura(monkeypatch, tmp_path, body=body)
    monkeypatch.setattr(article2md, "_MAX_BODY_CHARS", 30)
    monkeypatch.setattr(article2md, "validate_url", lambda *args, **kwargs: None)
    _archive_validation(monkeypatch)
    _queue_responses(monkeypatch, FakeResponse(200, {"Content-Type": "text/html"}, [HTML]))

    article = article2md.fetch_article(URL)

    assert len(article["body"]) <= 30
    assert any("truncated at a Markdown boundary" in note for note in article["notes"])


def test_body_truncation_closes_an_open_code_fence():
    body = "Intro.\n\n```python\nprint('one')\n\nprint('two')\nprint('three')\n```"
    cut = article2md._truncate_body_at_boundary(body, body.index("print('two')") + 5)

    assert "```python" in cut
    assert cut.endswith("```")
    assert cut.count("```") == 2


def test_result_trimming_uses_the_last_retrieval_notes_marker():
    article = {
        "title": "A Story",
        "body": "Article text mentions:\n\n## Retrieval Notes\n\n"
        + ("paragraph content. " * 30),
        "url": URL,
        "notes": ["Original URL retained."],
    }
    _, markdown = article2md.to_md(article)
    trimmed = article2md.trim_markdown_to_limit(markdown, len(markdown) - 120)
    assert trimmed.rsplit("## Retrieval Notes", 1)[-1].startswith("\n\n- Original URL retained.")
    assert "Article text was further truncated" in trimmed
    assert len(trimmed) <= len(markdown) - 120


def test_result_trimming_fails_when_only_metadata_exceeds_the_limit():
    _, markdown = article2md.to_md({"title": "Story", "body": "Some text", "notes": ["x" * 300]})
    with pytest.raises(article2md.Article2MdError, match="metadata exceeds"):
        article2md.trim_markdown_to_limit(markdown, 100)


def test_build_markdown_passes_the_default_or_user_vault_to_one_fetch_flow(
        monkeypatch):
    _points = []
    monkeypatch.setattr(article2md, "validate_url", lambda *args, **kwargs: None)

    def fake_fetch(url, vault, *, allow_local=False):
        _points.append((url, vault, allow_local))
        return {"title": "A Story", "body": "text"}

    monkeypatch.setattr(article2md, "fetch_article", fake_fetch)
    article2md.build_markdown(URL)
    article2md.build_markdown(URL, vault="archive.is", allow_local=True)
    assert _points == [(URL, "archive.is", False), (URL, "archive.is", True)]


def test_lock_wait_can_be_cancelled(monkeypatch):
    monkeypatch.setattr(article2md, "validate_url", lambda *args, **kwargs: None)
    event = threading.Event()
    assert article2md._ARTICLE_LOCK.acquire(blocking=False)
    timer = threading.Timer(0.05, event.set)
    try:
        timer.start()
        began = time.monotonic()
        with pytest.raises(article2md.Article2MdError, match="cancelled"):
            article2md.build_markdown(URL, cancel_event=event)
        assert time.monotonic() - began < 1
    finally:
        timer.cancel()
        article2md._ARTICLE_LOCK.release()


def test_second_article_call_fails_after_waiting_for_the_lock(monkeypatch):
    monkeypatch.setattr(article2md, "validate_url", lambda *args, **kwargs: None)
    monkeypatch.setattr(article2md, "_LOCK_WAIT_SECONDS", 0.06)
    assert article2md._ARTICLE_LOCK.acquire(blocking=False)
    began = time.monotonic()
    try:
        with pytest.raises(article2md.Article2MdError, match="another article request"):
            article2md.fetch_article(URL)
        elapsed = time.monotonic() - began
        assert 0.04 <= elapsed < 0.5
    finally:
        article2md._ARTICLE_LOCK.release()
