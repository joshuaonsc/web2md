import asyncio
import concurrent.futures
import contextvars
import functools
import hmac
import io
import os
import contextlib
import re
import sys
import threading
import time
from pathlib import Path
from typing import Literal, Optional
from urllib.parse import urlparse

from mcp.server.fastmcp import Context, FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
import article2md
import web2md_outcomes as outcomes
import web2md_version
from reddit2md import build_markdown, to_md, validate_url, Reddit2MdError, _append_notes
from reddit2md_playwright import PlaywrightFetcher, fetch_playwright_async

# --------------------------------------------------------------------------- #
# Who may call the server
# --------------------------------------------------------------------------- #
# The server used to listen on every network interface and answer any caller.
# Reached through a tunnel, that meant anyone who learned its address could
# make this machine run scrapes. Three settings, read from the environment
# (the launcher passes on what .env sets), decide who is answered now:
#
#   WEB2MD_HOST   the interface to listen on. Default 127.0.0.1: this machine
#                 only. A tunnel running on this machine still reaches it.
#   WEB2MD_PORT   the port. Default 3000.
#   WEB2MD_TOKEN  a secret. When set, every request has to carry it, and a
#                 request without it gets HTTP 401.
#
# With no token and the default host, the MCP SDK also refuses any request that
# was not addressed to this machine by name (its own protection for a server on
# localhost). A request arriving through a tunnel carries the tunnel's public
# name, so without a token it is refused: putting the server on a public
# address takes a token. With a token that check is turned off, because the
# token is then what decides, and the public name is one the server need not be
# told.
TOKEN_MIN_LENGTH = 16


class SettingsError(Exception):
    """A setting the server cannot start with, in words for whoever started it."""


def _read_settings(env):
    """(host, port, token) from the environment, or raise SettingsError."""
    host = (env.get("WEB2MD_HOST") or "").strip() or "127.0.0.1"
    port_text = (env.get("WEB2MD_PORT") or "").strip() or "3000"
    if not port_text.isdigit() or not 0 < int(port_text) < 65536:
        raise SettingsError(f"WEB2MD_PORT is {port_text!r}; it has to be a port number.")
    token = (env.get("WEB2MD_TOKEN") or "").strip()
    if token and len(token) < TOKEN_MIN_LENGTH:
        # A short secret on a public address is worse than none: it reads as
        # protection and is not. The message does not repeat the token.
        raise SettingsError(
            f"WEB2MD_TOKEN is {len(token)} characters long; use at least "
            f"{TOKEN_MIN_LENGTH}. One way to make one: "
            "python -c 'import secrets; print(secrets.token_urlsafe(32))'"
        )
    return host, int(port_text), token


def _transport_security(token):
    """What the SDK should check about where a request was addressed.

    None leaves the SDK to its own rule: for a server on localhost, only
    requests addressed to this machine by name are answered.
    """
    if token:
        return TransportSecuritySettings(enable_dns_rebinding_protection=False)
    return None


class _RequireToken:
    """Answer an HTTP request only if it carries the server's token.

    Plain ASGI, wrapped around the whole app, so that nothing behind it is
    reached without the token and the streamed replies of the MCP transport
    pass through untouched. The token is accepted as "Authorization: Bearer
    <token>", as the bare token in Authorization, or in X-API-Key or
    X-Auth-Token: the header names MCP clients offer for a fixed credential.
    """

    HEADERS = (b"authorization", b"x-api-key", b"x-auth-token")
    REFUSAL = b"A valid token is required.\n"

    def __init__(self, app, token):
        self._app = app
        self._token = token.encode()

    def _presented(self, scope):
        for name, value in scope.get("headers") or ():
            if name.lower() not in self.HEADERS:
                continue
            value = value.strip()
            if name.lower() == b"authorization" and value[:7].lower() == b"bearer ":
                value = value[7:].strip()
            yield value

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            # Start-up and shut-down messages for the app, not a caller.
            await self._app(scope, receive, send)
            return
        # Every value offered is compared, in time that does not depend on how
        # much of it was right.
        allowed = False
        for value in self._presented(scope):
            allowed |= hmac.compare_digest(value, self._token)
        if allowed:
            await self._app(scope, receive, send)
            return
        await send({
            "type": "http.response.start",
            "status": 401,
            "headers": [
                (b"content-type", b"text/plain; charset=utf-8"),
                (b"content-length", str(len(self.REFUSAL)).encode()),
                (b"www-authenticate", b"Bearer"),
            ],
        })
        await send({"type": "http.response.body", "body": self.REFUSAL})


