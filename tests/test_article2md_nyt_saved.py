"""Offline formatting checks using a synthetic Times-shaped saved page.

The structure was observed in a user-saved page. All text and picture URLs in
this fixture are invented, and none of these tests contacts the publisher.
"""

import json
import socket

import pytest
from lxml import html

pytest.importorskip("trafilatura")

import article2md_extract as extract  # noqa: E402

URL = "https://www.nytimes.com/2026/12/17/business/a-new-bridge.html"
PARAGRAPHS = [
    "The council approved a new bridge after residents discussed the plans at a meeting held on Tuesday evening.",
    "The proposal would connect both sides of the river and provide a safer route for people walking to school.",
    "Engineers plan to publish the design next month, followed by a period for public comments on the route.",
    "Construction is expected to begin in spring, and the team will provide updates throughout the work.",
]
IMAGE = "https://images.example.test/bridge.jpg"


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def denied(*args, **kwargs):
        raise AssertionError("the saved-page formatting test must not access the network")

    monkeypatch.setattr(socket.socket, "connect", denied)
    monkeypatch.setattr(socket.socket, "connect_ex", denied)
    monkeypatch.setattr(socket, "getaddrinfo", denied)


def saved_page():
    schema = json.dumps({
        "@context": "https://schema.org", "@type": "NewsArticle",
        "headline": "A bridge for the town", "url": URL, "isAccessibleForFree": False,
        "datePublished": "2026-12-17T12:00:00Z",
        "author": [{"@type": "Person", "name": "Jane Sample"}],
    })
    return f"""<!doctype html><html><head>
      <meta charset="utf-8"><title>A bridge for the town - The New York Times</title>
      <link rel="canonical" href="{URL}">
      <meta property="og:url" content="{URL}">
      <meta property="og:title" content="A bridge for the town">
      <meta property="og:site_name" content="The New York Times">
      <meta name="author" content="Jane Sample">
      <meta property="article:published_time" content="2026-12-17T12:00:00Z">
      <script type="application/ld+json">{schema}</script>
    </head><body><main><article id="story">
      <header><h1 data-testid="headline">A bridge for the town</h1></header>
      <section name="articleBody" class="meteredContent" data-paywall-inert="">
        <div class="StoryBodyCompanionColumn" data-testid="companionColumn-0"><div>
          <p>{PARAGRAPHS[0]}</p><p>{PARAGRAPHS[1]}</p>
        </div></div>
        <div data-testid="ImageBlock-1"><figure aria-label="media" role="group">
          <img src="{IMAGE}" alt="The planned crossing">
          <figcaption><span>The future bridge.</span> <span>Example credit.</span></figcaption>
        </figure></div>
        <div class="StoryBodyCompanionColumn" data-testid="companionColumn-1"><div>
          <p>{PARAGRAPHS[2]}</p><p>{PARAGRAPHS[3]}</p>
        </div></div>
      </section>
    </article></main></body></html>""".encode()


def test_saved_page_formatting_keeps_metadata_paragraphs_and_figure_in_order():
    result = extract._extract(saved_page(), URL, URL, "text/html; charset=utf-8")
    assert result["status"] == "ok"
    assert result["metadata_verified"]
    assert result["metadata"] == {
        "title": "A bridge for the town", "author": "Jane Sample",
        "site": "The New York Times", "published": "2026-12-17",
    }
    body = result["body"]
    assert all(paragraph in body for paragraph in PARAGRAPHS)
    assert body.index(PARAGRAPHS[0]) < body.index(PARAGRAPHS[1])
    assert body.index(PARAGRAPHS[1]) < body.index(IMAGE) < body.index(PARAGRAPHS[2])
    assert body.index(PARAGRAPHS[2]) < body.index(PARAGRAPHS[3])
    assert "[image: The planned crossing]" in body and "![image" not in body
    assert "The future bridge." in body and "Example credit." in body


