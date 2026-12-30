"""From what the page script read to the listing that ``to_md()`` takes.

The post's markers and text, the labels written where something could not be
read, and the tree of comments rebuilt from each comment's parent. Nothing here
touches the browser.
"""

import re
from datetime import datetime, timezone
from urllib.parse import urlparse


# --------------------------------------------------------------------------- #
# The post's body: what kind of post it is, then its text
# --------------------------------------------------------------------------- #

# Written in place of a comment's text when nothing was read from it and Reddit
# does not flag it as deleted (_EXTRACT_JS writes the same words). It means the
# scraper came away empty, which is not the same as a moderator's removal.
NO_TEXT_LABEL = "[no text captured]"
# The same for a post: the page showed no body text and nothing else to mark.
# Normal for a post that is only a title.
NO_POST_TEXT_LABEL = "[no post text captured]"
# A post Reddit calls a poll whose poll could not be read. Without this label
# such a post came out as its text alone, or as "[no post text captured]", and
# nothing said the thread was a poll at all.
NO_POLL_LABEL = "[poll not captured]"

# Written under the title when the address scraped was one comment's own page.
BRANCH_MARKER = (
    "[one branch of the thread: the comment at this address and the replies "
    "under it]"
)

# Reddit replaces the title of a post that is gone with one of these. They are
# its own words, so they count as evidence; an empty body alone does not.
_POST_GONE = (
    (re.compile(r"^\[\s*deleted by user\s*\]$", re.I), "[post deleted by user]"),
    (re.compile(r"^\[\s*removed by moderators?\s*\]$", re.I),
     "[post removed by moderators]"),
    (re.compile(r"^\[\s*removed by reddit\b[^\]]*\]$", re.I),
     "[post removed by Reddit]"),
    (re.compile(r"^\[\s*removed\s*\]$", re.I), "[post removed]"),
)

# Reddit's `post-type` values for a post that is a picture, a clip or a link
# rather than text. `content-href` is then the thing itself.
_POST_MEDIA = ("image", "video", "gif")


def _plural(n, word):
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _post_site(post):
    """The site a link post points at, e.g. "cnbc.com"."""
    site = (post.get("domain") or "").strip()
    if not site:
        site = urlparse(post.get("content_href") or "").netloc
    return site[4:] if site.startswith("www.") else site


def _post_markers(post):
    """Lines saying what the post holds besides text, and whether it is gone.

    The tool reads text only. A post that is an image, a gallery, a video or a
    link used to come out with an empty body and nothing to show for the thing
    the whole thread is about; each now leaves a marker with its address.
    """
    lines = []
    if post.get("branch"):
        lines.append(BRANCH_MARKER)
    title = (post.get("title") or "").strip()
    for pattern, marker in _POST_GONE:
        if pattern.match(title):
            lines.append(marker)
            break

    kind = (post.get("post_type") or "").strip()
    href = (post.get("content_href") or "").strip()
    post_id = (post.get("id") or "").strip()
    if kind == "gallery":
        pages = list(post.get("gallery") or [])
        label = f"gallery of {_plural(len(pages), 'image')}" if pages else "gallery"
        lines.append(f"[{label}]({href})" if href else f"[{label}]")
        listed = [
            f"- [image {i}]({address})"
            for i, address in enumerate(pages, 1) if address
        ]
        if listed:
            lines.append("\n".join(listed))
    elif kind in _POST_MEDIA:
        lines.append(f"[{kind}]({href})" if href else f"[{kind}]")
    elif kind == "link" and href:
        site = _post_site(post)
        lines.append(f"[link: {site}]({href})" if site else f"[link]({href})")
    elif kind and href and not (post_id and f"/comments/{post_id}" in href):
        # A kind not met yet that points somewhere other than this thread
        # (a crosspost, say): show where, under Reddit's own name for it.
        lines.append(f"[{kind}]({href})")
    return lines


