"""Offline browser tests for rendering a WSJ article."""

import json
import re
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

import article2md as article
import article2md_wsj as wsj

URL = "https://www.wsj.com/business/example-story-1234abcd"
OTHER = "https://www.wsj.com/business/another-story-9876abcd"
ALIAS = "https://www.wsj.com/articles/example-story-1234abcd"
WORDS = (
    "The council reviewed the plan and asked engineers to publish an update "
    "before the next public meeting. "
)


@pytest.mark.parametrize("product, major, full", [
    ("Chrome/148.0.7778.96", "148", "148.0.7778.96"),
    ("HeadlessChrome/160.0.8195.19", "160", "160.0.8195.19"),
])
def test_client_hints_keep_native_platform_and_match_browser_version(product, major, full):
    native = {
        "brands": [{"brand": "Chromium", "version": major},
                   {"brand": "Google Chrome", "version": "old"}],
        "fullVersionList": [{"brand": "Chromium", "version": full},
                            {"brand": "Google Chrome", "version": "old"}],
        "platform": "macOS", "platformVersion": "10_15_7", "architecture": "x86",
        "model": "", "mobile": False, "bitness": "64", "wow64": False,
    }
    before = json.loads(json.dumps(native))
    hints = wsj._chrome_client_hints(native, product)
    assert hints["brands"] == [
        {"brand": "Chromium", "version": major},
        {"brand": "Google Chrome", "version": major},
    ]
    assert hints["fullVersionList"] == [
        {"brand": "Chromium", "version": full},
        {"brand": "Google Chrome", "version": full},
    ]
    for key in ("platform", "platformVersion", "architecture", "model", "mobile",
                "bitness", "wow64"):
        assert hints[key] == native[key]
    assert native == before
    with pytest.raises(article.Article2MdError, match="could not determine its client hints"):
        wsj._chrome_client_hints(native, "Chrome/not-a-version")


@pytest.mark.parametrize("native, product", [
    (None, "Chrome/148.0.0.0"),
    ({}, "Chrome/148.0.0.0"),
    ({"brands": [], "fullVersionList": []}, "invalid"),
])
def test_missing_browser_identity_is_reported(native, product):
    with pytest.raises(article.Article2MdError, match="could not determine its client hints"):
        wsj._chrome_client_hints(native, product)


@pytest.mark.parametrize("url, expected", [
    (URL, URL),
    (URL.replace("https://www.", "http://"), URL),
    (URL + "?edition=us#read", URL + "?edition=us"),
])
def test_browser_address_uses_https_and_the_publisher_host(url, expected):
    assert wsj._browser_url(url) == expected


@pytest.mark.parametrize("url, method, kind, allowed", [
    (URL, "GET", "document", True),
    (OTHER, "GET", "document", False),
    (ALIAS, "GET", "document", True),
    (URL + "?other=1", "GET", "document", False),
    ("https://s.wsj.net/site.js", "GET", "script", True),
    ("https://www.wsj.com/site.css", "GET", "stylesheet", True),
    ("https://www.wsj.com/client", "GET", "fetch", True),
    ("https://api.wsj.net/private", "GET", "xhr", False),
    ("https://www.wsj.com/client", "POST", "fetch", False),
    ("https://www.wsj.com/image.jpg", "GET", "image", False),
    ("https://www.wsj.com:8443/site.js", "GET", "script", False),
    ("https://wsj.com.evil.example/site.js", "GET", "script", False),
    ("http://www.wsj.com/site.js", "GET", "script", False),
    ("https://archive.is/copy", "GET", "document", False),
])
def test_browser_request_boundary(url, method, kind, allowed):
    assert wsj._allowed(url, method, kind, URL) is allowed


