"""The scraper, run for real in headless Chromium against a fake Reddit.

Every request the browser makes is answered from inside the test, so nothing
leaves the machine. The fake pages copy the features of Reddit's markup that
decide what gets clicked and which pages get loaded (seen on a live thread,
2026-11-14):

  - every comment that has replies carries a hidden "More replies" link to its
    own page, which is NOT a sign that anything is missing;
  - a real depth cutoff is a comment with replies and none of them on the page,
    with a link Reddit actually shows;
  - some inline "N more replies" loaders are hidden by CSS and still work.

Skipped when Playwright's Chromium is not installed.
"""

import asyncio
import atexit
import io
import contextlib
from urllib.parse import urlparse

import pytest

import reddit2md
import reddit2md_playwright as backend
import reddit2md_settings as settings
from reddit2md_playwright import PlaywrightFetcher

BASE = "/r/test/comments/p1"
MAIN = f"https://www.reddit.com{BASE}/title/"

LOADER_SCRIPT = """
<script>
document.addEventListener("click", (ev) => {
  const btn = ev.target.closest("button");
  const loader = btn && btn.closest("faceplate-partial");
  if (!loader) return;
  window.loaderClicks = (window.loaderClicks || 0) + 1;
  if (loader.hasAttribute("data-dead")) return;
  const owner = loader.closest("shreddit-comment");
  const depth = parseInt(owner.getAttribute("depth"), 10) + 1;
  for (const id of loader.getAttribute("data-loads").split(",")) {
    const c = document.createElement("shreddit-comment");
    c.setAttribute("thingid", "t1_" + id);
    c.setAttribute("parentid", owner.getAttribute("thingid"));
    c.setAttribute("depth", String(depth));
    c.setAttribute("author", "late");
    c.setAttribute("score", "1");
    c.innerHTML = '<div slot="comment"><div class="md"><p>loaded ' + id + "</p></div></div>";
    owner.appendChild(c);
  }
  loader.parentElement.remove();
});
</script>
"""


def comment(cid, parent, depth, *inside, replies_link="hidden"):
    """One comment. `replies_link`: "hidden" = Reddit's always-present link to
    the comment's own page (only for comments given replies or a cutoff),
    "cutoff" = a shown link plus the hidden copy, None = no link at all."""
    link = f'<a href="{BASE}/comment/{cid}/?force-legacy-sct=1">More replies</a>'
    hidden = f'<details><div style="display:none"><div><div>{link}</div></div></div></details>'
    shown = f"<details open><div><div>{link.replace('More replies', '1 more reply')}</div></div></details>"
    links = {"hidden": hidden, "cutoff": shown + hidden, None: ""}[replies_link]
    return (
        f'<shreddit-comment thingid="t1_{cid}" parentid="{parent}" depth="{depth}" '
        f'author="user_{cid}" score="2">'
        f'<div slot="comment"><div class="md"><p>body of {cid}</p></div></div>'
        f"{links}{''.join(inside)}</shreddit-comment>"
    )


def loader(loads, dead=False):
    """An inline "N more replies" loader, hidden by CSS the way Reddit hides
    some of them, holding two copies of its button."""
    return (
        '<div style="display:none"><faceplate-partial loading="action" '
        f'src="/svc/shreddit/more-comments/test/t3_p1?x=1" data-loads="{loads}"'
        f'{" data-dead" if dead else ""}>'
        "<button>2 more replies</button><button>2 more replies</button>"
        "</faceplate-partial></div>"
    )


def page(*comments, count=12):
    return (
        "<!doctype html><html><body>"
        f'<shreddit-post id="t3_p1" author="op" score="5" comment-count="{count}" '
        'subreddit-prefixed-name="r/test">'
        '<h1 slot="title">A fake thread</h1>'
        '<shreddit-post-text-body slot="text-body"><div slot="text-body">'
        '<div class="md"><p>First paragraph.</p><p>Second paragraph.</p></div>'
        '<div><button id="t3_p1-read-more-button" class="md"><span><span>Read more'
        "</span></span></button></div>"
        "</div></shreddit-post-text-body></shreddit-post>"
        f"{''.join(comments)}{LOADER_SCRIPT}</body></html>"
    )


