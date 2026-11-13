import asyncio
import io
import os
import contextlib

from mcp.server.fastmcp import FastMCP
from reddit2md import build_markdown, to_md, validate_url, Reddit2MdError, _append_notes
from reddit2md_playwright import PlaywrightFetcher, fetch_playwright_async

mcp = FastMCP("reddit2md", host="0.0.0.0", port=3000)

# One warm Chromium browser/context for the whole server session. Lazily
# launched on the first playwright-backed call and reused thereafter, so we pay
# Chromium's cold-start cost once instead of per request.
_fetcher = PlaywrightFetcher()

# Soft time budget (seconds) for a playwright scrape, kept under the typical MCP
# client / streamable-http / tunnel request timeout so a deep-link-heavy thread
# returns partial data with an "expansion incomplete" note instead of being
# killed mid-flight (and discarding everything). Override via env; 0 disables.
_MAX_RUNTIME = float(os.environ.get("REDDIT2MD_MAX_RUNTIME", "240"))
if _MAX_RUNTIME <= 0:
    _MAX_RUNTIME = None

# Pause (seconds) before each "continue this thread" page navigation. Unset, a
# scrape uses its own `delay`; set it to pace those page loads separately from
# in-page expansion clicks (0 = no pause).
_NAV_DELAY = os.environ.get("REDDIT2MD_NAV_DELAY")
_NAV_DELAY = float(_NAV_DELAY) if _NAV_DELAY else None


@mcp.tool()
async def reddit_to_markdown(
    url: str,
    expand_deep: bool = False,
    expand_wide: bool = False,
    full: bool = False,
    delay: float = 2.0,
    buffer: float = 1.0,
    backend: str = "playwright",
) -> str:
    """Convert a Reddit thread URL to markdown.

    Args:
        url: Reddit thread URL (e.g. https://www.reddit.com/r/python/comments/abc/...)
        expand_deep: Expand depth-truncated "continue this thread" branches.
        expand_wide: Expand breadth-truncated "load more comments" stubs.
        full: Shorthand for expand_deep + expand_wide (fetch everything).
        delay: Seconds between expansion steps (raise to avoid bot detection).
        buffer: Extra seconds added on top of delay to absorb slow renders.
        backend: "playwright" (default) renders the page in headless Chromium
            and scrapes the DOM -- required since Reddit's 2026-05-31 lockdown
            of the unauthenticated .json endpoints. "json" is the legacy HTTP
            fetcher, kept as a fallback if Reddit rolls that change back.
    """
    if full:
        expand_deep = True
        expand_wide = True

    stderr_capture = io.StringIO()
    try:
        with contextlib.redirect_stderr(stderr_capture):
            # Share links (/r/<sub>/s/<code>) resolve in-browser, so allow them
            # for the playwright backend.
            validate_url(url, allow_share=(backend == "playwright"))
            if backend == "playwright":
                # Reuse the warm browser; expansion happens during scraping so
                # the resulting tree has no "more" nodes for to_md to chase.
                data, notes = await fetch_playwright_async(
                    url,
                    expand_deep=expand_deep,
                    expand_wide=expand_wide,
                    delay=delay,
                    buffer=buffer,
                    fetcher=_fetcher,
                    max_runtime=_MAX_RUNTIME,
                    nav_delay=_NAV_DELAY,
                )
                _, md = to_md(data)
                md = _append_notes(md, notes)
            elif backend == "json":
                # Legacy blocking HTTP path; run it off the event loop.
                _, md = await asyncio.to_thread(
                    lambda: build_markdown(
                        url,
                        backend="json",
                        expand_deep=expand_deep,
                        expand_wide=expand_wide,
                        delay=delay,
                        buffer=buffer,
                    )
                )
            else:
                raise Reddit2MdError(
                    f"unknown backend {backend!r} (expected 'playwright' or 'json')"
                )
    except Reddit2MdError as e:
        log_output = stderr_capture.getvalue()
        return f"FAILED: {e}\n\nDiagnostic log:\n{log_output}"

    log_output = stderr_capture.getvalue()
    if log_output.strip():
        return f"{md}\n\n---\n## Processing Log\n```\n{log_output}```"
    return md


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
