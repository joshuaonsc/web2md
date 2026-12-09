"""A post's poll is read from the page.

What a visitor who has not voted is shown depends on the poll. Once it has
closed, every option stands beside its votes. While it is open the page gives
the options, the votes cast so far in all, and when voting closes; it gives no
votes per option, and the Markdown says so instead of printing noughts.

The two fakes keep the structure of live polls (2026-12-08): a closed one whose
six options add up to its total, and an open one with radio buttons. A poll
with a single option, and one on a post with no text, were not met live.

Run in headless Chromium like test_media_markers.py; skipped without it.
"""

import pytest

import reddit2md
import reddit2md_playwright as backend
from test_fake_reddit import BASE, scrape
from test_media_markers import body, comment, extract, page, post, text_body

THREAD = "https://www.reddit.com/r/test/comments/p1/title/"
RELOAD = "/svc/shreddit/partial-post/polls/t3_p1?postViewContext=CommentsPage"


def closed_option(text, votes, pretty, core):
    return (
        "<div> <!-- Option text on top --> <div> "
        f"<span>{text}</span> </div> <!-- Progress bar and vote count on bottom --> "
        f'<div> <div> <rpl-tooltip content="{core} votes from core contributors" '
        'placement="bottom-start" trigger="hover" appearance="inverted"> <div> <div></div> '
        f'</div> </rpl-tooltip> </div> <div> <faceplate-number number="{votes}" pretty="">'
        f"<!---->{pretty}</faceplate-number> </div> </div> </div> "
    )


LEGEND = (
    "<div> <div> <div></div> <span>Core contributors</span> "
    '<button type="button" id="poll-legend-anchor" data-action="show-poll-coachmark"> '
    "<span>Who are core contributors?</span> </button> </div> <div> <div></div> "
    "<span>All</span> </div> </div> "
)


def closed_poll(total, pretty, *options):
    return (
        f'<shreddit-post-poll class="block" post-id="t3_p1" reload-url="{RELOAD}"> '
        f'<div> <span>Poll closed</span> <span> <faceplate-number number="{total}" pretty="">'
        f"<!---->{pretty}</faceplate-number> votes </span> </div> <div> "
        + "".join(options) + LEGEND + "</div> </shreddit-post-poll>"
    )


def open_poll(total, pretty, closes, *options):
    radios = "".join(
        '<faceplate-tracker source="post" action="click" noun="text">'
        f'<faceplate-radio-input name="poll" value="{33902670 + i}" role="radio" tabindex="0" '
        f'aria-disabled="false">{text}</faceplate-radio-input></faceplate-tracker>'
        for i, text in enumerate(options)
    )
    return (
        f'<shreddit-post-poll class="block" post-id="t3_p1" reload-url="{RELOAD}"> '
        f'<div> <span> Closes <faceplate-timeago ts="{closes}"> '
        '<time datetime="2026-12-14T18:37:51.094Z" title="Monday, December 14, 2026">in 6 days</time> '
        f'</faceplate-timeago> </span> <span>• <faceplate-number number="{total}" pretty="">'
        f"<!---->{pretty}</faceplate-number> total votes </span> </div> <div> {radios} </div> "
        '<div> <button rpl="" disabled=""> <span> <span>Vote</span> </span> </button> </div> '
        "</shreddit-post-poll>"
    )


CUISINES = closed_poll(
    6464, "6.5K",
    closed_option("American Food", 1778, "1.8K", 1178),
    closed_option("Chinese Food", 732, "732", 469),
    closed_option("Japanese Food", 989, "989", 676),
    closed_option("Indian Food", 2207, "2.2K", 1444),
    closed_option("Italian Food", 287, "287", 186),
    closed_option("Remove none, do not get $1 million", 471, "471", 339),
)
BUTTON = open_poll(3192, "3.2K", "2026-12-14T18:37:51.094000+0000", "Yes", "No", "Results")
POLL_ATTRS = f'post-type="poll" content-href="{THREAD}" domain="self.test"'

POSTS = {
    "closed": post(POLL_ATTRS, text_body("<p>\n      Remove one cuisine for $1 million.\n    </p>") + CUISINES),
    "open": post(POLL_ATTRS, text_body("<p>\n      Would you press it?\n    </p>") + BUTTON),
    "bare": post(POLL_ATTRS, CUISINES),
    "single": post(POLL_ATTRS, closed_poll(12, "12", closed_option("The only choice", 12, "12", 3))),
    "none": post(f'post-type="text" content-href="{THREAD}"', text_body("<p>Just words.</p>")),
    # A poll the page holds but nothing can be read from, as after a change in
    # Reddit's markup; and a poll post with no poll on the page at all. Neither
    # was met live.
    "unreadable": post(POLL_ATTRS, text_body("<p>\n      Which one?\n    </p>")
                       + f'<shreddit-post-poll class="block" post-id="t3_p1" reload-url="{RELOAD}">'
                         "<div></div></shreddit-post-poll>"),
    "missing": post(POLL_ATTRS),
}


