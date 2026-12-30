"""Archive history is read only from the banner of a verified, failed copy.

The sites, capture codes, times and article text here are all made up.
"""

import socket
import threading
from html import escape

import pytest
from lxml import html

import article2md as article
import article2md_extract as extract
from test_article2md_fetch import FakeResponse, _queue_responses

URL = "https://news.example.com/city/a-story"
NEW = "20260403091530"
OLD = "20260402081000"
FIRST = "20260401075512"
PRIOR = "https://archive.is/aB123"
EARLIER = "https://archive.ph/cD456"
CHECK = "<p>Please enable JS and disable any ad blocker</p>"
TIMEOUT = "<div>Error: Task timed-out after 15 seconds of inactivity</div>"
PAID = '<meta name="article.access" content="paid">'
PARA = (
    "On Monday the council agreed to repair both footbridges across the river. "
    "The work begins in May and should be finished before the summer holidays. "
    "People will be able to cross the river on the second bridge throughout the work."
)
TEASER = (
    '<article><h1>Repairs agreed</h1><p>By A. Writer</p>'
    f'<p data-type="paragraph">{PARA}</p>'
    f'<p data-type="paragraph"><style>{"a{} " * 100}</style>'
    'Local shops will remain open and the usual bus stops will stay in use. '
    'The clerk said maps showing the changes would be available at the library '
    'and the town hall later this week.</p>'
    '<p>News from the region</p></article>'
)
STORY = (
    "<article><h1>Repairs agreed</h1>"
    + "".join(f"<p>{index}. {PARA}</p>" for index in range(5))
    + "<p>The plan also funds new handrails.</p></article>"
)


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def blocked(*args, **kwargs):
        raise AssertionError("unexpected network access")

    monkeypatch.setattr(article, "_resolve", lambda host: {"1.1.1.1"})
    monkeypatch.setattr(article.requests, "get", blocked)
    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)


def _dated(stamp, source=URL):
    return f"https://archive.is/{stamp}/{source}"


def _redirect(address):
    return FakeResponse(302, {"Location": address})


def _page(stamp=NEW, body=STORY, prior=None, *, source=URL, banner=None, meta=""):
    dotted = f"{stamp[:4]}.{stamp[4:6]}.{stamp[6:8]}-{stamp[8:]}"
    link = f'<a href="{escape(prior)}">←<span>prior</span></a>' if prior else ""
    return f"""<!doctype html><html><head><meta charset="utf-8"><title>Repairs agreed</title>
      <link rel="canonical" href="{escape(_dated(dotted, source))}">{meta}
      </head><body><div id="HEADER"><input name="q" value="{escape(banner or source)}">
      {link}</div><div id="SOLID"><div id="CONTENT">{body}
      <div>0% 10% 20% 30% 40% 50% 60% 70% 80% 90% 100%</div>
      </div></div></body></html>""".encode()


def _saved(*args, **kwargs):
    return FakeResponse(chunks=[_page(*args, **kwargs)])


def _queue(monkeypatch, *responses):
    return _queue_responses(monkeypatch, _redirect(_dated(NEW)), *responses)


def _recover():
    return article.fetch_article(URL, snapshot="latest_readable")


@pytest.mark.parametrize("value", [
    "", "oldest", "latest", "NEWEST", "20250229010203", "20260101240000",
    "20260101122360", "2026010112234", "202601011223450", "２０２６０１０１１２２３４５",
    "20260101122345/other", "https://archive.is/aB123", None, 20260101122345,
])
def test_invalid_selection_fails_before_dns_or_io(monkeypatch, value):
    monkeypatch.setattr(article, "_resolve", lambda host: pytest.fail("resolved a host"))
    for read in article.fetch_article, article.build_markdown:
        with pytest.raises(article.Article2MdError, match="snapshot must be"):
            read(URL, snapshot=value)


def test_default_stops_on_saved_timeout_without_reading_an_older_copy(monkeypatch):
    calls = _queue(monkeypatch, _saved(NEW, TIMEOUT, PRIOR))
    with pytest.raises(article.Article2MdError, match="capture timeout error page") as failure:
        article.fetch_article(URL)
    assert "2026-04-03 09:15:30 UTC" in str(failure.value)
    assert len(calls) == 2


def test_article_can_quote_the_exact_timeout_notice():
    result = extract._extract(_page(body=TIMEOUT + STORY), _dated(NEW), URL)
    assert result["status"] == "ok"
    assert "handrails" in result["body"]


