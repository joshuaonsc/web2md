"""The walk over "continue this thread" pages.

Past Reddit's depth cutoff a reply chain lives on a page of its own. This
module finds the links to those pages and visits them, cutoffs first, merging
what each one adds into the comments already read.
"""

import time
from collections import Counter
from urllib.parse import urlparse

import reddit2md_settings as settings
from reddit2md import Reddit2MdError
from reddit2md_coverage import (
    _NOTHING_SHOWN,
    _REFUSALS,
    _add_reason,
    _budget_reason,
    _failure_kind,
    _first_line,
    _is_placeholder,
    _loader_refusal,
    _log,
    _report,
)
from reddit2md_listing import _around, _comment_in, _without
from reddit2md_page_js import _DEEPLINKS_JS
from reddit2md_time import _ask


async def _continuation_links(page, state, scope=None):
    """(cutoffs, shown, hidden links skipped) for the current page.

    See _DEEPLINKS_JS for the two kinds and for `scope`. What the page says
    about loaders that never brought their comments goes into `state`. So does
    a page that cannot be asked: it gives no links, and a thread whose links
    were never read must not pass for one that has none.
    """
    if scope is None and state.get("whole_thread"):
        scope = {"whole": True}
    try:
        found = await _ask(page, state, _DEEPLINKS_JS, scope)
    except Exception as e:  # noqa: BLE001 - whatever went wrong, the walk goes on
        found = None
        _log(f"[deeplink] could not read the links on a page: {_first_line(e)}")
    if not isinstance(found, dict):
        state["links_unread"] = state.get("links_unread", 0) + 1
        return [], [], 0
    _judge_loaders(found, state)
    return (
        list(found.get("cutoffs") or []),
        list(found.get("shown") or []),
        int(found.get("skipped") or 0),
    )


def _judge_loaders(found, state):
    """Keep what a page says about loaders that did not bring their comments."""
    for kind in ("stuck", "left"):
        key = f"loaders_{kind}"
        state[key] = state.get(key, 0) + int(found.get(kind) or 0)
    # A request that failed on an earlier page was judged there: its loader was
    # still to be seen, and its comments may have come from a page of their own.
    failed = sum((state.get("loader_failures") or {}).values())
    if failed > state.get("failures_judged", 0) and not found.get("loaders"):
        state["loaders_vanished"] = True
    state["failures_judged"] = failed


def _anon_key(c):
    """Stand-in identity for a comment that was scraped without a thingid.

    The thingid is the merge key. Without one, the same comment met again on a
    "continue this thread" page can only be recognised by where it sits and what
    it says. Score is left out: it drifts between page loads.
    """
    return (
        c.get("parent_id") or "",
        c.get("author") or "",
        c.get("created") or "",
        c.get("body") or "",
    )


def _inside(links, state):
    """The links a scrape of one branch has a use for; all of them otherwise."""
    outside = state.get("outside") or ()
    return [link for link in links if f"t1_{_comment_in(link)}" not in outside]


def _is_gone(name, comments):
    """Whether the comment was captured as one that was deleted or removed."""
    return any(c.get("name") == name and _is_placeholder(c) for c in comments)


def _came_without_replies(found, focus):
    """Whether a page shows the whole thread and no reply to the comment it is for.

    A reply that Reddit only keeps a place for ("t1_deleted-…", see _EXTRACT_JS)
    is none.
    """
    focus = focus.lower()
    return bool(_around(found, focus[len("t1_"):])[1]) and not any(
        (c.get("parent_id") or "").lower() == focus
        and not (c.get("name") or "").startswith("t1_deleted-")
        for c in found
    )


