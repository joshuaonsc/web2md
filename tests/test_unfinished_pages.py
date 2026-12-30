"""A result may say "all expansion controls exhausted" only if every page it was
read from had finished. Each test here is a way a page can fall short without
any page or click failing, run for real in headless Chromium against the fake
Reddit of test_fake_reddit.py (nothing leaves the machine).
"""

import pytest

import reddit2md
import reddit2md_continuation as continuation
import reddit2md_settings as settings
from reddit2md_playwright import _append_coverage_note, _failure_kind
from test_fake_reddit import BASE, comment, loader, page, scrape, site

COMPLETE = "all expansion controls exhausted"
TITLE = f"{BASE}/title/"
FEED = "/svc/shreddit/more-comments/test/t3_p1"
GONE = ("1 'continue this thread' page brought no replies: the comment was deleted "
        "or removed, and Reddit no longer shows any there.")

# A loader the way Reddit's own works: it asks for its comments, and stays where
# it is if they are not sent.
ASKS = """
<script>
document.addEventListener("click", async (ev) => {
  const box = ev.target.closest("faceplate-partial[data-asks]");
  if (!box || box.dataset.asked) return;
  box.dataset.asked = "1";
  const answer = await fetch(box.getAttribute("src"), { method: "POST" });
  if (!answer.ok) { if (box.dataset.asks === "leaves") box.remove(); return; }
  const c = document.createElement("shreddit-comment");
  c.setAttribute("thingid", "t1_fed"); c.setAttribute("parentid", "t3_p1");
  c.setAttribute("depth", "0"); c.setAttribute("author", "fed"); c.setAttribute("score", "1");
  c.innerHTML = '<div slot="comment"><div class="md"><p>came with the feed</p></div></div>';
  box.replaceWith(c);
});
</script>
"""


def feed_loader(after_failure="stays"):
    return (f'<faceplate-partial loading="action" data-asks="{after_failure}" src="{FEED}">'
            "<button>View more comments</button></faceplate-partial>" + ASKS)


def with_feed(pages, **kwargs):
    pages = dict(pages)
    pages[TITLE] = pages[TITLE].replace("</body>", feed_loader(**kwargs) + "</body>")
    return pages


def notes_of(md):
    return md.split("## Coverage Notes")[1]


def test_a_feed_that_loads_leaves_a_complete_result():
    md, log, requested = scrape({**with_feed(site()), FEED: "ok"})
    assert "came with the feed" in md
    assert COMPLETE in md and "expansion incomplete" not in md


def test_a_dead_loader_for_top_level_comments_makes_the_result_incomplete():
    # It hangs under no comment, so there is no page to fall back on.
    md, log, requested = scrape(with_feed(site()), status={FEED: 503})
    assert COMPLETE not in md
    assert ("expansion incomplete (1 control(s) that load more comments never "
            "loaded them: HTTP 503 ×1)") in notes_of(md)
    assert md.count("- **u/") == 11  # what did load is all there


def test_a_failed_request_is_told_even_if_its_loader_is_gone():
    md, log, requested = scrape(with_feed(site(), after_failure="leaves"),
                                status={FEED: 500})
    assert COMPLETE not in md
    assert "expansion incomplete (requests for more comments failed: HTTP 500 ×1)" in md
    assert "[load] 1 request(s) for more comments failed" in log


@pytest.mark.parametrize("status", [429, 403])
def test_a_refused_loader_ends_the_scrape_like_a_refused_page(status):
    md, log, requested = scrape(with_feed(site()), status={FEED: status})
    # The two cutoffs of this thread are not asked for after the refusal.
    assert requested == [TITLE]
    assert (f"Reddit refused requests for more comments: HTTP {status} ×1; "
            "1 control(s) that load more comments never loaded them; stopped "
            "following 'continue this thread' pages after that refusal, leaving "
            "1 unvisited") in notes_of(md)
    assert "do not re-run right away" in md
    assert f"  - https://www.reddit.com{BASE}/comment/c/" in notes_of(md)
    assert COMPLETE not in md


def test_a_dead_loader_under_a_pages_own_comment_makes_the_result_incomplete():
    # Its fallback would be the page already open.
    dead = ('<div><faceplate-partial loading="action" data-dead '
            f'src="{FEED}"><button>3 more replies</button></faceplate-partial></div>')
    pages = site()
    pages[f"{BASE}/comment/c2/"] = page(
        comment("c2", "t1_c1", 0, comment("c3", "t1_c2", 1, replies_link=None), dead))
    md, log, requested = scrape(pages)
    assert requested == [TITLE, f"{BASE}/comment/c/", f"{BASE}/comment/c2/"]
    assert "1 control(s) that load more comments never loaded them" in md
    assert COMPLETE not in md


