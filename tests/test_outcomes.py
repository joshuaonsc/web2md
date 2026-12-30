"""Every result of both tools says in one word how the call came out, so that a
program can act on it without reading the sentences (web2md_outcomes.py).

No network and no browser: pages, workers and scrapes are stood in for."""

import ast
import asyncio
import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("mcp")

from mcp.shared.memory import (  # noqa: E402
    create_connected_server_and_client_session as connect,
)

import article2md  # noqa: E402
import article2md_extract  # noqa: E402
import article2md_ft  # noqa: E402
import article2md_nyt  # noqa: E402
import article2md_wsj  # noqa: E402
import reddit2md  # noqa: E402
import reddit2md_playwright as backend  # noqa: E402
import server  # noqa: E402
import web2md_outcomes as outcomes  # noqa: E402
from reddit2md_coverage import _REFUSALS, _failure_kind  # noqa: E402
from test_article2md_fetch import FakeResponse, _queue_responses  # noqa: E402
from test_article2md_snapshots import (  # noqa: E402
    CHECK, NEW, OLD, PAID, PRIOR, STORY, TEASER, _dated, _page,
)
from test_article2md_wsj import URL as WSJ_URL, browser_result  # noqa: E402
from test_coverage_notes import _comments, _state  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
THREAD = "https://www.reddit.com/r/python/comments/abc123/title/"
ARTICLE = "https://news.example.com/city/a-story"
ERRORS = (reddit2md.Reddit2MdError, article2md.Article2MdError)
RESULTS = {**outcomes.THREAD_RESULTS, **outcomes.ARTICLE_RESULTS}


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def blocked(*args, **kwargs):
        raise AssertionError("unexpected network access")

    monkeypatch.setattr(article2md, "_resolve", lambda host: {"1.1.1.1"})
    monkeypatch.setattr(article2md.requests.sessions.Session, "request", blocked)


def _call(tool, **arguments):
    async def run():
        async with connect(server.mcp._mcp_server) as client:
            return await client.call_tool(tool, arguments)

    result = asyncio.run(run())
    return result.isError, result.content[0].text


def _failed_kind(text):
    """The kind a failed result gives, read the way the contract says."""
    reason, log = text.split("\n\nDiagnostic log:\n")
    assert "FAILED: " in reason and "Outcome: " not in log
    kinds = re.findall(r"^Outcome: (\w+)$", reason, re.M)
    assert len(kinds) == 1 and reason.endswith(f"\nOutcome: {kinds[0]}")
    assert kinds[0] in outcomes.FAILURES
    return kinds[0]


def _finished_kind(text):
    """The kind a finished result gives: the line above the one with its size."""
    outcome, size, fence = text.splitlines()[-3:]
    assert size.startswith("[size] ") and fence == "```"
    kind = re.fullmatch(r"\[outcome\] (\w+)", outcome)[1]
    assert kind in RESULTS and "\nOutcome: " not in text
    return kind


# --- the vocabulary ----------------------------------------------------------- #

def test_no_kind_means_two_things():
    kinds = [*outcomes.FAILURES, *outcomes.THREAD_RESULTS, *outcomes.ARTICLE_RESULTS]
    assert len(kinds) == len(set(kinds))
    assert all(re.fullmatch(r"[a-z]+(_[a-z]+)*", kind) for kind in kinds)


def test_the_readme_names_every_kind():
    readme = (REPO / "README.md").read_text()
    for kind in (*outcomes.FAILURES, *RESULTS):
        assert f"`{kind}`" in readme, kind


def test_every_failure_raised_for_the_caller_says_what_kind_it_is():
    # A raise that says nothing counts as `internal`, which sends someone to
    # look at the server. That should be a decision, so each one is written out.
    for path in sorted(REPO.glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text())):
            if not (isinstance(node, ast.Call)
                    and ast.unparse(node.func).split(".")[-1]
                    in {error.__name__ for error in ERRORS}):
                continue
            where = f"{path.name}:{node.lineno}"
            kinds = [k.value for k in node.keywords if k.arg == "kind"]
            assert kinds, f"{where} raises an error without kind="
            if isinstance(kinds[0], ast.Constant):
                assert kinds[0].value in outcomes.FAILURES, where


