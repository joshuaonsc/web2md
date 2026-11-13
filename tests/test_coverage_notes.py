"""The coverage note must ALWAYS emit exactly one completeness marker so a caller
can determine completeness mechanically (never by inferring from the log)."""

import pytest

from reddit2md_playwright import _append_coverage_note, _is_deleted_comment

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


def test_deleted_detection_no_username_corruption():
    assert _is_deleted_comment({"author": "[deleted]", "body": ""}) is True
    assert _is_deleted_comment({"author": "bob", "body": "[removed]"}) is True
    # A handle starting with 'u' must NOT be mistaken for deleted (lstrip bug).
    assert _is_deleted_comment({"author": "username", "body": "real text"}) is False
    assert _is_deleted_comment({"author": "Uther", "body": "real text"}) is False