def test_browser_guard_restricts_frames_websockets_and_redirects():
    callbacks, commands = {}, []
    session = SimpleNamespace(
        send=lambda command, args: commands.append((command, args)),
        on=lambda event, callback: callbacks.update({event: callback}),
        remove_listener=lambda event, callback: callbacks.pop(event),
    )
    context = SimpleNamespace(
        route=lambda pattern, callback: callbacks.update(request=callback),
        route_web_socket=lambda pattern, callback: callbacks.update(socket=callback),
        new_cdp_session=lambda page: session,
    )
    page = SimpleNamespace(main_frame=object())
    stop = wsj._guard(context, page, URL)
    actions = []
    request = SimpleNamespace(url=URL, method="GET", resource_type="document", frame=object())
    route = SimpleNamespace(
        request=request, abort=lambda: actions.append("stop"),
        continue_=lambda: actions.append("read"),
    )
    callbacks["request"](route)
    request.frame = page.main_frame
    callbacks["request"](route)
    callbacks["socket"](SimpleNamespace(close=lambda: actions.append("close")))
    assert actions == ["stop", "read", "close"]
    for status in (200, 301, 302, 307, 308):
        callbacks["Fetch.requestPaused"]({"requestId": "r", "responseStatusCode": status})
        expected = "Fetch.continueRequest" if status == 200 else "Fetch.failRequest"
        assert commands[-1][0] == expected
    stop()
    assert "Fetch.requestPaused" not in callbacks


@pytest.mark.parametrize("location, resource, expected", [
    (ALIAS, "Document", "Fetch.continueRequest"),
    ("/articles/example-story-1234abcd", "Document", "Fetch.continueRequest"),
    (OTHER, "Document", "Fetch.failRequest"),
    ("https://evil.example/articles/example-story-1234abcd", "Document", "Fetch.failRequest"),
    ("https://www.wsj.com:8443/articles/example-story-1234abcd", "Document", "Fetch.failRequest"),
    ("http://www.wsj.com/articles/example-story-1234abcd", "Document", "Fetch.failRequest"),
    (ALIAS + "?unrequested=1", "Document", "Fetch.failRequest"),
    (ALIAS, "Script", "Fetch.failRequest"),
])
def test_browser_validates_redirects_before_following(location, resource, expected):
    callbacks, commands = {}, []
    session = SimpleNamespace(
        send=lambda command, args: commands.append((command, args)),
        on=lambda event, callback: callbacks.update({event: callback}),
        remove_listener=lambda *args: None,
    )
    context = SimpleNamespace(
        route=lambda *args: None, route_web_socket=lambda *args: None,
        new_cdp_session=lambda page: session,
    )
    wsj._guard(context, SimpleNamespace(main_frame=object()), URL)
    callbacks["Fetch.requestPaused"]({
        "requestId": "r", "responseStatusCode": 308, "resourceType": resource,
        "request": {"url": URL}, "responseHeaders": [{"name": "Location", "value": location}],
    })
    assert commands[-1][0] == expected


def test_browser_redirect_count_is_bounded(monkeypatch):
    callbacks, commands = {}, []
    session = SimpleNamespace(
        send=lambda command, args: commands.append((command, args)),
        on=lambda event, callback: callbacks.update({event: callback}),
        remove_listener=lambda *args: None,
    )
    context = SimpleNamespace(
        route=lambda *args: None, route_web_socket=lambda *args: None,
        new_cdp_session=lambda page: session,
    )
    monkeypatch.setattr(wsj, "_MAX_REDIRECTS", 1)
    wsj._guard(context, SimpleNamespace(main_frame=object()), URL)
    event = {"requestId": "r", "responseStatusCode": 308, "resourceType": "Document",
             "request": {"url": URL}, "responseHeaders": [{"name": "Location", "value": ALIAS}]}
    callbacks["Fetch.requestPaused"](event)
    assert commands[-1][0] == "Fetch.continueRequest"
    callbacks["Fetch.requestPaused"](event)
    assert commands[-1][0] == "Fetch.failRequest"


@pytest.mark.parametrize("state, expected", [
    ({"declared": 382, "dataUrl": URL, "words": 71, "paragraphs": 2}, True),
    ({"declared": 382, "dataUrl": URL, "words": 376, "paragraphs": 11}, False),
    ({"declared": 120, "dataUrl": URL, "words": 55, "paragraphs": 2, "paid": True}, True),
    ({"declared": 80, "dataUrl": URL, "words": 70, "paragraphs": 2, "paid": True}, False),
    ({"declared": 382, "dataUrl": OTHER, "words": 71, "paragraphs": 2, "paid": True}, True),
    ({"declared": None, "dataUrl": None, "words": 71, "paragraphs": 2, "paid": True}, True),
    ({"declared": None, "dataUrl": None, "words": 71, "paragraphs": 2, "paid": False}, False),
])
def test_preview_check_uses_only_the_matching_articles_word_count(state, expected):
    assert wsj._is_preview(state, URL) is expected


