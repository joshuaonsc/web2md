"""The coverage note must ALWAYS emit exactly one completeness marker so a caller
can determine completeness mechanically (never by inferring from the log).

It also says what a reader would otherwise have to guess: why more comments were
captured than Reddit reports, what was marked instead of read, and how many
comments came back unread."""

import pytest

from reddit2md_playwright import (
    NO_TEXT_LABEL,
    _append_coverage_note,
    _is_placeholder,
)

MARKERS = (
    "all expansion controls exhausted",
    "expansion incomplete",
    "depth expansion not requested",
)


def _state(**k):
    base = {"reasons": [], "deeplinks_followed": 0,
            "deeplink_failed": 0, "deeplink_capped": False}
    base.update(k)
    return base


def _comments(n, deleted=0):
    real = [{"author": f"u{i}", "body": "text"} for i in range(max(0, n - deleted))]
    ghosts = [{"author": "[deleted]", "body": "Comment removed by moderator"}
              for _ in range(deleted)]
    return real + ghosts


CASES = [
    (51, 35, _state(deeplinks_followed=12), True),   # notable gap, deep
    (51, 49, _state(deeplinks_followed=2), True),    # small gap, deep
    (51, 51, _state(), True),                        # no gap, deep
    (6, 6, _state(), True),                          # tiny thread, deep
    (0, 7, _state(deeplinks_followed=1), True),      # reported count unavailable
    (0, 0, _state(), True),                          # empty thread
    (51, 40, _state(reasons=["hit the cap"]), True),  # incomplete (reason)
    (99, 80, _state(deeplink_capped=True), True),    # incomplete (deep-link cap)
    (51, 48, _state(), False),                       # no-depth, near complete
    (51, 33, _state(), False),                       # no-depth, notable gap
    (5, 5, _state(), False),                         # no-depth, tiny
]


@pytest.mark.parametrize("reported,n,state,deep", CASES)
def test_exactly_one_marker(reported, n, state, deep):
    notes = []
    _append_coverage_note(notes, {"num_comments": reported}, _comments(n), state, deep)
    markers = [line for line in notes if any(m in line for m in MARKERS)]
    assert len(markers) == 1, notes


def test_incomplete_marker_when_reason_present():
    notes = []
    _append_coverage_note(
        notes, {"num_comments": 51}, _comments(40),
        _state(reasons=["comment loading hit the 50-cycle safety limit"]), True)
    assert any("expansion incomplete" in n for n in notes)


def test_complete_marker_on_clean_full_run():
    notes = []
    _append_coverage_note(notes, {"num_comments": 51}, _comments(49),
                          _state(deeplinks_followed=2), True)
    assert any("all expansion controls exhausted" in n for n in notes)


def _note(reported, comments, state=None, deep=True, post=None):
    notes = []
    _append_coverage_note(
        notes, {"num_comments": reported, **(post or {})}, comments,
        state or _state(), deep)
    return notes


def _marker(notes):
    (line,) = [n for n in notes if any(m in n for m in MARKERS)]
    return line


# --- placeholders: comments that only stand in for one that is gone ---------- #

@pytest.mark.parametrize("body", [
    "[deleted]", "[removed]", "[ Removed by Reddit ]",
    "Comment deleted by user", "Comment removed by moderator",
    "Comment has been removed", "comment removed by Reddit.", "",
])
def test_reddits_wording_for_a_gone_comment_is_a_placeholder(body):
    assert _is_placeholder({"author": "[deleted]", "body": body}) is True
    assert _is_placeholder({"author": "someone", "body": body}) is True


def test_reddits_flag_makes_a_placeholder_whatever_the_text():
    assert _is_placeholder({"author": "x", "body": "anything", "deleted": True}) is True


@pytest.mark.parametrize("body", [
    "real text",
    "My comment was deleted by user error, sorry",
    "They said the post was removed by moderator action.",
    "deleted",
    NO_TEXT_LABEL,
    "[image](https://preview.redd.it/x.jpeg)",
])
def test_a_live_comment_is_not_a_placeholder(body):
    assert _is_placeholder({"author": "someone", "body": body}) is False