def site(dead_loader=False):
    """path -> html. Eleven comments in all: six on the main page at first, two
    behind a hidden inline loader, three behind two levels of real cutoff."""
    return {
        f"{BASE}/title/": page(
            comment("a", "t3_p1", 0,
                    comment("b", "t1_a", 1,
                            comment("c", "t1_b", 2, replies_link="cutoff"))),
            comment("d", "t3_p1", 0,
                    comment("e", "t1_d", 1, loader("e1,e2", dead=dead_loader),
                            replies_link=None)),
            comment("f", "t3_p1", 0, replies_link=None),
        ),
        f"{BASE}/comment/c/": page(
            comment("c", "t1_b", 0,
                    comment("c1", "t1_c", 1,
                            comment("c2", "t1_c1", 2, replies_link="cutoff"))),
        ),
        f"{BASE}/comment/c2/": page(
            comment("c2", "t1_c1", 0, comment("c3", "t1_c2", 1, replies_link=None)),
        ),
        # Only reached if the inline loader under `e` fails to load.
        f"{BASE}/comment/e/": page(
            comment("e", "t1_d", 0,
                    comment("e1", "t1_e", 1, replies_link=None),
                    comment("e2", "t1_e", 1, replies_link=None)),
        ),
    }


_WARM = []  # the event loop and the fetcher that scrape() goes on using


def _warm_fetcher():
    """One browser for all these scrapes, as in the server. A start takes a second."""
    if not _WARM:
        loop, fetcher = asyncio.new_event_loop(), PlaywrightFetcher()
        _WARM.extend((loop, fetcher))

        def end():
            with contextlib.suppress(Exception):
                loop.run_until_complete(fetcher.close())
            loop.close()
        atexit.register(end)
    return _WARM


def scrape(pages, status=None, never_answered=(), start=MAIN, wide=True, deep=True,
           asked=None):
    """Run the real fetch against `pages`; returns (markdown, log, requested paths).

    A request for a path in `never_answered` is left hanging, the way a stalled
    connection leaves one. `start` is the address handed to the scraper, and
    `wide` whether it may use the "more comments" controls, `deep` whether it
    may use the "more replies" ones and follow links. The loaders' own requests
    are added to `asked`."""
    status = status or {}
    requested, hanging = [], []

    async def answer(route):
        path = urlparse(route.request.url).path
        if route.request.resource_type == "document":
            requested.append(path)
        elif asked is not None and "/more-comments/" in path:
            asked.append(path)
        if path in never_answered:
            hanging.append(route)
            return
        if path in status:
            await route.fulfill(status=status[path], content_type="text/html",
                                body="<html><body>no</body></html>")
        elif path in pages:
            await route.fulfill(status=200, content_type="text/html", body=pages[path])
        else:
            await route.fulfill(status=404, content_type="text/plain", body="")

    loop, fetcher = _warm_fetcher()

    async def run():
        try:
            await fetcher._ensure_context()
        except Exception as e:  # noqa: BLE001
            if "Executable doesn't exist" in str(e) or "playwright install" in str(e):
                pytest.skip("Playwright's Chromium is not installed")
            raise
        context = fetcher._context
        await context.route("**/*", answer)
        try:
            return await fetcher.fetch(start, deep, wide, 0, 0, nav_delay=0)
        finally:
            for route in hanging:
                await route.abort()
            await context.unroute_all(behavior="ignoreErrors")
            await context.clear_cookies()

    log = io.StringIO()
    with contextlib.redirect_stderr(log):
        data, notes = loop.run_until_complete(run())
    _, md = reddit2md.to_md(data)
    return reddit2md._append_notes(md, notes), log.getvalue(), requested


@pytest.fixture(scope="module")
def clean_run():
    return scrape(site())


def test_everything_is_captured(clean_run):
    md, log, requested = clean_run
    assert md.count("- **u/") == 11
    for body in ("body of c1", "body of c2", "body of c3", "loaded e1", "loaded e2"):
        assert body in md
    assert "all expansion controls exhausted" in md
    assert "11 comments captured of 12 reported" in md


def test_only_real_cutoffs_cost_a_page_load(clean_run):
    md, log, requested = clean_run
    # The main page and the two cutoffs. Not a, b, c-again or d, whose hidden
    # links point at replies that are already on the page.
    assert requested == [f"{BASE}/title/", f"{BASE}/comment/c/", f"{BASE}/comment/c2/"]
    assert "Followed 2 'continue this thread' deep-link(s)" in md
    assert ("main page: 1 cutoff page(s) and 0 partly shown thread(s) to load; "
            "skipped 3 hidden link(s)") in log