def test_a_good_newest_copy_needs_no_second_read(monkeypatch):
    calls = _queue(monkeypatch, _saved(prior=PRIOR))
    result = _recover()
    assert result["url"] == _dated(NEW)
    assert "handrails" in result["body"]
    assert len(calls) == 2
    assert not any("Skipped" in note for note in result["notes"])


def test_recover_through_two_failed_copies_and_keep_the_short_links_metadata(monkeypatch):
    calls = _queue(monkeypatch, _saved(NEW, CHECK, PRIOR), _saved(OLD, TIMEOUT, EARLIER),
                   _saved(FIRST, STORY, "/eF789"))
    title, md = article.build_markdown(URL, snapshot="latest_readable")
    assert title == "Repairs agreed"
    assert f"<{EARLIER}>" in md and "handrails" in md
    assert "Archive copy date: 2026-04-01 07:55:12 UTC." in md
    assert md.count("Skipped archive copy:") == 2
    assert md.index("human-check page") < md.index("capture timeout error page")
    assert "2026-04-03 09:15:30 UTC" in md and "2026-04-02 08:10:00 UTC" in md
    assert "metadata was omitted" not in md
    assert [url for url, _ in calls] == [
        article._archive_lookup_url(URL), _dated(NEW), PRIOR, EARLIER,
    ]


def test_exhaustion_names_every_failed_copy_and_never_tries_a_fourth(monkeypatch):
    calls = _queue(monkeypatch, _saved(NEW, CHECK, "/aB123"), _saved(OLD, TIMEOUT, EARLIER),
                   _saved(FIRST, CHECK, "/eF789"))
    with pytest.raises(article.Article2MdError, match="no readable archive copy found in 3") as e:
        _recover()
    assert str(e.value).count("Skipped archive copy:") == 3
    assert len(calls) == 4 and calls[2][0] == PRIOR


def test_an_empty_saved_page_can_have_a_readable_predecessor(monkeypatch):
    _queue(monkeypatch, _saved(NEW, "", PRIOR), _saved(OLD))
    result = _recover()
    assert result["url"] == PRIOR
    assert "no article text" in " ".join(result["notes"])


@pytest.mark.parametrize("title, body, reason", [
    ("Page not found - The Example Post",
     "<main><h1>We can’t find that page</h1><p>The page you are looking for may "
     "have been moved or deleted. Please check the address and try again.</p></main>",
     "an error page (title: Page not found)"),
    ("502 Bad Gateway", "<h1>502 Bad Gateway</h1><hr>nginx",
     "an error page (title: 502 Bad Gateway)"),
    ("Before you continue",
     "<h1>Before you continue</h1><p>We and our partners store and access "
     "information on your device, such as cookies.</p>",
     "a page asking for consent to cookies"),
], ids=["site-error-page", "server-error", "consent-page"])
def test_a_saved_error_or_consent_page_can_have_a_readable_predecessor(
        monkeypatch, title, body, reason):
    def bad():
        page = _page(NEW, body, PRIOR)
        return FakeResponse(chunks=[page.replace(
            b"<title>Repairs agreed</title>", f"<title>{title}</title>".encode()
        )])

    _queue(monkeypatch, bad(), _saved(OLD))
    result = _recover()
    assert result["url"] == PRIOR and "handrails" in result["body"]
    assert any(
        note.startswith("Skipped archive copy:") and reason in note
        and "2026-04-03 09:15:30 UTC" in note for note in result["notes"]
    )

    calls = _queue(monkeypatch, bad())
    with pytest.raises(article.Article2MdError, match="the copy saved in archive.is holds") as e:
        article.fetch_article(URL)
    assert reason in str(e.value) and len(calls) == 2


def test_history_links_in_the_saved_content_are_never_used(monkeypatch):
    spoof = f'<div id="HEADER"><a href="{PRIOR}">←prior</a></div>'
    calls = _queue(monkeypatch, _saved(NEW, CHECK + spoof))
    with pytest.raises(article.Article2MdError, match="no earlier copy linked") as e:
        _recover()
    assert "human-check page" in str(e.value)
    assert len(calls) == 2


@pytest.mark.parametrize("href", [
    "https://outside.example/Ab123", "http://archive.is/Ab123", "//archive.ph/Ab123",
    "https://me@archive.is/Ab123", "https://archive.is:1234/Ab123", "/Ab123?url=foo",
    "/Ab123#link", "/o/Ab123/story", "/../Ab123", "https://archive.is.evil.example/Ab123",
])
def test_untrusted_history_links_are_never_requested(monkeypatch, href):
    calls = _queue(monkeypatch, _saved(NEW, CHECK, href))
    with pytest.raises(article.Article2MdError, match="link is invalid|outside its supported domains"):
        _recover()
    assert len(calls) == 2


