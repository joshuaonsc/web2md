"""FT app fixtures use only made-up pages. No FT account or live site needed."""

import socket
import sys
import threading
from types import SimpleNamespace

import pytest

import article2md as article
import article2md_ft as ft


ID = "12345678-90ab-4cde-8f01-234567890abc"
OTHER = "11111111-2222-3333-4444-555555555555"
URL = "https://www.ft.com/content/" + ID
APP = "https://app.ft.com/content/" + ID
STORY = """
<article data-content-id="STORY_ID">
  <h1 class="o-topper__headline">The bridge opens</h1>
  <div class="o-topper__standfirst">Work began on both banks last winter.</div>
  <figure class="o-topper__visual"><img src="/lead.jpg" alt="The new bridge">
    <figcaption>Opening day on the river.</figcaption></figure>
  <div class="article-info">
    <p class="article-info__byline">Jean Example and A. Writer</p>
    <div class="article-info__timestamp-item article-info__updated-timestamp">
      <time datetime="2026-12-14T14:09:00Z">Updated</time></div>
    <div class="article-info__timestamp-item">
      <time datetime="2026-12-13T21:00:07.986Z">Sunday</time></div>
  </div>
  <article class="n-content-body">
    <p>Traffic crossed the river this morning for the first time in two years,
    after the work on the bridge was finished <a href="/news">ahead of schedule</a>.</p>
    <div style="display:none">Hidden sentence.</div>
    <figure><button><picture><img src="https://images.ft.com/test.jpg" alt="Two boats"></picture></button>
      <dialog>Zoom this picture.</dialog><figcaption>The first crossing.</figcaption></figure>
    <p>The council said that the footpath on the <strong>north bank</strong>
    will stay open throughout the winter for people who walk to school.</p>
    <h2>Next steps</h2>
    <p>Engineers are still working on the last stretch of the road and expect
    it to be finished before the end of next month.</p>
  </article>
  <p>Read the comments here.</p>
</article>
""".replace("STORY_ID", ID)
NEIGHBOR = STORY.replace(ID, OTHER).replace("The bridge opens", "An unrelated report").replace(
    "Traffic crossed", "Other news"
)


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def unwanted(*args, **kwargs):
        pytest.fail("Unexpected network or archive call")

    monkeypatch.setattr(article, "_fetch_archive_html", unwanted)
    monkeypatch.setattr(article, "_extract_archive_content", unwanted)
    monkeypatch.setattr(article, "_resolve", lambda host: {"8.8.8.8"})
    monkeypatch.setattr(socket, "getaddrinfo", unwanted)


@pytest.mark.parametrize("url", [
    URL, APP, URL + "?syn-campaign=1&edition=uk#chart",
    "http://ft.com/content/" + ID + "/", "HTTPS://WWW.FT.COM/content/" + ID.upper(),
])
def test_only_the_article_id_goes_to_the_app(url):
    assert article._ft_app_url(url) == APP


@pytest.mark.parametrize("url", [
    "https://other.example/content/" + ID, URL + "/more", URL + "%2fanything",
    "https://www.ft.com:8000/content/" + ID, "https://ft.com.evil.example/content/" + ID,
    "https://a@www.ft.com/content/" + ID, "https://@ft.com/content/" + ID,
    "https://ft.com/content/abc", "https://ft.com/markets", "https://app.ft.com/",
    "https://www.ft.com/content/" + ID + "\n/fake", "file://ft.com/content/" + ID,
    "https://www.ft.com/content/" + ID.replace("-", ""), "https://[ft.com",
])
def test_rejects_other_inputs_before_opening_browser_or_resolving_them(monkeypatch, url):
    monkeypatch.setattr(article, "_resolve", lambda host: pytest.fail("DNS lookup"))
    monkeypatch.setattr(article, "_run_worker", lambda *args: pytest.fail("Worker started"))
    with pytest.raises(article.Article2MdError, match="ft_app requires"):
        article.build_markdown(url, vault="ft_app", allow_local=True)


def test_ft_does_not_relax_the_public_address_check(monkeypatch):
    monkeypatch.setattr(article, "_resolve", lambda host: {"127.0.0.1"})
    with pytest.raises(article.Article2MdError, match="public internet"):
        article.fetch_article(URL, vault="ft_app", allow_local=True)


