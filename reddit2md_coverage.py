"""What a scrape records as it runs, and the Coverage Notes written from it.

The first part is the record: why a scrape stopped short, which pages failed
and how, the lines of the processing log and the progress reports. The second
part turns that record into the notes that close a result, so that a gap in a
capture is never silent. Nothing here touches the browser.
"""

import asyncio
import re
import sys
from collections import Counter

import reddit2md_settings as settings
from reddit2md_listing import (
    NO_POLL_LABEL,
    NO_TEXT_LABEL,
    _POST_MEDIA,
    _comment_in,
    _plural,
    _poll_missed,
    _post_site,
)


# --------------------------------------------------------------------------- #
# Coverage reporting
# --------------------------------------------------------------------------- #

# A comment whose whole text is a notice that it is gone: Reddit's wording
# ("Comment deleted by user", "Comment removed by moderator", "Comment has been
# removed", "[ Removed by Reddit ]") or the bracketed [deleted] / [removed].
# The whole text, because a live comment may well contain those words.
_PLACEHOLDER_RE = re.compile(
    r"^(?:\[\s*(?:deleted|removed)(?:\s+by\s+[\w' ]{1,60})?\s*\]"
    r"|comment\s+(?:has\s+been\s+)?(?:deleted|removed)(?:\s+by\s+[\w' ]{1,60})?)"
    r"\.?$",
    re.I,
)


def _add_reason(state, reason):
    """Record a distinct incompleteness reason (deduped) on the run state."""
    reasons = state.setdefault("reasons", [])
    if reason not in reasons:
        reasons.append(reason)


def _budget_reason(state):
    """Canonical incompleteness reason for hitting the soft time budget.

    Identical from every call site so _add_reason dedups it to a single marker
    even when both the main-page loader and the deep-link loop trip it.
    """
    mr = state.get("max_runtime")
    reason = f"hit the {mr:.0f}s time budget" if mr else "hit the time budget"
    waited = state.get("waited") or 0
    if waited >= settings.QUEUE_WAIT_WORTH_REPORTING_S:
        reason += f", {waited:.0f}s of it spent waiting for another scrape to finish"
    return reason


def _log(line):
    """One line for the processing log (stderr; the server files it per call)."""
    print(line, file=sys.stderr, flush=True)


def _first_line(error):
    return str(error).strip().splitlines()[0][:200]


# A comment's own page that arrived with nothing on it.
_NOTHING_SHOWN = "Reddit shows nothing there"


def _failure_kind(message):
    """Short label for why a page failed, for tallying in the coverage note."""
    m = re.match(r"HTTP (\d{3}) ", message)
    if m:
        return f"HTTP {m.group(1)}"
    for needle, label in (
        ("bot-detection", "bot-detection block"),
        ("login wall", "login wall"),
        ("page load timed out", "page load timed out"),
        ("page navigation failed", "page navigation failed"),
        ("post content never rendered", "post content never rendered"),
        ("DOM extraction failed", "DOM extraction failed"),
        ("changed to another thread", "page left the thread"),
        ("does not show the comment", "its comment was not on the page"),
        ("shows nothing at this comment", _NOTHING_SHOWN),
        ("browser tab crashed", "browser tab crashed"),
        ("page stopped answering", "page stopped answering"),
        ("ran out of time on the page", "ran out of time"),
        ("browser error", "browser error"),
    ):
        if needle in message:
            return label
    return "other error"


# Causes that mean Reddit is declining to serve this address, as opposed to a
# page that was slow or broken. Pressing on after one of these is how a short
# block becomes a long one.
_REFUSALS = ("HTTP 429", "HTTP 403", "bot-detection block", "login wall")


def _loader_refusal(state):
    """'HTTP 429' if Reddit refused a request for more comments, else "".

    The loaders on a page fetch their comments with requests of their own. A
    refusal of one of those is the same answer as a refused page (5.4 in the
    design notes): stop asking.
    """
    answers = state.get("loader_failures") or {}
    for status in (429, 403):
        if answers.get(status):
            return f"HTTP {status}"
    return ""