@pytest.fixture(scope="module")
def browser():
    playwright = pytest.importorskip("playwright.sync_api")
    with playwright.sync_playwright() as pw:
        try:
            instance = pw.chromium.launch(headless=True)
        except playwright.Error as exc:
            if "Executable doesn't exist" in str(exc):
                pytest.skip("Playwright Chromium is not installed")
            raise
        try:
            yield instance
        finally:
            instance.close()


@pytest.fixture
def page(browser, monkeypatch):
    context = browser.new_context(service_workers="block")
    context.route("**/*", lambda route: route.abort())
    page = context.new_page()
    monkeypatch.setattr(wsj, "_RENDER_SECONDS", 1.5)
    monkeypatch.setattr(wsj, "_MIN_RENDER_SECONDS", 0.12)
    monkeypatch.setattr(wsj, "_SETTLE_SECONDS", 0.05)
    try:
        yield page
    finally:
        context.close()


def document(*, canonical=URL, declared=200, delay=None, count=2):
    data = {"props": {"pageProps": {"articleData": {
        "canonicalUrl": canonical, "meta": {"metrics": {"wordCount": declared}},
    }}}}
    paragraphs = "".join(f'<p data-type="paragraph">{WORDS}</p>' for _ in range(count))
    hydration = ""
    if delay is not None:
        more = "".join(f'<p data-type="paragraph">{WORDS}</p>' for _ in range(10))
        hydration = (
            "<script>setTimeout(() => document.querySelector('article')"
            f".insertAdjacentHTML('beforeend', {json.dumps(more)}), {delay});</script>"
        )
    return (
        '<!doctype html><html><head><meta charset="utf-8">'
        f'<link rel="canonical" href="{canonical}">'
        f'<meta property="og:url" content="{canonical}">'
        '<meta property="og:title" content="A bridge for the town">'
        '<meta name="author" content="A. Writer">'
        '<meta name="article.access" content="paid">'
        '<meta property="article:published_time" content="2026-12-14T12:00:00Z">'
        f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}</script>'
        "</head><body><main><h1>A bridge for the town</h1><article>"
        + paragraphs
        + '<figure><img src="https://images.example/bridge.jpg" alt="The bridge">'
          "<figcaption>The bridge crosses the river.</figcaption></figure>"
          '<div data-testid="author-module-wrapper"><p>Unrelated author biography.</p></div>'
          '<div data-testid="timestamp-text">Updated 9:00 ET</div>'
          '<p>Copyright © 2026 Dow Jones &amp; Company, Inc. All Rights Reserved.</p>'
          '<p class="example-PrintheadlineBlurb">Appeared in the print edition.</p>'
          '<div class="series-nav__inset-container"><h2>More stories</h2>'
          '<p>Unrelated recommendation.</p><img src="https://images.example/unrelated.jpg"></div>'
          "</article></main>" + hydration + "</body></html>"
    )


def serve(page, markup, *, status=200):
    observed = []

    def answer(route):
        observed.append(route.request.headers.get("referer"))
        route.fulfill(status=status, content_type="text/html", body=markup)

    page.route(URL, answer)
    return observed


def test_client_hint_probe_fulfils_its_page_without_network(browser):
    context = browser.new_context(service_workers="block")
    unexpected = []
    context.route("**/*", lambda route: (unexpected.append(route.request.url), route.abort()))
    try:
        native = wsj._native_client_hints(context)
        assert isinstance(native["brands"], list)
        assert isinstance(native["fullVersionList"], list)
        assert not unexpected
        assert not context.pages
    finally:
        context.close()


def test_render_uses_headless_chromium_with_a_desktop_user_agent_and_referrer(monkeypatch):
    pytest.importorskip("playwright.sync_api")
    observed = []
    monkeypatch.setattr(wsj, "validate_url", lambda url: None)
    monkeypatch.setattr(wsj, "_RENDER_SECONDS", 1.5)
    monkeypatch.setattr(wsj, "_MIN_RENDER_SECONDS", 0.12)
    monkeypatch.setattr(wsj, "_SETTLE_SECONDS", 0.05)

    def guard(context, page, url):
        context.route("**/*", lambda route: route.abort())

        def answer(route):
            observed.append(route.request.all_headers())
            script = (
                "<script>document.body.dataset.chromeMajor = "
                "(navigator.userAgentData.brands.find(b => b.brand === 'Google Chrome') || {}).version;"
                "</script>"
            )
            markup = document(count=12).replace("</body>", script + "</body>")
            route.fulfill(status=200, content_type="text/html", body=markup)

        page.route(url, answer)
        return lambda: None

    monkeypatch.setattr(wsj, "_guard", guard)
    try:
        # Other browser fixtures may already own the sync Playwright loop.
        with ThreadPoolExecutor(max_workers=1) as executor:
            result = executor.submit(wsj.render, URL).result()
    except article.Article2MdError as exc:
        if "requires Chromium" in str(exc):
            pytest.skip("Playwright Chromium is not installed")
        raise
    assert result["url"] == URL
    assert len(observed) == 1
    assert observed[0]["referer"] == article._WSJ_REFERRER
    assert "Chrome/" in observed[0]["user-agent"]
    assert "HeadlessChrome/" not in observed[0]["user-agent"]
    major = re.search(r"Chrome/(\d+)", observed[0]["user-agent"]).group(1)
    assert f'"Google Chrome";v="{major}"' in observed[0]["sec-ch-ua"]
    assert f'data-chrome-major="{major}"' in result["html"]