def test_a_hidden_inline_loader_is_clicked_once_and_loads(clean_run):
    md, log, requested = clean_run
    assert "loaded e1" in md and "loaded e2" in md
    assert f"{BASE}/comment/e/" not in requested  # loaded in place, no page needed


def test_each_continuation_page_is_logged_with_what_it_added(clean_run):
    md, log, requested = clean_run
    assert f"[deeplink] page 1: {BASE}/comment/c/ added 2 comment(s), queued 1 further page(s)" in log
    assert f"[deeplink] page 2: {BASE}/comment/c2/ added 1 comment(s), queued 0 further page(s)" in log


def test_the_read_more_button_is_not_part_of_the_post(clean_run):
    md, log, requested = clean_run
    assert "First paragraph." in md and "Second paragraph." in md
    assert "Read more" not in md


def test_a_refused_page_is_logged_tallied_and_not_to_be_retried_at_once():
    md, log, requested = scrape(site(), status={f"{BASE}/comment/c2/": 429})
    assert md.count("- **u/") == 10 and "body of c3" not in md
    assert f"[deeplink] page 2: {BASE}/comment/c2/ FAILED" in log
    assert "HTTP 429 loading" in log
    assert ("expansion incomplete (1 'continue this thread' deep-link page(s) "
            "failed to load: HTTP 429 ×1; stopped following 'continue this "
            "thread' pages after that refusal)") in md
    assert "do not re-run right away" in md
    assert "all expansion controls exhausted" not in md


def wide_site():
    """Three top-level comments, each a real cutoff with one reply on its own page."""
    pages = {
        f"{BASE}/title/": page(
            comment("p", "t3_p1", 0, replies_link="cutoff"),
            comment("q", "t3_p1", 0, replies_link="cutoff"),
            comment("r", "t3_p1", 0, replies_link="cutoff"),
            count=6,
        ),
    }
    for cid in "pqr":
        pages[f"{BASE}/comment/{cid}/"] = page(
            comment(cid, "t3_p1", 0,
                    comment(cid + "1", "t1_" + cid, 1, replies_link=None)),
            count=6)
    return pages


@pytest.mark.parametrize("status", [429, 403])
def test_the_walk_stops_at_the_first_page_reddit_refuses(status):
    md, log, requested = scrape(wide_site(), status={f"{BASE}/comment/q/": status})
    # p is read, q is refused, and r is never asked for.
    assert requested == [f"{BASE}/title/", f"{BASE}/comment/p/", f"{BASE}/comment/q/"]
    assert "body of p1" in md and "body of r1" not in md
    assert (f"[deeplink] stopping: Reddit refused page 2 (HTTP {status}); "
            "1 queued page(s) left unvisited") in log
    assert (f"1 'continue this thread' deep-link page(s) failed to load: HTTP "
            f"{status} ×1; stopped following 'continue this thread' pages after "
            "that refusal, leaving 1 unvisited") in md
    assert "do not re-run right away" in md


def test_a_page_that_is_merely_broken_does_not_stop_the_walk():
    md, log, requested = scrape(wide_site(), status={f"{BASE}/comment/q/": 503})
    assert requested == [f"{BASE}/title/", f"{BASE}/comment/p/",
                         f"{BASE}/comment/q/", f"{BASE}/comment/r/"]
    assert "body of p1" in md and "body of r1" in md
    assert "failed to load: HTTP 503 ×1)" in md
    assert "stopped following" not in md
    assert "Re-running may recover them." in md


def revisit_site():
    """A thread where a continuation page shows again, unexpanded, a branch the
    main page already delivered in full.

    Main page: x has two replies here (y, whose own reply y1 is here too, and
    z) plus a link Reddit SHOWS for one more, and w is a real cutoff. x's own
    page lists a new reply (n) but shows y without y1 behind a loader, and with
    a shown link to y's page."""
    y_again = (
        comment("y", "t1_x", 1, loader("y1"),
                replies_link="cutoff")  # a shown link, and no reply of y on this page
    )
    return {
        f"{BASE}/title/": page(
            comment("x", "t3_p1", 0,
                    comment("y", "t1_x", 1,
                            comment("y1", "t1_y", 2, replies_link=None)),
                    comment("z", "t1_x", 1, replies_link=None),
                    replies_link="cutoff"),
            comment("w", "t3_p1", 0, replies_link="cutoff"),
            count=7,
        ),
        f"{BASE}/comment/x/": page(
            comment("x", "t3_p1", 0,
                    y_again,
                    comment("z", "t1_x", 1, replies_link=None),
                    comment("n", "t1_x", 1, replies_link=None)),
            count=7),
        f"{BASE}/comment/w/": page(
            comment("w", "t3_p1", 0, comment("w1", "t1_w", 1, replies_link=None)),
            count=7),
        # Must never be asked for: y and everything under it came with the main page.
        f"{BASE}/comment/y/": page(comment("y", "t1_x", 0), count=7),
    }