def test_matching_structured_article_can_supply_publication_date_without_meta_date():
    page = saved_page().replace(
        b'<meta property="article:published_time" content="2026-12-17T12:00:00Z">',
        b"",
    )
    tree = html.fromstring(page)
    assert extract._article_published_date(tree, URL, URL) == "2026-12-17"


def test_conflicting_matching_structured_dates_are_ignored():
    page = saved_page().replace(
        b'<meta property="article:published_time" content="2026-12-17T12:00:00Z">',
        b"",
    )
    other = {
        "@type": "NewsArticle", "url": URL,
        "datePublished": "2026-12-18T12:00:00Z",
    }
    page = page.replace(
        b"</head>",
        f'<script type="application/ld+json">{json.dumps(other)}</script></head>'.encode(),
    )
    tree = html.fromstring(page)
    assert extract._article_published_date(tree, URL, URL) is None


def test_conflicting_structured_article_cannot_supply_publication_date():
    page = saved_page().replace(
        b'<meta property="article:published_time" content="2026-12-17T12:00:00Z">',
        b"",
    ).replace(
        f'"url": "{URL}"'.encode(),
        b'"url": "https://www.nytimes.com/2026/12/17/business/another-story.html"',
    )
    tree = html.fromstring(page)
    assert extract._article_published_date(tree, URL, URL) is None


def test_author_initial_keeps_its_period_in_verified_publisher_metadata():
    page = saved_page().replace(b"Jane Sample", b"A. Writer")
    result = extract._extract(page, URL, URL, "text/html; charset=utf-8")
    assert result["metadata_verified"]
    assert result["metadata"]["author"] == "A. Writer"


def test_author_initial_is_preserved_from_structured_article_data():
    page = saved_page().replace(b"Jane Sample", b"A. Writer").replace(
        b'<meta name="author" content="A. Writer">', b""
    )
    result = extract._extract(page, URL, URL, "text/html; charset=utf-8")
    assert result["metadata_verified"]
    assert result["metadata"]["author"] == "A. Writer"


@pytest.mark.parametrize("marked, extracted, expected", [
    ('<meta name="author" content="A. Writer">', "A Writer", "A. Writer"),
    ('<meta name="AUTHOR" content="J. O’Connor">', "J OConnor", "J. O’Connor"),
    ('<meta name="author" content="Another Writer">', "A Writer", "A Writer"),
    ('<meta name="author" content="A. Writer*">', "A Writer", "A Writer"),
    ('<meta name="author" content="A. Writer"><meta name="author" content="A Writer">',
     "A Writer", "A Writer"),
    ('<meta name="author" content="A. Writer">', None, None),
])
def test_author_spelling_only_uses_one_safe_agreeing_metadata_value(marked, extracted, expected):
    tree = html.fromstring(f"<html><head>{marked}</head><body></body></html>")
    assert extract._author_punctuation(tree, extracted) == expected


@pytest.mark.parametrize("identity, expected", [
    (URL, "A. Writer"),
    ("/2026/12/17/business/a-new-bridge.html", "A. Writer"),
    ("https://www.nytimes.com/2026/12/17/business/another-story.html", "A Writer"),
    ("https://user@www.nytimes.com/2026/12/17/business/a-new-bridge.html", "A Writer"),
    ("https://www.nytimes.com:8443/2026/12/17/business/a-new-bridge.html", "A Writer"),
    ("https://another.example/2026/12/17/business/a-new-bridge.html", "A Writer"),
])
def test_structured_author_must_identify_the_requested_article(identity, expected):
    data = {"@type": "NewsArticle", "url": identity,
            "author": [{"@type": "Person", "name": "A. Writer"}]}
    tree = html.fromstring(
        f'<html><head><script type="application/ld+json">{json.dumps(data)}</script>'
        '</head><body></body></html>'
    )
    assert extract._author_punctuation(tree, "A Writer", URL) == expected