try:
    _HOST, _PORT, _TOKEN = _read_settings(os.environ)
except SettingsError as error:
    sys.exit(f"error: {error}")
# The browser and the article worker are started later and inherit this
# environment. Both handle pages from outside, and neither needs the token.
os.environ.pop("WEB2MD_TOKEN", None)

mcp = FastMCP(
    "web2md", host=_HOST, port=_PORT,
    transport_security=_transport_security(_TOKEN),
)

# Read once, here, because this is the code the server goes on running whatever
# happens to the folder afterwards. FastMCP takes no version of its own and
# would give clients that of the MCP package.
_VERSION = web2md_version.at_start(Path(__file__).resolve().parent)
mcp._mcp_server.version = _VERSION.for_clients()

# One warm Chromium browser/context for the whole server session. Lazily
# launched on the first playwright-backed call and reused thereafter, so we pay
# Chromium's cold-start cost once instead of per request.
_fetcher = PlaywrightFetcher()

# Soft time budget (seconds) for a playwright scrape. It has to END inside the
# client's tool-call timeout -- 240s for Claude's connector
# (https://claude.com/docs/connectors/building) -- because a late result is
# discarded whole. The budget only stops between steps. A step under way when
# it runs out is cut short 15s later (HARD_STOP_AFTER_BUDGET_S in
# reddit2md_settings), which leaves 15s for writing the result and its trip
# back. Override via env; 0 disables.
_MAX_RUNTIME = float(os.environ.get("REDDIT2MD_MAX_RUNTIME", "210"))
if _MAX_RUNTIME <= 0:
    _MAX_RUNTIME = None

# Pause (seconds) before each "continue this thread" page navigation. Unset, a
# scrape uses its own `delay`; set it to pace those page loads separately from
# in-page expansion clicks (0 = no pause).
_NAV_DELAY = os.environ.get("REDDIT2MD_NAV_DELAY")
_NAV_DELAY = float(_NAV_DELAY) if _NAV_DELAY else None

# The log of the tool call running in the current context; None outside a call.
_call_log = contextvars.ContextVar("web2md_call_log", default=None)


class _PerCallStderr:
    """Stands in for sys.stderr and files each line under the call that wrote it.

    Both backends report what they are doing by printing to stderr, and every
    result carries that log. contextlib.redirect_stderr cannot collect it here:
    it swaps sys.stderr for the whole process, so two calls that overlap capture
    each other's lines and leave sys.stderr pointing at a dead buffer. A context
    variable is private to each call (every request runs in its own context,
    and asyncio.to_thread carries it into the json backend's worker thread), so
    what is written during a call goes to that call's buffer and everything
    else goes to the real stderr.
    """

    def __init__(self, real):
        self._real = real

    def _target(self):
        buffer = _call_log.get()
        return self._real if buffer is None else buffer

    def write(self, text):
        return self._target().write(text)

    def flush(self):
        self._target().flush()

    def __getattr__(self, name):
        # isatty, fileno, encoding ...: whatever else is asked of stderr.
        return getattr(self._real, name)


@contextlib.contextmanager
def _capture_log(buffer):
    """Send what the current tool call prints to stderr into `buffer`."""
    # Installed on first use rather than at import, and re-installed if
    # something else has replaced sys.stderr since.
    if not isinstance(sys.stderr, _PerCallStderr):
        sys.stderr = _PerCallStderr(sys.stderr)
    token = _call_log.set(buffer)
    try:
        yield
    finally:
        _call_log.reset(token)


def _announce(line):
    """Write one line, with the clock time, in the server's own window.

    A call's log travels back inside its result. When a result never reaches
    the model (the client went away, or something between here and the model
    restarted) that log is lost with it, and nothing shows whether the scrape
    ran, how it ended or how long it took. These lines are the server's own
    record: one when a call starts, one when it ends.
    """
    stream = sys.stderr
    if isinstance(stream, _PerCallStderr):
        stream = stream._real  # the window, not the call's own log
    print(f"[web2md] {time.strftime('%H:%M:%S')} {line}", file=stream, flush=True)