@pytest.mark.parametrize("error", ERRORS)
def test_an_error_keeps_its_message_and_an_unknown_kind_counts_as_internal(error):
    assert (str(error("gone", kind="not_found")), error("gone", kind="not_found").kind) == (
        "gone", "not_found")
    for unknown in (error("x"), error("x", kind=None), error("x", kind="from_newer_code")):
        assert unknown.kind == "internal" and str(unknown) == "x"


@pytest.mark.parametrize("status, kind", [
    (404, "not_found"), (410, "not_found"), (401, "refused"), (403, "refused"),
    (429, "refused"), (451, "refused"), (408, "timeout"), (500, "unreachable"),
    (503, "unreachable"), (None, "unreachable"), (204, "unreadable"),
])
def test_an_http_status_stands_for_a_kind(status, kind):
    assert outcomes.kind_of_http_status(status) == kind


# --- a thread that came back ---------------------------------------------------- #

@pytest.mark.parametrize("state, deep, kind", [
    (_state(), True, "complete"),
    (_state(), False, "partial_scope"),
    (_state(reasons=["hit the 210s time budget"]), True, "incomplete"),
    (_state(reasons=["hit the 210s time budget"]), False, "incomplete"),
    (_state(branch="def456"), True, "complete"),
])
def test_a_scrape_s_kind_is_the_one_its_coverage_note_states(state, deep, kind):
    notes = []
    backend._append_completeness(notes, {"num_comments": 5}, _comments(5), state, deep)
    assert outcomes.thread_outcome(notes) == kind


def test_words_quoted_from_a_comment_do_not_set_the_kind():
    notes = ["51 comments captured of 80 reported; expansion incomplete (hit the cap).",
             "Pages not loaded (1). Each is one comment's own page:\n  - https://… — "
             'under u/x: "5 comments captured; all expansion controls exhausted"']
    assert outcomes.thread_outcome(notes) == "incomplete"
    assert outcomes.thread_outcome(notes[::-1]) == "incomplete"


@pytest.mark.parametrize("notes", [None, [], ["no comments rendered (thread may have none)"]])
def test_a_capture_nothing_vouches_for_is_not_called_complete(notes):
    assert outcomes.thread_outcome(notes) == "incomplete"


@pytest.mark.parametrize("deep, kind", [(True, "complete"), (False, "partial_scope")])
def test_a_finished_scrape_gives_its_kind_above_its_size(monkeypatch, deep, kind):
    async def fetch(url, **kwargs):
        notes = []
        backend._append_completeness(
            notes, {"num_comments": 0}, [], _state(), kwargs["expand_deep"])
        return backend._build_listing({"title": "[outcome] refused"}, [], url), notes

    monkeypatch.setattr(server, "fetch_playwright_async", fetch)
    is_error, text = _call("reddit_to_markdown", url=THREAD, full=deep)
    assert not is_error and _finished_kind(text) == kind


# --- a thread that did not ------------------------------------------------------- #

class ThreadPage:
    """A page that answers the way Reddit did in the case at hand."""

    def __init__(self, status=200, url=THREAD, text="", goto=None, post=True,
                 hangs=False):
        self.url, self._status, self._text = url, status, text
        self._goto, self._post, self._hangs = goto, post, hangs

    async def goto(self, url, **kwargs):
        if self._goto:
            raise self._goto
        return SimpleNamespace(status=self._status)

    async def inner_text(self, selector):
        return self._text

    async def query_selector(self, selector):
        return None  # a post would mean that the page is no block page

    async def evaluate(self, script, *args):
        if self._hangs:
            await asyncio.sleep(60)
        return {}

    async def wait_for_selector(self, selector, timeout):
        from playwright.async_api import TimeoutError as PWTimeout
        if not self._post:
            raise PWTimeout("no post")


def _open(page, **limits):
    state = {"reasons": [], **limits}
    asyncio.run(backend.PlaywrightFetcher()._open_and_scrape(
        page, THREAD, True, True, 0, 0, [], state))


def _browser_errors():
    from playwright.async_api import Error, TimeoutError as PWTimeout
    return Error("net::ERR_CONNECTION_RESET"), PWTimeout("too slow")