@pytest.mark.parametrize("address", [
    "https://outside.example/Ab123", "http://archive.is/Ab123",
    "https://archive.is:8443/Ab123", "https://user@archive.is/Ab123",
])
def test_history_redirects_are_checked_too(monkeypatch, address):
    calls = _queue(monkeypatch, _saved(NEW, CHECK, PRIOR), _redirect(address))
    with pytest.raises(article.Article2MdError, match="outside its supported domains") as e:
        _recover()
    assert "human-check page" in str(e.value)
    assert len(calls) == 3


@pytest.mark.parametrize("bad", [
    {"source": URL + "-other"}, {"source": URL + "?edition=print"},
    {"source": URL.replace("news.", "other.")}, {"banner": URL + "-other"},
    {"stamp": "20260431010101"},
])
def test_wrong_article_or_unverifiable_date_on_an_older_copy_stops_the_call(monkeypatch, bad):
    calls = _queue(monkeypatch, _saved(NEW, CHECK, PRIOR),
                   _saved(**{"stamp": OLD, "prior": EARLIER, **bad}))
    with pytest.raises(article.Article2MdError, match="could not verify") as e:
        _recover()
    assert "human-check page" in str(e.value)
    assert len(calls) == 3


@pytest.mark.parametrize("stamp", [NEW, "20260404000000"])
def test_a_different_code_must_still_lead_strictly_backwards(monkeypatch, stamp):
    _queue(monkeypatch, _saved(NEW, CHECK, PRIOR), _saved(stamp, STORY, EARLIER))
    with pytest.raises(article.Article2MdError, match="did not lead to an older copy"):
        _recover()


def test_duplicate_link_stops_before_a_third_read(monkeypatch):
    calls = _queue(monkeypatch, _saved(NEW, CHECK, PRIOR), _saved(OLD, CHECK, PRIOR))
    with pytest.raises(article.Article2MdError, match="history repeats a copy"):
        _recover()
    assert len(calls) == 3


def test_the_initial_failed_copy_must_also_belong_to_the_requested_story(monkeypatch):
    other = URL + "-other"
    calls = _queue_responses(monkeypatch, _redirect(_dated(NEW, other)),
                             _saved(NEW, CHECK, PRIOR, source=other))
    with pytest.raises(article.Article2MdError, match="could not verify"):
        _recover()
    assert len(calls) == 2


def test_an_exact_address_does_not_override_a_different_save_time_in_the_banner(monkeypatch):
    page = _page(OLD).replace(
        b'<div id="HEADER">', b'<div id="HEADER"><input name="t" value="1609459200000">',
    )
    _queue_responses(monkeypatch, FakeResponse(chunks=[page]))
    with pytest.raises(article.Article2MdError, match="could not verify"):
        article.fetch_article(URL, snapshot=OLD)


def test_a_pin_cannot_substitute_a_nearby_copy_even_after_a_redirect(monkeypatch):
    calls = _queue(monkeypatch, _saved(NEW, STORY, PRIOR))
    with pytest.raises(article.Article2MdError, match=f"{NEW} UTC instead of .*{OLD} UTC"):
        article.fetch_article(URL, snapshot=OLD)
    assert [url for url, _ in calls] == [_dated(OLD), _dated(NEW)]


def test_a_pin_rejects_a_conflicting_canonical_address(monkeypatch):
    _queue_responses(monkeypatch, _saved(NEW))
    with pytest.raises(article.Article2MdError, match="could not verify"):
        article.fetch_article(URL, snapshot=OLD)


def test_a_pinned_failure_does_not_follow_prior(monkeypatch):
    calls = _queue_responses(monkeypatch, _saved(OLD, CHECK, PRIOR))
    with pytest.raises(article.Article2MdError, match="human-check page"):
        article.fetch_article(URL, snapshot=OLD)
    assert [url for url, _ in calls] == [_dated(OLD)]


def test_exact_time_on_a_short_link_preserves_query_order_and_ignores_fragment(monkeypatch):
    source = URL + "?a=1&a=2&blank="
    calls = _queue_responses(monkeypatch, _redirect(PRIOR), _saved(OLD, source=source))
    result = article.fetch_article(source + "#read", snapshot=OLD)
    assert calls[0][0] == _dated(OLD) + "%3Fa%3D1%26a%3D2%26blank%3D%23read"
    assert result["title"] == "Repairs agreed" and result["url"] == PRIOR
    assert "Archive copy date: 2026-04-02 08:10:00 UTC." in result["notes"]