def _thread_label(url):
    """A thread URL cut down to what identifies it: r/<sub>/comments/<id>."""
    try:
        path = urlparse(url).path
    except ValueError:  # a stray bracket; validate_url() says so in full
        return "invalid URL"
    parts = [part for part in path.split("/") if part]
    if "comments" in parts:
        parts = parts[: parts.index("comments") + 2]
    return "/".join(parts)[:80] or url[:80]


def _outcome(notes):
    """'267 comments captured of 231 reported, complete' from the coverage notes."""
    for note in notes or []:
        tally = re.match(r"\d+ comments captured(?: of \d+ reported)?", note)
        if not tally:
            continue
        if "all expansion controls exhausted" in note:
            return f"{tally.group(0)}, complete"
        if "expansion incomplete" in note:
            return f"{tally.group(0)}, incomplete"
        if "depth expansion not requested" in note:
            return f"{tally.group(0)}, depth not expanded"
        return tally.group(0)
    return ""


def _logged(buffer):
    """A call's log as the client gets it: which version of the code answered,
    then whatever the call printed."""
    return f"[server] {_VERSION.line()}\n{buffer.getvalue()}"


def _with_log(md, log, outcome):
    """The finished result and its length: the Markdown, then the call's log.

    The log closes with two lines of its own. The first gives the outcome, one
    of the kinds in web2md_outcomes.py. The last gives the length of the whole
    result in characters, that line included. A client limits how large a tool
    result may be (Claude's connector: about 150,000 characters), and nothing
    here trims a result to fit, so each one says how large it was. The server's
    window gets the same number.
    """
    if log and not log.endswith("\n"):
        log += "\n"

    def build(size):
        return (
            f"{md}\n\n---\n## Processing Log\n```\n{log}"
            f"[outcome] {outcome}\n"
            f"[size] this result: {size} characters, log included\n```"
        )

    # The number is part of what it counts, so settle on the length that the
    # result has once that length is written into it.
    size = len(build(0))
    while len(build(size)) != size:
        size = len(build(size))
    return build(size), size


def _failed(reason, kind, log):
    """The error a failed call raises: its reason, its kind, then its log.

    Raised rather than returned so that the result is flagged as an error in
    the protocol (isError).
    """
    return ToolError(f"FAILED: {reason}\nOutcome: {kind}\n\nDiagnostic log:\n{log}")


_TITLE = "Reddit thread to Markdown"


@mcp.tool(
    title=_TITLE,
    # Read-only: it fetches and converts, and changes nothing anywhere.
    # Open-world: what it reads is the live web, not a closed data set.
    annotations=ToolAnnotations(
        title=_TITLE, readOnlyHint=True, openWorldHint=True
    ),
    # The result is one Markdown document. Without this the SDK wraps the `str`
    # return in an output schema and sends the whole document a second time as
    # structured content, doubling it against the client's result-size cap.
    structured_output=False,
)
async def reddit_to_markdown(
    url: str,
    expand_deep: bool = False,
    expand_wide: bool = False,
    full: bool = False,
    delay: float = 2.0,
    buffer: float = 1.0,
    backend: str = "playwright",
    ctx: Optional[Context] = None,
) -> str:
    """Convert a Reddit thread URL to markdown.

    The server runs one scrape at a time. A call made while another is still
    running waits for it, and the wait comes out of the waiting call's own time
    budget, so overlapping calls come back incomplete or fail with "server
    busy". Calls made one after another are not affected.

    Args:
        url: Reddit thread URL (e.g. https://www.reddit.com/r/python/comments/abc/...).
            The address of one comment (.../comments/abc/comment/def/) returns
            that comment and the replies under it only: one branch of the
            thread. For a removed comment Reddit may show the whole thread, and
            the Coverage Notes then say so. A scrape that could not load every
            page lists such addresses under "Pages not loaded" in its Coverage
            Notes.
        expand_deep: Expand depth-truncated "continue this thread" branches.
        expand_wide: Expand breadth-truncated "load more comments" stubs.
        full: Shorthand for expand_deep + expand_wide (fetch everything).
        delay: Seconds to wait after each round of expansion clicks and, unless
            the server sets its own value, before each "continue this thread"
            page. The default suits normal use. A higher value slows the scrape,
            so large threads reach the time budget sooner, and it neither
            prevents nor clears a bot-detection block; raise it only after a
            rate-limit response (HTTP 429).
        buffer: Extra seconds added on top of delay to absorb slow renders.
        backend: "playwright" (default) renders the page in headless Chromium
            and scrapes the DOM -- required since Reddit's 2026-05-31 lockdown
            of the unauthenticated .json endpoints. "json" is the legacy HTTP
            fetcher, kept as a fallback if Reddit rolls that change back.
    """
    if full:
        expand_deep = True
        expand_wide = True

    step = 0

    async def on_progress(message):
        # MCP progress has to increase with every notification and a scrape's
        # length is not known up front, so count steps and leave the total open.
        nonlocal step
        step += 1
        await ctx.report_progress(step, message=message)

    began = time.monotonic()
    thread = _thread_label(url)
    _announce(f"reddit_to_markdown started: {thread}")
    ended, detail, notes = "stopped after", "", None

    stderr_capture = io.StringIO()
    try:
        with _capture_log(stderr_capture):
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
                    on_progress=on_progress if ctx is not None else None,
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
                    f"unknown backend {backend!r} (expected 'playwright' or 'json')",
                    kind="bad_request",
                )
        result, size = _with_log(
            md, _logged(stderr_capture), outcomes.thread_outcome(notes)
        )
        ended = "finished in"
        detail = ", ".join(
            part for part in (_outcome(notes), f"{size} characters") if part
        )
    except Reddit2MdError as e:
        ended, detail = "failed after", str(e).strip().splitlines()[0][:160]
        raise _failed(e, e.kind, _logged(stderr_capture)) from e
    except asyncio.CancelledError:
        # The client withdrew the call, or the connection it came over is gone.
        ended = "cancelled after"
        raise
    except Exception as e:
        ended, detail = "crashed after", f"{type(e).__name__}: {e}"[:160]
        raise _failed(
            f"Reddit conversion crashed ({type(e).__name__}: {e})",
            "internal", _logged(stderr_capture),
        ) from e
    finally:
        _announce(
            f"reddit_to_markdown {ended} {time.monotonic() - began:.1f}s: {thread}"
            + (f", {detail}" if detail else "")
        )

    return result


