"""Offline tests for the explicit NYT BPC-style browser source."""

import socket
from types import SimpleNamespace

import pytest

import article2md as article
import article2md_nyt as nyt

URL = "https://www.nytimes.com/2026/12/13/business/china-us-rare-earths.html"
PAGE = """<!doctype html><html><head>
<link rel="canonical" href="https://www.nytimes.com/2026/12/13/business/china-us-rare-earths.html">
<meta property="og:url" content="https://www.nytimes.com/2026/12/13/business/china-us-rare-earths.html">
<meta property="og:title" content="A bridge for the town">
<meta property="og:site_name" content="The New York Times">
<meta name="author" content="A. Writer">
<meta property="article:published_time" content="2026-12-13T22:40:07Z">
<script type="application/ld+json">{"@type":"NewsArticle","url":"https://www.nytimes.com/2026/12/13/business/china-us-rare-earths.html","author":{"@type":"Person","name":"A. Writer"},"datePublished":"2026-12-13T22:40:07Z","isAccessibleForFree":false}</script>
</head><body><main><article><h1>A bridge for the town</h1>
<section name="articleBody" class="meteredContent">
<p>The town approved the new crossing after a long public meeting.</p>
<figure><img src="https://static01.nyt.com/bridge.jpg" alt="The bridge plan">
<figcaption>The planned crossing over the river.</figcaption></figure>
<p>Engineers will publish a design next month and begin work in spring.</p>
<p>Residents will receive regular updates from the construction team.</p>
</section></article></main></body></html>"""


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.delenv("WEB2MD_NYT_BROWSER", raising=False)

    def denied(*args, **kwargs):
        raise AssertionError("NYT source tests must not access the network")

    monkeypatch.setattr(article, "_resolve", lambda host: {"1.1.1.1"})
    monkeypatch.setattr(socket.socket, "connect", denied)
    monkeypatch.setattr(socket.socket, "connect_ex", denied)
    monkeypatch.setattr(socket, "getaddrinfo", denied)


@pytest.mark.parametrize("url, expected", [
    (URL, URL),
    (URL.replace("www.", ""), URL),
    (URL.replace("https://", "http://"), URL),
    (URL + "?smid=nytcore-android-share", URL + "?smid=nytcore-android-share"),
])
def test_nyt_url_accepts_a_dated_article_and_normalizes_it(url, expected):
    assert article._nyt_url(url) == expected


@pytest.mark.parametrize("bad", [
    "https://example.com/2026/12/13/business/story.html",
    "https://www.nytimes.com.evil.example/2026/12/13/business/story.html",
    "https://user@www.nytimes.com/2026/12/13/business/story.html",
    "https://www.nytimes.com:8443/2026/12/13/business/story.html",
    "https://www.nytimes.com/",
    "https://www.nytimes.com/2026/12/13/business/../story.html",
    "https://www.nytimes.com/2026/12/13/business/%2e%2e/story.html",
    "https://www.nytimes.com/2026/12/13/business/story%2fother.html",
    "https://www.nytimes.com/2026/12/13/business/%xx.html",
    "file://www.nytimes.com/2026/12/13/business/story.html",
])
def test_nyt_url_rejects_nonarticle_and_unsafe_addresses(monkeypatch, bad):
    monkeypatch.setattr(article, "_resolve", lambda host: pytest.fail("DNS lookup"))
    with pytest.raises(article.Article2MdError, match="nyt_bpc requires"):
        article.fetch_article(bad, vault="nyt_bpc")


def test_same_page_allows_only_path_identity_and_tracking_query_removal():
    assert article._same_nyt_page(URL, URL.replace("www.", ""))
    assert article._same_nyt_page(URL, URL + "?smid=nytcore-android-share")
    assert not article._same_nyt_page(URL, URL.replace("china-us-rare-earths", "other-story"))


@pytest.mark.parametrize("url", [
    "https://meter-svc.nytimes.com/meter.js",
    "https://mwcm.nyt.com/content/v1/article.js",
    "https://cooking.nytimes.com/api/v1/access",
])
def test_bpc_nyt_rule_blocks_metering_requests(url):
    assert nyt._blocked_by_bpc(url)


def test_nyt_uses_the_browser_version_in_a_desktop_chrome_user_agent():
    class Session:
        def __init__(self):
            self.detached = False

        def send(self, method):
            assert method == "Browser.getVersion"
            return {
                "userAgent": "Mozilla/5.0 HeadlessChrome/131.0.6778.33 Safari/537.36",
                "product": "HeadlessChrome/131.0.6778.33",
            }

        def detach(self):
            self.detached = True

    class Browser:
        def __init__(self):
            self.session = Session()

        def new_browser_cdp_session(self):
            return self.session

    browser = Browser()
    version = nyt._browser_version(browser)
    user_agent = nyt._chrome_user_agent(version)

    assert browser.session.detached
    assert "Chrome/131.0.6778.33" in user_agent
    assert "HeadlessChrome/" not in user_agent


