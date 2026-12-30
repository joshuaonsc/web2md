import argparse
import email.utils
import os
import re
import secrets
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import requests

from web2md_outcomes import ReportedError, kind_of_http_status

UA_CACHE = Path.home() / ".reddit2md_ua"


class Reddit2MdError(ReportedError):
    """Raised for any recoverable failure (bad URL, network error, bad response).

    Replaces the former sys.exit() calls so callers that import this module
    (e.g. an MCP server wrapper) can catch failures without the process dying.
    Its `kind` (web2md_outcomes.py) says what sort of failure it is.
    """


def get_user_agent():
    ua = os.environ.get("REDDIT_USER_AGENT")
    if ua:
        return ua

    if UA_CACHE.exists():
        cached = UA_CACHE.read_text().strip()
        if cached:
            return cached

    token = secrets.token_hex(8)  # 16-char hex, ~64 bits entropy
    ua = f"anon-{token}/1.0"
    UA_CACHE.write_text(ua)
    print(
        f"info: generated local User-Agent (saved to {UA_CACHE}). "
        "Set REDDIT_USER_AGENT env var to override.",
        file=sys.stderr,
    )
    return ua


REDDIT_URL_RE = re.compile(
    r"^https?://(?:[a-z0-9-]+\.)?reddit\.com/r/[^/]+/comments/[a-z0-9]+",
    re.IGNORECASE,
)

# Reddit app "share" links (https://www.reddit.com/r/<sub>/s/<code>) redirect to
# the canonical /comments/ URL. They carry no thread id, so the JSON backend
# can't use them, but the Playwright backend can follow the redirect in-browser.
REDDIT_SHARE_RE = re.compile(
    r"^https?://(?:[a-z0-9-]+\.)?reddit\.com/r/[^/]+/s/[A-Za-z0-9]+",
    re.IGNORECASE,
)


def validate_url(url, allow_share=False):
    if REDDIT_URL_RE.match(url):
        return
    if allow_share and REDDIT_SHARE_RE.match(url):
        return
    raise Reddit2MdError(
        f"{url!r} is not a valid Reddit thread URL.\n"
        f"expected shape: https://www.reddit.com/r/<sub>/comments/<id>/..."
        + ("\n(share links of the form /r/<sub>/s/<code> are also accepted)"
           if allow_share else ""),
        kind="bad_request",
    )


def parse_args():
    parser = argparse.ArgumentParser(
        description="Convert a Reddit thread to Markdown.",
        epilog='example: python reddit2md.py "https://www.reddit.com/r/python/comments/abc/foo/" -o ~/notes --full',
    )
    parser.add_argument("url", help="Reddit thread URL")
    parser.add_argument(
        "-o",
        "--output-dir",
        default=".",
        help="directory to save the .md file (default: current directory)",
    )
    parser.add_argument(
        "--expand-deep",
        action="store_true",
        help="recursively fetch depth-truncated 'continue this thread' branches "
             "(slower, consumes Reddit's unauthenticated rate limit)",
    )
    parser.add_argument(
        "--expand-wide",
        action="store_true",
        help="fetch breadth-truncated 'load more comments' stubs via the "
             "morechildren endpoint (this is what fills in '+N sibling comments "
             "not fetched'; much slower on large threads, batched in groups of 100)",
    )
    parser.add_argument(
        "--full",
        action="store_true",
        help="shorthand for --expand-deep --expand-wide (fetch everything; "
             "slowest, heaviest on the rate limit)",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=2.0,
        help="seconds to wait between expansion requests (default: 2.0). "
             "Raise this if you keep hitting HTTP 429; lower it if authenticated.",
    )
    parser.add_argument(
        "--buffer",
        type=float,
        default=1.0,
        help="extra seconds added on top of Reddit's reported reset time before "
             "retrying after a 429, to avoid waking up a hair too early (default: 1.0). "
             "For the playwright backend, extra wait added on top of --delay after "
             "each expansion click to absorb slow renders.",
    )
    parser.add_argument(
        "--backend",
        choices=("playwright", "json"),
        default="playwright",
        help="fetching backend. 'playwright' (default) renders the page in "
             "headless Chromium and scrapes the DOM -- required since Reddit's "
             "2026-05-31 lockdown of the unauthenticated .json endpoints. 'json' "
             "is the legacy HTTP fetcher, kept for if/when Reddit rolls that back.",
    )
    parser.add_argument(
        "--max-runtime",
        type=float,
        default=None,
        help="playwright soft time budget in seconds. When exceeded, the scrape "
             "stops expanding and writes whatever it has with an 'expansion "
             "incomplete' note, instead of running unbounded. Default: no limit "
             "(useful when scraping behind a request timeout, e.g. an MCP server).",
    )
    parser.add_argument(
        "--nav-delay",
        type=float,
        default=None,
        help="playwright only: seconds to pause before loading each 'continue "
             "this thread' page (default: same as --delay). Set it to pace those "
             "page loads separately from the expansion clicks --delay governs.",
    )
    return parser.parse_args()


