import requests, sys, re, os, secrets
from pathlib import Path
from datetime import datetime, timezone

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

def fetch(url):
    if "/.json" not in url:
        url = url.rstrip("/") + "/.json"
    url += "?limit=500&raw_json=1"
    return requests.get(url, headers={"User-Agent": get_user_agent()}).json()

def slugify(title):
    s = title.lower()
    s = re.sub(r"[^\w\s-]", "", s)   # drop punctuation
    s = re.sub(r"[\s_-]+", "-", s)   # collapse whitespace/underscores to single hyphen
    s = s.strip("-")
    return s[:80] or "thread"        # cap length, fallback if empty

def render_poll(poll):
    total = poll.get("total_vote_count", 0)
    lines = [f"**Poll** — {total} votes total", ""]
    for opt in poll.get("options", []):
        votes = opt.get("vote_count", 0)
        pct = (votes / total * 100) if total else 0
        lines.append(f"- {opt['text']} — {votes} ({pct:.1f}%)")
    if poll.get("voting_end_timestamp"):
        ts = poll["voting_end_timestamp"] / 1000  # ms → s
        ended = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        lines.append("")
        lines.append(f"*Voting ended: {ended}*")
    return "\n".join(lines)

def render(node, depth, out):
    if node["kind"] == "more":
        n = node["data"].get("count", 0)
        out.append("  " * depth + f"- *[+{n} collapsed]*")
        return
    d = node["data"]
    indent = "  " * depth
    body = d["body"].replace("\n", "\n" + indent + "  ")
    out.append(f"{indent}- **u/{d['author']}** ({d['score']}): {body}")
    replies = d.get("replies")
    if isinstance(replies, dict):
        for child in replies["data"]["children"]:
            render(child, depth + 1, out)

def to_md(data):
    p = data[0]["data"]["children"][0]["data"]

    body = p.get("selftext", "")
    if p.get("poll_data"):
        body = (body + "\n\n" if body else "") + render_poll(p["poll_data"])

    out = [
        f"# {p['title']}",
        "",
        f"*u/{p['author']} in r/{p['subreddit']} — {p['score']} pts, {p['num_comments']} comments*",
        "",
        body,
        "",
        "---",
        "## Comments",
        "",
    ]
    for c in data[1]["data"]["children"]:
        render(c, 0, out)
        out.append("")
    return p["title"], "\n".join(out)

if __name__ == "__main__":
    data = fetch(sys.argv[1])
    title, md = to_md(data)
    filename = slugify(title) + ".md"
    with open(filename, "w", encoding="utf-8") as f:
        f.write(md)
    print(filename)