@pytest.fixture(scope="module")
def revisit_run():
    return scrape(revisit_site())


def test_real_cutoffs_are_loaded_before_partly_shown_threads(revisit_run):
    md, log, requested = revisit_run
    # w has none of its replies on the main page; x has some. w goes first.
    assert requested == [f"{BASE}/title/", f"{BASE}/comment/w/", f"{BASE}/comment/x/"]
    assert "main page: 1 cutoff page(s) and 1 partly shown thread(s) to load" in log


def test_a_continuation_page_does_not_reopen_branches_already_delivered(revisit_run):
    md, log, requested = revisit_run
    # On x's page y is shown again without its reply. Its loader is left alone
    # and its link is not followed: y1 came with the main page.
    assert f"{BASE}/comment/y/" not in requested
    assert md.count("body of y1") == 1
    assert "loaded y1" not in md
    assert f"[deeplink] page 2: {BASE}/comment/x/ added 1 comment(s), queued 0 further page(s)" in log


def test_what_is_new_on_a_continuation_page_is_still_collected(revisit_run):
    md, log, requested = revisit_run
    assert "body of n" in md and "body of w1" in md
    assert md.count("- **u/") == 7
    assert "all expansion controls exhausted" in md


def test_the_log_times_the_main_page_and_the_whole_run(clean_run):
    md, log, requested = clean_run
    assert "[main] thread page: 8 comments (" in log
    assert "[done] 11 comments, 2 continuation page(s), " in log


def passes_per_page(log):
    """How many passes the load loop made over each page, in the order the
    pages were loaded: the thread page first, then each continuation page."""
    passes, current = [], 0
    for line in log.splitlines():
        if line.startswith("[load] cycle"):
            current += 1
        elif line.startswith(("[main] thread page", "[deeplink] page")):
            passes.append(current)
            current = 0
    return passes


def test_a_continuation_page_with_nothing_to_click_is_checked_twice(clean_run):
    md, log, requested = clean_run
    main, *continuation = passes_per_page(log)
    # The thread page: one pass that finds everything, then two that add nothing.
    assert main == 3
    assert continuation == [2, 2]
    assert md.count("- **u/") == 11  # and nothing was lost to the shorter check


def test_a_skipped_loader_does_not_cost_a_continuation_page_a_third_pass(revisit_run):
    md, log, requested = revisit_run
    # x's page holds a loader, but it sits under a comment already delivered
    # and is left alone, so nothing was clicked there.
    assert passes_per_page(log)[1:] == [2, 2]


def loader_on_a_continuation_page():
    """g is a real cutoff. Its own page shows one reply, g1, whose two replies
    sit behind an inline loader there."""
    return {
        f"{BASE}/title/": page(comment("g", "t3_p1", 0, replies_link="cutoff"), count=4),
        f"{BASE}/comment/g/": page(
            comment("g", "t3_p1", 0,
                    comment("g1", "t1_g", 1, loader("g2,g3"), replies_link=None)),
            count=4),
        # Only reached if the loader on g's page is given up on.
        f"{BASE}/comment/g1/": page(
            comment("g1", "t1_g", 0,
                    comment("g2", "t1_g1", 1, replies_link=None),
                    comment("g3", "t1_g1", 1, replies_link=None)),
            count=4),
    }


def test_a_continuation_page_that_clicked_a_loader_keeps_its_third_pass():
    md, log, requested = scrape(loader_on_a_continuation_page())
    assert passes_per_page(log)[1:] == [3]
    assert requested == [f"{BASE}/title/", f"{BASE}/comment/g/"]  # loaded in place
    assert "loaded g2" in md and "loaded g3" in md
    assert md.count("- **u/") == 4
    assert "all expansion controls exhausted" in md