@pytest.fixture(scope="module")
def read():
    pages = {f"/polls/{name}/": page(html) for name, html in POSTS.items()}
    scraped = extract(pages)
    return {name: scraped[f"/polls/{name}/"]["post"] for name in POSTS}


# --- what is read from the page ---------------------------------------------- #

def test_a_closed_poll_gives_every_option_its_votes(read):
    poll = read["closed"]["poll"]
    assert poll["closed"] is True and poll["total"] == 6464
    assert poll["options"] == [
        {"text": "American Food", "votes": 1778},
        {"text": "Chinese Food", "votes": 732},
        {"text": "Japanese Food", "votes": 989},
        {"text": "Indian Food", "votes": 2207},
        {"text": "Italian Food", "votes": 287},
        {"text": "Remove none, do not get $1 million", "votes": 471},
    ]
    assert sum(option["votes"] for option in poll["options"]) == poll["total"]


def test_the_votes_are_the_exact_numbers_not_the_rounded_ones_on_screen(read):
    # The page prints "6.5K" and "1.8K"; the element carries 6464 and 1778.
    assert read["closed"]["poll"]["total"] == 6464
    assert read["closed"]["poll"]["options"][0]["votes"] == 1778


def test_the_legend_under_a_closed_poll_is_not_an_option(read):
    texts = [option["text"] for option in read["closed"]["poll"]["options"]]
    assert "Core contributors" not in texts and "All" not in texts


def test_an_open_poll_gives_its_options_the_total_so_far_and_when_it_closes(read):
    assert read["open"]["poll"] == {
        "closed": False, "total": 3192, "closes": "2026-12-14T18:37:51.094000+0000",
        "options": [{"text": "Yes", "votes": None}, {"text": "No", "votes": None},
                    {"text": "Results", "votes": None}],
    }


def test_a_poll_with_one_option_is_still_read(read):
    assert read["single"]["poll"]["options"] == [{"text": "The only choice", "votes": 12}]


def test_a_post_without_a_poll_has_none(read):
    assert read["none"]["poll"] is None


def test_the_poll_is_kept_out_of_the_posts_own_text(read):
    assert read["closed"]["selftext"] == "Remove one cuisine for $1 million."
    assert read["bare"]["selftext"] == ""


# --- how it is written ------------------------------------------------------- #

def test_a_closed_poll_is_written_with_votes_and_shares_after_the_post_text(read):
    assert backend._post_body(read["closed"]) == (
        "Remove one cuisine for $1 million.\n\n"
        "**Poll** — 6464 votes total\n\n"
        "- American Food — 1778 (27.5%)\n"
        "- Chinese Food — 732 (11.3%)\n"
        "- Japanese Food — 989 (15.3%)\n"
        "- Indian Food — 2207 (34.1%)\n"
        "- Italian Food — 287 (4.4%)\n"
        "- Remove none, do not get $1 million — 471 (7.3%)\n\n"
        "*Voting closed*")


def test_an_open_poll_is_written_without_votes_and_says_why(read):
    assert backend._post_body(read["open"]) == (
        "Would you press it?\n\n"
        "**Poll** — 3192 votes so far\n\n"
        "- Yes\n- No\n- Results\n\n"
        "*Voting closes: 2026-12-14 18:37 UTC. Reddit does not show a visitor the "
        "votes per option while a poll is open.*")


def test_a_poll_is_a_body_in_itself(read):
    # A post that is only a poll is not one with nothing under its title.
    written = backend._post_body(read["bare"])
    assert written.startswith("**Poll** — 6464 votes total")
    assert backend.NO_POST_TEXT_LABEL not in written