_ARTICLE_TITLE = "Article to Markdown"
_ARTICLE_MAX_RESULT_CHARS = article2md._MAX_TOOL_RESULT_CHARS
# A call holds its thread while it waits in line. In the pool that the rest of
# the server shares (12 threads on an 8-core machine) the waiting calls could
# take every one, and the next call's 100 seconds would not have begun.
_ARTICLE_THREADS = concurrent.futures.ThreadPoolExecutor(64, "article")
_ARTICLE_VAULT = Literal[article2md.SUPPORTED_VAULTS]


def _article_label(url):
    """Return only the submitted article host for server-window log lines."""
    try:
        return (urlparse(url).hostname or "invalid URL").lower()[:100]
    except (TypeError, ValueError):
        return "invalid URL"


async def article_to_markdown(
    url: str, vault: _ARTICLE_VAULT | None = None,
    snapshot: str = article2md.DEFAULT_SNAPSHOT,
) -> str:
    """Convert one article to Markdown from the selected source.

    Args:
        url: The article's web address (http or https).
        vault: Use `archive.is` (default) for a saved copy, or
            `ft_app` for a Financial Times /content/<UUID> link on ft.com,
            www.ft.com or app.ft.com. The latter reads the FT web app in a
            fresh signed-out browser. `wsj_referrer` reads a WSJ article
            directly in fresh headless Chromium by default, or in regular
            Google Chrome on macOS if the server owner has enabled it.
            `nyt_bpc` renders a New York Times article in fresh
            headless Chromium using Chromium's desktop Chrome user agent and
            matching client hints, plus selected NYT metering blocks from
            BPC's rule. It does not apply BPC's request-only
            `Google-InspectionTool/1.0` user agent. A publisher check or
            possible preview may still stop it. Sources do not switch
            automatically.
        snapshot: For archive.is, use newest (default), latest_readable to
            check up to three copies newest first, or an exact 14-digit UTC
            timestamp (YYYYMMDDhhmmss). Omit for direct publisher sources.

    `wapo_crawler` reads a Washington Post article directly with the crawler
    headers identified by BPC. A publisher check may still block it.

    `nyt_bpc` uses Chromium's desktop Chrome user agent and matching client
    hints, and applies selected NYT metering blocks from BPC's rule in an
    isolated session. It does not apply BPC's request-only
    `Google-InspectionTool/1.0` user agent or use a browser profile or
    installed extension.

    The tool returns Markdown with article metadata, retrieval notes, a
    processing log, and the total result size. Article calls are serialized.
    All copies share a 90-second network budget. Archive requests have 5-second
    connect and 15-second read timeouts. One blocking read may extend the
    budget by that read timeout. Extraction of at most 8 MiB runs in an isolated
    worker capped at 15 seconds. The lock wait is capped at 100 seconds, for
    about 220 seconds plus result delivery. The complete response is capped at
    145,000 characters.
    """
    began = time.monotonic()
    host = _article_label(url)
    _announce(f"article_to_markdown started: {host}")
    ended, detail = "stopped after", ""
    stderr_capture = io.StringIO()
    cancel_event = threading.Event()
    try:
        with _capture_log(stderr_capture):
            # Article retrieval is blocking; keep it off the event loop.
            # The copied context carries the call's own log along.
            _, md = await asyncio.get_running_loop().run_in_executor(
                _ARTICLE_THREADS,
                functools.partial(
                    contextvars.copy_context().run,
                    article2md.build_markdown,
                    url,
                    vault=vault,
                    snapshot=snapshot,
                    cancel_event=cancel_event,
                ),
            )
        log = _logged(stderr_capture)
        result, size = _with_log(md, log, outcomes.article_outcome(md))
        for _ in range(3):
            if size <= _ARTICLE_MAX_RESULT_CHARS:
                break
            markdown_budget = len(md) - (size - _ARTICLE_MAX_RESULT_CHARS) - 8
            md = article2md.trim_markdown_to_limit(md, markdown_budget)
            result, size = _with_log(md, log, outcomes.article_outcome(md))
        if size > _ARTICLE_MAX_RESULT_CHARS:
            raise article2md.Article2MdError(
                "article metadata and processing log exceed the tool result size limit",
                kind="unreadable",
            )
        ended, detail = "finished in", f"{size} characters"
    except article2md.Article2MdError as e:
        ended, detail = "failed after", str(e).strip().splitlines()[0][:160]
        raise _failed(e, e.kind, _logged(stderr_capture)) from e
    except asyncio.CancelledError:
        cancel_event.set()
        ended = "cancelled after"
        raise
    except Exception as e:
        ended, detail = "crashed after", f"{type(e).__name__}: {e}"[:160]
        raise _failed(
            f"article conversion crashed ({type(e).__name__}: {e})",
            "internal", _logged(stderr_capture),
        ) from e
    finally:
        _announce(
            f"article_to_markdown {ended} {time.monotonic() - began:.1f}s: {host}"
            + (f", {detail}" if detail else "")
        )

    return result