def test_disagreeing_author_metadata_does_not_restore_punctuation():
    data = {"@type": "NewsArticle", "url": URL,
            "author": [{"@type": "Person", "name": "A. Writer"}]}
    tree = html.fromstring(
        f'<html><head><meta name="author" content="A Writer">'
        f'<script type="application/ld+json">{json.dumps(data)}</script>'
        '</head><body></body></html>'
    )
    assert extract._author_punctuation(tree, "A Writer", URL) == "A Writer"


def test_structured_author_list_keeps_each_name_and_its_punctuation():
    data = {"@graph": [{"@type": ["Article", "NewsArticle"], "url": URL,
                       "author": [{"@type": "Person", "name": "A. Writer"},
                                  {"@type": "Person", "name": "Jane Sample"}]}]}
    tree = html.fromstring(
        f'<html><head><script type="application/ld+json">{json.dumps(data)}</script>'
        '</head><body></body></html>'
    )
    assert extract._author_punctuation(tree, "A Writer; Jane Sample", URL) == "A. Writer; Jane Sample"


def test_author_metadata_is_not_exposed_for_an_unverified_page():
    page = saved_page().replace(b"Jane Sample", b"A. Writer")
    elsewhere = "https://other.example.test/2026/a-story"
    result = extract._extract(page, elsewhere, elsewhere, "text/html; charset=utf-8")
    assert not result["metadata_verified"]
    assert result["metadata"]["author"] is None


def _short_page():
    page = saved_page()
    for paragraph in PARAGRAPHS[2:]:
        page = page.replace(f"<p>{paragraph}</p>".encode(), b"")
    return page


def test_short_paid_times_article_is_reported_as_a_possible_preview():
    result = extract._extract(_short_page(), URL, URL, "text/html; charset=utf-8")
    assert result["status"] == "ok"
    assert result.get("possible_preview") is True
    assert any(note.startswith("Possible article preview:") for note in result["notes"])


def test_nyt_truncator_marker_flags_a_longer_paid_preview():
    page = saved_page()
    fillers = b"".join(
        (
            f"<p>Fixture paragraph {number} describes a sample project and its "
            "planned work, schedule, public meetings, and expected results.</p>"
        ).encode()
        for number in range(1, 9)
    )
    page = page.replace(b"</section>", fillers + b"""
      <div data-testid="optimistic-truncator-noscript"></div>
      <div data-testid="optimistic-truncator-message">Subscribe to continue.</div>
    </section>""")
    result = extract._extract(page, URL, URL, "text/html; charset=utf-8")
    assert result["status"] == "ok"
    assert result.get("possible_preview") is True
    assert len(html.fromstring(page).xpath("//section[@name='articleBody']//p")) == 12
    assert any("optimistic-truncator markup" in note for note in result["notes"])


def _observed_shape_page(paragraph_count, *, preview=False):
    """Invented full/preview fixtures with the saved NYT pages' DOM shape."""
    page = saved_page()
    second_figure = f"""
        <div data-testid="ImageBlock-2"><figure aria-label="media" role="group">
          <img src="https://images.example.test/bridge-work.jpg" alt="Bridge work">
          <figcaption><span>Construction at the river.</span> <span>Sample credit.</span></figcaption>
        </figure></div>""".encode()
    page = page.replace(b"</figure>", b"</figure>" + second_figure, 1)
    fillers = b"".join(
        (
            f"<p>Fixture paragraph {number} describes the sample project, "
            "its schedule, public meetings, and expected results.</p>"
        ).encode()
        for number in range(1, paragraph_count - len(PARAGRAPHS) + 1)
    )
    truncator = b"""<div data-testid="optimistic-truncator-noscript"></div>
      <div data-testid="optimistic-truncator-message">Subscribe to continue.</div>""" if preview else b""
    return page.replace(b"</section>", fillers + truncator + b"</section>")