def test_the_rest_of_the_thread_is_not_missing_from_a_comments_own_page():
    # A loader for other top-level comments there is not part of the branch.
    pages = site()
    path = f"{BASE}/comment/c/"
    pages[path] = pages[path].replace("</body>", feed_loader() + "</body>")
    md, log, requested = scrape(pages, status={FEED: 503},
                                start=f"https://www.reddit.com{path}")
    assert "never loaded them" not in md


def test_controls_left_alone_on_request_are_not_called_exhausted():
    md, log, requested = scrape({**with_feed(site()), FEED: "ok"}, wide=False)
    assert "came with the feed" not in md
    assert ("expansion incomplete (1 'load more comments' control(s) left "
            "unclicked, because expand_wide was not requested)") in md
    assert "Re-run with full (or expand_wide) to load them." in md
    assert COMPLETE not in md


def test_only_controls_nobody_clicked_are_called_unclicked():
    # "more replies" is depth, which was asked for: it was clicked and failed.
    dead = ('<div><faceplate-partial loading="action" data-dead '
            f'src="{FEED}"><button>3 more replies</button></faceplate-partial></div>')
    path = f"{BASE}/comment/c2/"
    md, log, requested = scrape(
        {path: page(comment("c2", "t1_c1", 0, dead))}, wide=False,
        start=f"https://www.reddit.com{path}")
    assert "1 control(s) that load more comments never loaded them" in md
    assert "left unclicked" not in md


def test_a_dead_loader_is_told_without_the_deep_walk_too():
    md, log, requested = scrape(with_feed(site()), status={FEED: 503}, deep=False)
    assert requested == [TITLE]
    assert ("expansion incomplete (1 control(s) that load more comments never "
            "loaded them: HTTP 503 ×1)") in md
    md, log, requested = scrape({**with_feed(site()), FEED: "ok"}, deep=False)
    assert "depth expansion not requested" in md and "expansion incomplete" not in md


def test_a_failed_request_is_made_good_by_the_page_that_has_the_replies():
    # The loader under c fails, and c's own page then delivers everything.
    asks = ('<div><faceplate-partial loading="action" data-asks="stays" '
            f'src="{FEED}"><button>2 more replies</button></faceplate-partial></div>')
    pages = {
        TITLE: page(comment("c", "t3_p1", 0, asks, replies_link=None), ASKS, count=2),
        f"{BASE}/comment/c/": page(comment("c", "t3_p1", 0, comment(
            "c1", "t1_c", 1, replies_link=None), replies_link=None), count=2),
    }
    md, log, requested = scrape(pages, status={FEED: 503})
    assert "body of c1" in md and "[load] 1 request(s) for more comments failed" in log
    assert COMPLETE in md and "expansion incomplete" not in md


def test_a_comment_addressed_behind_the_title_has_its_own_page_to_fall_back_on():
    dead = ('<div><faceplate-partial loading="action" data-dead '
            f'src="{FEED}"><button>1 more reply</button></faceplate-partial></div>')
    own = f"{BASE}/comment/c/"
    pages = {
        f"{TITLE}c/": page(comment("c", "t3_p1", 0, dead, replies_link=None)),
        own: page(comment("c", "t3_p1", 0, comment("c1", "t1_c", 1, replies_link=None),
                          replies_link=None)),
    }
    md, log, requested = scrape(pages, start=f"https://www.reddit.com{TITLE}c/")
    assert requested == [f"{TITLE}c/", own]
    assert "body of c1" in md and COMPLETE in md


def test_a_page_that_changes_its_own_address_is_still_judged_as_the_one_opened():
    renamed = f'<script>history.replaceState(null, "", "{TITLE}")</script>'
    dead = ('<div><faceplate-partial loading="action" data-dead '
            f'src="{FEED}"><button>3 more replies</button></faceplate-partial></div>')
    pages = site()
    path = f"{BASE}/comment/c2/"
    pages[path] = page(comment("c2", "t1_c1", 0, dead), renamed)
    assert COMPLETE not in scrape(pages)[0]
    # A loader for the rest of the thread is still not part of the branch.
    pages[path] = page(comment("c2", "t1_c1", 0, replies_link=None), renamed, feed_loader())
    assert "never loaded them" not in scrape(pages, status={FEED: 503})[0]