def register_article_tool(app):
    """Offer article_to_markdown on `app`, labelled like the Reddit tool."""
    app.add_tool(
        article_to_markdown,
        title=_ARTICLE_TITLE,
        annotations=ToolAnnotations(
            title=_ARTICLE_TITLE, readOnlyHint=True, openWorldHint=True
        ),
        structured_output=False,
    )


# The article tool stays out of the list until its fetch implementation is ready.
if article2md.IMPLEMENTED:
    register_article_tool(mcp)


def build_app(token=None):
    """The HTTP app clients talk to: the MCP endpoint at /mcp, behind the token
    check when a token is set."""
    token = _TOKEN if token is None else token
    app = mcp.streamable_http_app()
    return _RequireToken(app, token) if token else app


def _who_is_answered(host, token):
    """One line for the server's window saying who can call it as started."""
    local = host in ("127.0.0.1", "localhost", "::1")
    if token:
        return "a token is set: only callers that present it are answered"
    if local:
        return ("no token is set: only callers on this machine are answered "
                "(set WEB2MD_TOKEN to use it through a tunnel)")
    return ("NO TOKEN IS SET and the server is not limited to this machine: "
            "anyone who can reach it is answered")


def _listening_line():
    """The first line in the server's window."""
    return (f"listening on {_HOST}:{_PORT}; {_VERSION.line()}; "
            f"{_who_is_answered(_HOST, _TOKEN)}")


if __name__ == "__main__":
    import uvicorn

    _announce(_listening_line())
    try:
        uvicorn.run(
            build_app(), host=_HOST, port=_PORT,
            log_level=mcp.settings.log_level.lower(),
        )
    finally:
        article2md.stop_active_extractors()
