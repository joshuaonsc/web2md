"""Render one NYT article with the browser changes used by BPC."""

import json
import re
import sys
import time
from urllib.parse import urlsplit, urlunsplit

from article2md import Article2MdError, _same_nyt_page, _nyt_url, validate_url
from article2md_limits import MAX_ARCHIVE_HTML_BYTES
from web2md_outcomes import kind_of_browser_error, kind_of_http_status

_HOSTS = {"nytimes.com", "www.nytimes.com"}
_GOOGLEBOT = (
    "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"
)
_BPC_BLOCK = re.compile(
    r"(?:\.nytimes\.com/meter\.js|mwcm\.nyt\.com/.+\.js|"
    r"cooking\.nytimes\.com/api/.+/access)",
    re.IGNORECASE,
)
_RENDER_SECONDS = 25
_SETTLE_SECONDS = 0.75
_MIN_RENDER_SECONDS = 3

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
        'unusual activity', 'access denied', 'we need to make sure you are human'
    ];
    return {
        canonical: document.querySelector('head link[rel="canonical"]')?.href || null,
        title: body?.closest('article')?.querySelector('h1')?.innerText?.trim() || null,
        bodies: bodies.length,
        paragraphs: paragraphs.length,
        words: paragraphs.join(' ').split(/\s+/).filter(Boolean).length,
        humanCheck: checks.some(phrase => text.includes(phrase))
    };
}
"""


def _blocked_by_bpc(url):
    """Whether BPC's NYT rule blocks this request URL."""
    return bool(_BPC_BLOCK.search(url))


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
    if not response or response.status != 200:
        status = f"HTTP {response.status}" if response else "no response"
        raise Article2MdError(
            f"NYT browser returned {status}",
            kind=kind_of_http_status(response.status if response else None),
        )

    started = time.monotonic()
    deadline = started + _RENDER_SECONDS
    previous = None
    stable_since = None
    saw_human_check = False
    while time.monotonic() < deadline:
        if not _same_nyt_page(page.url, article_url):
            raise Article2MdError(
                "NYT browser navigated away from the requested article", kind="unreadable"
            )
        state = page.evaluate(_ARTICLE_STATE)
        if state.get("humanCheck"):
            saw_human_check = True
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

    if saw_human_check:
        raise Article2MdError("NYT browser returned a human-check page", kind="refused")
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
                context = browser.new_context(
                    user_agent=_GOOGLEBOT,
                    service_workers="block",
                    accept_downloads=False,
                    locale="en-US",
                    viewport={"width": 1280, "height": 800},
                )
                try:
                    page = context.new_page()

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


def main():
    try:
        url = _nyt_url(json.load(sys.stdin)["url"])
        result = {"status": "ok", **render(url)}
    except Article2MdError as exc:
        result = {"status": "error", "error": str(exc), "kind": exc.kind}
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False).encode("utf-8"))
    sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