def test_observed_full_and_preview_shapes_keep_metadata_images_and_captions():
    full_page = _observed_shape_page(37)
    preview_page = _observed_shape_page(12, preview=True)
    full = extract._extract(
        full_page, URL, URL, "text/html; charset=utf-8", nyt_direct=True,
    )
    preview = extract._extract(
        preview_page, URL, URL, "text/html; charset=utf-8", nyt_direct=True,
    )
    full_tree = html.fromstring(full_page)
    preview_tree = html.fromstring(preview_page)
    full_body = full["body"]

    assert full["status"] == preview["status"] == "ok"
    assert full["metadata_verified"] and preview["metadata_verified"]
    assert full["metadata"] == preview["metadata"] == {
        "title": "A bridge for the town", "author": "Jane Sample",
        "site": "The New York Times", "published": "2026-12-17",
    }
    assert len(full_tree.xpath("//section[@name='articleBody']//p")) == 37
    assert len(preview_tree.xpath("//section[@name='articleBody']//p")) == 12
    assert len(full_tree.xpath("//section[@name='articleBody']//img")) == 2
    assert full_body.count("[image:") == 2
    assert "The future bridge." in full_body
    assert "Construction at the river." in full_body
    assert full.get("possible_preview") is not True
    assert preview.get("possible_preview") is True


def test_full_times_article_is_not_a_preview_just_because_it_is_paid():
    result = extract._extract(saved_page(), URL, URL, "text/html; charset=utf-8")
    assert result["status"] == "ok"
    assert result.get("possible_preview") is not True


@pytest.mark.parametrize("replacement", [
    b'"isAccessibleForFree": true',
    b'"isAccessibleForFree": "unknown"',
    b'"isAccessibleForFree": 0',
])
def test_short_times_article_without_a_paid_marker_is_not_called_a_preview(replacement):
    page = _short_page().replace(b'"isAccessibleForFree": false', replacement)
    result = extract._extract(page, URL, URL, "text/html; charset=utf-8")
    assert result["status"] == "ok"
    assert result.get("possible_preview") is not True


def test_short_paid_schema_for_a_different_article_is_not_used_as_a_preview_marker():
    page = _short_page().replace(
        f'"url": "{URL}"'.encode(),
        b'"url": "https://www.nytimes.com/2026/12/17/business/another-story.html"',
    )
    result = extract._extract(page, URL, URL, "text/html; charset=utf-8")
    assert result["status"] == "ok"
    assert result.get("possible_preview") is not True


def test_long_single_paragraph_is_not_assumed_to_be_a_preview():
    paragraph = " ".join(["fixture"] * 101)
    page = _short_page().replace(PARAGRAPHS[0].encode(), paragraph.encode()).replace(
        f"<p>{PARAGRAPHS[1]}</p>".encode(), b""
    )
    assert not extract._possible_preview(html.fromstring(page), URL)


def test_conflicting_structured_access_markers_are_not_used_to_guess_a_preview():
    extra = {"@type": "NewsArticle", "url": URL, "isAccessibleForFree": True}
    page = _short_page().replace(
        b"</head>",
        f'<script type="application/ld+json">{json.dumps(extra)}</script></head>'.encode(),
    )
    assert not extract._possible_preview(html.fromstring(page), URL)


def test_conflicting_structured_addresses_are_not_used_to_guess_a_preview():
    original = f'"url": "{URL}"'.encode()
    conflicting = original + b', "@id": "https://www.nytimes.com/2026/12/17/business/another-story.html"'
    page = _short_page().replace(original, conflicting)
    assert not extract._possible_preview(html.fromstring(page), URL)


def test_conflicting_structured_article_addresses_cannot_supply_a_byline():
    data = {"@type": "NewsArticle", "url": URL,
            "@id": "https://www.nytimes.com/2026/12/17/business/another-story.html",
            "author": [{"@type": "Person", "name": "A. Writer"}]}
    tree = html.fromstring(
        f'<html><head><script type="application/ld+json">{json.dumps(data)}</script>'
        '</head><body></body></html>'
    )
    assert extract._author_punctuation(tree, "A Writer", URL) == "A Writer"