def test_nyt_chrome_client_hints_match_browser_version_and_platform():
    native = {
        "brands": [
            {"brand": "Chromium", "version": "131"},
            {"brand": "Not_A Brand", "version": "99"},
        ],
        "fullVersionList": [
            {"brand": "Chromium", "version": "131.0.6778.33"},
            {"brand": "Not_A Brand", "version": "99.0.0.0"},
        ],
        "platform": "Windows",
        "platformVersion": "19.0.0",
        "architecture": "x86",
        "model": "",
        "mobile": False,
        "bitness": "64",
        "wow64": False,
    }

    hints = nyt._chrome_client_hints(native, "HeadlessChrome/131.0.6778.33")

    assert hints["platform"] == "Windows"
    assert hints["architecture"] == "x86"
    assert {item["brand"]: item["version"] for item in hints["brands"]}["Google Chrome"] == "131"
    assert {item["brand"]: item["version"] for item in hints["fullVersionList"]}["Google Chrome"] == "131.0.6778.33"


def test_browser_guard_keeps_requests_on_the_requested_nyt_story_and_assets():
    assert nyt._allowed(URL, "GET", "document", URL)
    assert nyt._allowed("https://static01.nyt.com/bridge.jpg", "GET", "image", URL)
    assert not nyt._allowed(URL, "POST", "document", URL)
    assert not nyt._allowed("https://evil.example/script.js", "GET", "script", URL)
    assert not nyt._allowed(
        URL.replace("china-us-rare-earths", "other-story"), "GET", "document", URL
    )
    assert not nyt._allowed("https://mwcm.nyt.com/content/v1/article.js", "GET", "script", URL)


def test_nyt_uses_one_explicit_browser_source_and_the_shared_article_fields(monkeypatch):
    calls = []

    def worker(filename, request, html, seconds, stage, cancel_event):
        calls.append((filename, request, html, seconds, stage))
        return {"status": "ok", "url": URL, "html": PAGE, "notes": []}

    def extract(content, source_url, requested_url, cancel_event, **kwargs):
        assert content == PAGE.encode()
        assert source_url == URL and requested_url == URL
        assert kwargs["nyt_direct"] is True
        return {
            "status": "ok", "metadata_verified": True,
            "metadata": {"title": "A bridge for the town", "author": "A. Writer",
                         "site": "The New York Times", "published": "2026-12-13"},
            "body": "First paragraph.\n\n[image: The bridge plan](https://static01.nyt.com/bridge.jpg)\n\nThe planned crossing over the river.",
            "notes": [],
        }

    monkeypatch.setattr(article, "_run_worker", worker)
    monkeypatch.setattr(article, "_extract_content", extract)
    monkeypatch.setattr(article, "_fetch_archive_html", lambda *a, **k: pytest.fail("archive used"))
    result = article.fetch_article(URL, vault="nyt_bpc")
    assert result["title"] == "A bridge for the town"
    assert result["author"] == "A. Writer"
    assert result["published"] == "2026-12-13"
    assert "bridge.jpg" in result["body"] and "planned crossing" in result["body"]
    assert result["notes"][0] == "Vault used: nyt_bpc."
    assert "fresh headless Chromium session" in result["notes"][3]
    assert calls == [(
        "article2md_nyt.py", {"url": URL}, b"", article._MAX_FETCH_SECONDS,
        "NYT browser rendering",
    )]


def test_403_response_diagnostic_keeps_safe_headers_and_visible_prefix():
    class Response:
        status = 403
        url = URL + "?private=tracking-value"
        headers = {
            "content-type": "text/html; charset=utf-8",
            "server": "edge-proxy",
            "cf-ray": "safe-request-id",
            "set-cookie": "session=do-not-log",
        }

        def body(self):
            return (
                b"<html><body>Access denied. Please verify this request."
                b"<script>private-script-value</script>"
                b"</body></html>"
            )

    error = nyt.NYTHTTPError(Response())
    diagnostic = error.diagnostic
    assert str(error) == "NYT browser returned HTTP 403"
    assert "status=403" in diagnostic
    assert "content-type" in diagnostic and "edge-proxy" in diagnostic
    assert "safe-request-id" in diagnostic and "Access denied." in diagnostic
    assert "private-script-value" not in diagnostic
    assert "session=do-not-log" not in diagnostic
    assert "private=tracking-value" not in diagnostic


