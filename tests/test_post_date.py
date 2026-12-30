"""The date of the post itself, beside the time of the scrape.

Reddit's page carries it on the post as `created-timestamp`. The value here has
the form a live page gave on 2026-12-30. The first test runs in headless
Chromium against a fake page, like test_fake_reddit.py, and is skipped without
it; the rest need no browser.
"""

import time

import pytest

import reddit2md
from reddit2md_playwright import _build_listing
from test_fake_reddit import BASE, scrape
from test_media_markers import body, comment, page, post

URL = f"https://www.reddit.com{BASE}/title/"
STAMP = "2018-07-25T17:13:36.845000+0000"


@pytest.fixture(autouse=True)
def a_server_in_chicago(monkeypatch):
    if not hasattr(time, "tzset"):
        pytest.skip("this system cannot change its time zone for a test")
    monkeypatch.setenv("TZ", "America/Chicago")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def _header(post_fields):
    """The lines of a result above its text."""
    md = reddit2md.to_md(_build_listing({"title": "T", **post_fields}, [], URL))[1]
    return md.split("\n---\n## Comments")[0].split("\n")


def test_the_post_s_date_is_read_from_the_page_and_shown():
    dated = post(f'post-type="text" created-timestamp="{STAMP}"')
    md, _, _ = scrape({f"{BASE}/title/": page(dated, comment("a", body("<p>hello</p>")))})
    lines = md.split("\n")
    at = lines.index("*Posted: 2018-07-25T12:13:36-05:00*")
    # Between the line on the post and the time of the scrape, set off from both.
    assert lines[at - 2].startswith("*u/op in r/test") and lines[at - 1] == ""
    assert lines[at + 1] == "" and lines[at + 2].startswith("*Recorded: ")
    assert md.count("Posted: ") == 1  # the post's date only


@pytest.mark.parametrize("stamp, shown", [
    (STAMP, "2018-07-25T12:13:36-05:00"),
    ("2018-07-25T17:13:36+0000", "2018-07-25T12:13:36-05:00"),
    ("2018-07-25T17:13:36.845Z", "2018-07-25T12:13:36-05:00"),
    # The clock of the season the post was made in, and its day there.
    ("2018-01-01T03:00:00.000000+0000", "2017-12-31T21:00:00-06:00"),
])
def test_the_date_is_on_the_server_s_clock(stamp, shown):
    assert f"*Posted: {shown}*" in _header({"created": stamp})


@pytest.mark.parametrize("fields", [
    {}, {"created": ""}, {"created": None}, {"created": "yesterday"},
    {"created": "2018-07-25"}, {"created": "2018-07-25T17:13:36"},
    {"created": "0001-01-01T00:00:00.000000+0000"},
], ids=["none", "empty", "null", "words", "no-time", "no-offset", "before-any-clock"])
def test_without_a_date_that_can_be_read_there_is_no_line_for_it(fields):
    header = _header(fields)
    assert not [line for line in header if "Posted" in line]
    at = header.index("*u/[unknown] in r/test — 0 pts, 0 comments*")
    assert header[at + 1] == "" and header[at + 2].startswith("*Recorded: ")


def test_the_json_backend_s_date_is_shown_the_same_way():
    data = [{"data": {"children": [{"data": {
        "id": "p1", "subreddit": "test", "title": "T", "author": "op", "score": 1,
        "num_comments": 0, "selftext": "", "permalink": f"{BASE}/title/",
        # Reddit's JSON also holds `created`, which is not this moment.
        "created": 1532567616.0, "created_utc": 1532538816.0,
    }}]}}, {"data": {"children": []}}]
    assert "*Posted: 2018-07-25T12:13:36-05:00*" in reddit2md.to_md(data)[1].split("\n")