@pytest.mark.parametrize("url,method,kind,allowed", [
    (APP, "GET", "document", True),
    (APP.replace(ID, OTHER), "GET", "document", False),
    ("https://app.ft.com/site.js", "GET", "script", True),
    ("https://app-api.ft.com/onlinecheck", "HEAD", "fetch", True),
    ("https://app-api.ft.com/article/" + ID, "GET", "xhr", True),
    ("https://app-api.ft.com/article/" + OTHER, "GET", "xhr", False),
    ("https://app.ft.com/site.js", "POST", "fetch", False),
    ("https://app.ft.com/private", "GET", "document", False),
    ("https://app.ft.com.evil.test/abc", "GET", "fetch", False),
    ("https://app.ft.com:1234/abc", "GET", "fetch", False),
    ("https://127.0.0.1/", "GET", "xhr", False),
    ("https://archive.is/newest/", "GET", "fetch", False),
    ("http://app.ft.com/", "GET", "fetch", False),
    ("https://app.ft.com/image.png", "GET", "image", False),
])
def test_browser_request_boundary(url, method, kind, allowed):
    assert ft._allowed(url, method, kind, APP) is allowed


def test_browser_guard_stops_cross_frame_requests_and_redirects():
    # The browser must never follow a Location before the address check.
    callbacks, commands = {}, []
    session = SimpleNamespace(
        send=lambda command, args: commands.append((command, args)),
        on=lambda event, callback: callbacks.update({event: callback}),
        remove_listener=lambda event, callback: callbacks.pop(event),
    )
    context = SimpleNamespace(
        route=lambda pattern, callback: callbacks.update(request=callback),
        route_web_socket=lambda pattern, callback: callbacks.update(socket=callback),
        new_cdp_session=lambda page: session,
    )
    page = SimpleNamespace(main_frame=object())
    stop = ft._guard(context, page, APP)
    actions = []
    request = SimpleNamespace(url=APP, method="GET", resource_type="document", frame=object())
    route = SimpleNamespace(
        request=request, abort=lambda: actions.append("stop"),
        continue_=lambda: actions.append("read"),
    )
    callbacks["request"](route)
    request.frame = page.main_frame
    callbacks["request"](route)
    callbacks["socket"](SimpleNamespace(close=lambda: actions.append("close")))
    assert actions == ["stop", "read", "close"]
    for status in (200, 301, 302, 307, 308):
        callbacks["Fetch.requestPaused"]({"requestId": "r", "responseStatusCode": status})
        assert commands[-1][0] == ("Fetch.continueRequest" if status == 200 else "Fetch.failRequest")
    stop()
    assert "Fetch.requestPaused" not in callbacks


def test_ft_errors_and_cancellation_stop_with_one_source(monkeypatch):
    calls = []

    def worker(filename, request, html, seconds, stage, cancel):
        calls.append((filename, request))
        return {"status": "error", "error": "ft_app could not load the requested article"}

    monkeypatch.setattr(article, "_run_worker", worker)
    with pytest.raises(article.Article2MdError, match="could not load"):
        article.build_markdown(URL, vault="ft_app")
    cancelled = threading.Event()
    cancelled.set()
    with pytest.raises(article.Article2MdError, match="cancelled"):
        article.build_markdown(URL, vault="ft_app", cancel_event=cancelled)
    assert calls == [("article2md_ft.py", {"url": APP})]
    assert not article._ARTICLE_LOCK.locked()


def test_ft_obeys_the_render_budget_and_cleans_up(monkeypatch, tmp_path):
    # Use an offline slow child in place of Chromium.
    script = tmp_path / "article2md_ft.py"
    script.write_text("import time\ntime.sleep(10)\n")
    monkeypatch.setattr(article, "__file__", str(tmp_path / "article2md.py"))
    monkeypatch.setattr(article, "_MAX_FETCH_SECONDS", 0.2)
    with pytest.raises(article.Article2MdError, match="FT app rendering exceeded"):
        article.fetch_article(URL, vault="ft_app")
    assert not article._ACTIVE_EXTRACTORS
    assert not article._ARTICLE_LOCK.locked()