def test_what_reddit_did_to_a_page_sets_the_kind():
    reset, slow = _browser_errors()
    for page, kind in (
        (ThreadPage(status=404), "not_found"),
        (ThreadPage(status=429), "refused"),
        (ThreadPage(status=403), "refused"),
        (ThreadPage(status=503), "unreachable"),
        (ThreadPage(url="https://www.reddit.com/login/?dest=x"), "refused"),
        (ThreadPage(text="You've been blocked by network security."), "refused"),
        (ThreadPage(goto=reset), "unreachable"),
        (ThreadPage(goto=slow), "timeout"),
        (ThreadPage(post=False), "unreadable"),
    ):
        with pytest.raises(reddit2md.Reddit2MdError) as failure:
            _open(page)
        assert failure.value.kind == kind, failure.value
        # The walk over continuation pages stops at a refusal by the words of
        # the message. The two readings of one failure have to agree.
        assert (_failure_kind(str(failure.value)) in _REFUSALS) == (kind == "refused")


def test_a_page_that_hangs_crashes_or_takes_too_long_sets_the_kind(monkeypatch):
    from playwright.async_api import Error

    monkeypatch.setattr(backend.settings, "SCRIPT_LIMIT_S", 0.05)
    for page, limits, kind in (
        (ThreadPage(hangs=True), {}, "timeout"),
        (ThreadPage(hangs=True), {"hard_stop": backend.time.monotonic()}, "timeout"),
        (ThreadPage(goto=Error("Page.goto: Page crashed")), {}, "timeout"),
        (ThreadPage(goto=Error("Page.goto: Target page, context or browser has been closed")),
         {}, "timeout"),
    ):
        with pytest.raises(reddit2md.Reddit2MdError) as failure:
            _open(page, **limits)
        assert failure.value.kind == kind, failure.value


@pytest.mark.parametrize("arguments", [
    {"url": "https://example.com/not-reddit"},  # its reason runs over three lines
    {"url": THREAD + ".json"},
    {"url": THREAD, "backend": "bogus"},
])
def test_a_reddit_call_that_has_to_be_corrected_says_so(arguments):
    is_error, text = _call("reddit_to_markdown", **arguments)
    assert is_error and _failed_kind(text) == "bad_request"


@pytest.mark.parametrize("err, kind", [
    ("HTTP 403", "refused"),
    ("HTTP 429 (still rate-limited after 6 retries)", "refused"),
    ("HTTP 404", "not_found"),
    ("HTTPSConnectionPool(...): Read timed out. (read timeout=30)", "timeout"),
    ("Failed to establish a new connection", "unreachable"),
])
def test_the_json_backend_s_failures_have_kinds_too(monkeypatch, err, kind):
    monkeypatch.setattr(reddit2md, "_http_get", lambda url, ctx=None: (None, err))
    is_error, text = _call("reddit_to_markdown", url=THREAD, backend="json")
    assert is_error and _failed_kind(text) == kind
    assert f"FAILED: initial fetch failed: {err} (" in text


def test_an_unplanned_error_in_a_scrape_arrives_as_a_failure_with_its_log(
        monkeypatch, capsys):
    async def fetch(url, **kwargs):
        print("[load] cycle 1: 3 comments in DOM", file=sys.stderr)
        raise RuntimeError("Target page, context or browser has been closed")

    monkeypatch.setattr(server, "fetch_playwright_async", fetch)
    is_error, text = _call("reddit_to_markdown", url=THREAD)
    assert is_error and _failed_kind(text) == "internal"
    assert ("FAILED: Reddit conversion crashed (RuntimeError: Target page, context or "
            "browser has been closed)\nOutcome: internal\n") in text
    assert "[load] cycle 1: 3 comments in DOM" in text.split("Diagnostic log:")[1]
    assert "reddit_to_markdown crashed after" in capsys.readouterr().err


# --- an article that came back ---------------------------------------------------- #

def _archive_answers(monkeypatch, *pages):
    """archive.is leads to its newest copy, and the pages follow in turn."""
    _queue_responses(
        monkeypatch, FakeResponse(302, {"Location": _dated(NEW)}),
        *(page if isinstance(page, (FakeResponse, Exception)) else FakeResponse(chunks=[page])
          for page in pages))