def _retry_wait_seconds(resp):
    """Seconds Reddit wants us to wait, from rate-limit headers, or None.

    Prefers Retry-After (integer seconds or an HTTP-date), then falls back to
    x-ratelimit-reset (seconds until the window resets)."""
    ra = resp.headers.get("Retry-After")
    if ra is not None:
        try:
            return max(0.0, float(ra))
        except ValueError:
            dt = email.utils.parsedate_to_datetime(ra)
            if dt is not None:
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return max(0.0, dt.timestamp() - time.time())
    reset = resp.headers.get("x-ratelimit-reset")
    if reset is not None:
        try:
            return max(0.0, float(reset))
        except ValueError:
            pass
    return None


def _http_get(url, ctx=None, max_retries=6):
    """GET with deadline-based rate-limit handling.

    Rather than blindly sleeping a fixed amount per retry, this computes a
    monotonic 'resume_at' deadline from Reddit's reset headers (plus a buffer)
    and sleeps only the time *remaining* until that deadline -- so the request
    round-trip and any work done between calls counts against the wait instead
    of being added on top. The deadline is shared via ctx['next_request_at'] so
    pacing carries across separate call sites, and elapsed time there counts too.
    Returns (response, None) on HTTP 200, else (None, error_string)."""
    headers = {"User-Agent": get_user_agent()}
    delay = ctx.get("delay", 0.0) if ctx else 0.0
    buffer = ctx.get("buffer", 1.0) if ctx else 1.0
    # earliest monotonic time the next request may fire
    next_at = ctx.get("next_request_at", 0.0) if ctx else 0.0

    def set_gate(value):
        nonlocal next_at
        next_at = value
        if ctx is not None:
            ctx["next_request_at"] = value

    for attempt in range(max_retries + 1):
        # Sleep only what's left until the gate; elapsed time is already counted.
        remaining = next_at - time.monotonic()
        if remaining > 0:
            time.sleep(remaining)

        try:
            resp = requests.get(url, headers=headers, timeout=30)
        except requests.RequestException as e:
            return None, str(e)

        if resp.status_code == 429:
            if attempt >= max_retries:
                return None, f"HTTP 429 (still rate-limited after {max_retries} retries)"
            wait = _retry_wait_seconds(resp)
            src = "reset header" if wait is not None else "backoff"
            if wait is None:
                wait = min(60.0, 5.0 * (2 ** attempt))  # 5,10,20,40,60,60...
            resume_at = time.monotonic() + wait + buffer
            set_gate(resume_at)
            print(
                f"  429 ({src}); holding ~{wait + buffer:.1f}s until window reset "
                f"(+{buffer:.0f}s buffer), retry {attempt + 1}/{max_retries}...",
                file=sys.stderr,
                flush=True,
            )
            continue  # next iteration sleeps (resume_at - now), i.e. minus elapsed

        if resp.status_code != 200:
            return None, f"HTTP {resp.status_code}"

        # Success. Pace the *next* request: normally `delay`, but if Reddit says
        # the budget is nearly spent, hold until the reported reset (+ buffer).
        gate_delay = delay
        rem_hdr = resp.headers.get("x-ratelimit-remaining")
        reset_hdr = resp.headers.get("x-ratelimit-reset")
        try:
            if rem_hdr is not None and float(rem_hdr) <= 1.0 and reset_hdr is not None:
                gate_delay = max(gate_delay, float(reset_hdr) + buffer)
        except ValueError:
            pass
        set_gate(time.monotonic() + gate_delay)
        return resp, None

    return None, "HTTP 429 (retries exhausted)"


def _fetch_failure_kind(err):
    """The kind of failure behind the reason _http_get gives, which is a string."""
    status = re.match(r"HTTP (\d{3})\b", err)
    if status:
        return kind_of_http_status(int(status[1]))
    return "timeout" if "timed out" in err.lower() else "unreachable"