def _poll_block(poll):
    """A post's poll as Markdown, or "" if the post has none.

    Laid out as the JSON backend laid polls out ("**Poll** — N votes total",
    then an option to a line with its votes and share). A poll that is still
    open gives a visitor no votes per option, so there the options stand alone
    and a closing line says why.
    """
    options = [o for o in (poll or {}).get("options") or [] if o.get("text")]
    if not options:
        return ""
    counted = all(isinstance(o.get("votes"), int) for o in options)
    total = poll.get("total")
    if not isinstance(total, int):
        total = sum(o["votes"] for o in options) if counted else None
    closed = bool(poll.get("closed")) or counted
    head = "**Poll**"
    if total is not None:
        head += f" — {total} votes {'total' if closed else 'so far'}"
    lines = [head, ""]
    for option in options:
        if counted:
            share = (option["votes"] / total * 100) if total else 0
            lines.append(f"- {option['text']} — {option['votes']} ({share:.1f}%)")
        else:
            lines.append(f"- {option['text']}")
    lines.append("")
    if closed:
        lines.append("*Voting closed*")
    else:
        when = ""
        try:
            closes = datetime.strptime(poll.get("closes") or "", "%Y-%m-%dT%H:%M:%S.%f%z")
            when = closes.astimezone(timezone.utc).strftime(": %Y-%m-%d %H:%M UTC")
        except ValueError:
            pass
        lines.append(
            f"*Voting closes{when}. Reddit does not show a visitor the votes per "
            "option while a poll is open.*"
        )
    return "\n".join(lines)


def _poll_missed(post):
    """True if the post is a poll and nothing of the poll could be read.

    Reddit names the post's kind ("poll"), and the page holds an element for
    the poll. Either one says a poll is there; no option read from it says it
    was missed, which is what a change in Reddit's markup would look like.
    """
    is_poll = (post.get("post_type") or "").strip() == "poll" or post.get("poll") is not None
    return is_poll and not _poll_block(post.get("poll"))


def _post_body(post):
    """The post's body for the Markdown: its markers, its text, then its poll."""
    parts = _post_markers(post)
    text = (post.get("selftext") or "").strip()
    if text:
        parts.append(text)
    poll = _poll_block(post.get("poll"))
    if poll:
        parts.append(poll)
    elif _poll_missed(post):
        parts.append(NO_POLL_LABEL)
    return "\n\n".join(parts) if parts else NO_POST_TEXT_LABEL


def _thread_id(url):
    """The thread a Reddit address belongs to: the id after /comments/, or ""."""
    found = re.search(r"/comments/([a-z0-9]+)", urlparse(url or "").path, re.I)
    return found.group(1).lower() if found else ""


def _comment_in(url):
    """The comment an address is the page of, or "" for a thread's own address.

    A comment's page is /r/<sub>/comments/<thread>/comment/<comment>/ (older
    links carry the thread's title where "comment" stands). It shows that
    comment and the replies under it, not the thread.
    """
    found = re.search(
        r"/comments/[^/]+/[^/]+/([a-z0-9]+)/?$", urlparse(url or "").path, re.I
    )
    return found.group(1).lower() if found else ""


def _around(comments, wanted):
    """The names of the comments above `wanted`, and of those beside its branch.

    The page of one comment holds that comment, the replies under it and, where
    the address asks for context, the comments above it. A comment is beside
    the branch if it leads up to the post and is none of these. A chain that
    ends at a comment the page does not have says nothing about where it
    belongs, so it is in neither set.
    """
    parents = {
        c["name"].lower(): (c.get("parent_id") or "").lower()
        for c in comments if c.get("name")
    }
    under = {}
    for name, parent in parents.items():
        under.setdefault(parent, []).append(name)
    target = f"t1_{wanted}"
    # Without the comment itself, one that has no id may be the one meant.
    climbs = [parents[target]] if target in parents else [
        (c.get("parent_id") or "").lower() for c in comments if not c.get("name")
    ]
    above = set()
    for name in climbs:
        while name in parents and name not in above:
            above.add(name)
            name = parents[name]
    # From the post downwards, leaving out what hangs under the comment itself.
    waiting = [
        name for parent, names in under.items() if not parent.startswith("t1_")
        for name in names if name != "t1_deleted"
    ]
    beside = set()
    while waiting:
        name = waiting.pop()
        if name != target:
            if name not in above:
                beside.add(name)
            waiting += under.get(name, [])
    # A stand-in that stands inside no comment says nothing about its place. It
    # is beside the branch only if something else is.
    if beside and "t1_deleted" in parents:
        beside.add("t1_deleted")
    return above, beside


def _without(comments, names):
    """`comments` without the named ones, and without replies that have no id."""
    return [
        c for c in comments
        if (c.get("name") or c.get("parent_id") or "").lower() not in names
    ]