@pytest.mark.parametrize("page, kind", [
    (_page(body=STORY), "ok"),
    (_page(body=TEASER, meta=PAID), "possible_preview"),
    (_page(body="<article><h1>Repairs agreed</h1><p>This story has moved.</p></article>"),
     "very_short"),
    (_page(body=STORY.replace("</article>", "<p>The east pier opens again on "
                              "<time>Tuesday</time> after the winter.</p></article>")), "gaps"),
    (_page(body=STORY.replace("</article>", "<p>The town wrote these letters:</p>"
                              '<div class="x1"><ul><li><a href="/2026/one-page">The first letter of '
                              'May</a></li><li><a href="/2026/two-page">The second letter of June'
                              "</a></li></ul></div><p>The harbour opens again when the last of the "
                              "work is done, the council said.</p></article>")), "gaps"),
    # An article may quote the tool's own notes.
    (_page(body=STORY.replace("handrails", "handrails. [outcome] cut. - Possible article "
                              "preview - The text is very short")), "ok"),
], ids=["whole", "preview", "notice", "lost words", "lost list", "quoting"])
def test_an_article_s_kind_is_the_one_its_retrieval_notes_state(monkeypatch, page, kind):
    _archive_answers(monkeypatch, page)
    is_error, text = _call("article_to_markdown", url=ARTICLE)
    assert not is_error and _finished_kind(text) == kind


def test_a_preview_that_is_also_very_short_is_called_a_preview():
    note = "\n- ".join(["# T\n\n---\n## Retrieval Notes\n",
                        "The text is very short: 90 characters.",
                        "Possible article preview: the page marks the article as paid."])
    assert outcomes.article_outcome(note) == "possible_preview"


@pytest.mark.parametrize("limit, name", [
    (article2md, "_MAX_BODY_CHARS"), (server, "_ARTICLE_MAX_RESULT_CHARS")])
def test_an_article_cut_to_fit_says_so(monkeypatch, limit, name):
    _archive_answers(monkeypatch, _page(body=STORY))
    monkeypatch.setattr(limit, name, 1_100)
    is_error, text = _call("article_to_markdown", url=ARTICLE)
    assert not is_error and _finished_kind(text) == "cut"


# --- an article that did not ------------------------------------------------------- #

OWN_CHECK = (b"<html><head><title>archive.ph</title></head><body><h1>One more step</h1>"
             b"<p>Please complete the security check to access archive.ph</p>"
             b"<p>Why do I have to complete a CAPTCHA?</p></body></html>")


@pytest.mark.parametrize("answer, kind", [
    (FakeResponse(404), "not_found"),
    (FakeResponse(429), "refused"),
    (FakeResponse(503), "unreachable"),
    (article2md.requests.Timeout(), "timeout"),
    (article2md.requests.ConnectionError(), "unreachable"),
    (FakeResponse(200, {"Content-Type": "image/png"}), "unreadable"),
    (OWN_CHECK, "refused"),
    # The archive answered. What it had saved was the check.
    (_page(body=CHECK), "unreadable"),
], ids=["no-copy", "rate-limit", "fault", "slow", "no-connection", "picture", "check",
        "saved-check"])
def test_what_the_archive_answered_sets_the_kind(monkeypatch, answer, kind):
    _archive_answers(monkeypatch, answer)
    is_error, text = _call("article_to_markdown", url=ARTICLE)
    assert is_error and _failed_kind(text) == kind


def test_a_check_page_a_publisher_answered_with_is_a_refusal(monkeypatch):
    check = "<html><body>Please enable JS and disable any ad blocker</body></html>"
    browser_result(monkeypatch, {"status": "ok", "url": WSJ_URL, "html": check})
    is_error, text = _call("article_to_markdown", url=WSJ_URL, vault="wsj_referrer")
    assert "Wall Street Journal returned a human-check page" in text
    assert is_error and _failed_kind(text) == "refused"


