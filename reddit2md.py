import argparse
import os
import re
import secrets
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

UA_CACHE = Path.home() / ".reddit2md_ua"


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


def validate_url(url):
    if not REDDIT_URL_RE.match(url):
        sys.exit(
            f"error: {url!r} is not a valid Reddit thread URL.\n"
            f"expected shape: https://www.reddit.com/r/<sub>/comments/<id>/..."
        )


def parse_args():
    parser = argparse.ArgumentParser(
        description="Convert a Reddit thread to Markdown.",
        epilog='example: python reddit2md.py "https://www.reddit.com/r/python/comments/abc/foo/" -o ~/notes',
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
        help="recursively fetch depth-truncated 'continue thread' branches "
             "(slower, consumes Reddit's unauthenticated rate limit)",
    )
    return parser.parse_args()


def fetch(url):
    if "/.json" not in url:
        url = url.rstrip("/") + "/.json"
    url += "?limit=500&raw_json=1"
    try:
        resp = requests.get(url, headers={"User-Agent": get_user_agent()}, timeout=30)
    except requests.RequestException as e:
        sys.exit(f"error: network request failed: {e}")
    if resp.status_code != 200:
        sys.exit(f"error: Reddit returned HTTP {resp.status_code} for {url}")
    try:
        data = resp.json()
    except ValueError:
        sys.exit(
            "error: Reddit response was not valid JSON (thread may not exist or be private)"
        )
    if not isinstance(data, list) or len(data) < 2:
        sys.exit(f"error: unexpected response shape from Reddit: {data!r:.200}")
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


def fetch_subtree(post_id, subreddit, comment_id):
    url = (
        f"https://www.reddit.com/r/{subreddit}/comments/{post_id}/_/{comment_id}"
        "/.json?limit=500&raw_json=1"
    )
    try:
        resp = requests.get(url, headers={"User-Agent": get_user_agent()}, timeout=30)
    except requests.RequestException as e:
        return None, str(e)
    if resp.status_code != 200:
        return None, f"HTTP {resp.status_code}"
    try:
        data = resp.json()
    except ValueError:
        return None, "non-JSON response"
    if not isinstance(data, list) or len(data) < 2:
        return None, "unexpected response shape"
    return data[1]["data"]["children"], None


def render(node, depth, out, ctx):
    if node["kind"] == "more":
        d = node["data"]
        n = d.get("count", 0)
        parent_id = d.get("parent_id", "").replace("t1_", "").replace("t3_", "")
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
            children, err = fetch_subtree(ctx["post_id"], ctx["subreddit"], parent_id)
            time.sleep(1)  # be polite to the unauthenticated rate limit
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
        else:
            out.append(
                "  " * depth
                + f"- **[INCOMPLETE: +{n} sibling comments not fetched]**"
            )
        return

    d = node["data"]
    indent = "  " * depth
    body = d["body"].replace("\n", "\n" + indent + "  ")
    out.append(f"{indent}- **u/{d['author']}** ({d['score']}): {body}")
    replies = d.get("replies")
    if isinstance(replies, dict):
        for child in replies["data"]["children"]:
            render(child, depth + 1, out, ctx)


def to_md(data, expand_deep=False):
    p = data[0]["data"]["children"][0]["data"]
    ctx = {
        "post_id": p["id"],
        "subreddit": p["subreddit"],
        "expand_deep": expand_deep,
        "fetch_count": 0,
    }

    body = p.get("selftext", "")
    if p.get("poll_data"):
        body = (body + "\n\n" if body else "") + render_poll(p["poll_data"])

    url = "https://www.reddit.com" + p["permalink"]
    recorded = datetime.now().astimezone().isoformat(timespec="seconds")

    out = [
        f"# {p['title']}",
        "",
        f"<{url}>",
        "",
        f"*u/{p['author']} in r/{p['subreddit']} — {p['score']} pts, {p['num_comments']} comments*",
        "",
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


def main():
    args = parse_args()
    validate_url(args.url)

    output_dir = Path(args.output_dir).expanduser()
    if not output_dir.is_dir():
        sys.exit(f"error: output directory does not exist: {output_dir}")

    data = fetch(args.url)
    title, md = to_md(data, expand_deep=args.expand_deep)
    filepath = output_dir / (slugify(title) + ".md")
    with open(filepath, "w", encoding="utf-8") as f:
        f.write(md)
    print(filepath)


if __name__ == "__main__":
    main()
