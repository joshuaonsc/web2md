"""Render one NYT article with isolated Chromium and selected BPC meter blocks."""

import json
import re
import sys
import time
from html import unescape as html_unescape
from urllib.parse import urlsplit, urlunsplit

from article2md import Article2MdError, _same_nyt_page, _nyt_url, validate_url
from article2md_limits import MAX_ARCHIVE_HTML_BYTES
from web2md_outcomes import kind_of_browser_error, kind_of_http_status

_HOSTS = {"nytimes.com", "www.nytimes.com"}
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
_BPC_BLOCK = re.compile(
    r"(?:\.nytimes\.com/meter\.js|mwcm\.nyt\.com/.+\.js|"
    r"cooking\.nytimes\.com/api/.+/access)",
    re.IGNORECASE,
)
_RENDER_SECONDS = 25
_SETTLE_SECONDS = 0.75
_MIN_RENDER_SECONDS = 3
_MAX_DIAGNOSTIC_BODY_BYTES = 64 * 1024
_MAX_DIAGNOSTIC_BODY_CHARS = 240
_DIAGNOSTIC_HEADERS = (
    "content-type", "server", "cf-ray", "cf-cache-status", "retry-after",
    "x-cache", "x-request-id",
)


class NYTHTTPError(Article2MdError):
    """HTTP failure with a bounded, sanitized response diagnostic."""

    def __init__(self, response):
        status = response.status
        self.diagnostic, verification = _response_details(response)
        detail = " (publisher verification page)" if verification else ""
        super().__init__(
            f"NYT browser returned HTTP {status}{detail}", kind=kind_of_http_status(status)
        )


def _response_details(response):
    """Identify a verification response without logging its challenge payload."""
    try:
        headers = response.headers
    except Exception:
        headers = {}
    if not isinstance(headers, dict):
        headers = {}
    safe_headers = {}
    for name in _DIAGNOSTIC_HEADERS:
        value = headers.get(name)
        if value is None:
            continue
        value = " ".join(str(value).split())
        value = "".join(char for char in value if ord(char) >= 32 and ord(char) != 127)
        safe_headers[name] = value[:120]

    address = getattr(response, "url", None)
    try:
        if not isinstance(address, str):
            raise ValueError("response URL is unavailable")
        parts = urlsplit(address)
        address = urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
    except (TypeError, ValueError):
        address = "unavailable"

    content_type = str(headers.get("content-type", "")).lower()
    body_prefix = "unavailable"
    verification = False
    if any(kind in content_type for kind in ("text/", "application/json", "+json")):
        try:
            length = headers.get("content-length")
            if length and str(length).isdigit() and int(length) > _MAX_DIAGNOSTIC_BODY_BYTES:
                body_prefix = "omitted (response exceeds 64 KiB)"
            else:
                raw = response.body()
                truncated = len(raw) > _MAX_DIAGNOSTIC_BODY_BYTES
                text = raw[:_MAX_DIAGNOSTIC_BODY_BYTES].decode("utf-8", errors="replace")
                challenge = ".captcha-delivery.com/" in text.lower()
                text = re.sub(
                    r"(?is)<(script|style|noscript)\b[^>]*>.*?</\1\s*>",
                    " ", text,
                )
                text = re.sub(r"(?s)<!--.*?-->", " ", text)
                text = re.sub(r"(?s)<[^>]*>", " ", text)
                text = " ".join(html_unescape(text).split())
                body_prefix = text[:_MAX_DIAGNOSTIC_BODY_CHARS]
                if response.status in (401, 403) and (
                    challenge or "please enable js and disable any ad blocker" in body_prefix.lower()
                ):
                    verification = True
                    body_prefix = "(verification page omitted)"
                elif len(text) > _MAX_DIAGNOSTIC_BODY_CHARS or truncated:
                    body_prefix += "…"
                if not body_prefix:
                    body_prefix = "(empty)"
        except Exception:
            body_prefix = "unavailable"

    return (
        f"status={response.status}; url={address}; "
        f"headers={json.dumps(safe_headers, sort_keys=True)}; "
        f"body_prefix={json.dumps(body_prefix, ensure_ascii=False)}"
    ), verification