def test_links_that_cannot_be_read_are_not_taken_for_no_links(monkeypatch):
    monkeypatch.setattr(continuation, "_DEEPLINKS_JS", "() => { throw new Error('gone') }")
    md, log, requested = scrape(site())
    assert requested == [TITLE]
    assert ("expansion incomplete (the links to further pages could not be read "
            "on 1 page)") in md
    assert "[deeplink] could not read the links on a page:" in log


# --- pages without the comments they should show ------------------------------ #

@pytest.fixture
def short_waits(monkeypatch):
    monkeypatch.setattr(settings, "COMMENT_WAIT_TIMEOUT_MS", 1500)
    monkeypatch.setattr(settings, "LIGHT_COMMENT_WAIT_MS", 800)


def test_a_thread_that_shows_none_of_its_comments_is_incomplete(short_waits):
    md, log, requested = scrape({TITLE: page(count=500)})
    assert ("0 comments captured of 500 reported; expansion incomplete (no comment "
            "appeared, although Reddit reports 500)") in md
    assert "thread may have none" not in md
    assert "First paragraph." in md  # the post is still worth having


def test_a_thread_without_comments_is_complete(short_waits):
    md, log, requested = scrape({TITLE: page(count=0)})
    assert "no comments rendered (thread may have none)" in md
    assert COMPLETE in md


@pytest.mark.parametrize("shown", [
    "", comment("stranger", "t3_p1", 0, replies_link=None),
], ids=["no comment", "another comment"])
def test_a_continuation_page_without_its_own_comment_counts_as_not_loaded(short_waits, shown):
    pages = site()
    pages[f"{BASE}/comment/c/"] = page(shown)
    md, log, requested = scrape(pages)
    assert "body of stranger" not in md
    assert (f"  - https://www.reddit.com{BASE}/comment/c/ (failed to load: its "
            "comment was not on the page)") in notes_of(md)
    assert COMPLETE not in md


def test_a_page_with_the_replies_but_not_the_comment_is_a_good_one(short_waits):
    pages = site()
    pages[f"{BASE}/comment/c/"] = page(comment("c1", "t1_c", 1, replies_link=None))
    md, log, requested = scrape(pages)
    assert "body of c1" in md and COMPLETE in md


def test_a_page_whose_comments_carry_no_ids_is_not_refused(short_waits):
    # Nothing on it says whose page it is, so nothing says it is another's.
    pages = site()
    pages[f"{BASE}/comment/c/"] = page(
        comment("c1", "t1_c", 1, replies_link=None)
        .replace(' thingid="t1_c1"', "").replace(' parentid="t1_c"', ""))
    md, log, requested = scrape(pages)
    assert "body of c1" in md and "failed to load" not in md


def test_a_dead_loader_has_no_page_to_fall_back_on_in_a_profile_thread():
    dead = ('<div><faceplate-partial loading="action" data-dead '
            f'src="{FEED}"><button>3 more replies</button></faceplate-partial></div>')
    path = "/user/someone/comments/p1/title/"
    md, log, requested = scrape(
        {path: page(comment("c", "t3_p1", 0, dead, replies_link=None))},
        start=f"https://www.reddit.com{path}")
    assert requested == [path]
    assert "1 control(s) that load more comments never loaded them" in md


def test_nothing_more_is_asked_for_on_a_page_after_a_refusal():
    # The second loader comes into view only after the first was refused.
    second = feed_loader().split("<script>")[0].replace(FEED, FEED + "/b")
    late = ("<script>setTimeout(() => document.body.insertAdjacentHTML('beforeend', "
            f"`{second}`), 1500)</script>")
    pages = {TITLE: page(comment("a", "t3_p1", 0, replies_link=None), feed_loader(), late)}
    asked = []
    md, log, requested = scrape(pages, status={FEED: 429, FEED + "/b": 429}, asked=asked)
    assert asked == [FEED]
    assert "not asking for any more" in log


def feed_of(cid):
    """The element that holds the comments on a comment's own page."""
    return f'<shreddit-comment-tree thingid="t1_{cid}"></shreddit-comment-tree>'


def without_words(pages, cid, words):
    """The thread with one comment's words replaced by Reddit's own for a gone one."""
    return {**pages, TITLE: pages[TITLE].replace(f"<p>body of {cid}</p>", f"<p>{words}</p>")}