def test_a_deleted_account_does_not_make_its_comments_placeholders():
    # The account is gone; the comment's text is still there and still counted.
    assert _is_placeholder({"author": "[deleted]", "body": "real text"}) is False
    # A handle starting with 'u' must NOT be mistaken for deleted (lstrip bug).
    assert _is_placeholder({"author": "username", "body": "real text"}) is False
    assert _is_placeholder({"author": "Uther", "body": "real text"}) is False


# --- more captured than reported --------------------------------------------- #

def _old_thread():
    """Shaped like a real 2018 thread: 267 captured of 231 reported. 41 are
    placeholders, and 47 more are live comments by deleted accounts."""
    live = [{"author": f"u{i}", "body": "text"} for i in range(179)]
    orphaned = [{"author": "[deleted]", "body": "still here"} for _ in range(47)]
    gone = ([{"author": "[deleted]", "body": "Comment deleted by user", "deleted": True}] * 34
            + [{"author": "[deleted]", "body": "Comment has been removed"}] * 4
            + [{"author": "[deleted]", "body": "Comment removed by moderator"}] * 3)
    return live + orphaned + gone


def test_a_surplus_over_the_reported_count_is_explained():
    marker = _marker(_note(231, _old_thread(), _state(deeplinks_followed=21)))
    assert marker.startswith(
        "267 comments captured of 231 reported (41 of the captured are "
        "placeholders for deleted or removed comments, which Reddit's count "
        "leaves out); all expansion controls exhausted")
    assert marker.endswith("Capture complete.")


def test_the_surplus_is_explained_on_an_incomplete_scrape_too():
    marker = _marker(_note(231, _old_thread(), _state(reasons=["hit the 210s time budget"])))
    assert "267 comments captured of 231 reported (41 of the captured are" in marker
    assert "; expansion incomplete (hit the 210s time budget)" in marker


def test_no_explanation_is_offered_when_there_is_no_surplus():
    for reported, n in ((51, 49), (51, 51), (0, 7)):
        marker = _marker(_note(reported, _comments(n, deleted=3)))
        assert "which Reddit's count leaves out" not in marker


def test_no_explanation_is_invented_when_no_placeholder_was_captured():
    marker = _marker(_note(40, _comments(45)))
    assert marker.startswith("45 comments captured of 40 reported; all expansion")


def test_the_shortfall_note_counts_placeholders_not_deleted_accounts():
    comments = (_comments(30)
                + [{"author": "[deleted]", "body": "still here"}] * 5
                + [{"author": "[deleted]", "body": "Comment deleted by user"}] * 2)
    marker = _marker(_note(60, comments))
    assert "includes 2 deleted/removed placeholder comment(s)" in marker


# --- what was marked instead of read ----------------------------------------- #

def test_nothing_is_said_about_media_when_there_is_none():
    notes = _note(10, _comments(10), post={"post_type": "text"})
    assert not any("Marked but not read" in n for n in notes)
    assert len(notes) == 1


def test_media_in_comments_is_counted_by_kind():
    comments = _comments(6) + [
        {"author": "a", "body": "[image](u)", "media": {"image": 1}},
        {"author": "b", "body": "[image](u)\n\n[image](v)", "media": {"image": 2}},
        {"author": "c", "body": "[gif](u)", "media": {"gif": 1}},
        {"author": "d", "body": "words", "media": {}},
    ]
    (line,) = [n for n in _note(10, comments) if "Marked but not read" in n]
    assert line.startswith("Marked but not read: 3 images and 1 GIF in comments.")
    assert "[image](url), [gif](url), [video](url)" in line


@pytest.mark.parametrize("post, said", [
    ({"post_type": "image", "content_href": "https://i.redd.it/a.jpeg"}, "the post's image"),
    ({"post_type": "video", "content_href": "https://v.redd.it/a"}, "the post's video"),
    ({"post_type": "gif", "content_href": "https://v.redd.it/a"}, "the post's GIF"),
    ({"post_type": "gallery", "content_href": "https://www.reddit.com/gallery/a",
      "gallery": ["u1", "u2", "u3"]}, "the post's gallery of 3 images"),
    ({"post_type": "gallery", "gallery": []}, "the post's gallery"),
    ({"post_type": "link", "content_href": "https://www.cnbc.com/x", "domain": "cnbc.com"},
     "the page the post links to (cnbc.com)"),
    ({"post_type": "text", "body_media": {"image": 2}}, "2 images in the post's text"),
])
def test_what_the_post_itself_holds_is_named(post, said):
    (line,) = [n for n in _note(5, _comments(5), post=post) if "Marked but not read" in n]
    assert line.startswith(f"Marked but not read: {said}.")