def test_a_request_that_never_finishes_costs_one_wait_not_one_per_pass(monkeypatch):
    # The thread page asks for a picture that is never answered, so its network
    # never goes quiet. Each pass used to wait the whole timeout for that; three
    # passes here. The wait is shortened so the test does not take ten seconds.
    monkeypatch.setattr(settings, "EXPANSION_CLICK_TIMEOUT_MS", 1500)
    pages = site()
    pages[f"{BASE}/title/"] = pages[f"{BASE}/title/"].replace(
        "</body>", '<img src="/stalled.png" width="1" height="1"></body>')
    md, log, requested = scrape(pages, never_answered={"/stalled.png"})
    assert log.count("network still busy after 1.5s; not waiting on it again for this page") == 1
    assert passes_per_page(log)[0] == 3
    # Nothing else about the scrape changes.
    assert md.count("- **u/") == 11
    assert "all expansion controls exhausted" in md


# --- what is, and is not, a control to click --------------------------------- #

ELSEWHERE = "/r/other/comments/zzz/when_reddit_says_theres_more_comments_than_there/"

# Reddit's rail of related posts, as it sits on every thread page. This post's
# title holds the words "more comments", which is what the scraper looks for in
# a control. The link is written twice, as on the live page (2026-12-08).
RAIL = (
    '<div slot="tab-panel"><ul><li><reddit-pdp-right-rail-post><div>'
    f'<a href="https://www.reddit.com{ELSEWHERE}">when reddit says theres more '
    "comments than there is on a post</a></div><div><div><div><div>"
    f'<a href="{ELSEWHERE}">when reddit says theres more comments than there is '
    "on a post</a></div></div></div></div></reddit-pdp-right-rail-post></li></ul></div>"
)


def with_extra(pages, extra):
    """`pages` with `extra` markup at the end of every page's body."""
    return {path: html.replace("</body>", extra + "</body>") for path, html in pages.items()}


def test_a_link_is_never_clicked_however_its_words_read():
    pages = with_extra(site(), RAIL)
    pages[ELSEWHERE] = page(comment("stranger", "t3_p1", 0, replies_link=None), count=1)
    md, log, requested = scrape(pages)
    # Only the thread's own pages were loaded: nothing took the browser elsewhere.
    assert requested == [f"{BASE}/title/", f"{BASE}/comment/c/", f"{BASE}/comment/c2/"]
    assert f"<https://www.reddit.com{BASE}/title/>" in md
    assert md.count("- **u/") == 11 and "body of stranger" not in md
    assert "all expansion controls exhausted" in md
    # And it does not count as something clicked: no third pass on those pages.
    assert passes_per_page(log)[1:] == [2, 2]


def test_the_header_gives_the_address_the_thread_loaded_at():
    # Reddit moves between its pages without loading a new one. If the address
    # changes while the thread is being read, here on the first click of a
    # loader, the thread is still the one that was opened.
    moved = ('<script>document.addEventListener("click", () => history.pushState('
             '{}, "", "/r/elsewhere/comments/zzz/another_thread/"), {once: true});</script>')
    pages = site()
    pages[f"{BASE}/title/"] = pages[f"{BASE}/title/"].replace("</body>", moved + "</body>")
    md, log, requested = scrape(pages)
    assert f"<https://www.reddit.com{BASE}/title/>" in md
    assert "/r/elsewhere/" not in md
    assert md.count("- **u/") == 11


def test_a_button_is_still_clicked_wherever_it_sits():
    # Not one of Reddit's inline loaders, and not a link: a plain control.
    plain = (
        '<button id="plain">load more comments</button><script>'
        'document.getElementById("plain").addEventListener("click", () => {'
        'const c = document.createElement("shreddit-comment");'
        'c.setAttribute("thingid", "t1_late"); c.setAttribute("parentid", "t3_p1");'
        'c.setAttribute("depth", "0"); c.setAttribute("author", "late"); c.setAttribute("score", "1");'
        "c.innerHTML = '<div slot=\"comment\"><div class=\"md\"><p>came with the button</p></div></div>';"
        "document.body.appendChild(c); });</script>"
    )
    pages = site()
    pages[f"{BASE}/title/"] = pages[f"{BASE}/title/"].replace("</body>", plain + "</body>")
    md, log, requested = scrape(pages)
    assert "came with the button" in md and md.count("- **u/") == 12


