"""Progress reporting from the Playwright backend (no browser: pages are faked)."""

import asyncio

import reddit2md_playwright as backend
from reddit2md_playwright import PlaywrightFetcher, _report

MAIN = "https://www.reddit.com/r/python/comments/abc123/title/"
DEEP1 = "https://www.reddit.com/r/python/comments/abc123/comment/d1/"
DEEP2 = "https://www.reddit.com/r/python/comments/abc123/comment/d2/"


def _recorder():
    seen = []

    async def on_progress(message):
        seen.append(message)

    return seen, on_progress


def _state(on_progress=None):
    return {"reasons": [], "deeplinks_followed": 0, "deeplink_failed": 0,
            "deeplink_capped": False, "deadline": None, "max_runtime": None,
            "on_progress": on_progress}


class LoadingPage:
    """Fakes the calls _load_comments makes; the DOM comment count follows a script."""

    def __init__(self, counts):
        self._counts = list(counts)

    async def evaluate(self, script, *args):
        if script == backend._COUNT_JS:
            return self._counts.pop(0)
        return 0

    async def wait_for_load_state(self, *args, **kwargs):
        return None

    async def wait_for_timeout(self, ms):
        return None


class LinksPage:
    def __init__(self, link_batches, url=MAIN):
        self._link_batches = list(link_batches)
        self.url = url

    async def evaluate(self, script, *args):
        # The shape the page script returns: links worth a page load, and how
        # many hidden ones were left out.
        links = self._link_batches.pop(0) if self._link_batches else []
        return {"cutoffs": links, "shown": [], "skipped": 0}

    async def wait_for_timeout(self, ms):
        return None


def test_report_is_a_noop_without_a_listener():
    asyncio.run(_report(_state(), "anything"))  # must not raise


def test_a_failing_listener_never_fails_the_scrape():
    async def broken(message):
        raise RuntimeError("client went away")

    asyncio.run(_report(_state(broken), "anything"))  # must not raise


def test_main_page_reports_every_pass():
    seen, on_progress = _recorder()
    page = LoadingPage([5, 9, 9, 9])  # grows twice, then settles
    asyncio.run(PlaywrightFetcher()._load_comments(
        page, True, True, 0, 0, _state(on_progress)))
    assert seen == [
        "main page, pass 1: 5 comments loaded",
        "main page, pass 2: 9 comments loaded",
        "main page, pass 3: 9 comments loaded",
        "main page, pass 4: 9 comments loaded",
    ]


def test_continuation_pages_do_not_report_their_own_passes():
    seen, on_progress = _recorder()
    page = LoadingPage([2, 2, 2])
    asyncio.run(PlaywrightFetcher()._load_comments(
        page, True, True, 0, 0, _state(on_progress), light=True))
    assert seen == []


def test_each_continuation_page_is_announced_with_the_running_count():
    seen, on_progress = _recorder()
    fetcher = PlaywrightFetcher()
    pages = {
        DEEP1: [{"name": "t1_b", "parent_id": "t1_a", "body": "x"}],
        DEEP2: [{"name": "t1_c", "parent_id": "t1_a", "body": "y"}],
    }

    async def fake_open_and_scrape(page, url, *args, **kwargs):
        return {"comments": pages[url]}

    fetcher._open_and_scrape = fake_open_and_scrape
    comments = [{"name": "t1_a", "parent_id": "t3_abc123", "body": "top"}]
    asyncio.run(fetcher._follow_deeplinks(
        LinksPage([[DEEP1, DEEP2]]), MAIN, comments, True, True, 0, 0,
        _state(on_progress)))
    assert seen == [
        "loading 'continue this thread' page 1 (1 comments so far)",
        "loading 'continue this thread' page 2 (2 comments so far)",
    ]


def test_a_scrape_opens_by_announcing_the_thread_page():
    seen, on_progress = _recorder()
    fetcher = PlaywrightFetcher()

    async def fake_open_and_scrape(page, url, *args, **kwargs):
        return {"post": {"title": "T", "num_comments": 0}, "comments": []}

    fetcher._open_and_scrape = fake_open_and_scrape
    asyncio.run(fetcher._fetch_on_page(
        LinksPage([]), MAIN, True, True, 0, 0, [], None, None, on_progress))
    assert seen[0] == "loading the thread page"