def test_the_post_and_the_comments_are_listed_together():
    comments = _comments(4) + [{"author": "a", "body": "[video](u)", "media": {"video": 1}}]
    (line,) = [n for n in _note(5, comments, post={"post_type": "image", "content_href": "u"})
               if "Marked but not read" in n]
    assert line.startswith("Marked but not read: the post's image; 1 video in comments.")


# --- comments that came back unread ------------------------------------------ #

def test_unread_comments_are_counted_and_not_called_removed():
    comments = _comments(8) + [{"author": "a", "body": NO_TEXT_LABEL}] * 2
    notes = _note(10, comments)
    (line,) = [n for n in notes if NO_TEXT_LABEL in n]
    assert line == ("2 comments had no text or media the scraper could read and are "
                    "labelled [no text captured]: unread, which is not the same as removed.")
    assert "placeholder" not in _marker(notes)


def test_one_unread_comment_reads_in_the_singular():
    notes = _note(3, _comments(2) + [{"author": "a", "body": NO_TEXT_LABEL}])
    assert any(n.startswith("1 comment had no text or media the scraper could read and is "
                            "labelled") for n in notes)


def test_extra_lines_never_replace_the_one_marker():
    comments = (_comments(4)
                + [{"author": "a", "body": "[image](u)", "media": {"image": 1}},
                   {"author": "b", "body": NO_TEXT_LABEL}])
    notes = _note(6, comments, _state(deeplinks_followed=2),
                  post={"post_type": "link", "content_href": "https://x.test/a"})
    assert len([n for n in notes if any(m in n for m in MARKERS)]) == 1
    assert notes[-1] == _marker(notes)  # the marker closes the notes


# --- one comment's own page: a branch, not a thread --------------------------- #

BRANCH = _state(branch="d51oh8f", deeplinks_followed=1)


def test_a_branch_is_reported_as_a_branch_and_not_set_against_the_thread():
    marker = _marker(_note(994, _comments(7), dict(BRANCH)))
    assert marker == (
        "7 comments captured from one branch of the thread (the comment at this "
        "address and the replies under it; the whole thread reports 994); all "
        "expansion controls exhausted (no 'more replies', 'load more', or "
        "'continue this thread' deep-links remaining). Capture complete (this "
        "branch only).")


def test_a_branch_far_smaller_than_its_thread_is_not_called_a_gap():
    # 7 of 994 would be a "notable gap" for a thread. For a branch it is the point.
    marker = _marker(_note(994, _comments(7, deleted=2), dict(BRANCH)))
    assert "gap" not in marker and "placeholder" not in marker


def test_an_incomplete_branch_says_so_in_the_usual_words():
    state = dict(BRANCH, reasons=["hit the 210s time budget"], deeplink_unvisited=3)
    marker = _marker(_note(994, _comments(40), state))
    assert marker.startswith("40 comments captured from one branch of the thread (")
    assert ("; expansion incomplete (hit the 210s time budget; 3 'continue this "
            "thread' page(s) left unvisited). Renderable comments may be missing.") in marker


def test_a_branch_scraped_without_depth_says_depth_was_not_requested():
    marker = _marker(_note(994, _comments(5), dict(BRANCH), deep=False))
    assert marker.startswith("5 comments captured from one branch of the thread (")
    assert "depth expansion not requested" in marker and "gap" not in marker


def test_a_branch_whose_thread_count_is_unknown_leaves_it_out():
    marker = _marker(_note(0, _comments(3), dict(BRANCH)))
    assert marker.startswith(
        "3 comments captured from one branch of the thread (the comment at this "
        "address and the replies under it); all expansion controls exhausted")


@pytest.mark.parametrize("deep", [True, False])
def test_a_branch_still_has_exactly_one_marker(deep):
    notes = _note(994, _comments(7), dict(BRANCH), deep=deep)
    assert len([n for n in notes if any(m in n for m in MARKERS)]) == 1