@pytest.mark.parametrize("words", [
    "Comment removed by moderator", "Comment deleted by user",
])
def test_the_empty_page_of_a_removed_comment_leaves_the_result_complete(short_waits, words):
    # As on a live thread: "1 more reply" under a removed comment, whose own
    # page arrives with its feed and nothing in it. No re-run can fill it.
    pages = without_words(site(), "c", words)
    pages[f"{BASE}/comment/c/"] = page(feed_of("c"))
    md, log, requested = scrape(pages)
    assert COMPLETE in md and "Pages not loaded" not in md
    assert GONE in notes_of(md)
    assert "is empty, for a deleted or removed comment" in log


@pytest.mark.parametrize("why, gone, shown", [
    ("the comment still has its words", False, feed_of("c")),
    ("no feed for it arrived", True, ""),
    ("the feed is another comment's", True, feed_of("zzz")),
    ("other comments are shown", True,
     feed_of("c") + comment("stranger", "t3_p1", 0, replies_link=None)),
])
def test_any_other_page_without_its_comment_still_counts_as_not_loaded(
        short_waits, why, gone, shown):
    pages = without_words(site(), "c", "Comment removed by moderator") if gone else site()
    pages[f"{BASE}/comment/c/"] = page(shown)
    md, log, requested = scrape(pages)
    assert COMPLETE not in md, why
    assert f"  - https://www.reddit.com{BASE}/comment/c/ (failed to load: " in notes_of(md)


def test_the_address_of_a_removed_comment_says_that_nothing_is_shown_there(short_waits):
    with pytest.raises(reddit2md.Reddit2MdError) as failure:
        scrape({f"{BASE}/comment/zzz/": page(feed_of("zzz"))},
               start=f"https://www.reddit.com{BASE}/comment/zzz/")
    assert "Reddit shows nothing at this comment's own page" in str(failure.value)
    assert failure.value.kind == "not_found"


def test_an_address_whose_comment_is_gone_fails_instead_of_giving_others():
    # What is on the page hangs on a comment that is not, so it cannot be placed.
    with pytest.raises(reddit2md.Reddit2MdError) as failure:
        scrape({f"{BASE}/comment/zzz/": page(comment("q", "t1_zz", 0, replies_link=None))},
               start=f"https://www.reddit.com{BASE}/comment/zzz/")
    assert "the page does not show the comment it is for (it shows 1 other comment(s))" in str(
        failure.value)
    assert _failure_kind(str(failure.value)) == "its comment was not on the page"
    assert failure.value.kind == "not_found"


def test_a_page_in_markup_the_scraper_cannot_read_is_not_complete(short_waits):
    unread = ('<!doctype html><html><body><div data-testid="post-container"><h1>A title</h1>'
              '</div><div data-testid="comment"><p>words</p></div></body></html>')
    md, log, requested = scrape({TITLE: unread})
    assert "expansion incomplete (the post could not be read from the page)" in md
    assert COMPLETE not in md


def test_every_new_reason_still_gives_exactly_one_marker():
    state = {"reasons": [], "loaders_stuck": 1, "loaders_left": 1, "links_unread": 1,
             "expand_wide": True,
             "loader_failures": {503: 2}}
    notes = []
    _append_coverage_note(notes, {"num_comments": 9}, [], state, True)
    (marker,) = [n for n in notes if "expansion incomplete" in n]
    assert COMPLETE not in marker
    for reason in ("no comment appeared, although Reddit reports 9",
                   "2 control(s) that load more comments never loaded them: HTTP 503 ×2",
                   "the links to further pages could not be read on 1 page"):
        assert reason in marker


# --- a comment's own page that shows the whole thread -------------------------- #

OWN = f"{BASE}/comment/c/"
AT_C = f"https://www.reddit.com{OWN}"
THREAD_THERE = ("- The address is one comment's own page, but Reddit showed the thread "
                "there, so the count is the thread's.")


def removed(html, *names):
    for name in names:
        assert f"<p>body of {name}</p>" in html
        html = html.replace(f"<p>body of {name}</p>", "<p>Comment removed by moderator</p>")
    return html


def lone(name, parent, depth=0, *inside):
    return comment(name, parent, depth, *inside, replies_link=None)


def dead_loader():
    return ('<div><faceplate-partial loading="action" data-dead '
            f'src="{FEED}"><button>3 more replies</button></faceplate-partial></div>')


