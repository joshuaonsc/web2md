"""Render one WSJ article in a disposable Chromium session.

The parent supplies a validated URL and enforces the overall time limit.
This worker never opens the user's browser profile or loads an extension.
"""

import json
import sys
import time
from urllib.parse import urljoin, urlsplit, urlunsplit

from article2md import (
    Article2MdError, _MAX_REDIRECTS, _WSJ_REFERRER, _same_wsj_page, _wsj_url,
    validate_url,
)
from article2md_limits import MAX_ARCHIVE_HTML_BYTES
from web2md_outcomes import kind_of_browser_error, kind_of_http_status

_HOSTS = {"wsj.com", "www.wsj.com", "s.wsj.net"}
_RENDER_SECONDS = 25
_SETTLE_SECONDS = 0.75
_MIN_RENDER_SECONDS = 3
_IDENTITY_PROBE = "https://web2md.invalid/"

_NATIVE_CLIENT_HINTS = r"""
async () => {
    const data = navigator.userAgentData;
    if (!data) return null;
    const high = await data.getHighEntropyValues([
        'architecture', 'bitness', 'model', 'platformVersion',
        'fullVersionList', 'wow64'
    ]);
    return {...high, brands: data.brands, mobile: data.mobile, platform: data.platform};
}
"""


def _native_client_hints(context):
    """Read browser-provided metadata from a locally fulfilled secure page."""
    page = context.new_page()

    def answer(route):
        request = route.request
        if (request.url == _IDENTITY_PROBE and request.method == "GET"
                and request.resource_type == "document"):
            route.fulfill(
                status=200, content_type="text/html", body="<!doctype html><html></html>"
            )
        else:
            route.abort()

    try:
        # A secure origin exposes userAgentData; every request in this probe is
        # fulfilled locally or aborted, before the publisher guard is installed.
        page.route("**/*", answer)
        page.goto(_IDENTITY_PROBE, wait_until="domcontentloaded", timeout=5000)
        return page.evaluate(_NATIVE_CLIENT_HINTS)
    finally:
        page.close()


def _chrome_client_hints(native, product):
    """Keep native platform details while adding the matching Chrome brand."""
    full_version = product.rpartition("/")[2] if isinstance(product, str) else ""
    parts = full_version.split(".")
    required = ("platform", "platformVersion", "architecture", "model")
    if (not full_version or not all(part.isdecimal() for part in parts)
            or not isinstance(native, dict)
            or not all(isinstance(native.get(key), str) for key in required)
            or not isinstance(native.get("mobile"), bool)):
        raise Article2MdError("WSJ browser could not determine its client hints", kind="internal")
    for key in ("brands", "fullVersionList"):
        values = native.get(key)
        if (not isinstance(values, list)
                or any(not isinstance(item, dict) or not isinstance(item.get("brand"), str)
                       or not isinstance(item.get("version"), str) for item in values)):
            raise Article2MdError(
                "WSJ browser could not determine its client hints", kind="internal"
            )

    keys = ("brands", "fullVersionList", "platform", "platformVersion",
            "architecture", "model", "mobile", "bitness", "wow64")
    result = {key: native[key] for key in keys if key in native}
    result["brands"] = [item for item in native["brands"] if item["brand"] != "Google Chrome"]
    result["brands"].append({"brand": "Google Chrome", "version": parts[0]})
    result["fullVersionList"] = [
        item for item in native["fullVersionList"] if item["brand"] != "Google Chrome"
    ]
    result["fullVersionList"].append({"brand": "Google Chrome", "version": full_version})
    return result


def _browser_url(url):
    """Use the publisher's canonical host without dropping an article query."""
    parts = urlsplit(_wsj_url(url))
    return urlunsplit(("https", "www.wsj.com", parts.path, parts.query, ""))