_ARTICLE_STATE = r"""
() => {
    const bodies = [...document.querySelectorAll('main article section[name="articleBody"]')];
    const body = bodies.length === 1 ? bodies[0] : null;
    const paragraphs = body
        ? [...body.querySelectorAll('p:not([hidden]):not([aria-hidden="true"])')]
            .map(p => p.innerText.trim()).filter(Boolean)
        : [];
    const text = document.body?.innerText?.toLowerCase() || '';
    const checks = [
        'verify you are human', 'are you a robot', 'complete the captcha',
        'unusual activity', 'access denied', 'we need to make sure you are human',
        'please enable js and disable any ad blocker'
    ];
    return {
        canonical: document.querySelector('head link[rel="canonical"]')?.href || null,
        title: body?.closest('article')?.querySelector('h1')?.innerText?.trim() || null,
        bodies: bodies.length,
        paragraphs: paragraphs.length,
        words: paragraphs.join(' ').split(/\s+/).filter(Boolean).length,
        humanCheck: !!document.querySelector('iframe[src*=".captcha-delivery.com/"]') ||
            (!paragraphs.length && checks.some(phrase => text.includes(phrase))),
        login: !!document.querySelector('input[type="password"], #gateway-content')
    };
}
"""


def _blocked_by_bpc(url):
    """Whether BPC's NYT rule blocks this request URL."""
    return bool(_BPC_BLOCK.search(url))


def _browser_version(browser):
    """Read the version and user agent from the Chromium process."""
    session = browser.new_browser_cdp_session()
    try:
        return session.send("Browser.getVersion")
    finally:
        session.detach()


def _chrome_user_agent(version):
    """Use Chromium's current desktop UA, without its headless marker."""
    user_agent = version.get("userAgent") if isinstance(version, dict) else None
    if not isinstance(user_agent, str) or not user_agent:
        raise Article2MdError(
            "NYT browser could not determine its Chrome user agent", kind="internal"
        )
    user_agent = user_agent.replace("HeadlessChrome/", "Chrome/")
    if "Chrome/" not in user_agent:
        raise Article2MdError(
            "NYT browser could not determine its Chrome user agent", kind="internal"
        )
    return user_agent


def _native_client_hints(context):
    """Read browser-provided client hints from a locally fulfilled secure page."""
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
        page.route("**/*", answer)
        page.goto(_IDENTITY_PROBE, wait_until="domcontentloaded", timeout=5000)
        return page.evaluate(_NATIVE_CLIENT_HINTS)
    finally:
        page.close()


def _chrome_client_hints(native, product):
    """Keep Chromium's native platform details and add its matching Chrome brand."""
    full_version = product.rpartition("/")[2] if isinstance(product, str) else ""
    parts = full_version.split(".")
    required = ("platform", "platformVersion", "architecture", "model")
    if (not full_version or not all(part.isdecimal() for part in parts)
            or not isinstance(native, dict)
            or not all(isinstance(native.get(key), str) for key in required)
            or not isinstance(native.get("mobile"), bool)):
        raise Article2MdError("NYT browser could not determine its client hints", kind="internal")
    for key in ("brands", "fullVersionList"):
        values = native.get(key)
        if (not isinstance(values, list)
                or any(not isinstance(item, dict) or not isinstance(item.get("brand"), str)
                       or not isinstance(item.get("version"), str) for item in values)):
            raise Article2MdError("NYT browser could not determine its client hints", kind="internal")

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


def _allowed(url, method, kind, article_url, *, main_frame=True):
    """Limit browser traffic to the requested story and NYT first-party assets."""
    try:
        parts = urlsplit(url)
        _ = parts.port
    except (TypeError, ValueError):
        return False
    host = (parts.hostname or "").lower()
    first_party = host in _HOSTS or host.endswith(".nytimes.com") or host.endswith(".nyt.com")
    if (parts.scheme != "https" or not first_party or parts.username or parts.password
            or method != "GET" or _blocked_by_bpc(url)):
        return False
    if kind == "document":
        return main_frame and _same_nyt_page(url, article_url)
    return kind in {"font", "image", "media", "script", "stylesheet", "fetch", "xhr"}