@pytest.fixture(scope="module")
def whole_thread_run():
    # Reddit shows the whole thread at the address of a removed comment.
    return scrape({OWN: removed(site()[TITLE], "c")}, start=AT_C)


def test_a_whole_thread_at_a_comments_address_is_not_called_a_branch(whole_thread_run):
    md, log, requested = whole_thread_run
    for body in ("body of a", "body of b", "body of d", "loaded e1", "body of f"):
        assert body in md
    assert "one branch of the thread" not in md and "this branch only" not in md
    assert f"{THREAD_THERE} That comment was deleted or removed.\n" in notes_of(md)


def test_a_whole_thread_at_a_comments_address_is_counted_as_a_thread(whole_thread_run):
    md, log, requested = whole_thread_run
    assert "8 comments captured of 12 reported" in notes_of(md)
    assert "4-comment gap" in notes_of(md)


def test_the_link_under_the_removed_comment_itself_is_tried(whole_thread_run):
    # It leads to the address that is open, which showed the thread and not
    # the replies the link promises.
    md, log, requested = whole_thread_run
    assert requested == [OWN, OWN]
    assert GONE in notes_of(md) and COMPLETE in md


def test_a_comment_that_is_still_there_is_not_called_removed():
    pages = {OWN: removed(site()[TITLE], "d")}
    md, log, requested = scrape(pages, start=AT_C)
    assert f"{THREAD_THERE}\n" in notes_of(md)
    assert "That comment" not in md


def test_a_thread_without_the_comment_asked_for_is_still_the_thread():
    address = f"{BASE}/comment/zzz/"
    md, log, requested = scrape({address: page(lone("q", "t3_p1"), count=1)},
                                start=f"https://www.reddit.com{address}")
    assert f"{THREAD_THERE} That comment is not among those captured.\n" in notes_of(md)
    assert "1 comments captured of 1 reported" in notes_of(md) and "body of q" in md


@pytest.mark.parametrize("wide", [True, False])
def test_a_dead_loader_counts_when_the_page_shows_the_whole_thread(wide):
    # On a page that is one branch the same loader is no part of what was asked.
    pages = {OWN: removed(site()[TITLE], "c").replace("</body>", feed_loader() + "</body>")}
    md, log, requested = scrape(pages, status={FEED: 503}, wide=wide, start=AT_C)
    assert "expansion incomplete (" in md and COMPLETE not in md
    assert ("1 control(s) that load more comments never loaded them" if wide else
            "1 'load more comments' control(s) left unclicked") in md


def test_the_comments_own_page_is_tried_when_its_loader_fails_beside_the_thread():
    behind_title = f"{TITLE}c/"
    pages = {behind_title: page(lone("c", "t3_p1", 0, dead_loader()), lone("d", "t3_p1"),
                                count=3),
             OWN: page(lone("c", "t3_p1", 0, lone("c1", "t1_c", 1)), count=3)}
    md, log, requested = scrape(pages, start=f"https://www.reddit.com{behind_title}")
    assert requested == [behind_title, OWN]
    assert THREAD_THERE in md and "body of c1" in md and COMPLETE in md


# --- replies that Reddit only keeps a place for -------------------------------- #

def stand_in(depth):
    """What Reddit sends for some removed replies: no parent, one name for all."""
    return (f'<shreddit-comment thingid="t1_deleted" depth="{depth}" author="[deleted]" '
            'is-comment-deleted><div slot="comment"><div class="md"><p>Comment has been '
            "removed</p></div></div></shreddit-comment>")


def test_a_stand_in_keeps_its_place_under_the_comment_it_answers():
    thread = page(lone("a", "t3_p1", 0, stand_in(1), lone("a1", "t1_a", 1, stand_in(2))),
                  lone("b", "t3_p1", 0, stand_in(1)))
    md, log, requested = scrape({TITLE: thread})
    place = "- **u/[deleted]** (0): Comment has been removed"
    assert [line[:len(line) - len(line.lstrip())] for line in md.splitlines()
            if line.lstrip() == place] == ["  ", "    ", "  "]
    assert "6 comments captured of 12 reported" in notes_of(md)


def test_a_stand_in_does_not_make_a_branch_the_whole_thread():
    pages = {OWN: page(lone("c", "t3_p1", 0, stand_in(1), lone("c1", "t1_c", 1, stand_in(2))),
                       count=400)}
    md, log, requested = scrape(pages, start=AT_C)
    assert "4 comments captured from one branch of the thread" in notes_of(md)
    assert THREAD_THERE not in md


