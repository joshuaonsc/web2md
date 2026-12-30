"""Render one public Financial Times article in a short-lived browser.

The parent gives this process a canonical app URL and a hard time limit.
Only the requested article fragment goes to the shared Markdown extractor.
"""

import json
import re
import sys
import time
from urllib.parse import urlsplit

from article2md import Article2MdError, _ft_app_url, validate_url
from article2md_limits import MAX_ARCHIVE_HTML_BYTES
from web2md_outcomes import kind_of_browser_error, kind_of_http_status

_HOSTS = {"app.ft.com", "app-api.ft.com"}
_RENDER_SECONDS = 25
_SETTLE_SECONDS = 0.75


def _allowed(url, method, kind, app_url):
    """Allow the app, its scripts and styles, and read requests for this story."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if parts.scheme != "https" or parts.netloc not in _HOSTS:
        return False
    if kind == "document":
        return method == "GET" and url == app_url
    if kind in {"script", "stylesheet"}:
        return method == "GET" and parts.netloc == "app.ft.com"
    if kind not in {"fetch", "xhr"} or method not in {"GET", "HEAD", "OPTIONS"}:
        return False
    # The app preloads articles either side of the current one as well.
    story = re.search(r"/article/([^/]+)", parts.path)
    return not story or story[1] == app_url.rsplit("/", 1)[1]


def _guard(context, page, app_url):
    """Check requests before sending them, and stop redirects before Chromium follows."""
    def route_request(route):
        request = route.request
        if (_allowed(request.url, request.method, request.resource_type, app_url)
                and request.frame == page.main_frame):
            route.continue_()
        else:
            route.abort()

    context.route("**/*", route_request)
    context.route_web_socket("**/*", lambda ws: ws.close())

    # Playwright calls route() only for the first request of a redirect chain.
    # Intercept the response too, while its Location is still just a header.
    session = context.new_cdp_session(page)

    def check_response(response):
        args = {"requestId": response["requestId"]}
        if 300 <= response.get("responseStatusCode", 0) < 400:
            session.send("Fetch.failRequest", {**args, "errorReason": "BlockedByClient"})
        else:
            session.send("Fetch.continueRequest", args)

    session.on("Fetch.requestPaused", check_response)
    session.send("Fetch.enable", {"patterns": [{"urlPattern": "*", "requestStage": "Response"}]})

    def stop():
        # A response for a background request may arrive as we close the page.
        session.remove_listener("Fetch.requestPaused", check_response)

    return stop


# An FT app page can contain several complete articles. Never use the first,
# the longest, the document title or a page-wide metadata search as a fallback.
_READ_ARTICLE = r"""
id => {
    const visible = e => !!e && e.getClientRects().length > 0 &&
        !e.closest('[hidden], [aria-hidden="true"]') && getComputedStyle(e).visibility !== 'hidden';
    const text = e => visible(e) ? e.innerText.trim().replace(/\s+/g, ' ') : '';
    const shown = document.body.innerText.trim();
    const barrier = '#barrier-page, [data-trackable="paywall"], .article-paywall, .paywall';
    if ([...document.querySelectorAll(barrier)].some(visible) ||
        /^(?:subscribe to read|sign in to read|register to read|verify you are human)\b/im.test(shown))
        return {error: 'ft_app requires sign-in, a subscription or a human check'};
    // The initial HTML says "The App has failed to load" even on a successful load.
    // Only the app's own settled failure screen ends the wait.
    if (/^(?:unable to update|check your connection|article not found)\b/im.test(shown))
        return {error: 'ft_app could not load the requested article'};
    const matches = [...document.querySelectorAll('article[data-content-id]')]
        .filter(e => e.dataset.contentId === id);
    if (matches.length > 1) return {error: 'ft_app returned duplicate article IDs'};
    const story = matches[0];
    if (!visible(story)) return null;
    const bodies = story.querySelectorAll('.n-content-body');
    if (bodies.length !== 1 || !visible(bodies[0])) return null;
    const body = bodies[0];
    if (body.querySelector('article[data-content-id]') ||
        ![...body.querySelectorAll('p')].some(p => text(p) && !p.closest('figure'))) return null;
    const title = text(story.querySelector('.o-topper__headline, h1'));
    if (!title) return null;
    const author = text(story.querySelector('.article-info__byline'));
    const stamp = story.querySelector('.article-info__timestamp-item:not(.article-info__updated-timestamp) time[datetime]');
    const metadata = {title, author, published: stamp?.dateTime || null};
    if (JSON.stringify(metadata).length > 2000)
        return {error: 'ft_app returned unexpectedly large article metadata'};
    const out = document.createElement('article');
    const notes = [];
    const add = (parent, tag, words) => {
        const node = document.createElement(tag);
        node.textContent = words;
        parent.append(node);
        return node;
    };
    const intro = text(story.querySelector('.o-topper__standfirst'));
    if (intro) add(out, 'p', intro);
    // The app puts images inside buttons and repeats them in zoom dialogs.
    // Keep a single ordinary picture and caption, including a chart thumbnail.
    const figure = (src, parent) => {
        const img = [...src.querySelectorAll('img')].find(e => !e.closest('dialog'));
        const caption = text(src.querySelector('figcaption'));
        const url = [img?.currentSrc, img?.src].find(u => /^https?:\/\//i.test(u));
        if (!url) {
            if (caption) add(parent, 'p', caption);
            notes.push('An FT figure had no usable image link.' +
                (caption ? ' Its caption is included in the text.' : ''));
            return;
        }
        const fig = add(parent, 'figure', '');
        const picture = add(fig, 'img', '');
        picture.src = url;
        picture.alt = img.alt;
        if (caption) add(fig, 'figcaption', caption);
    };
    const lead = story.querySelector('figure.o-topper__visual');
    if (visible(lead) && !body.contains(lead)) figure(lead, out);
    const copy = (src, parent) => {
        for (const child of src.childNodes) {
            if (child.nodeType === Node.TEXT_NODE) {
                parent.append(document.createTextNode(child.data));
                continue;
            }
            if (child.nodeType !== Node.ELEMENT_NODE ||
                child.matches('script, style, template, noscript, nav, aside, dialog, button, form, pg-slot, [hidden], [aria-hidden="true"], [role=complementary], .o-ads-slot-wrapper')) continue;
            if (child.matches('figure')) {
                if (visible(child)) figure(child, parent);
                continue;
            }
            if (child.matches('iframe, video, audio')) {
                notes.push('An interactive or media element in the FT article was left out.');
                continue;
            }
            if (!visible(child) && getComputedStyle(child).display !== 'contents') continue;
            const node = child.cloneNode(false);
            if (child.matches('a[href]')) {
                if (/^https?:\/\//i.test(child.href)) node.href = child.href;
                else node.removeAttribute('href');
            }
            parent.append(node);
            copy(child, node);
        }
    };
    copy(body, out);
    // Trafilatura looks for article inside a document. With a bare fragment it
    // can fall back to text alone and silently lose every image link.
    return {metadata, html: '<html><body>' + out.outerHTML + '</body></html>', notes};
}
"""


def _read_page(page, app_url):
    article_id = app_url.rsplit("/", 1)[1]
    response = page.goto(app_url, wait_until="domcontentloaded", timeout=30_000)
    if not response or response.status != 200:
        status = f"HTTP {response.status}" if response else "no response"
        raise Article2MdError(
            f"ft_app returned {status}",
            kind=kind_of_http_status(response.status if response else None),
        )
    deadline = time.monotonic() + _RENDER_SECONDS
    previous = None
    stable_since = None
    while time.monotonic() < deadline:
        result = page.evaluate(_READ_ARTICLE, article_id)
        if page.url != app_url:
            raise Article2MdError(
                "ft_app navigated away from the requested article", kind="unreadable"
            )
        if result and len(result.get("html", "").encode("utf-8")) > MAX_ARCHIVE_HTML_BYTES:
            raise Article2MdError(
                "ft_app returned an article that is too large to read", kind="unreadable"
            )
        if result != previous:
            previous = result
            stable_since = time.monotonic()
        elif result and time.monotonic() - stable_since >= _SETTLE_SECONDS:
            if result.get("error"):
                raise Article2MdError(
                    result["error"],
                    kind="refused" if "requires sign-in" in result["error"] else "unreadable",
                )
            return result
        page.wait_for_timeout(250)
    raise Article2MdError(
        "ft_app did not render a stable article matching the requested ID", kind="unreadable"
    )


def render(app_url):
    try:
        from playwright.sync_api import Error, TimeoutError, sync_playwright
    except ImportError as exc:
        raise Article2MdError(
            "ft_app requires Playwright and its Chromium browser", kind="internal"
        ) from exc

    for host in _HOSTS:
        validate_url("https://" + host)
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            try:
                context = browser.new_context(
                    **pw.devices["Desktop Chrome"], service_workers="block", accept_downloads=False
                )
                page = context.new_page()
                stop_intercepting = _guard(context, page, app_url)
                try:
                    return _read_page(page, app_url)
                finally:
                    stop_intercepting()
                    context.close()
            finally:
                browser.close()
    except TimeoutError as exc:
        raise Article2MdError("ft_app timed out loading the article", kind="timeout") from exc
    except Error as exc:
        if "Executable doesn't exist" in str(exc):
            raise Article2MdError(
                "ft_app requires Chromium. Run playwright install chromium", kind="internal"
            ) from exc
        raise Article2MdError(
            "ft_app could not open the requested article in Chromium",
            kind=kind_of_browser_error(str(exc)),
        ) from exc


def main():
    try:
        app_url = _ft_app_url(json.load(sys.stdin)["url"])
        result = {"status": "ok", **render(app_url)}
    except Article2MdError as exc:
        result = {"status": "error", "error": str(exc), "kind": exc.kind}
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False).encode("utf-8"))


if __name__ == "__main__":
    main()