def _loader_reasons(state):
    """Why comments may be missing although no page and no click failed.

    `loaders_stuck` counts the loaders that were clicked, never brought their
    comments and have no page to fall back on, `loaders_left` those that were
    not clicked, and `loaders_vanished` tells of failed requests after which no
    loader was left to show for it (see _judge_loaders).
    """
    reasons = []
    answers = state.get("loader_failures") or {}
    listed = ", ".join(f"HTTP {status} ×{n}" for status, n in sorted(answers.items()))
    if _loader_refusal(state):
        reasons.append(f"Reddit refused requests for more comments: {listed}")
    stuck, left = state.get("loaders_stuck", 0), state.get("loaders_left", 0)
    if left and state.get("expand_wide") is False:
        reasons.append(
            f"{left} 'load more comments' control(s) left unclicked, because "
            "expand_wide was not requested"
        )
    else:  # nothing on them told the scraper what they are
        stuck += left
    if stuck:
        reasons.append(
            f"{stuck} control(s) that load more comments never loaded them"
            + (f": {listed}" if listed and not _loader_refusal(state) else "")
        )
    elif state.get("loaders_vanished") and not _loader_refusal(state):
        reasons.append(f"requests for more comments failed: {listed}")
    if state.get("links_unread"):
        reasons.append(
            "the links to further pages could not be read on "
            f"{_plural(state['links_unread'], 'page')}"
        )
    return reasons


async def _report(state, message):
    """Tell the caller where the scrape has got to, if it asked to be told.

    Best-effort: a reporter that fails must never fail the scrape, and one that
    does not come back must not hold it up.
    """
    on_progress = state.get("on_progress")
    if on_progress is None:
        return
    try:
        await asyncio.wait_for(on_progress(message), settings.REPORT_LIMIT_S)
    except Exception:  # noqa: BLE001
        pass


def _is_placeholder(c):
    """True for a comment that only stands in for one that is gone.

    Reddit keeps a deleted or removed comment in the tree while replies hang
    off it, and leaves it out of the comment count it reports. Told by Reddit's
    flag or by the text. NOT by the author: an account that was deleted leaves
    "[deleted]" as the author of comments whose text is still there and still
    counted (47 of the 88 such comments on one old thread).
    """
    if c.get("deleted"):
        return True
    body = (c.get("body") or "").strip()
    return not body or bool(_PLACEHOLDER_RE.match(body))


def _listed(parts):
    """'a', 'a and b', 'a, b and c'."""
    parts = list(parts)
    if len(parts) < 2:
        return "".join(parts)
    return ", ".join(parts[:-1]) + " and " + parts[-1]


def _media_tally(counts):
    """'14 images and 3 GIFs' from {"image": 14, "gif": 3}; '' for nothing."""
    counts = counts or {}
    return _listed(
        _plural(counts[kind], word)
        for kind, word in (("image", "image"), ("gif", "GIF"), ("video", "video"))
        if counts.get(kind)
    )


def _media_note(post, comments):
    """One line naming what was marked instead of read, or None.

    The tool reads text. Pictures, clips and the page a link post points at are
    left as markers in the Markdown; this says how many, so a reader knows the
    thread held them without counting markers.
    """
    items = []
    kind = (post.get("post_type") or "").strip()
    if kind == "gallery":
        pages = len(post.get("gallery") or [])
        items.append(
            f"the post's gallery of {_plural(pages, 'image')}" if pages
            else "the post's gallery"
        )
    elif kind in _POST_MEDIA:
        items.append(f"the post's {'GIF' if kind == 'gif' else kind}")
    elif kind == "link" and post.get("content_href"):
        site = _post_site(post)
        items.append(
            f"the page the post links to ({site})" if site
            else "the page the post links to"
        )
    in_text = _media_tally(post.get("body_media"))
    if in_text:
        items.append(f"{in_text} in the post's text")
    total = Counter()
    for c in comments:
        for media_kind, n in (c.get("media") or {}).items():
            total[media_kind] += n
    in_comments = _media_tally(total)
    if in_comments:
        items.append(f"{in_comments} in comments")
    if not items:
        return None
    return (
        f"Marked but not read: {'; '.join(items)}. Each is marked where it "
        "appears, as [image](url), [gif](url), [video](url) or "
        "[link: site](url)."
    )


# How many pages the list of those not loaded names before it says "and N more".
MAX_LEFT_OUT_LISTED = 50


def _excerpt(text, limit=60):
    """The opening words of a comment, on one line."""
    line = " ".join((text or "").split())
    return line if len(line) <= limit else line[: limit - 1].rstrip() + "…"