def _stand_in_browser(monkeypatch, tmp_path, lines):
    """Run `lines` where the article module would run its browser worker."""
    (tmp_path / "article2md_ft.py").write_text("".join(line + chr(10) for line in lines))
    monkeypatch.setattr(article, "__file__", str(tmp_path / "article2md.py"))


@pytest.mark.parametrize("lines, reason", [
    (["raise SystemExit(3)"], r"^FT app rendering stopped without a result \(exit 3\)$"),
    (["print('no result here')"], "^FT app rendering returned an invalid result$"),
    (["print('[1, 2]')"], "^FT app rendering returned an invalid result$"),
])
def test_a_browser_that_stops_is_reported_as_the_browser(monkeypatch, tmp_path, lines, reason):
    """One function runs the browser and the extractor. Its failures named the
    extractor whichever of them had stopped, so a browser that crashed read as
    a fault in the extraction."""
    _stand_in_browser(monkeypatch, tmp_path, lines)
    with pytest.raises(article.Article2MdError, match=reason):
        article.fetch_article(URL, vault="ft_app")
    assert not article._ACTIVE_EXTRACTORS
    assert not article._ARTICLE_LOCK.locked()


def test_a_browser_that_cannot_start_is_reported_as_the_browser(monkeypatch):
    def refuse(*args, **kwargs):
        raise OSError("no such program")

    monkeypatch.setattr(article.subprocess, "Popen", refuse)
    with pytest.raises(article.Article2MdError, match="^could not start FT app rendering$"):
        article.fetch_article(URL, vault="ft_app")
    assert not article._ARTICLE_LOCK.locked()


def test_what_the_browser_prints_is_logged_under_its_name(monkeypatch, tmp_path, capsys):
    _stand_in_browser(monkeypatch, tmp_path, [
        "import sys",
        "print('first', file=sys.stderr)",
        "print('second', file=sys.stderr)",
        "raise SystemExit(1)",
    ])
    with pytest.raises(article.Article2MdError, match="^FT app rendering stopped"):
        article.fetch_article(URL, vault="ft_app")
    err = capsys.readouterr().err
    assert "[article2md] FT app rendering emitted 2 stderr lines" in err
    assert "[article2md] FT app rendering: first" in err
    assert "extract" not in err


def test_a_note_that_repeats_is_given_once_with_its_count(monkeypatch):
    """The page script writes one identical line for each picture it has no
    address for, and the Retrieval Notes repeated it as often."""
    no_link = "An FT figure had no usable image link. Its caption is included in the text."
    media = "An interactive or media element in the FT article was left out."
    assert article._once_each([no_link, media, no_link, no_link]) == [
        no_link + " This happened 3 times.", media,
    ]
    assert article._once_each([media]) == [media]
    assert article._once_each([]) == []

    paragraphs = "".join(f"<p>{words}</p>" for words in (
        "Traffic crossed the river this morning for the first time in two years, "
        "after the work on the bridge was finished ahead of schedule.",
        "The council said that the footpath on the north bank will stay open "
        "throughout the winter for people who walk to school.",
        "Engineers are still working on the last stretch of the road and expect "
        "it to be finished before the end of next month.",
    ))
    rendered = {
        "status": "ok",
        "metadata": {
            "title": "The bridge opens", "author": "Jean Example",
            "published": "2026-12-13T21:00:07.986Z",
        },
        "html": "<html><body><article>" + paragraphs + "</article></body></html>",
        "notes": [no_link, media, no_link, no_link],
    }
    run = article._run_worker

    def worker(filename, request, html, seconds, stage, cancel):
        if filename == "article2md_ft.py":
            return rendered
        return run(filename, request, html, seconds, stage, cancel)

    monkeypatch.setattr(article, "_run_worker", worker)
    _, md = article.build_markdown(URL, vault="ft_app")
    notes = md.split("## Retrieval Notes")[1].splitlines()
    assert "- " + no_link + " This happened 3 times." in notes
    assert "- " + media in notes
    assert sum("no usable image link" in line for line in notes) == 1
    assert "the end of next month" in md


def test_cli_accepts_the_same_vault(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["article2md.py", URL, "--vault", "ft_app"])
    assert article.parse_args().vault == "ft_app"