def fetch(url):
    if "/.json" not in url:
        url = url.rstrip("/") + "/.json"
    url += "?limit=500&raw_json=1"
    resp, err = _http_get(url)
    if err:
        raise Reddit2MdError(f"initial fetch failed: {err} ({url})", kind=_fetch_failure_kind(err))
    try:
        data = resp.json()
    except ValueError:
        raise Reddit2MdError(
            "Reddit response was not valid JSON (thread may not exist or be private)",
            kind="unreadable",
        )
    if not isinstance(data, list) or len(data) < 2:
        raise Reddit2MdError(
            f"unexpected response shape from Reddit: {data!r:.200}", kind="unreadable"
        )
    return data


def slugify(title):
    s = title.lower()
    s = re.sub(r"[^\w\s-]", "", s)  # drop punctuation
    s = re.sub(r"[\s_-]+", "-", s)  # collapse whitespace/underscores to single hyphen
    s = s.strip("-")
    return s[:80] or "thread"  # cap length, fallback if empty


def render_poll(poll):
    total = poll.get("total_vote_count", 0)
    lines = [f"**Poll** — {total} votes total", ""]
    for opt in poll.get("options", []):
        votes = opt.get("vote_count", 0)
        pct = (votes / total * 100) if total else 0
        lines.append(f"- {opt['text']} — {votes} ({pct:.1f}%)")
    if poll.get("voting_end_timestamp"):
        ts = poll["voting_end_timestamp"] / 1000  # ms → s
        ended = datetime.fromtimestamp(ts, tz=timezone.utc).strftime(
            "%Y-%m-%d %H:%M UTC"
        )
        lines.append("")
        lines.append(f"*Voting ended: {ended}*")
    return "\n".join(lines)


def fetch_subtree(post_id, subreddit, comment_id, ctx=None):
    url = (
        f"https://www.reddit.com/r/{subreddit}/comments/{post_id}/_/{comment_id}"
        "/.json?limit=500&raw_json=1"
    )
    resp, err = _http_get(url, ctx)
    if err:
        return None, err
    try:
        data = resp.json()
    except ValueError:
        return None, "non-JSON response"
    if not isinstance(data, list) or len(data) < 2:
        return None, "unexpected response shape"
    return data[1]["data"]["children"], None


def _extract_things(j):
    """Pull the 'things' list out of a morechildren JSON payload.

    Expected shape (api_type=json):
        {"json": {"errors": [...], "data": {"things": [...]}}}
    Tolerates a response that is already unwrapped to the inner object.
    """
    node = j["json"] if isinstance(j, dict) and "json" in j else j
    if not isinstance(node, dict):
        return None, "unexpected morechildren shape"
    errors = node.get("errors")
    if errors:
        return None, f"reddit error: {errors}"
    data = node.get("data")
    if not isinstance(data, dict):
        return None, "unexpected morechildren shape"
    things = data.get("things")
    if things is None:
        return None, "unexpected morechildren shape"
    return things, None


def fetch_morechildren(post_id, child_ids, ctx):
    """Expand a breadth-truncated 'load more comments' stub.

    Reddit caps morechildren at ~100 ids per request, so batch. The response is
    a FLAT list of things (comments are not nested under their parents); the
    caller must reconstruct the tree via parent_id. The flat list can itself
    contain further 'more' stubs, which render() will recurse on.
    """
    things = []
    for i in range(0, len(child_ids), 100):
        chunk = child_ids[i : i + 100]
        url = (
            "https://www.reddit.com/api/morechildren.json"
            f"?api_type=json&link_id=t3_{post_id}"
            f"&children={','.join(chunk)}&raw_json=1"
        )
        resp, err = _http_get(url, ctx)  # gate handles pacing + 429 deadlines
        if err:
            return None, err
        try:
            j = resp.json()
        except ValueError:
            return None, "non-JSON response"
        chunk_things, err = _extract_things(j)
        if err:
            return None, err
        things.extend(chunk_things)
    return things, None


def render_morechildren(things, parent_name, depth, out, ctx):
    """Reconstruct the tree from a flat morechildren response and render the
    siblings that were missing under `parent_name`."""
    by_parent = defaultdict(list)
    for t in things:
        by_parent[t["data"].get("parent_id")].append(t)

    def attach(t):
        kids = by_parent.get(t["data"].get("name"), [])
        for k in kids:
            attach(k)
        if kids:
            t["data"]["replies"] = {"data": {"children": kids}}
        elif not isinstance(t["data"].get("replies"), dict):
            t["data"]["replies"] = ""
        return t

    siblings = by_parent.get(parent_name, [])
    for sib in siblings:
        attach(sib)
        render(sib, depth, out, ctx)


def _heading(title):
    """A thread's title as the words of one heading line.

    After a line break the rest of a title would stand at the margin as a line
    of the result's own. A "#" that ends a heading is dropped by a Markdown
    reader unless a backslash stands before it.
    """
    return re.sub(r"(^| )(#+)$", r"\1\\\2", " ".join(title.split()))


