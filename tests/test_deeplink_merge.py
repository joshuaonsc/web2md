"""'Continue this thread' pages: navigation pacing and the cross-page merge."""

import asyncio
import os
import subprocess
import sys
from pathlib import Path

import pytest

import reddit2md
import reddit2md_playwright
from reddit2md_playwright import PlaywrightFetcher, fetch_playwright_async

REPO = Path(__file__).resolve().parent.parent
MAIN = "https://www.reddit.com/r/python/comments/abc123/title/"
DEEP1 = "https://www.reddit.com/r/python/comments/abc123/comment/d1/"
DEEP2 = "https://www.reddit.com/r/python/comments/abc123/comment/d2/"


class FakePage:
    """Stands in for the Playwright page: _follow_deeplinks only asks it for
    the deep-links currently in the DOM and for timed pauses."""

    def __init__(self, link_batches):
        self._link_batches = list(link_batches)
        self.waits = []

    async def evaluate(self, script, *args):
        # The shape the page script returns: links worth a page load, and how
        # many hidden ones were left out.
        links = self._link_batches.pop(0) if self._link_batches else []
        return {"cutoffs": links, "shown": [], "skipped": 0}

    async def wait_for_timeout(self, ms):
        self.waits.append(ms)


def _walk(pages, comments, link_batches, delay=2.0, nav_delay=None):
    """Run _follow_deeplinks with canned per-URL scrapes; return what happened."""
    fetcher = PlaywrightFetcher()
    opened = []

    async def fake_open_and_scrape(page, url, deep, wide, delay, buffer, notes,
                                   state, light=False):
        opened.append({"url": url, "delay": delay, "light": light})
        return {"comments": pages[url]}

    fetcher._open_and_scrape = fake_open_and_scrape
    page = FakePage(link_batches)
    state = {"reasons": [], "deeplinks_followed": 0, "deeplink_failed": 0,
             "deeplink_capped": False, "deadline": None, "max_runtime": None}
    asyncio.run(fetcher._follow_deeplinks(
        page, MAIN, comments, True, True, delay, 1.0, state, nav_delay))
    return page, opened, state


def _named(tid, parent="t3_abc123", body="text"):
    return {"name": tid, "parent_id": parent, "author": "ann", "score": 1,
            "created": "2026-01-01T00:00:00Z", "body": body}


def _anon(body, parent="t1_a", author="bob", score=1,
          created="2026-01-01T00:00:00Z"):
    return {"name": "", "parent_id": parent, "author": author, "score": score,
            "created": created, "body": body}


# --- navigation pacing ----------------------------------------------------- #

TWO_PAGES = {DEEP1: [], DEEP2: []}


def test_nav_pause_follows_delay_by_default():
    page, opened, state = _walk(TWO_PAGES, [], [[DEEP1, DEEP2]], delay=2.0)
    assert page.waits == [2000, 2000]
    assert state["deeplinks_followed"] == 2


def test_nav_pause_can_be_set_apart_from_delay():
    page, opened, _ = _walk(TWO_PAGES, [], [[DEEP1, DEEP2]], delay=2.0,
                            nav_delay=0.5)
    assert page.waits == [500, 500]
    # The in-page pacing handed to each page load is untouched.
    assert [o["delay"] for o in opened] == [2.0, 2.0]
    assert all(o["light"] for o in opened)


def test_nav_pause_zero_means_no_pause():
    page, _, _ = _walk(TWO_PAGES, [], [[DEEP1, DEEP2]], delay=2.0, nav_delay=0)
    assert page.waits == []


def test_zero_delay_still_means_no_pause_when_unset():
    page, _, _ = _walk(TWO_PAGES, [], [[DEEP1, DEEP2]], delay=0)
    assert page.waits == []


def test_negative_nav_delay_is_treated_as_zero():
    page, _, _ = _walk(TWO_PAGES, [], [[DEEP1]], delay=2.0, nav_delay=-3)
    assert page.waits == []


# --- cross-page merge ------------------------------------------------------ #

def test_thingid_dedup_unchanged():
    comments = [_named("t1_a")]
    pages = {DEEP1: [_named("t1_a"), _named("t1_b", "t1_a"), _named("t1_b", "t1_a")]}
    _walk(pages, comments, [[DEEP1]])
    assert [c["name"] for c in comments] == ["t1_a", "t1_b"]


