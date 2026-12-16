"""The pages a scrape did not get to are named, not just counted.

A big thread runs out of time with "continue this thread" pages still queued;
Reddit can refuse a page; one can simply fail. The coverage note said how many
were left. That is no help to someone who wants what is on them, so the notes
now list each page's address and whose comment it hangs under. A reader can open
one, or hand it back to the tool, which scrapes that one branch.

The walk is driven with stand-in pages here (no browser); the whole thing, in a
browser, is in test_fake_reddit.py.
"""

import asyncio
import time

import pytest

import reddit2md
import reddit2md_playwright as backend
import reddit2md_settings as settings
from reddit2md_playwright import PlaywrightFetcher, _append_coverage_note, _left_out_note

HOME = "https://www.reddit.com/r/python/comments/abc123"
MAIN = f"{HOME}/title/"


def link(cid, tracking=True):
    """A continuation link as it stands in a page, tracking and all."""
    return f"{HOME}/comment/{cid}/" + ("?force-legacy-sct=1" if tracking else "")


def clean(cid):
    return f"{HOME}/comment/{cid}/"


class LinksPage:
    def __init__(self, batches):
        self._batches = list(batches)

    async def evaluate(self, script, *args):
        found = self._batches.pop(0) if self._batches else {}
        if isinstance(found, list):
            found = {"cutoffs": found}
        return {"cutoffs": found.get("cutoffs", []), "shown": found.get("shown", []),
                "skipped": 0}

    async def wait_for_timeout(self, ms):
        return None


def walk(batches, fail=None, deadline=None, comments=None):
    """Run the walk; `fail` maps a comment id to the error its page raises."""
    fail = fail or {}
    fetcher = PlaywrightFetcher()
    opened = []

    async def fake_open_and_scrape(page, url, *args, **kwargs):
        cid = url.split("/comment/")[1].split("/")[0]
        opened.append(cid)
        if cid in fail:
            raise reddit2md.Reddit2MdError(fail[cid])
        return {"comments": []}

    fetcher._open_and_scrape = fake_open_and_scrape
    state = {"reasons": [], "deeplinks_followed": 0, "deeplink_failed": 0,
             "deeplink_capped": False, "deadline": deadline, "max_runtime": 210}
    asyncio.run(fetcher._follow_deeplinks(
        LinksPage(batches), MAIN, comments if comments is not None else [],
        True, True, 0, 0, state, 0))
    return opened, state


# --- what the walk remembers ------------------------------------------------- #

def test_a_walk_that_reads_every_page_leaves_nothing_to_list():
    opened, state = walk([[link("d1"), link("d2")]])
    assert opened == ["d1", "d2"]
    assert not state.get("deeplink_unvisited_urls") and not state.get("deeplink_failed_urls")


def test_out_of_time_every_page_still_queued_is_kept_in_the_order_it_was_due():
    past = time.monotonic() - 1
    opened, state = walk(
        [{"cutoffs": [link("d1"), link("d2")], "shown": [link("s1")]}], deadline=past)
    assert opened == []
    assert state["deeplink_unvisited"] == 3
    # Real cutoffs first, then threads Reddit shows in part: the order of the walk.
    assert state["deeplink_unvisited_urls"] == [clean("d1"), clean("d2"), clean("s1")]


def test_the_addresses_kept_are_without_reddits_tracking_and_without_repeats():
    past = time.monotonic() - 1
    _, state = walk([[link("d1"), link("d1", tracking=False), link("d2")]], deadline=past)
    assert state["deeplink_unvisited_urls"] == [clean("d1"), clean("d2")]


def test_after_a_refusal_the_refused_page_and_the_rest_are_both_kept():
    opened, state = walk([[link("d1"), link("d2"), link("d3")]],
                         fail={"d2": "HTTP 429 loading " + link("d2")})
    assert opened == ["d1", "d2"]
    assert state["deeplink_failed_urls"] == [(clean("d2"), "HTTP 429")]
    assert state["deeplink_unvisited_urls"] == [clean("d3")]


def test_a_page_that_merely_fails_is_kept_and_the_walk_goes_on():
    opened, state = walk([[link("d1"), link("d2"), link("d3")]],
                         fail={"d2": "page load timed out after 20s: " + link("d2")})
    assert opened == ["d1", "d2", "d3"]
    assert state["deeplink_failed_urls"] == [(clean("d2"), "page load timed out")]
    assert not state.get("deeplink_unvisited_urls")