def test_waits_for_full_text_and_uses_the_shared_markdown_extractor(page):
    observed = serve(page, document(delay=200))
    rendered = wsj._read_page(page, URL)
    assert observed == [article._WSJ_REFERRER]
    assert rendered["url"] == URL
    result = article._extract_content(
        rendered["html"].encode(), URL, URL,
        content_type="text/html; charset=utf-8", wsj_direct=True,
    )
    assert result["metadata"]["title"] == "A bridge for the town"
    assert "The council reviewed the plan" in result["body"]
    assert "[image](https://images.example/bridge.jpg)" in result["body"]
    assert "The bridge crosses the river." in result["body"]
    assert "Unrelated author biography" not in result["body"]
    assert "Appeared in the print edition" not in result["body"]
    assert "All Rights Reserved" not in result["body"]
    assert "Updated 9:00 ET" not in result["body"]
    assert "Unrelated recommendation" not in result["body"]
    assert "https://images.example/unrelated.jpg" not in rendered["html"]
    assert result.get("possible_preview") is not True


def test_persistent_preview_is_reported_as_a_failure(page):
    serve(page, document())
    with pytest.raises(article.Article2MdError, match="possible article preview"):
        wsj._read_page(page, URL)


def test_unrelated_canonical_page_is_rejected(page):
    serve(page, document(canonical=OTHER, count=12))
    with pytest.raises(article.Article2MdError, match="different article"):
        wsj._read_page(page, URL)


def test_multiple_article_bodies_are_rejected(page):
    markup = document(count=12).replace(
        "</main>", f'<article><p data-type="paragraph">{WORDS}</p></article></main>'
    )
    serve(page, markup)
    with pytest.raises(article.Article2MdError, match="more than one article body"):
        wsj._read_page(page, URL)


def test_browser_surfaces_http_failure(page):
    serve(page, "<html><body>Check page</body></html>", status=401)
    with pytest.raises(article.Article2MdError, match="WSJ browser returned HTTP 401"):
        wsj._read_page(page, URL)


@pytest.mark.parametrize("status, markup, reason", [
    (401, '<p>Please enable JS and disable any ad blocker</p>', 'publisher verification page'),
    (403, '<script src="https://geo.captcha-delivery.com/check.js"></script>',
     'publisher verification page'),
    (401, '<form>Sign in <input type="password"></form>', 'sign-in page'),
    (200, '<p>Please enable JS and disable any ad blocker</p>', 'publisher verification page'),
])
def test_access_pages_are_refused_without_retry_or_leaking_page_text(
        page, monkeypatch, status, markup, reason):
    monkeypatch.setattr(wsj, "_RENDER_SECONDS", 0.1)
    seen = serve(page, f"<html><body>{markup}<p>private-value</p></body></html>", status=status)
    with pytest.raises(article.Article2MdError) as caught:
        wsj._read_page(page, URL)
    assert caught.value.kind == "refused"
    assert reason in str(caught.value)
    if status != 200:
        assert f"HTTP {status}" in str(caught.value)
    assert "private-value" not in str(caught.value)
    assert seen == [article._WSJ_REFERRER]


def test_no_verification_diagnosis_from_article_text_or_unknown_response(page):
    page.set_content('<main><article><p data-type="paragraph">'
                     'Please enable JS and disable any ad blocker</p></article></main>')
    assert wsj._access_page(page) is None
    page.set_content("<p>Access denied</p>")
    assert wsj._access_page(page) is None