def test_a_link_that_goes_nowhere_is_a_control_too():
    nowhere = (
        '<a href="#" id="hash">view more comments</a><script>'
        'document.getElementById("hash").addEventListener("click", (ev) => {'
        "ev.preventDefault(); document.body.dataset.hashClicked = '1';"
        'const c = document.createElement("shreddit-comment");'
        'c.setAttribute("thingid", "t1_hash"); c.setAttribute("parentid", "t3_p1");'
        'c.setAttribute("depth", "0"); c.setAttribute("author", "late"); c.setAttribute("score", "1");'
        "c.innerHTML = '<div slot=\"comment\"><div class=\"md\"><p>came with the link</p></div></div>';"
        "document.body.appendChild(c); });</script>"
    )
    pages = site()
    pages[f"{BASE}/title/"] = pages[f"{BASE}/title/"].replace("</body>", nowhere + "</body>")
    md, log, requested = scrape(pages)
    assert "came with the link" in md
    assert requested == [f"{BASE}/title/", f"{BASE}/comment/c/", f"{BASE}/comment/c2/"]


# --- the page has to stay the thread that was opened ------------------------- #

OTHER = "/r/other/comments/zzz/another_thread/"


def other_thread():
    return page(comment("stranger", "t3_zzz", 0, replies_link=None),
                count=1).replace("t3_p1", "t3_zzz")


def test_a_thread_page_replaced_by_another_thread_fails_the_scrape():
    # The first click on the page takes the browser to another thread, this
    # time for real: a new page, with another post and other comments.
    leaves = ('<script>document.addEventListener("click", () => { location.href = '
              f'"{OTHER}"; }}, {{once: true}});</script>')
    pages = site()
    pages[f"{BASE}/title/"] = pages[f"{BASE}/title/"].replace("</body>", leaves + "</body>")
    pages[OTHER] = other_thread()
    with pytest.raises(reddit2md.Reddit2MdError) as failure:
        scrape(pages)
    message = str(failure.value)
    assert "the page changed to another thread while it was being read" in message
    assert "opened p1, ended on zzz" in message


def test_a_continuation_page_replaced_by_another_thread_is_dropped_not_merged():
    pages = site()
    pages[f"{BASE}/comment/c/"] = (
        f'<!doctype html><html><body><script>location.replace("{OTHER}")</script></body></html>')
    pages[OTHER] = other_thread()
    md, log, requested = scrape(pages)
    assert "body of stranger" not in md
    assert md.count("- **u/") == 8  # the thread page's own comments, and no others
    assert f"[deeplink] page 1: {BASE}/comment/c/ FAILED" in log
    assert ("1 'continue this thread' deep-link page(s) failed to load: "
            "page left the thread ×1") in md
    assert (f"  - https://www.reddit.com{BASE}/comment/c/ (failed to load: page left "
            'the thread) — under u/user_c: "body of c"') in md


@pytest.mark.parametrize("url, thread", [
    ("https://www.reddit.com/r/AskReddit/comments/4rizo0/when_a_post/", "4rizo0"),
    ("https://www.reddit.com/r/AskReddit/comments/4RIZO0/", "4rizo0"),
    ("https://www.reddit.com/r/AskReddit/comments/4rizo0/comment/d51oh8f/?x=1", "4rizo0"),
    ("https://www.reddit.com/r/python/s/AbCdEf1234", ""),
    ("", ""),
])
def test_the_thread_an_address_belongs_to(url, thread):
    assert backend._thread_id(url) == thread


# --- one comment's own page: a branch, not a thread --------------------------- #

@pytest.mark.parametrize("url, comment_id", [
    ("https://www.reddit.com/r/AskReddit/comments/4rizo0/comment/d51oh8f/", "d51oh8f"),
    ("https://www.reddit.com/r/AskReddit/comments/4rizo0/comment/d51oh8f", "d51oh8f"),
    ("https://www.reddit.com/r/AskReddit/comments/4rizo0/when_a_post/d51oh8f/?context=3", "d51oh8f"),
    ("https://www.reddit.com/r/AskReddit/comments/4rizo0/when_a_post/", ""),
    ("https://www.reddit.com/r/AskReddit/comments/4rizo0/", ""),
    ("https://www.reddit.com/r/AskReddit/comments/4rizo0", ""),
])
def test_which_addresses_are_a_comments_own_page(url, comment_id):
    assert backend._comment_in(url) == comment_id


@pytest.fixture(scope="module")
def branch_run():
    return scrape(site(), start=f"https://www.reddit.com{BASE}/comment/c/")