def _browser_url(url):
    parts = urlsplit(_nyt_url(url))
    return urlunsplit(("https", "www.nytimes.com", parts.path, parts.query, ""))


def _read_page(page, article_url):
    response = page.goto(
        article_url, wait_until="domcontentloaded", timeout=30_000,
    )
    if not response:
        raise Article2MdError(
            "NYT browser returned no response", kind=kind_of_http_status(None)
        )
    if response.status != 200:
        raise NYTHTTPError(response)

    started = time.monotonic()
    deadline = started + _RENDER_SECONDS
    previous = None
    stable_since = None
    while time.monotonic() < deadline:
        if not _same_nyt_page(page.url, article_url):
            raise Article2MdError(
                "NYT browser navigated away from the requested article", kind="unreadable"
            )
        state = page.evaluate(_ARTICLE_STATE)
        if state.get("humanCheck"):
            raise Article2MdError("NYT browser returned a publisher verification page", kind="refused")
        if state.get("login"):
            raise Article2MdError("NYT browser returned a sign-in or subscription page", kind="refused")
        canonical = state.get("canonical")
        if canonical and not _same_nyt_page(canonical, article_url):
            raise Article2MdError("NYT browser returned a different article", kind="unreadable")
        if state.get("bodies", 0) > 1:
            raise Article2MdError("NYT browser found more than one article body", kind="unreadable")
        ready = bool(
            canonical and state.get("title") and state.get("bodies") == 1
            and state.get("paragraphs", 0) > 0
        )
        if ready and state == previous:
            if (time.monotonic() - stable_since >= _SETTLE_SECONDS
                    and time.monotonic() - started >= _MIN_RENDER_SECONDS):
                content = page.content()
                if len(content.encode("utf-8")) > MAX_ARCHIVE_HTML_BYTES:
                    raise Article2MdError(
                        "NYT browser returned an article that is too large to read",
                        kind="unreadable",
                    )
                return {"url": _browser_url(page.url), "html": content}
        elif ready:
            previous, stable_since = state, time.monotonic()
        else:
            previous, stable_since = None, None
        page.wait_for_timeout(250)

    raise Article2MdError("NYT browser did not render the requested article", kind="unreadable")


def render(url):
    try:
        from playwright.sync_api import Error, TimeoutError, sync_playwright
    except ImportError as exc:
        raise Article2MdError("nyt_bpc requires Playwright and Chromium", kind="internal") from exc

    article_url = _browser_url(url)
    for host in _HOSTS:
        validate_url("https://" + host)
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            try:
                version = _browser_version(browser)
                user_agent = _chrome_user_agent(version)
                context = browser.new_context(
                    user_agent=user_agent,
                    service_workers="block",
                    accept_downloads=False,
                    locale="en-US",
                    viewport={"width": 1280, "height": 800},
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

                    def route_request(route):
                        request = route.request
                        allowed = _allowed(
                            request.url, request.method, request.resource_type,
                            article_url, main_frame=request.frame == page.main_frame,
                        )
                        if allowed:
                            route.continue_()
                        else:
                            route.abort()

                    context.route("**/*", route_request)
                    context.route_web_socket("**/*", lambda websocket: websocket.close())
                    return _read_page(page, article_url)
                finally:
                    context.close()
            finally:
                browser.close()
    except TimeoutError as exc:
        raise Article2MdError("NYT browser timed out loading the article", kind="timeout") from exc
    except Error as exc:
        if "Executable doesn't exist" in str(exc):
            raise Article2MdError(
                "nyt_bpc requires Chromium. Run playwright install chromium", kind="internal"
            ) from exc
        raise Article2MdError(
            "NYT browser could not open the requested article",
            kind=kind_of_browser_error(str(exc)),
        ) from exc


def main(renderer=None):
    try:
        url = _nyt_url(json.load(sys.stdin)["url"])
        result = {"status": "ok", **(renderer or render)(url)}
    except NYTHTTPError as exc:
        result = {
            "status": "error", "error": str(exc), "kind": exc.kind,
            "diagnostic": exc.diagnostic,
        }
    except Article2MdError as exc:
        result = {"status": "error", "error": str(exc), "kind": exc.kind}
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False).encode("utf-8"))
    sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