def _left_out_note(comments, state):
    """The continuation pages that were queued and never read, with addresses.

    A scrape that runs out of time, is refused a page or loses one to an error
    says how many pages it left. A count is no use to someone who wants what is
    on them: this lists each page's address and whose comment it hangs under,
    so it can be opened, or handed back to the tool to scrape as a branch.
    """
    failed = list(state.get("deeplink_failed_urls") or [])
    unvisited = list(state.get("deeplink_unvisited_urls") or [])
    if not failed and not unvisited:
        return None
    by_name = {c.get("name"): c for c in comments if c.get("name")}

    def entry(url, why=""):
        parent = by_name.get("t1_" + _comment_in(url))
        under = (
            f" — under u/{parent.get('author')}: \"{_excerpt(parent.get('body'))}\""
            if parent else ""
        )
        return f"  - {url}{why}{under}"

    entries = [entry(url, f" (failed to load: {kind})") for url, kind in failed]
    entries += [entry(url) for url in unvisited]
    listed = entries[:MAX_LEFT_OUT_LISTED]
    if len(entries) > len(listed):
        listed.append(f"  - … and {len(entries) - len(listed)} more")
    return (
        f"Pages not loaded ({len(entries)}). Each is one comment's own page, "
        "holding the replies under it that are missing from this capture. Open "
        "one to read them, or give its address to this tool to scrape that "
        "branch:\n" + "\n".join(listed)
    )


def _append_coverage_note(notes, post, comments, state, expand_deep):
    """Report coverage: the completeness marker, then the pages left out."""
    _append_completeness(notes, post, comments, state, expand_deep)
    left_out = _left_out_note(comments, state)
    if left_out:
        notes.append(left_out)