def test_pages_beyond_the_cap_are_kept(monkeypatch):
    monkeypatch.setattr(settings, "MAX_DEEPLINK_FETCHES", 1)
    opened, state = walk([[link("d1"), link("d2"), link("d3")]])
    assert opened == ["d1"] and state["deeplink_capped"] is True
    assert state["deeplink_unvisited_urls"] == [clean("d2"), clean("d3")]


# --- how the list reads ------------------------------------------------------ #

COMMENTS = [
    {"name": "t1_d1", "author": "alice", "body": "Found the vegan!"},
    {"name": "t1_d2", "author": "[deleted]", "body": "Comment deleted by user"},
    {"name": "t1_d3", "author": "carol",
     "body": "A first line that runs on well past the sixty characters an excerpt is given\n\nand a second paragraph"},
]


def state_with(unvisited=(), failed=()):
    return {"reasons": ["hit the 210s time budget"], "deeplinks_followed": 4,
            "deeplink_failed": len(failed), "deeplink_capped": False,
            "deeplink_failures": {kind: 1 for _, kind in failed},
            "deeplink_unvisited": len(unvisited),
            "deeplink_unvisited_urls": list(unvisited),
            "deeplink_failed_urls": list(failed)}


def test_nothing_is_listed_when_nothing_was_left_out():
    assert _left_out_note(COMMENTS, {"reasons": []}) is None
    assert _left_out_note(COMMENTS, state_with()) is None


def test_each_page_is_listed_with_its_address_and_whose_comment_it_hangs_under():
    note = _left_out_note(COMMENTS, state_with([clean("d1"), clean("d3")]))
    head, first, second = note.split("\n")
    assert head == (
        "Pages not loaded (2). Each is one comment's own page, holding the replies "
        "under it that are missing from this capture. Open one to read them, or "
        "give its address to this tool to scrape that branch:")
    assert first == f'  - {clean("d1")} — under u/alice: "Found the vegan!"'
    assert second == (f'  - {clean("d3")} — under u/carol: "A first line that runs on '
                      'well past the sixty characters an…"')


def test_a_page_that_failed_says_why_and_comes_before_those_never_tried():
    note = _left_out_note(COMMENTS, state_with([clean("d1")], [(clean("d2"), "HTTP 429")]))
    lines = note.split("\n")
    assert lines[0].startswith("Pages not loaded (2).")
    assert lines[1] == (f'  - {clean("d2")} (failed to load: HTTP 429) — under '
                        'u/[deleted]: "Comment deleted by user"')
    assert lines[2].startswith(f'  - {clean("d1")} — under u/alice')


def test_a_page_whose_comment_was_not_captured_is_listed_by_address_alone():
    note = _left_out_note(COMMENTS, state_with([clean("unknown")]))
    assert note.split("\n")[1] == f'  - {clean("unknown")}'


def test_a_very_long_list_is_cut_and_says_how_many_it_left_off():
    many = [clean(f"c{i}") for i in range(backend.MAX_LEFT_OUT_LISTED + 23)]
    lines = _left_out_note([], state_with(many)).split("\n")
    assert lines[0].startswith(f"Pages not loaded ({len(many)}).")
    assert len(lines) == 1 + backend.MAX_LEFT_OUT_LISTED + 1
    assert lines[-1] == "  - … and 23 more"


MARKERS = ("all expansion controls exhausted", "expansion incomplete",
           "depth expansion not requested")


def test_the_list_follows_the_completeness_marker_and_is_not_mistaken_for_one():
    notes = []
    _append_coverage_note(notes, {"num_comments": 994}, COMMENTS,
                          state_with([clean("d1")], [(clean("d2"), "HTTP 429")]), True)
    marked = [n for n in notes if any(m in n for m in MARKERS)]
    assert len(marked) == 1 and "expansion incomplete" in marked[0]
    assert notes[-1].startswith("Pages not loaded (2).")
    assert notes[-2] == marked[0]


def test_in_the_markdown_the_list_is_a_list_under_its_note():
    notes = []
    _append_coverage_note(notes, {"num_comments": 994}, COMMENTS,
                          state_with([clean("d1"), clean("d3")]), True)
    md = reddit2md._append_notes("# T", notes)
    assert ("\n- Pages not loaded (2). Each is one comment's own page" in md)
    assert f'branch:\n  - {clean("d1")} — under u/alice: "Found the vegan!"\n  - {clean("d3")}' in md


def test_the_servers_closing_line_still_reads_the_marker():
    server = pytest.importorskip("server")
    notes = []
    _append_coverage_note(notes, {"num_comments": 994}, COMMENTS,
                          state_with([clean("d1")]), True)
    assert server._outcome(notes) == "3 comments captured of 994 reported, incomplete"
