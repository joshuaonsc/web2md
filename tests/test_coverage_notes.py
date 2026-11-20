"""The coverage note must ALWAYS emit exactly one completeness marker so a caller
can determine completeness mechanically (never by inferring from the log).

It also says what a reader would otherwise have to guess: why more comments were
captured than Reddit reports."""

import pytest

from reddit2md_playwright import _append_coverage_note, _is_placeholder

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


@pytest.mark.parametrize("body", [
    "real text",
    "My comment was deleted by user error, sorry",
    "They said the post was removed by moderator action.",
    "deleted",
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
    gone = ([{"author": "[deleted]", "body": "Comment deleted by user"}] * 34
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