@pytest.fixture(scope="module")
def browser():
    playwright = pytest.importorskip("playwright.sync_api")
    with playwright.sync_playwright() as pw:
        try:
            b = pw.chromium.launch(headless=True)
        except playwright.Error as exc:
            if "Executable doesn't exist" in str(exc):
                pytest.skip("Playwright Chromium is not installed")
            raise
        try:
            yield b
        finally:
            b.close()


@pytest.fixture
def page(browser, monkeypatch):
    context = browser.new_context(service_workers="block")
    # The page route supplies a synthetic document. Any unhandled resource fails
    # inside Playwright, including CSS, images and links to other origins.
    context.route("**/*", lambda route: route.abort())
    p = context.new_page()
    monkeypatch.setattr(ft, "_SETTLE_SECONDS", 0.12)
    monkeypatch.setattr(ft, "_RENDER_SECONDS", 1.8)
    try:
        yield p
    finally:
        context.close()


def _serve(page, markup):
    page.route(APP, lambda route: route.fulfill(
        content_type="text/html", body="<!doctype html><html><body>" + markup + "</body></html>"
    ))


def test_renders_just_the_requested_article_in_the_shared_markdown_format(page, monkeypatch):
    # The app's initial error wording disappears when its scripts load.
    _serve(page, "The App has failed to load" + NEIGHBOR +
           "<script>setTimeout(()=>document.body.insertAdjacentHTML('beforeend',"
           + repr(STORY) + "), 100)</script>")
    rendered = ft._read_page(page, APP)
    run = article._run_worker

    def worker(filename, request, html, seconds, stage, cancel):
        if filename == "article2md_ft.py":
            assert request == {"url": APP}
            return {"status": "ok", **rendered}
        return run(filename, request, html, seconds, stage, cancel)

    monkeypatch.setattr(article, "_run_worker", worker)
    raw_url = URL + "?syn-abc=1#top"
    title, md = article.build_markdown(raw_url, vault="ft_app")
    assert title == "The bridge opens"
    assert f"<{APP}>" in md
    assert "*By Jean Example and A. Writer — Financial Times — 2026-12-13*" in md
    assert "*Recorded: " in md and "## Retrieval Notes" in md
    assert f"Original article URL: {raw_url}" in md and "Vault used: ft_app." in md
    assert "Archive copy date" not in md and "archive.is" not in md
    assert "Traffic crossed" in md and "the end of next month" in md
    assert "[ahead of schedule](https://app.ft.com/news)" in md
    assert "**north bank**" in md and "Next steps" in md
    assert "[image: The new bridge](https://app.ft.com/lead.jpg)" in md
    assert "[image: Two boats](https://images.ft.com/test.jpg)" in md
    assert md.index("Two boats") < md.index("The first crossing.") < md.index("The council")
    assert "![" not in md
    for unwanted in ("Hidden sentence", "unrelated report", "Other news", "Zoom this", "Read the comments"):
        assert unwanted not in md


def test_caption_without_an_image_is_reported_and_update_date_is_not_used(page):
    markup = STORY.replace('<img src="/lead.jpg" alt="The new bridge">', "")
    markup = markup.replace('datetime="2026-12-13T21:00:07.986Z"', "")
    _serve(page, markup)
    result = ft._read_page(page, APP)
    assert result["metadata"]["published"] is None
    assert "Opening day on the river." in result["html"]
    assert any("no usable image link" in note for note in result["notes"])


def test_ft_article_size_limit(page, monkeypatch):
    monkeypatch.setattr(ft, "MAX_ARCHIVE_HTML_BYTES", 80)
    _serve(page, STORY)
    with pytest.raises(article.Article2MdError, match="too large"):
        ft._read_page(page, APP)


@pytest.mark.parametrize("markup,reason", [
    (NEIGHBOR, "matching the requested ID"),
    (STORY + STORY, "duplicate article IDs"),
    (STORY + '<div id="barrier-page">You must subscribe</div>', "sign-in"),
    ("Unable to update<br>Check your connection", "could not load"),
    (STORY.replace('class="n-content-body"', 'class="n-content-body" hidden'), "matching the requested ID"),
    ("<script>history.replaceState(null,'','/other')</script>" + STORY, "navigated away"),
])
def test_refuses_another_story_or_a_blocked_page(page, markup, reason):
    _serve(page, markup)
    with pytest.raises(article.Article2MdError, match=reason):
        ft._read_page(page, APP)