def test_a_comments_address_gives_that_comment_and_what_is_under_it(branch_run):
    md, log, requested = branch_run
    assert requested == [f"{BASE}/comment/c/", f"{BASE}/comment/c2/"]
    assert md.count("- **u/") == 4
    for body in ("body of c", "body of c1", "body of c2", "body of c3"):
        assert body in md
    assert "body of a" not in md


def test_a_branch_says_it_is_a_branch_under_the_title(branch_run):
    md, log, requested = branch_run
    head = md.split("## Comments")[0]
    assert f"<https://www.reddit.com{BASE}/comment/c/>" in head
    assert ("\n[one branch of the thread: the comment at this address and the "
            "replies under it]\n") in head
    assert "First paragraph." in head  # the post is still shown above it


def test_a_branch_is_not_counted_against_the_whole_thread(branch_run):
    md, log, requested = branch_run
    notes = md.split("## Coverage Notes")[1]
    assert ("4 comments captured from one branch of the thread (the comment at this "
            "address and the replies under it; the whole thread reports 12); all "
            "expansion controls exhausted") in notes
    assert "Capture complete (this branch only)." in notes
    assert "gap" not in notes and "of 12 reported" not in notes


def test_the_pages_a_refusal_left_out_are_listed_with_their_addresses():
    md, log, requested = scrape(wide_site(), status={f"{BASE}/comment/q/": 429})
    notes = md.split("## Coverage Notes")[1]
    assert "- Pages not loaded (2). Each is one comment's own page" in notes
    assert (f"  - https://www.reddit.com{BASE}/comment/q/ (failed to load: HTTP 429) "
            '— under u/user_q: "body of q"') in notes
    assert f'  - https://www.reddit.com{BASE}/comment/r/ — under u/user_r: "body of r"' in notes


def test_a_complete_scrape_lists_no_pages(clean_run):
    md, log, requested = clean_run
    assert "Pages not loaded" not in md


def test_an_inline_loader_that_does_not_load_falls_back_to_the_comments_page():
    md, log, requested = scrape(site(dead_loader=True))
    # The loader stayed put, so the page of the comment it hangs under is loaded.
    assert f"{BASE}/comment/e/" in requested
    assert md.count("- **u/") == 11
    assert "body of e1" in md and "body of e2" in md


@pytest.mark.parametrize("message, kind", [
    ("HTTP 429 loading https://x", "HTTP 429"),
    ("HTTP 503 loading https://x", "HTTP 503"),
    ("bot-detection / block interstitial detected (matched 'x', HTTP 200)", "bot-detection block"),
    ("redirected to a login wall: https://x/login", "login wall"),
    ("page load timed out after 60s: https://x", "page load timed out"),
    ("page navigation failed: net::ERR (https://x)", "page navigation failed"),
    ("post content never rendered within 60s", "post content never rendered"),
    ("DOM extraction failed: boom", "DOM extraction failed"),
    ("something else entirely", "other error"),
])
def test_failure_kinds(message, kind):
    assert backend._failure_kind(message) == kind


@pytest.mark.parametrize("state, advice", [
    ({"reasons": ["hit the 210s time budget"]}, "A re-run starts from the beginning"),
    ({"reasons": [], "deeplink_failed": 2,
      "deeplink_failures": {"page load timed out": 2}}, "Re-running may recover them."),
    ({"reasons": ["hit the 210s time budget"], "deeplink_failed": 1,
      "deeplink_failures": {"HTTP 429": 1}}, "do not re-run right away"),
    ({"reasons": [], "deeplink_failed": 1,
      "deeplink_failures": {"bot-detection block": 1}}, "do not re-run right away"),
    # The hard stop cut off the last page of the walk.
    ({"reasons": [], "deeplink_failed": 1, "deeplink_failures": {"ran out of time": 1}},
     "A re-run starts from the beginning"),
    ({"reasons": ["hit the 210s time budget"], "deeplink_unvisited": 4},
     "hit the 210s time budget; 4 'continue this thread' page(s) left unvisited"),
])
def test_an_incomplete_note_ends_with_advice_that_fits_the_cause(state, advice):
    notes = []
    backend._append_coverage_note(
        notes, {"num_comments": 50}, [{"author": "a", "body": "x"}] * 40, state, True)
    (marker,) = [n for n in notes if "expansion incomplete" in n]
    assert advice in marker