def _allowed(url, method, kind, article_url):
    """Allow the article and the publisher resources needed to render it."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if parts.scheme != "https" or parts.netloc.lower() not in _HOSTS or method != "GET":
        return False
    if kind == "document":
        try:
            return _same_wsj_page(_wsj_url(url), article_url)
        except Article2MdError:
            return False
    if kind in {"script", "stylesheet"}:
        return parts.netloc.lower() in {"www.wsj.com", "s.wsj.net"}
    if kind in {"fetch", "xhr"}:
        return parts.netloc.lower() == "www.wsj.com"
    return False


def _guard(context, page, article_url):
    """Restrict requests and verify each article redirect before following it."""
    def route_request(route):
        request = route.request
        if (request.frame == page.main_frame
                and _allowed(request.url, request.method, request.resource_type, article_url)):
            route.continue_()
        else:
            route.abort()

    context.route("**/*", route_request)
    context.route_web_socket("**/*", lambda ws: ws.close())
    session = context.new_cdp_session(page)
    redirects = 0

    def check_response(response):
        nonlocal redirects
        args = {"requestId": response["requestId"]}
        if 300 <= response.get("responseStatusCode", 0) < 400:
            headers = response.get("responseHeaders", [])
            locations = [h["value"] for h in headers if h["name"].lower() == "location"]
            source = response.get("request", {}).get("url", "")
            destination = urljoin(source, locations[0]) if len(locations) == 1 else ""
            try:
                valid = (
                    response.get("resourceType") == "Document"
                    and urlsplit(destination).scheme == "https"
                    and _same_wsj_page(_wsj_url(destination), _wsj_url(source))
                    and _same_wsj_page(_wsj_url(destination), article_url)
                    and redirects < _MAX_REDIRECTS
                )
            except (Article2MdError, ValueError):
                valid = False
            if valid:
                redirects += 1
                session.send("Fetch.continueRequest", args)
            else:
                session.send("Fetch.failRequest", {**args, "errorReason": "BlockedByClient"})
        else:
            session.send("Fetch.continueRequest", args)

    session.on("Fetch.requestPaused", check_response)
    session.send("Fetch.enable", {"patterns": [{"urlPattern": "*", "requestStage": "Response"}]})

    def stop():
        session.remove_listener("Fetch.requestPaused", check_response)

    return stop


_ARTICLE_STATE = r"""
() => {
    const visible = e => !!e && e.getClientRects().length > 0 &&
        !e.closest('[hidden], [aria-hidden="true"]') &&
        getComputedStyle(e).visibility !== 'hidden';
    const candidates = [...document.querySelectorAll('main article')]
        .filter(a => [...a.querySelectorAll('p[data-type="paragraph"]')].some(visible));
    const story = candidates.length === 1 ? candidates[0] : null;
    const paragraphs = story ? [...story.querySelectorAll('p[data-type="paragraph"]')]
        .filter(visible).map(p => p.innerText.trim()).filter(Boolean) : [];
    let declared = null, dataUrl = null;
    try {
        const data = JSON.parse(document.querySelector('#__NEXT_DATA__')?.textContent || '{}')
            ?.props?.pageProps?.articleData;
        declared = data?.meta?.metrics?.wordCount ?? null;
        dataUrl = data?.canonicalUrl ?? null;
    } catch {}
    return {
        candidates: candidates.length,
        canonical: document.querySelector('head link[rel="canonical"]')?.href || null,
        heading: !!document.querySelector('main h1'),
        paragraphs: paragraphs.length,
        words: paragraphs.reduce((n, p) => n + p.split(/\s+/).filter(Boolean).length, 0),
        paid: document.querySelector('meta[name="article.access"]')?.content?.toLowerCase() === 'paid',
        declared, dataUrl
    };
}
"""

_CLEAN_HTML = r"""
() => {
    const copy = document.documentElement.cloneNode(true);
    const removable = copy.querySelectorAll(
        '[data-testid="author-module-wrapper"], [data-testid="author-module-bio"], ' +
        '[data-testid="timestamp-text"], p[class*="PrintheadlineBlurb"], ' +
        '.series-nav__inset-container'
    );
    for (const node of removable) {
        if (!node.matches('p[data-type="paragraph"]') &&
            !node.querySelector('p[data-type="paragraph"]')) node.remove();
    }
    for (const node of copy.querySelectorAll('p:not([data-type="paragraph"])')) {
        if (/^\s*Copyright\s*©\s*\d{4}\s+Dow Jones & Company, Inc\./i.test(node.textContent)) {
            node.remove();
        }
    }
    return '<!doctype html>' + copy.outerHTML;
}
"""


def _is_preview(state, article_url):
    """Use the publisher's word count only when it identifies this article."""
    expected = state.get("declared")
    data_url = state.get("dataUrl")
    if type(expected) is not int or expected <= 0 or not data_url:
        expected = None
    else:
        try:
            if not _same_wsj_page(_wsj_url(data_url), article_url):
                expected = None
        except Article2MdError:
            expected = None
    words = state.get("words", 0)
    if expected is not None and expected >= 100:
        return words < expected * 0.65 and expected - words >= 60
    if expected is not None:
        return False
    return bool(state.get("paid") and state.get("paragraphs", 0) <= 2 and words <= 100)


_ACCESS_PAGE = r"""
() => {
    if (document.querySelector('main article p[data-type="paragraph"]')) return null;
    const text = (document.body?.innerText || '').trim();
    if (text.length > 1500) return null;
    if (/^please enable js and disable any ad blocker/i.test(text) ||
        document.querySelector('iframe[src*=".captcha-delivery.com/"], script[src*=".captcha-delivery.com/"]'))
        return 'check';
    if (document.querySelector('input[type="password"]') && /sign in|log in/i.test(text))
        return 'login';
    return null;
}
"""


def _access_page(page):
    """Describe a known barrier without logging response text, cookies or tokens."""
    try:
        result = page.evaluate(_ACCESS_PAGE)
    except Exception:
        # A closing tab or a non-HTML response must not mask the HTTP status.
        return None
    if result == "check":
        return "publisher verification page"
    if result == "login":
        return "sign-in page"
    return None