def render(node, depth, out, ctx):
    if node["kind"] == "more":
        d = node["data"]
        n = d.get("count", 0)
        raw_parent = d.get("parent_id", "")
        parent_id = raw_parent.replace("t1_", "").replace("t3_", "")
        # Depth-truncated stubs ("continue this thread") have a parent_id and an
        # empty children list. Breadth-truncated stubs ("load more") have child IDs.
        is_depth = parent_id and not d.get("children")

        if is_depth and ctx["expand_deep"]:
            ctx["fetch_count"] += 1
            idx = ctx["fetch_count"]
            print(
                f"[{idx}] expanding chain at depth {depth} (parent t1_{parent_id}, +{n})... ",
                end="",
                file=sys.stderr,
                flush=True,
            )
            children, err = fetch_subtree(
                ctx["post_id"], ctx["subreddit"], parent_id, ctx
            )  # gate handles pacing + 429 deadlines
            if children is not None:
                print(f"ok ({len(children)} comments)", file=sys.stderr, flush=True)
                for child in children:
                    render(child, depth, out, ctx)
                return
            print(f"failed: {err}", file=sys.stderr, flush=True)
            out.append(
                "  " * depth
                + f"- **[INCOMPLETE: +{n} comments — fetch failed: {err}]**"
            )
            return

        if is_depth:
            out.append(
                "  " * depth
                + f"- **[INCOMPLETE: +{n} comments in continued chain not fetched "
                "(re-run with --expand-deep)]**"
            )
            return

        # Breadth-truncated "load more comments" stub.
        if ctx["expand_wide"]:
            ctx["fetch_count"] += 1
            idx = ctx["fetch_count"]
            print(
                f"[{idx}] expanding +{n} siblings at depth {depth} "
                f"(parent {raw_parent})... ",
                end="",
                file=sys.stderr,
                flush=True,
            )
            things, err = fetch_morechildren(ctx["post_id"], d.get("children", []), ctx)
            if things is not None:
                print(f"ok ({len(things)} things)", file=sys.stderr, flush=True)
                render_morechildren(things, raw_parent, depth, out, ctx)
                return
            print(f"failed: {err}", file=sys.stderr, flush=True)
            out.append(
                "  " * depth
                + f"- **[INCOMPLETE: +{n} sibling comments — fetch failed: {err}]**"
            )
            return

        out.append(
            "  " * depth
            + f"- **[INCOMPLETE: +{n} sibling comments not fetched "
            "(re-run with --expand-wide)]**"
        )
        return

    d = node["data"]
    indent = "  " * depth
    author = d.get("author") or "[unknown]"
    score = d.get("score", 0)
    # Some nodes returned by morechildren (or administratively removed comments)
    # can lack a body; don't let one malformed node abort a long expansion run.
    raw = d.get("body") or "[unavailable]"
    # A multi-paragraph body's continuation lines are indented to the bullet's
    # content column (marker indent + 2) so CommonMark renders them as further
    # paragraphs *inside* this comment's list item (aligning with the content
    # column keeps them paragraphs, never a 4-space code block, at any depth).
    # Blank separator lines are emitted empty, not padded with trailing
    # whitespace, which otherwise showed up as ragged indented blank lines.
    cont = indent + "  "
    pieces = raw.split("\n")
    body = pieces[0]
    for line in pieces[1:]:
        body += "\n" + (cont + line if line.strip() else "")
    # The space after the colon keeps it off the body's first word. A body that
    # opens on a line of its own (a list, a table, a quote, a code block) puts
    # nothing after the colon, and the space would only trail the line.
    gap = " " if pieces[0] else ""
    out.append(f"{indent}- **u/{author}** ({score}):{gap}{body}")
    replies = d.get("replies")
    if isinstance(replies, dict):
        for child in replies["data"]["children"]:
            render(child, depth + 1, out, ctx)


def _posted(post):
    """When the post was made, on the server's clock like "Recorded", or ""."""
    try:
        made = datetime.fromtimestamp(post.get("created_utc"), timezone.utc)
        return made.astimezone().isoformat(timespec="seconds")
    except (TypeError, ValueError, OverflowError, OSError):
        return ""  # no date, or none that can be read