# to_md() writes a comment as "- **u/name** (score): " and carries on with its
# body on the same line. A body that opens with a list, a table, a quote or a
# code block has to open on a line of its own instead. Sharing the author's
# line, its first item, heading row, ">" or code fence is plain text to a
# Markdown reader, and what follows is then no list, table, quote or code
# either. The empty line in between is what lets a table, or a list that
# starts past 1, begin at all.
_OPENS_WITH_A_BLOCK = re.compile(r"(?:[*-] |\d+\. |\| |> |```)")


def _set_off(body):
    """`body`, moved below the author's line if it opens with a block."""
    return "\n\n" + body if _OPENS_WITH_A_BLOCK.match(body) else body


# --------------------------------------------------------------------------- #
# Tree assembly: flat depth-tagged list -> Reddit "listing" data structure
# --------------------------------------------------------------------------- #


def _seconds(stamp):
    """A time stamp from Reddit's page as the seconds its JSON gives, or None.

    The page writes "2018-07-25T17:13:36.845000+0000". A stamp without its
    offset says no one moment, so it counts as unreadable.
    """
    for layout in ("%Y-%m-%dT%H:%M:%S.%f%z", "%Y-%m-%dT%H:%M:%S%z"):
        try:
            return datetime.strptime(stamp or "", layout).timestamp()
        except ValueError:
            pass
    return None


def _build_listing(post, comments, url):
    """Turn the scraped dict into the exact shape ``to_md()`` expects.

    ``to_md()`` reads:
        data[0]["data"]["children"][0]["data"]      -> post fields
        data[1]["data"]["children"]                  -> comment node tree
    and each comment node is {"kind": "t1", "data": {... "replies": ...}}.
    Because the Playwright path expands stubs *before* extraction, the tree
    contains no "more" nodes, so ``render()`` never takes its HTTP path.
    """
    parsed = urlparse(url)
    # Fall back to URL-derived values so the markdown header is always sane even
    # if a particular attribute was missing from the DOM.
    path_parts = [p for p in parsed.path.split("/") if p]
    url_sub = ""
    url_id = ""
    if "r" in path_parts:
        i = path_parts.index("r")
        if i + 1 < len(path_parts):
            url_sub = path_parts[i + 1]
    if "comments" in path_parts:
        i = path_parts.index("comments")
        if i + 1 < len(path_parts):
            url_id = path_parts[i + 1]

    post_data = {
        "id": post.get("id") or url_id,
        "title": post.get("title") or "[untitled]",
        "author": post.get("author") or "[unknown]",
        "subreddit": post.get("subreddit") or url_sub,
        "score": post.get("score", 0),
        "num_comments": post.get("num_comments", 0),
        "selftext": _post_body(post),
        "permalink": parsed.path or f"/r/{url_sub}/comments/{url_id}/",
        "created_utc": _seconds(post.get("created")),
    }

    # Rebuild the parent/child tree purely from `parentid` (each shreddit comment
    # carries its parent's thingid, or the t3_ post for top-level). parentid is
    # authoritative and order-independent, so two passes -- build a name->node
    # index first, then attach -- resolve the tree regardless of the order
    # comments arrived in, including focused "continue this thread" pages merged
    # in later. We deliberately do NOT fall back to the DOM `depth` attribute:
    # after a deep-link merge each page's depths are page-relative (a focused
    # page re-roots its target comment at depth 0), so a depth heuristic would
    # misplace nodes. A comment whose parentid resolves to no captured comment
    # (a genuine orphan, or a t3_ top-level) becomes a root.
    nodes = []
    by_name = {}
    for c in comments:
        node = {
            "kind": "t1",
            "data": {
                "name": c.get("name", ""),
                "author": c.get("author", "[unknown]"),
                "score": c.get("score", 0),
                "body": _set_off(c.get("body", "")),
                "created": c.get("created", ""),
                "replies": "",
            },
        }
        nodes.append((node, c.get("parent_id", "")))
        if node["data"]["name"]:
            by_name[node["data"]["name"]] = node

    def add_child(parent_node, child_node):
        if not isinstance(parent_node["data"]["replies"], dict):
            parent_node["data"]["replies"] = {"data": {"children": []}}
        parent_node["data"]["replies"]["data"]["children"].append(child_node)

    roots = []
    for node, parent_id in nodes:
        parent_node = by_name.get(parent_id)  # None for t3_ post or an orphan
        if parent_node is not None:
            add_child(parent_node, node)
        else:
            roots.append(node)

    return [
        {"data": {"children": [{"data": post_data}]}},
        {"data": {"children": roots}},
    ]