@pytest.mark.parametrize("inside, count", [
    ((), 1), ((lone("r1", "t1_c", 1), lone("r2", "t1_c", 1)), 3),
    ((lone("c", "t1_up", 1, lone("c1", "t1_c", 2)),), 3),
], ids=["asked-for", "with-replies", "above-it"])
def test_a_stand_in_inside_no_comment_does_not_make_a_branch_the_whole_thread(
        short_waits, inside, count):
    own = stand_in(0).replace("</shreddit-comment>", "".join(inside) + "</shreddit-comment>")
    md, log, requested = scrape({OWN: page(own, count=400)}, start=AT_C)
    assert f"{count} comments captured from one branch of the thread" in notes_of(md)
    assert THREAD_THERE not in md


def test_a_stand_in_is_no_reply_that_a_page_brought():
    # Reddit shows the whole thread at the address of c, which was removed.
    thread = removed(page(comment("c", "t3_p1", 0, stand_in(1), replies_link="cutoff"),
                          lone("d", "t3_p1")), "c")
    md, log, requested = scrape({TITLE: thread, OWN: thread})
    assert requested == [TITLE, OWN]
    assert GONE in notes_of(md) and COMPLETE in md
    assert md.count("Comment has been removed") == 1


# --- a comment's own page is one branch, whatever a click brings --------------- #

@pytest.mark.parametrize("deep, wide", [(True, True), (True, False), (False, False)])
def test_a_page_with_the_comments_above_it_is_still_a_branch(deep, wide):
    # The loader under `a` brings replies beside the one asked for.
    chain = lone("b", "t1_a", 1, lone("c", "t1_b", 2, lone("c1", "t1_c", 3)))
    pages = {OWN: page(lone("a", "t3_p1", 0, chain, loader("s1,s2")), count=994)}
    md, log, requested = scrape(pages, start=f"{AT_C}?context=3", deep=deep, wide=wide)
    assert requested == [OWN]
    assert "4 comments captured from one branch of the thread" in notes_of(md)
    assert "loaded s1" not in md and THREAD_THERE not in md


def test_a_link_under_a_comment_above_is_not_followed():
    # It would bring every reply to that comment.
    chain = lone("b", "t1_a", 1, lone("c", "t1_b", 2, comment(
        "c1", "t1_c", 3, replies_link="cutoff")))
    pages = {OWN: page(lone("a", "t3_p1", 0, chain, dead_loader())),
             f"{BASE}/comment/c1/": page(lone("c1", "t1_c", 0, lone("c2", "t1_c1", 1)))}
    md, log, requested = scrape(pages, start=f"{AT_C}?context=3")
    assert requested == [OWN, f"{BASE}/comment/c1/"]
    assert "5 comments captured from one branch" in notes_of(md) and COMPLETE in md


def test_the_rest_of_the_thread_is_left_out_of_a_branch():
    pages = {OWN: page(lone("c", "t1_b", 0, lone("c1", "t1_c", 1))).replace(
        "</body>", feed_loader() + "</body>"), FEED: "ok"}
    md, log, requested = scrape(pages, start=AT_C)
    assert "2 comments captured from one branch of the thread" in notes_of(md)
    assert "came with the feed" not in md and "this branch only" in md


@pytest.mark.parametrize("reply", [None, "g1"])
def test_a_removed_comments_page_does_not_bring_the_thread_into_a_branch(reply):
    # The scrape is of c. Under it is g, which was removed, and whose own page
    # shows the whole thread: r above c, others beside it, and cut-offs there.
    under_g = [lone(reply, "t1_g", 3)] if reply else []
    thread = page(
        lone("r", "t3_p1", 0, lone("c", "t1_r", 1, lone("g", "t1_c", 2, *under_g))),
        comment("o", "t3_p1", 0, replies_link="cutoff"), count=300)
    pages = {
        OWN: removed(page(lone("c", "t1_r", 0, comment(
            "g", "t1_c", 1, replies_link="cutoff")), count=300), "g"),
        f"{BASE}/comment/g/": removed(thread, "g"),
    }
    md, log, requested = scrape(pages, start=AT_C)
    assert requested == [OWN, f"{BASE}/comment/g/"]
    captured = 3 if reply else 2
    assert f"{captured} comments captured from one branch of the thread" in notes_of(md)
    assert "body of o" not in md and "body of r" not in md
    assert (GONE in md) == (not reply) and ("body of g1" in md) == bool(reply)