def to_md(data, expand_deep=False, expand_wide=False, delay=2.0, buffer=1.0):
    p = data[0]["data"]["children"][0]["data"]
    ctx = {
        "post_id": p["id"],
        "subreddit": p["subreddit"],
        "expand_deep": expand_deep,
        "expand_wide": expand_wide,
        "delay": delay,
        "buffer": buffer,
        "next_request_at": 0.0,
        "fetch_count": 0,
    }

    body = p.get("selftext", "")
    if p.get("poll_data"):
        body = (body + "\n\n" if body else "") + render_poll(p["poll_data"])

    url = "https://www.reddit.com" + p["permalink"]
    recorded = datetime.now().astimezone().isoformat(timespec="seconds")
    posted = _posted(p)

    out = [
        f"# {_heading(p['title'])}",
        "",
        f"<{url}>",
        "",
        f"*u/{p['author']} in r/{p['subreddit']} — {p['score']} pts, {p['num_comments']} comments*",
        "",
        *([f"*Posted: {posted}*", ""] if posted else []),
        f"*Recorded: {recorded}*",
        "",
        body,
        "",
        "---",
        "## Comments",
        "",
    ]
    for c in data[1]["data"]["children"]:
        render(c, 0, out, ctx)
        out.append("")
    return p["title"], "\n".join(out)


def _append_notes(md, notes):
    """Append coverage notes so completeness is explicit, never silent.

    The playwright backend reports here both ways: when it can't reach every
    branch (a click failed, a cap was hit) it says so, and when it fully
    exhausts expansion it confirms the capture is complete and explains any
    residual gap versus Reddit's reported count. Either way the caller can
    trust the result without recounting comments by hand.
    """
    if not notes:
        return md
    lines = [md, "", "---", "## Coverage Notes", ""]
    lines += [f"- {n}" for n in notes]
    return "\n".join(lines)


def build_markdown(
    url,
    backend="playwright",
    expand_deep=False,
    expand_wide=False,
    delay=2.0,
    buffer=1.0,
    max_runtime=None,
    nav_delay=None,
):
    """Validate, fetch via the chosen backend, and return (title, markdown).

    Both backends feed the same intermediate listing structure into ``to_md``,
    so the markdown output is identical regardless of source. The playwright
    backend expands stubs while scraping, so its tree has no "more" nodes and
    ``to_md`` is called with expansion off (its HTTP path never triggers).
    ``max_runtime`` (seconds) is the playwright soft time budget and
    ``nav_delay`` (seconds) its pause before each "continue this thread" page
    (None = use ``delay``); both are ignored by the json backend.

    The MCP server, which reuses a warm browser, calls ``fetch_playwright_async``
    directly rather than going through this CLI/library dispatcher.
    """
    # Share links (/r/<sub>/s/<code>) only resolve in-browser, so allow them
    # for the playwright path but not the json path.
    validate_url(url, allow_share=(backend == "playwright"))

    if backend == "json":
        data = fetch(url)
        return to_md(
            data,
            expand_deep=expand_deep,
            expand_wide=expand_wide,
            delay=delay,
            buffer=buffer,
        )

    if backend == "playwright":
        # Imported here so the json backend has no hard dependency on playwright.
        from reddit2md_playwright import fetch_playwright

        data, notes = fetch_playwright(
            url,
            expand_deep=expand_deep,
            expand_wide=expand_wide,
            delay=delay,
            buffer=buffer,
            max_runtime=max_runtime,
            nav_delay=nav_delay,
        )
        title, md = to_md(data)
        return title, _append_notes(md, notes)

    raise Reddit2MdError(
        f"unknown backend {backend!r} (expected 'playwright' or 'json')",
        kind="bad_request",
    )


def main():
    args = parse_args()

    expand_deep = args.expand_deep or args.full
    expand_wide = args.expand_wide or args.full

    output_dir = Path(args.output_dir).expanduser()
    if not output_dir.is_dir():
        sys.exit(f"error: output directory does not exist: {output_dir}")

    # build_markdown validates the URL (share-link-aware per backend), so no
    # separate pre-check is needed here.
    try:
        title, md = build_markdown(
            args.url,
            backend=args.backend,
            expand_deep=expand_deep,
            expand_wide=expand_wide,
            delay=args.delay,
            buffer=args.buffer,
            max_runtime=args.max_runtime,
            nav_delay=args.nav_delay,
        )
    except Reddit2MdError as e:
        sys.exit(f"error: {e}")

    filepath = output_dir / (slugify(title) + ".md")
    with open(filepath, "w", encoding="utf-8") as f:
        f.write(md)
    print(filepath)


if __name__ == "__main__":
    # Run main() from the importable `reddit2md` module, not this `__main__`
    # copy of the file. reddit2md_playwright imports `reddit2md`, so the errors
    # it raises are that module's Reddit2MdError -- a different class object
    # from `__main__`'s, which main()'s `except Reddit2MdError` would not match.
    import reddit2md

    reddit2md.main()