def test_idless_comment_seen_again_is_not_duplicated():
    comments = [_named("t1_a"), _anon("hello")]
    pages = {DEEP1: [_named("t1_a"), _anon("hello"), _anon("a new reply"),
                     _named("t1_b", "t1_a")]}
    _walk(pages, comments, [[DEEP1]])
    assert [c["body"] for c in comments if not c["name"]] == ["hello", "a new reply"]
    assert len(comments) == 4


def test_idless_comment_matched_despite_score_drift():
    comments = [_anon("hello", score=3)]
    _walk({DEEP1: [_anon("hello", score=7)]}, comments, [[DEEP1]])
    assert len(comments) == 1


@pytest.mark.parametrize("field", ["parent", "author", "created"])
def test_idless_comments_differing_anywhere_else_are_distinct(field):
    other = {"parent": "t1_z", "author": "carol", "created": "2026-02-02T00:00:00Z"}
    comments = [_anon("hello")]
    _walk({DEEP1: [_anon("hello", **{field: other[field]})]}, comments, [[DEEP1]])
    assert len(comments) == 2


def test_identical_idless_siblings_on_one_page_are_all_kept():
    # Two indistinguishable id-less comments on the same page are two comments.
    comments = []
    twins = [_anon("[deleted]", author="[deleted]", created=""),
             _anon("[deleted]", author="[deleted]", created="")]
    _walk({DEEP1: twins, DEEP2: list(twins)}, comments, [[DEEP1, DEEP2]])
    assert len(comments) == 2  # the second page re-shows them; nothing is added


def test_later_page_adds_only_the_extra_idless_copies():
    comments = [_anon("same")]
    _walk({DEEP1: [_anon("same"), _anon("same"), _anon("same")]}, comments,
          [[DEEP1]])
    assert len(comments) == 3


def test_merged_idless_comment_lands_under_its_parent():
    comments = [_named("t1_a")]
    _walk({DEEP1: [_named("t1_a"), _anon("orphan-proof reply")]}, comments,
          [[DEEP1]])
    listing = reddit2md_playwright._build_listing({"title": "T"}, comments, MAIN)
    (root,) = listing[1]["data"]["children"]
    (reply,) = root["data"]["replies"]["data"]["children"]
    assert reply["data"]["body"] == "orphan-proof reply"


# --- the setting reaches the backend from every entry point ---------------- #

def test_fetch_playwright_async_hands_nav_delay_to_the_fetcher():
    got = {}

    class Fake:
        async def fetch(self, url, deep, wide, delay, buffer, max_runtime,
                        nav_delay, on_progress):
            got.update(delay=delay, nav_delay=nav_delay)
            return ("data", [])

    asyncio.run(fetch_playwright_async(MAIN, fetcher=Fake(), nav_delay=0.5))
    assert got == {"delay": 2.0, "nav_delay": 0.5}
    asyncio.run(fetch_playwright_async(MAIN, fetcher=Fake()))
    assert got == {"delay": 2.0, "nav_delay": None}


def test_build_markdown_passes_nav_delay_through(monkeypatch):
    got = {}

    def fake_fetch_playwright(url, **kwargs):
        got.update(kwargs)
        return reddit2md_playwright._build_listing({"title": "T"}, [], url), []

    monkeypatch.setattr(reddit2md_playwright, "fetch_playwright",
                        fake_fetch_playwright)
    reddit2md.build_markdown(MAIN, nav_delay=0.25)
    assert got["nav_delay"] == 0.25 and got["delay"] == 2.0
    reddit2md.build_markdown(MAIN)
    assert got["nav_delay"] is None


def test_cli_nav_delay_defaults_to_unset(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["reddit2md.py", MAIN])
    assert reddit2md.parse_args().nav_delay is None
    monkeypatch.setattr(sys, "argv", ["reddit2md.py", MAIN, "--nav-delay", "0.5"])
    assert reddit2md.parse_args().nav_delay == 0.5


@pytest.mark.parametrize("value, expected", [
    (None, "None"), ("", "None"), ("0.5", "0.5"), ("0", "0.0"),
])
def test_server_reads_nav_delay_from_the_environment(value, expected):
    pytest.importorskip("mcp")
    env = {k: v for k, v in os.environ.items() if k != "REDDIT2MD_NAV_DELAY"}
    if value is not None:
        env["REDDIT2MD_NAV_DELAY"] = value
    proc = subprocess.run(
        [sys.executable, "-c", "import server; print(server._NAV_DELAY)"],
        cwd=REPO, env=env, capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == expected