class ContinuationWalk:
    """The part of PlaywrightFetcher that follows continuation pages.

    It opens each page through ``_open_and_scrape``, which the class it is
    mixed into provides, together with ``_page_broken`` and ``_fresh_page``:
    whether the tab in use has crashed or hangs, and a new one in its place.
    """

    async def _links_on(self, page, state, scope=None):
        """_continuation_links, noting a tab that could not be asked."""
        unread = state.get("links_unread", 0)
        found = await _continuation_links(page, state, scope)
        if state.get("links_unread", 0) > unread:
            self._page_broken = True
        return found

    async def _follow_deeplinks(
        self, page, main_url, comments, deep, wide, delay, buffer, state,
        nav_delay=None,
    ):
        """Breadth-first walk the "continue this thread" permalink pages.

        `comments` is mutated in place: every newly-seen comment (deduped by
        thingid, or by content when it has none) is appended, so the caller can
        build one tree from the whole set. A focused page is discovered, visited
        once, and may itself reveal further deep-links (deeper cutoffs), which
        are enqueued. Bounded by MAX_DEEPLINK_FETCHES and a visited set so
        mega-threads can't run away. Progress and any incompleteness are
        recorded in `state`; per-page failures degrade to a skip rather than
        aborting the whole scrape.

        `nav_delay` is the pause before each navigation. It defaults to `delay`
        but is a separate setting: these pages take the light settle, so the
        pause is the only pacing between one page load and the next, whereas
        `delay` otherwise paces expansion clicks within a page.
        """
        nav_pause_ms = int(
            max(0.0, delay if nav_delay is None else nav_delay) * 1000
        )
        seen = {c.get("name") for c in comments if c.get("name")}
        # Counted, not set-tested: one page can hold several identical id-less
        # comments, so a later page adds only the copies beyond what an earlier
        # page already supplied.
        anon_seen = Counter(_anon_key(c) for c in comments if not c.get("name"))
        # The page already open is not asked for again. If it was one comment's
        # and showed the whole thread, the link under that comment is still to
        # be tried: it can lead to the comment's page after all.
        visited = set() if state.get("whole_thread") else {urlparse(main_url).path}
        # Two queues, cutoffs first: see _DEEPLINKS_JS for why they differ.
        cutoffs, shown, skipped = await self._links_on(page, state)
        first, later = _inside(cutoffs, state), _inside(shown, state)
        _log(
            f"[deeplink] main page: {len(first)} cutoff page(s) and "
            f"{len(later)} partly shown thread(s) to load"
            + (f"; skipped {skipped} hidden link(s) to replies already loaded"
               if skipped else "")
        )

        home = urlparse(main_url)

        def address(path):
            """A continuation page's address without the tracking Reddit adds."""
            return f"{home.scheme}://{home.netloc}{path}"

        def unvisited():
            """How many queued pages were never asked for; their addresses are
            kept, in the order they would have been loaded."""
            left = []
            for queued_link in first + later:
                queued_path = urlparse(queued_link).path
                if queued_path not in visited and address(queued_path) not in left:
                    left.append(address(queued_path))
            state["deeplink_unvisited_urls"] = left
            return len(left)

        deadline = state.get("deadline")
        sink = []  # absorbs per-page soft notes so they don't spam the output
        while (first or later) and state["deeplinks_followed"] < settings.MAX_DEEPLINK_FETCHES:
            queue = first or later
            if urlparse(queue[0]).path in visited:
                queue.pop(0)
                continue
            # The pause before a page is part of its cost: a page whose pause
            # would already use up the budget is not begun.
            if deadline and time.monotonic() + nav_pause_ms / 1000 > deadline:
                _add_reason(state, _budget_reason(state))
                state["deeplink_unvisited"] = unvisited()
                return
            refusal = _loader_refusal(state)
            if refusal:
                # A loader's request was refused. That is Reddit declining to
                # serve this address as much as a refused page is.
                state["deeplink_refused"] = refusal
                state["deeplink_unvisited"] = unvisited()
                _log(
                    f"[deeplink] stopping: Reddit refused a request for more "
                    f"comments ({refusal}); {state['deeplink_unvisited']} "
                    f"queued page(s) left unvisited"
                )
                return
            if nav_pause_ms:
                # Pace navigations to stay under client-side bot detection.
                try:
                    await page.wait_for_timeout(nav_pause_ms)
                except Exception:  # noqa: BLE001 - the tab went, or the browser
                    self._page_broken = True
            if self._page_broken:
                # The rest of the pages are none the worse for one tab.
                fresh = await self._fresh_page(state)
                if fresh is None:
                    _add_reason(state, "the browser tab failed and was not replaced")
                    state["deeplink_unvisited"] = unvisited()
                    return
                page = fresh
            link = queue.pop(0)
            path = urlparse(link).path
            visited.add(path)
            state["deeplinks_followed"] += 1
            number = state["deeplinks_followed"]
            await _report(
                state,
                f"loading 'continue this thread' page {number} "
                f"({len(comments)} comments so far)",
            )
            # What earlier pages delivered, and the comment this page is rooted
            # at: on this page only what hangs off new comments is expanded or
            # queued (see _EXPAND_JS and _DEEPLINKS_JS).
            scope = {
                "known": sorted(seen),
                "focus": "t1_" + path.rstrip("/").rsplit("/", 1)[-1],
            }
            state["expand_scope"] = scope
            began = time.monotonic()
            try:
                scraped = await self._open_and_scrape(
                    page, link, deep, wide, delay, buffer, sink, state, light=True
                )
            except Reddit2MdError as e:
                # One page failing must not sink the scrape, but it must not
                # pass unrecorded either: why it failed is what tells a slow
                # page from Reddit refusing to serve this address.
                kind = _failure_kind(str(e))
                if kind == _NOTHING_SHOWN and _is_gone(scope["focus"], comments):
                    # The comment is gone and so is everything under it. There
                    # is nothing left to load, now or in a re-run. The same
                    # page for a comment that still has its words is a failure.
                    state["branches_gone"] = state.get("branches_gone", 0) + 1
                    _log(f"[deeplink] page {number}: {path} is empty, for a "
                         f"deleted or removed comment")
                    continue
                state["deeplink_failed"] += 1
                state.setdefault("deeplink_failures", Counter())[kind] += 1
                state.setdefault("deeplink_failed_urls", []).append(
                    (address(path), kind)
                )
                _log(
                    f"[deeplink] page {number}: {path} FAILED after "
                    f"{time.monotonic() - began:.1f}s: {_first_line(e)}"
                )
                if kind in _REFUSALS:
                    # Reddit is declining to serve this address. Asking for
                    # the remaining pages one after another would only add to
                    # whatever tripped it, so the walk ends here.
                    state["deeplink_refused"] = kind
                    state["deeplink_unvisited"] = unvisited()
                    _log(
                        f"[deeplink] stopping: Reddit refused page {number} "
                        f"({kind}); {state['deeplink_unvisited']} queued "
                        f"page(s) left unvisited"
                    )
                    return
                continue
            finally:
                state.pop("expand_scope", None)
            had = len(comments)
            page_anon = Counter()
            found = scraped.get("comments", [])
            if _is_gone(scope["focus"], comments) and _came_without_replies(
                found, scope["focus"]
            ):
                state["branches_gone"] = state.get("branches_gone", 0) + 1
            if state.get("branch"):
                above, beside = _around(found, state["branch"])
                found = _without(found, above | beside)
                state["outside"] = state.get("outside", set()) | above | beside
            for c in found:
                tid = c.get("name")
                if tid:
                    if tid in seen:
                        continue
                    seen.add(tid)
                else:
                    anon = _anon_key(c)
                    page_anon[anon] += 1
                    if page_anon[anon] <= anon_seen[anon]:
                        continue
                    anon_seen[anon] = page_anon[anon]
                comments.append(c)
            # A focused page can have its own deeper cutoffs -> enqueue them.
            more_cutoffs, more_shown, _ = await self._links_on(page, state, scope)
            queued = {urlparse(q).path for q in first + later}
            added = 0
            for links, queue in ((more_cutoffs, first), (more_shown, later)):
                for nxt in _inside(links, state):
                    nxt_path = urlparse(nxt).path
                    if nxt_path not in visited and nxt_path not in queued:
                        queue.append(nxt)
                        queued.add(nxt_path)
                        added += 1
            _log(
                f"[deeplink] page {number}: {path} added {len(comments) - had} "
                f"comment(s), queued {added} further page(s) "
                f"({time.monotonic() - began:.1f}s)"
            )

        if (first or later) and state["deeplinks_followed"] >= settings.MAX_DEEPLINK_FETCHES:
            state["deeplink_capped"] = True
            unvisited()