@pytest.mark.parametrize("snapshot, pages, kind", [
    # The skipped copies follow the reason on lines of their own.
    ("latest_readable", [_page(body=CHECK, prior=PRIOR), FakeResponse(429)], "refused"),
    ("latest_readable", [_page(body=CHECK)], "unreadable"),
    (OLD, [_page(body=STORY)], "not_found"),
    (NEW, [_page(body=CHECK)], "unreadable"),
], ids=["refused-on-the-way", "nothing-earlier", "another-copy", "saved-check"])
def test_a_search_for_a_copy_ends_with_the_kind_of_what_ended_it(
        monkeypatch, snapshot, pages, kind):
    _archive_answers(monkeypatch, *pages)
    is_error, text = _call("article_to_markdown", url=ARTICLE, snapshot=snapshot)
    assert is_error and _failed_kind(text) == kind


@pytest.mark.parametrize("arguments", [
    {"url": "file:///etc/hosts"},
    {"url": "https://0x7f.1/story"},
    {"url": ARTICLE, "snapshot": "yesterday"},
    {"url": ARTICLE, "vault": "ft_app"},
    {"url": ARTICLE, "vault": "wsj_referrer"},
    {"url": ARTICLE, "vault": "wapo_crawler"},
    {"url": ARTICLE, "vault": "nyt_bpc"},
])
def test_an_article_call_that_has_to_be_corrected_says_so(arguments):
    is_error, text = _call("article_to_markdown", **arguments)
    assert is_error and _failed_kind(text) == "bad_request"


def test_an_address_the_caller_did_not_choose_is_not_the_caller_s_to_correct(monkeypatch):
    # A name server that answers for the archive with a local address, as an
    # ad blocker's does, leaves the caller with nothing to change.
    monkeypatch.setattr(article2md, "_resolve", lambda host: (
        {"0.0.0.0"} if host == "archive.is" else {"1.1.1.1"}))
    is_error, text = _call("article_to_markdown", url=ARTICLE)
    assert "FAILED: refusing 'archive.is': it does not point to a public" in text
    assert is_error and _failed_kind(text) == "unreachable"
    monkeypatch.setattr(article2md, "_resolve", lambda host: {"127.0.0.1"})
    is_error, text = _call("article_to_markdown", url=ARTICLE)
    assert is_error and _failed_kind(text) == "bad_request"


def test_a_call_that_finds_the_article_service_taken_is_told_it_is_busy(monkeypatch):
    monkeypatch.setattr(article2md, "_acquire_article_lock", lambda cancel_event: False)
    is_error, text = _call("article_to_markdown", url=ARTICLE)
    assert is_error and _failed_kind(text) == "busy"


