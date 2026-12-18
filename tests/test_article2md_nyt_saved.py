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
