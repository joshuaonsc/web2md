"""Tuning-round changes: share-link validation, time-budget marker, self-heal,
legacy .json-URL diagnostic."""

import asyncio

import pytest

import reddit2md
from reddit2md_playwright import (
    PlaywrightFetcher,
    _append_coverage_note,
    _budget_reason,
    _reject_json_endpoint_url,
    fetch_playwright_async,
)

CANONICAL = "https://www.reddit.com/r/python/comments/abc123/title/"
SHARE = "https://www.reddit.com/r/python/s/AbCdEf1234"
JSON_URL = CANONICAL + ".json?limit=500&raw_json=1"


def test_json_endpoint_url_rejected_before_any_navigation():
    class MustNotFetch:
        async def fetch(self, *args, **kwargs):
            raise AssertionError("navigated despite a .json endpoint URL")

    with pytest.raises(reddit2md.Reddit2MdError, match="legacy JSON-endpoint"):
        asyncio.run(fetch_playwright_async(JSON_URL, fetcher=MustNotFetch()))


@pytest.mark.parametrize("url", [
    CANONICAL + ".json",
    CANONICAL + ".json/",
    CANONICAL + ".JSON?raw_json=1",
    "https://www.reddit.com/r/python/comments/abc123.json",
])
def test_json_endpoint_url_shapes_detected(url):
    with pytest.raises(reddit2md.Reddit2MdError, match="legacy JSON-endpoint"):
        _reject_json_endpoint_url(url)


@pytest.mark.parametrize("url", [
    CANONICAL,
    CANONICAL + "?raw_json=1",          # JSON-ish query alone is harmless
    SHARE,
    "https://www.reddit.com/r/python/comments/abc123/parsing_package_json/",
])
def test_plain_urls_not_mistaken_for_json_endpoint(url):
    _reject_json_endpoint_url(url)  # must not raise


def test_plain_url_still_reaches_the_fetcher():
    class Fake:
        async def fetch(self, *args, **kwargs):
            return ("data", ["notes"])

    result = asyncio.run(fetch_playwright_async(CANONICAL, fetcher=Fake()))
    assert result == ("data", ["notes"])


def test_json_backend_still_accepts_json_url():
    # The legacy JSON backend's own URL form must stay valid for it.
    reddit2md.validate_url(JSON_URL)


def test_validate_url_canonical_always_ok():
    reddit2md.validate_url(CANONICAL)
    reddit2md.validate_url(CANONICAL, allow_share=True)


def test_validate_url_share_link_gated():
    reddit2md.validate_url(SHARE, allow_share=True)  # ok with the flag
    with pytest.raises(reddit2md.Reddit2MdError):
        reddit2md.validate_url(SHARE)  # rejected without it (json path)


def test_validate_url_still_rejects_junk():
    for bad in ("https://example.com/foo",
                "https://www.reddit.com/r/python/",
                "not a url"):
        with pytest.raises(reddit2md.Reddit2MdError):
            reddit2md.validate_url(bad, allow_share=True)


def test_budget_reason_text():
    assert "240s time budget" in _budget_reason({"max_runtime": 240})
    assert "time budget" in _budget_reason({})


def test_ensure_context_reuses_live_browser():
    # With a connected browser, _ensure_context must early-return without
    # touching the handles (no relaunch, no playwright import needed).
    f = PlaywrightFetcher()

    class FakeBrowser:
        def is_connected(self):
            return True

    fake_browser, fake_context = FakeBrowser(), object()
    f._browser, f._context, f._pw = fake_browser, fake_context, object()
    asyncio.run(f._ensure_context())
    assert f._browser is fake_browser and f._context is fake_context


def test_time_budget_produces_incomplete_marker():
    # A recorded time-budget reason must surface as the 'expansion incomplete'
    # completeness marker (so a partial return is never reported as complete).
    notes = []
    state = {
        "reasons": [_budget_reason({"max_runtime": 240})],
        "deeplinks_followed": 5, "deeplink_failed": 0, "deeplink_capped": False,
    }
    comments = [{"author": f"u{i}", "body": "x"} for i in range(40)]
    _append_coverage_note(notes, {"num_comments": 100}, comments, state, True)
    joined = " ".join(notes)
    assert "expansion incomplete" in joined
    assert "time budget" in joined
    assert "all expansion controls exhausted" not in joined