def _read_page(page, article_url):
    response = page.goto(
        article_url, referer=_WSJ_REFERRER, wait_until="domcontentloaded", timeout=30_000,
    )
    if not response or response.status != 200:
        status = f"HTTP {response.status}" if response else "no response"
        barrier = _access_page(page) if response and response.status in (401, 403) else None
        detail = f" ({barrier})" if barrier else ""
        raise Article2MdError(
            f"WSJ browser returned {status}{detail}",
            kind=kind_of_http_status(response.status if response else None),
        )
    started = time.monotonic()
    deadline = started + _RENDER_SECONDS
    previous = None
    stable_since = None
    saw_preview = False
    while time.monotonic() < deadline:
        try:
            same_page = _same_wsj_page(_wsj_url(page.url), article_url)
        except Article2MdError:
            same_page = False
        if not same_page:
            raise Article2MdError(
                "WSJ browser navigated away from the requested article", kind="unreadable"
            )
        state = page.evaluate(_ARTICLE_STATE)
        canonical = state.get("canonical")
        if canonical:
            try:
                same = _same_wsj_page(_wsj_url(canonical), article_url)
            except Article2MdError:
                same = False
            if not same:
                raise Article2MdError("WSJ browser returned a different article", kind="unreadable")
        if state.get("candidates", 0) > 1:
            raise Article2MdError("WSJ browser found more than one article body", kind="unreadable")
        ready = (
            canonical and state.get("heading") and state.get("candidates") == 1
            and state.get("paragraphs", 0) > 0
        )
        preview = ready and _is_preview(state, article_url)
        saw_preview = saw_preview or preview
        if not ready or preview:
            previous, stable_since = None, None
        elif state != previous:
            previous, stable_since = state, time.monotonic()
        elif (time.monotonic() - stable_since >= _SETTLE_SECONDS
              and time.monotonic() - started >= _MIN_RENDER_SECONDS):
            content = page.evaluate(_CLEAN_HTML)
            if len(content.encode("utf-8")) > MAX_ARCHIVE_HTML_BYTES:
                raise Article2MdError(
                    "WSJ browser returned an article that is too large to read",
                    kind="unreadable",
                )
            return {"url": _wsj_url(page.url), "html": content}
        page.wait_for_timeout(250)
    barrier = _access_page(page)
    if barrier:
        raise Article2MdError(f"WSJ browser returned a {barrier}", kind="refused")
    if saw_preview:
        raise Article2MdError(
            "WSJ browser returned only a possible article preview", kind="unreadable"
        )
    raise Article2MdError("WSJ browser did not render the requested article", kind="unreadable")


def render(url):
    try:
        from playwright.sync_api import Error, TimeoutError, sync_playwright
    except ImportError as exc:
        raise Article2MdError(
            "wsj_referrer requires Playwright and Chromium", kind="internal"
        ) from exc

    article_url = _browser_url(url)
    for host in _HOSTS:
        validate_url("https://" + host)
    try:
        with sync_playwright() as pw:
            # Use the browser's own platform and version in a desktop user agent.
            # The unmodified headless user agent received a publisher check.
            browser = pw.chromium.launch(channel="chromium", headless=True)
            try:
                session = browser.new_browser_cdp_session()
                try:
                    version = session.send("Browser.getVersion")
                    user_agent = version["userAgent"].replace("HeadlessChrome/", "Chrome/")
                finally:
                    session.detach()
                context = browser.new_context(
                    service_workers="block", accept_downloads=False,
                    extra_http_headers={"Referer": _WSJ_REFERRER},
                    user_agent=user_agent,
                )
                try:
                    hints = _chrome_client_hints(
                        _native_client_hints(context), version.get("product")
                    )
                    page = context.new_page()
                    identity = context.new_cdp_session(page)
                    identity.send("Network.setUserAgentOverride", {
                        "userAgent": user_agent, "userAgentMetadata": hints,
                    })
                    stop_intercepting = _guard(context, page, article_url)
                    try:
                        return _read_page(page, article_url)
                    finally:
                        stop_intercepting()
                finally:
                    context.close()
            finally:
                browser.close()
    except TimeoutError as exc:
        raise Article2MdError("WSJ browser timed out loading the article", kind="timeout") from exc
    except Error as exc:
        if "Executable doesn't exist" in str(exc):
            raise Article2MdError(
                "wsj_referrer requires Chromium. Run playwright install chromium",
                kind="internal",
            ) from exc
        raise Article2MdError(
            "WSJ browser could not open the requested article",
            kind=kind_of_browser_error(str(exc)),
        ) from exc


def main(renderer=None):
    try:
        url = _wsj_url(json.load(sys.stdin)["url"])
        result = {"status": "ok", **(renderer or render)(url)}
    except Article2MdError as exc:
        result = {"status": "error", "error": str(exc), "kind": exc.kind}
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False).encode("utf-8"))


if __name__ == "__main__":
    main()