@pytest.mark.parametrize("poll, expected", [
    (None, ""),
    ({"options": []}, ""),
    # Votes on every option mean the poll is over, whatever the page's heading says.
    ({"closed": False, "total": 10, "options": [{"text": "a", "votes": 4}, {"text": "b", "votes": 6}]},
     "**Poll** — 10 votes total\n\n- a — 4 (40.0%)\n- b — 6 (60.0%)\n\n*Voting closed*"),
    # No total on the page: the options' votes are added up.
    ({"closed": True, "total": None, "options": [{"text": "a", "votes": 1}, {"text": "b", "votes": 3}]},
     "**Poll** — 4 votes total\n\n- a — 1 (25.0%)\n- b — 3 (75.0%)\n\n*Voting closed*"),
    ({"closed": True, "total": 0, "options": [{"text": "a", "votes": 0}]},
     "**Poll** — 0 votes total\n\n- a — 0 (0.0%)\n\n*Voting closed*"),
    # Open, and the page gives no closing time or one that cannot be read.
    ({"closed": False, "total": 5, "closes": "", "options": [{"text": "a", "votes": None}]},
     "**Poll** — 5 votes so far\n\n- a\n\n*Voting closes. Reddit does not show a visitor the "
     "votes per option while a poll is open.*"),
    ({"closed": False, "total": None, "closes": "soon", "options": [{"text": "a", "votes": None}]},
     "**Poll**\n\n- a\n\n*Voting closes. Reddit does not show a visitor the votes per option "
     "while a poll is open.*"),
])
def test_how_a_poll_is_written(poll, expected):
    assert backend._poll_block(poll) == expected


# --- a poll that could not be read -------------------------------------------- #

def test_a_poll_that_cannot_be_read_is_labelled_where_it_would_stand(read):
    # It used to come out as the post's text alone, with nothing to say the
    # thread was a poll.
    assert backend._post_body(read["unreadable"]) == "Which one?\n\n[poll not captured]"


def test_a_poll_post_with_no_poll_on_the_page_is_labelled_too(read):
    # Reddit's own name for the post's kind is enough to know a poll is missing.
    written = backend._post_body(read["missing"])
    assert written == "[poll not captured]"
    assert backend.NO_POST_TEXT_LABEL not in written


@pytest.mark.parametrize("name", ["closed", "open", "bare", "single", "none"])
def test_a_poll_that_was_read_and_a_post_without_one_get_no_label(read, name):
    assert backend._poll_missed(read[name]) is False
    assert backend.NO_POLL_LABEL not in backend._post_body(read[name])


def test_the_coverage_notes_say_when_the_poll_was_missed(read):
    def notes_for(name):
        notes = []
        backend._append_completeness(notes, read[name], [], {}, True)
        return [note for note in notes if backend.NO_POLL_LABEL in note]

    assert notes_for("unreadable") == [
        "The post is a poll that the scraper could not read; it is labelled "
        "[poll not captured]. Its options and votes are not in this capture."]
    assert notes_for("missing") == notes_for("unreadable")
    assert notes_for("closed") == [] and notes_for("none") == []


def test_a_missed_poll_shows_in_the_whole_result():
    replies = [comment("first", body("<p>Hard to pick.</p>"))]
    md, log, requested = scrape({f"{BASE}/title/": page(POSTS["unreadable"], *replies)})
    head, rest = md.split("## Comments")
    assert "Which one?\n\n[poll not captured]\n\n---\n" in head
    assert "labelled [poll not captured]" in rest.split("## Coverage Notes")[1]


# --- the whole way through --------------------------------------------------- #

def test_the_poll_stands_between_the_post_and_its_comments():
    replies = [comment("first", body("<p>Indian, easily.</p>"))]
    md, log, requested = scrape({f"{BASE}/title/": page(POSTS["closed"], *replies)})
    head, comments = md.split("## Comments")
    assert ("Remove one cuisine for $1 million.\n\n**Poll** — 6464 votes total\n\n"
            "- American Food — 1778 (27.5%)\n") in head
    assert "*Voting closed*\n\n---\n" in head
    assert "- **u/user_first** (3): Indian, easily." in comments
    assert "Marked but not read" not in md  # a poll is read, not merely marked
    assert "[poll not captured]" not in md
    assert [line for line in md.split("\n") if line != line.rstrip()] == []


def test_the_json_backends_polls_are_written_as_before():
    # The legacy converter has its own poll writer, fed by Reddit's JSON.
    post_data = {"id": "x", "subreddit": "s", "title": "T", "author": "op", "score": 1,
                 "num_comments": 0, "selftext": "", "permalink": "/r/s/comments/x/t/",
                 "poll_data": {"total_vote_count": 4, "options": [
                     {"text": "a", "vote_count": 1}, {"text": "b", "vote_count": 3}]}}
    data = [{"data": {"children": [{"data": post_data}]}}, {"data": {"children": []}}]
    assert "**Poll** — 4 votes total\n\n- a — 1 (25.0%)\n- b — 3 (75.0%)" in reddit2md.to_md(data)[1]