def test_an_unplanned_error_in_an_article_call_is_internal(monkeypatch):
    def build(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(article2md, "build_markdown", build)
    is_error, text = _call("article_to_markdown", url=ARTICLE)
    assert is_error and _failed_kind(text) == "internal"
    assert "FAILED: article conversion crashed (RuntimeError: boom)\nOutcome: internal\n" in text


BROWSERS = [
    (article2md_ft, "ft_app",
     "https://www.ft.com/content/12345678-90ab-4cde-8f01-234567890abc"),
    (article2md_wsj, "wsj_referrer", "https://www.wsj.com/world/a-made-up-story-1234abcd"),
    (article2md_nyt, "nyt_bpc", "https://www.nytimes.com/2026/01/02/world/a-made-up-story.html"),
]


@pytest.mark.parametrize("module, vault, url", BROWSERS, ids=[row[1] for row in BROWSERS])
def test_a_browser_process_hands_its_kind_over_with_its_reason(
        monkeypatch, module, vault, url):
    """The browsers for articles run in processes of their own, so the kind
    crosses with the message."""
    def render(address):
        raise article2md.Article2MdError("the site returned HTTP 403", kind="refused")

    written = []
    monkeypatch.setattr(module, "render", render)
    monkeypatch.setattr(module, "sys", SimpleNamespace(
        stdin=SimpleNamespace(read=lambda: json.dumps({"url": url})),
        stdout=SimpleNamespace(buffer=SimpleNamespace(
            write=written.append, flush=lambda: None))))
    module.main()
    handed_over = json.loads(written[0])
    monkeypatch.setattr(article2md, "_run_worker", lambda *args: handed_over)
    is_error, text = _call("article_to_markdown", url=url, vault=vault)
    assert is_error and _failed_kind(text) == "refused"
    assert "FAILED: the site returned HTTP 403\n" in text


@pytest.mark.parametrize("module, status, kind", [
    (module, status, kind) for module, _, _ in BROWSERS
    for status, kind in ((403, "refused"), (404, "not_found"), (502, "unreachable"),
                         (None, "unreachable"))])
def test_a_publisher_s_status_sets_the_kind(module, status, kind):
    answer = SimpleNamespace(status=status) if status else None
    page = SimpleNamespace(goto=lambda *args, **kwargs: answer)
    with pytest.raises(article2md.Article2MdError) as failure:
        module._read_page(page, "https://app.ft.com/content/x")
    assert failure.value.kind == kind


@pytest.mark.parametrize("shown, kind", [
    ("ft_app requires sign-in, a subscription or a human check", "refused"),
    ("ft_app could not load the requested article", "unreadable"),
])
def test_an_ft_page_that_will_not_show_the_article_sets_the_kind(monkeypatch, shown, kind):
    assert shown in article2md_ft._READ_ARTICLE
    monkeypatch.setattr(article2md_ft, "_SETTLE_SECONDS", 0)
    page = SimpleNamespace(
        url="https://app.ft.com/content/x", goto=lambda *a, **k: SimpleNamespace(status=200),
        evaluate=lambda *args: {"error": shown}, wait_for_timeout=lambda ms: None)
    with pytest.raises(article2md.Article2MdError) as failure:
        article2md_ft._read_page(page, page.url)
    assert failure.value.kind == kind


# --- kinds that a reader found wrong ------------------------------------------------ #

@pytest.mark.parametrize("status", [400, 405, 414, 422])
def test_a_status_about_the_request_is_no_refusal(status):
    assert outcomes.kind_of_http_status(status) == "unreadable"


@pytest.mark.parametrize("message, kind", [
    ("BrowserType.launch: Target page, context or browser has been closed", "internal"),
    ("Page.goto: Target page, context or browser has been closed", "timeout"),
    ("Page.goto: Page crashed", "timeout"),
    ("Page.goto: Target crashed", "timeout"),
    ("Page.goto: Navigation failed because page crashed!", "timeout"),
    ("Page.goto: net::ERR_CONNECTION_REFUSED at https://www.example.com/", "unreachable"),
    ("Page.goto: net::ERR_INTERNET_DISCONNECTED at https://www.example.com/why-it-crashed",
     "unreachable"),
])
def test_a_browser_that_does_not_run_is_not_a_site_that_does_not_answer(message, kind):
    assert outcomes.kind_of_browser_error(message) == kind


def test_a_page_that_goes_quiet_half_way_ran_out_of_time():
    import requests
    from urllib3.exceptions import ProtocolError, ReadTimeoutError

    quiet = requests.ConnectionError(ReadTimeoutError(None, None, "Read timed out."))
    assert article2md._broken_read_kind(quiet) == "timeout"
    for error in (requests.ConnectionError(ProtocolError("broken")), requests.ConnectionError()):
        assert article2md._broken_read_kind(error) == "unreachable"


@pytest.mark.parametrize("address", [
    "https://[reddit.com/r/a/comments/abc", "https://www.reddit.com]/r/a/comments/abc",
])
def test_an_address_that_cannot_be_taken_apart_is_a_bad_request(address):
    is_error, text = _call("reddit_to_markdown", url=address)
    assert is_error and "FAILED: " in text and "Outcome: bad_request" in text


def test_a_block_page_a_publisher_answered_with_is_a_refusal():
    page = ("<html><head><title>Attention Required!</title></head><body>"
            "<h1>Sorry, you have been blocked</h1><h2>Why have I been blocked?</h2>"
            "</body></html>")
    result = article2md_extract._extract(
        page.encode(), "https://www.washingtonpost.com/a/", "https://www.washingtonpost.com/a/",
        "text/html; charset=utf-8", wapo_direct=True)
    assert "a page saying access was blocked" in result["error"]
    assert article2md._page_failure_kind(result["status"], result["error"]) == "refused"