def _append_completeness(notes, post, comments, state, expand_deep):
    """Report coverage in concise, technical terms for an LLM consumer.

    Completeness, not raw count, is the signal, because the count Reddit
    reports and the count captured rarely agree, in either direction. Reddit
    counts some comments that no page renders ("ghosts"), which leaves the
    capture short. It also leaves out deleted and removed comments, which are
    captured as placeholders while replies hang off them, and on an old thread
    that puts the capture ABOVE the reported count (267 of 231 on one). If every
    expansion control was exhausted the difference is Reddit-side; if a cap, a
    stalled stub, or a failed 'continue this thread' deep-link stopped expansion
    short, renderable comments may be missing.

    Always appends EXACTLY ONE completeness marker so it can be detected
    mechanically: "expansion incomplete (...)", "depth expansion not requested",
    or "all expansion controls exhausted" (the clean fully-expanded case). The
    informational lines ("Followed N ...", "Marked but not read: ...", the
    count of comments labelled [no text captured], a poll that could not be
    read), when present, are in addition to the marker, never instead of it.
    """
    reported = post.get("num_comments", 0) or 0
    scraped_n = len(comments)
    placeholder_n = sum(1 for c in comments if _is_placeholder(c))

    followed = state.get("deeplinks_followed", 0)
    if followed:
        notes.append(
            f"Followed {followed} 'continue this thread' deep-link(s) to recover "
            "nested replies."
        )

    gone = state.get("branches_gone", 0)
    if gone:
        pages = _plural(gone, "'continue this thread' page")
        notes.append(
            f"{pages} brought no replies: the comment was deleted or removed, "
            "and Reddit no longer shows any there."
        )

    asked_for = state.get("whole_thread")
    if asked_for:
        itself = [
            c for c in comments if (c.get("name") or "").lower() == f"t1_{asked_for}"
        ]
        about = "" if itself else " That comment is not among those captured."
        if any(map(_is_placeholder, itself)):
            about = " That comment was deleted or removed."
        notes.append(
            "The address is one comment's own page, but Reddit showed the thread "
            f"there, so the count is the thread's.{about}"
        )

    media = _media_note(post, comments)
    if media:
        notes.append(media)
    unread = sum(1 for c in comments if (c.get("body") or "") == NO_TEXT_LABEL)
    if unread:
        notes.append(
            f"{_plural(unread, 'comment')} had no text or media the scraper "
            f"could read and {'is' if unread == 1 else 'are'} labelled "
            f"{NO_TEXT_LABEL}: unread, which is not the same as removed."
        )
    if _poll_missed(post):
        notes.append(
            f"The post is a poll that the scraper could not read; it is labelled "
            f"{NO_POLL_LABEL}. Its options and votes are not in this capture."
        )

    # More captured than reported is normal on an old thread, and left
    # unexplained it invites a wrong explanation. Say what the surplus is.
    surplus = ""
    if reported and scraped_n > reported and placeholder_n:
        surplus = (
            f" ({placeholder_n} of the captured are placeholders for deleted "
            "or removed comments, which Reddit's count leaves out)"
        )

    # One comment's own page was scraped, not the thread: there is nothing to
    # set the count against, and the thread's total would only mislead (7
    # captured "of 994" reads as a thread that came back almost empty).
    branch = bool(state.get("branch"))
    counted = f"{scraped_n} comments captured of {reported} reported{surplus}"
    if branch:
        counted = (
            f"{scraped_n} comments captured from one branch of the thread (the "
            "comment at this address and the replies under it"
            + (f"; the whole thread reports {reported})" if reported else ")")
        )

    if "ran out of time" in (state.get("deeplink_failures") or {}):
        # The last page of the walk can be cut off by the hard stop without any
        # reason naming the budget, or the wait that took a part of it.
        _add_reason(state, _budget_reason(state))
    reasons = list(state.get("reasons", []))
    if reported and not scraped_n:
        reasons.append(f"no comment appeared, although Reddit reports {reported}")
    reasons += _loader_reasons(state)
    if state.get("deeplink_capped"):
        reasons.append(
            f"hit the {settings.MAX_DEEPLINK_FETCHES} 'continue this thread' deep-link cap"
        )
    failed = state.get("deeplink_failed", 0)
    if failed:
        kinds = state.get("deeplink_failures") or {}
        why = ", ".join(f"{kind} ×{n}" for kind, n in sorted(kinds.items()))
        reasons.append(
            f"{failed} 'continue this thread' deep-link page(s) failed to load"
            + (f": {why}" if why else "")
        )
    left = state.get("deeplink_unvisited", 0)
    if state.get("deeplink_refused"):
        reasons.append(
            "stopped following 'continue this thread' pages after that refusal"
            + (f", leaving {left} unvisited" if left else "")
        )
    elif left:
        reasons.append(f"{left} 'continue this thread' page(s) left unvisited")

    # Incomplete: something stopped expansion short -> real comments may be missing.
    if reasons:
        # What to do next depends on what stopped it. A run that ran out of time
        # starts from the beginning when repeated, and repeating a run that
        # Reddit refused pages to is how a temporary block becomes a longer one.
        kinds = state.get("deeplink_failures") or {}
        refused = _loader_refusal(state) or any(k in _REFUSALS for k in kinds)
        out_of_time = any("time budget" in r for r in reasons)
        if refused:
            advice = ("Reddit refused some pages, so do not re-run right away; "
                      "that can lengthen a block.")
        elif out_of_time:
            advice = ("A re-run starts from the beginning, so it is unlikely "
                      "to get further.")
        elif len(reasons) == 1 and "expand_wide was not requested" in reasons[0]:
            advice = "Re-run with full (or expand_wide) to load them."
        else:
            advice = "Re-running may recover them."
        notes.append(
            f"{counted}; expansion incomplete ({'; '.join(reasons)}). Renderable "
            f"comments may be missing. {advice}"
        )
        return

    # Past the incompleteness check the scrape settled cleanly. Emit exactly one
    # completeness marker UNCONDITIONALLY (no early return), so protocol-driven
    # validation can read completeness mechanically and never has to infer it
    # from the per-cycle log. Count phrasing adapts to whether Reddit's reported
    # count was available.
    tally = counted if branch or reported else f"{scraped_n} comments captured"
    gap = reported - scraped_n
    notable_gap = not branch and reported >= 10 and scraped_n < reported * 0.85

    # Depth not requested: 'continue this thread' deep-links were left unfollowed,
    # so full-depth coverage can't be claimed even if the top-level feed settled.
    if not expand_deep:
        if notable_gap:
            notes.append(
                f"{tally}; depth expansion not requested, so the {gap}-comment "
                "gap may include unfollowed 'continue this thread' deep-links and "
                "inline 'more replies' stubs. Re-run with depth expansion "
                "(full / expand_deep) for complete coverage."
            )
        else:
            notes.append(
                f"{tally}; depth expansion not requested (run with full / "
                "expand_deep to also follow 'continue this thread' deep-links)."
            )
        return

    # Fully-expanded run with no incompleteness reasons: every expansion control
    # was exhausted, so the capture is complete. When the gap is notable,
    # attribute it to Reddit-side ghosts.
    head = (
        f"{tally}; all expansion controls exhausted (no 'more replies', "
        "'load more', or 'continue this thread' deep-links remaining)."
    )
    if notable_gap:
        extra = (
            f"; includes {placeholder_n} deleted/removed placeholder comment(s)"
            if placeholder_n
            else ""
        )
        notes.append(
            f"{head} {gap}-comment gap possibly attributable to deleted/removed/"
            f"ghost comments not rendered by Reddit{extra}."
        )
    elif branch:
        notes.append(f"{head} Capture complete (this branch only).")
    else:
        notes.append(f"{head} Capture complete.")