@pytest.mark.parametrize("body", [
    b"<title>nytimes.com</title><p>Please enable JS and disable any ad blocker</p>",
    b'<iframe src="https://geo.captcha-delivery.com/check"></iframe>',
])
def test_verification_response_reports_http_status_and_redacts_challenge(body):
    response = SimpleNamespace(
        status=403, url=URL + "?private-query",
        headers={"server": "DataDome", "content-type": "text/html;charset=utf-8"},
        body=lambda: body + b" private-value",
    )
    calls = []

    def goto(url, **kwargs):
        calls.append(url)
        return response

    with pytest.raises(nyt.NYTHTTPError, match="HTTP 403 .*verification page") as caught:
        nyt._read_page(SimpleNamespace(goto=goto), URL)
    assert caught.value.kind == "refused"
    assert "DataDome" in caught.value.diagnostic
    assert "private-" not in caught.value.diagnostic
    assert calls == [URL]


@pytest.fixture(scope="module")
def browser():
    playwright = pytest.importorskip("playwright.sync_api")
    with playwright.sync_playwright() as pw:
        try:
            chromium = pw.chromium.launch(headless=True)
        except playwright.Error as exc:
            if "Executable doesn't exist" in str(exc):
                pytest.skip("Playwright Chromium is not installed")
            raise
        try:
            yield chromium
        finally:
            chromium.close()


@pytest.mark.parametrize("markup, reason", [
    ("<p>nytimes.com Please enable JS and disable any ad blocker</p>", "verification"),
    (PAGE.replace("<main>", '<iframe src="https://geo.captcha-delivery.com/check"></iframe><main>'),
     "verification"),
    (PAGE.replace("<main>", '<div id="gateway-content">Sign in</div><main>'), "sign-in"),
    ('<form><input type="password"></form>', "sign-in"),
], ids=["challenge", "challenge-overlay", "subscription", "login"])
def test_http_200_access_checks_stop_before_accepting_any_article_text(browser, markup, reason):
    page = browser.new_page(service_workers="block")
    try:
        page.route("**/*", lambda route: route.abort())
        page.route(URL, lambda route: route.fulfill(status=200, content_type="text/html", body=markup))
        with pytest.raises(article.Article2MdError, match=reason) as caught:
            nyt._read_page(page, URL)
        assert caught.value.kind == "refused"
    finally:
        page.close()


def test_an_article_quoting_the_challenge_is_not_itself_a_challenge(browser):
    page = browser.new_page(service_workers="block")
    try:
        page.route("**/*", lambda route: route.abort())
        page.set_content(PAGE.replace("The town approved", "Please enable JS and disable any ad blocker"))
        assert not page.evaluate(nyt._ARTICLE_STATE)["humanCheck"]
    finally:
        page.close()


def test_nyt_403_diagnostic_reaches_tool_log_without_retry_or_fallback(monkeypatch, capsys):
    calls = []

    def worker(*args, **kwargs):
        calls.append(args[0])
        return {
            "status": "error", "error": "NYT browser returned HTTP 403",
            "diagnostic": 'status=403; headers={"server":"edge-proxy"}; body_prefix="Access denied"',
        }

    monkeypatch.setattr(article, "_run_worker", worker)
    monkeypatch.setattr(
        article, "_fetch_archive_html", lambda *a, **k: pytest.fail("archive used")
    )
    with pytest.raises(article.Article2MdError, match="HTTP 403"):
        article.fetch_article(URL, vault="nyt_bpc")

    assert calls == ["article2md_nyt.py"]
    log = capsys.readouterr().err
    assert "nyt_bpc response details: status=403" in log


def test_nyt_preview_and_browser_failures_stop_without_archive_fallback(monkeypatch):
    def worker(filename, request, html, seconds, stage, cancel_event):
        return {"status": "ok", "url": URL, "html": PAGE, "notes": []}

    monkeypatch.setattr(article, "_run_worker", worker)
    monkeypatch.setattr(article, "_extract_content", lambda *a, **k: {
        "status": "ok", "metadata_verified": True, "possible_preview": True,
        "metadata": {}, "body": "Opening words.", "notes": [],
    })
    monkeypatch.setattr(article, "_fetch_archive_html", lambda *a, **k: pytest.fail("archive used"))
    with pytest.raises(article.Article2MdError, match="only a possible article preview"):
        article.fetch_article(URL, vault="nyt_bpc")

    monkeypatch.setattr(article, "_run_worker", lambda *a, **k: {
        "status": "error", "error": "NYT browser returned HTTP 403",
    })
    with pytest.raises(article.Article2MdError, match="HTTP 403"):
        article.fetch_article(URL, vault="nyt_bpc")


def test_nyt_browser_result_must_be_the_requested_article(monkeypatch):
    monkeypatch.setattr(article, "_run_worker", lambda *a, **k: {
        "status": "ok", "url": URL.replace("china-us-rare-earths", "other-story"),
        "html": PAGE,
    })
    monkeypatch.setattr(article, "_extract_content", lambda *a, **k: pytest.fail("extractor used"))
    with pytest.raises(article.Article2MdError, match="invalid article result"):
        article.fetch_article(URL, vault="nyt_bpc")