def test_an_unframed_archive_check_is_terminal_even_with_a_history_link(monkeypatch):
    fake = f'<div id="HEADER"><a href="{PRIOR}">←prior</a></div>{CHECK}'.encode()
    calls = _queue(monkeypatch, FakeResponse(chunks=[fake]))
    with pytest.raises(article.Article2MdError, match="archive.is returned a human-check page") as e:
        _recover()
    assert "Skipped" not in str(e.value) and len(calls) == 2


@pytest.mark.parametrize("response, reason", [
    (FakeResponse(429), "HTTP 429"),
    (article.requests.Timeout(), "timed out"),
    (FakeResponse(chunks=[b"<!-- no HTML tree -->"]), "could not inspect"),
])
def test_archive_or_parser_failure_stops_and_preserves_earlier_diagnostics(
        monkeypatch, response, reason):
    calls = _queue(monkeypatch, _saved(NEW, CHECK, PRIOR), response)
    with pytest.raises(article.Article2MdError, match=reason) as e:
        _recover()
    assert str(e.value).count("Skipped archive copy:") == 1 and len(calls) == 3


@pytest.mark.parametrize("snapshot", ["newest", NEW])
def test_a_single_copy_warns_about_two_paid_paragraphs_despite_extra_text(monkeypatch, snapshot):
    calls = _queue(monkeypatch, _saved(NEW, TEASER, PRIOR, meta=PAID))
    result = article.fetch_article(URL, snapshot=snapshot)
    assert len(result["body"]) > 300
    assert any(note.startswith("Possible article preview:") for note in result["notes"])
    assert len(calls) == 2


def test_recovery_skips_a_likely_preview_but_does_not_guarantee_a_complete_article(monkeypatch):
    _queue(monkeypatch, _saved(NEW, TEASER, PRIOR, meta=PAID), _saved(OLD, STORY, meta=PAID))
    result = _recover()
    assert result["url"] == PRIOR and "handrails" in result["body"]
    assert any("possible article preview" in note for note in result["notes"])


def test_a_lone_preview_is_not_a_success_in_recovery_mode(monkeypatch):
    _queue(monkeypatch, _saved(NEW, TEASER, meta=PAID))
    with pytest.raises(article.Article2MdError, match="no earlier copy linked") as e:
        _recover()
    assert "possible article preview" in str(e.value)


@pytest.mark.parametrize("body, meta, expected", [
    (TEASER, "", False), (TEASER, PAID, True), (STORY, PAID, False),
    (TEASER, '<meta name="cXenseParse:wsj-access" content="paid">', True),
    (f"<article><p>{PARA * 3}</p></article>", PAID, False),
    ("<article><p>News brief.</p></article>", '<meta name="article.access" content="free">', False),
])
def test_preview_requires_both_paid_metadata_and_sparse_prose(body, meta, expected):
    assert extract._possible_preview(html.fromstring(_page(body=body, meta=meta))) is expected


def test_short_text_alone_never_triggers_an_older_fetch(monkeypatch):
    brief = "<article><h1>Repair</h1><p>Work will start in May. The vote was unanimous.</p></article>"
    calls = _queue(monkeypatch, _saved(NEW, brief, PRIOR))
    result = _recover()
    assert any("very short" in note for note in result["notes"])
    assert len(calls) == 2


@pytest.mark.parametrize("cancelled", [True, False])
def test_cancellation_or_an_expired_budget_prevents_the_next_request(monkeypatch, cancelled):
    calls = _queue(monkeypatch, _saved(NEW, CHECK, PRIOR))
    event = threading.Event()
    real_extract = article._extract_archive_content
    clock = article.time.monotonic

    def extract_then_stop(*args, **kwargs):
        result = real_extract(*args, **kwargs)
        if cancelled:
            event.set()
        else:
            monkeypatch.setattr(article.time, "monotonic", lambda: clock() + 100)
        return result

    monkeypatch.setattr(article, "_extract_archive_content", extract_then_stop)
    with pytest.raises(article.Article2MdError, match="cancelled" if cancelled else "timed out"):
        article.build_markdown(URL, snapshot="latest_readable", cancel_event=event)
    assert len(calls) == 2 and not article._ARTICLE_LOCK.locked()
    assert event not in article._ACTIVE_CALLS
