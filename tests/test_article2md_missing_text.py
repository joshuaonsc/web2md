"""Sentences of an article that its text lacks are counted in the Retrieval Notes.

The extractor drops some of a page's text without a word about it. The page's
own sentences are looked up in the text it gave. A note on a good page would
teach the reader to pass over it, so most of these tests hold that it is quiet.
Every page here is made up.
"""

import socket

import pytest

pytest.importorskip("trafilatura")

import article2md_extract  # noqa: E402
import test_article2md_wapo as wapo  # noqa: E402

SITE = "https://news.example.com"
URL = f"{SITE}/2026/a-story"
COPY = f"https://archive.is/20261129202200/{URL}"
PROSE = [
    f"The {nth} paragraph of a made-up story has enough words in it that an "
    "extractor which looks for prose takes it for article text and keeps it, "
    "even where the page around it holds a good many other things."
    for nth in ("first", "second", "third", "fourth", "fifth", "sixth")
]
MISSING = "Missing from the text, whole or in part: "


@pytest.fixture(autouse=True)
def forbid_test_network(monkeypatch):
    def blocked(*args, **kwargs):
        raise AssertionError("article tests must not make network calls")

    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)


def _wrapped(words):
    return f'<div><div dir="null">{words}</div></div>'


def _paragraph(words):
    return f"<p>{words}</p>"


LAYOUTS = pytest.mark.parametrize(
    "layout", [_wrapped, _paragraph], ids=["wrapped", "paragraph"]
)
PLACES = pytest.mark.parametrize(
    "after", [PROSE[4:], []], ids=["in-the-middle", "at-the-end"]
)


def _page(main):
    return (
        '<!doctype html><html><head><meta charset="utf-8"><title>A Story</title>'
        f'<link rel="canonical" href="{URL}"><meta name="author" content="Jane Doe">'
        f"</head><body><main>{main}</main></body></html>"
    ).encode("utf-8")


def _article(middle, layout=_paragraph, after=PROSE[4:]):
    return (
        "<article><h1>A Story</h1>" + "".join(map(layout, PROSE[:4])) + middle
        + "".join(map(layout, after)) + "</article>"
    )


def _result(main, **source):
    result = article2md_extract._extract(
        _page(main), COPY, URL, "text/html; charset=utf-8", **source
    )
    assert result["status"] == "ok"
    return result


def _missing(result):
    return [note for note in result["notes"] if note.startswith("Missing")]


# What is missing

@LAYOUTS
@PLACES
def test_a_sentence_that_lost_words_is_counted(after, layout):
    """The extractor takes out a <time> with its words, inside a sentence too."""
    sentence = "The council met on <time>Tuesday evening</time> to hear the plan."
    result = _result(_article(layout(sentence), layout, after))

    assert "Tuesday evening" not in result["body"]
    assert _missing(result) == [
        f"{MISSING}1 passage of the article. Opening words: "
        '"The council met on Tuesday evening to hear…".'
    ]


def test_a_sentence_that_stands_bare_among_paragraphs_is_counted():
    result = _result(_article("<div>The ferry stops in winter.</div>"))

    assert "ferry" not in result["body"]
    assert _missing(result) == [
        f"{MISSING}1 passage of the article. "
        'Opening words: "The ferry stops in winter".'
    ]


@pytest.mark.parametrize("count, listed", [
    (2, '"Ferry number 0 stops in winter"; "Ferry number 1 stops in winter"'),
    (3, '"Ferry number 0 stops in winter"; "Ferry number 1 stops in winter"; '
        '"Ferry number 2 stops in winter"'),
    (5, '"Ferry number 0 stops in winter"; "Ferry number 1 stops in winter"; '
        '"Ferry number 2 stops in winter"; and 2 more'),
])
def test_all_are_counted_and_the_first_three_quoted(count, listed):
    result = _result(_article("".join(
        f"<div>Ferry number {number} stops in winter.</div>" for number in range(count)
    )))

    assert _missing(result) == [
        f"{MISSING}{count} passages of the article. Opening words: {listed}."
    ]


def test_a_sentence_in_the_header_beside_the_article_is_counted():
    """The header is taken into the article first, so the lookup has to come later."""
    header = (
        "<header><h1>A Story</h1><p>The council met on <time>Tuesday</time> to "
        "hear the plan.</p></header>"
    )
    result = _result(
        header + "<article>" + "".join(map(_paragraph, PROSE)) + "</article>"
    )

    assert '"The council met on Tuesday to hear the…"' in _missing(result)[0]


def test_a_financial_times_article_is_checked_too():
    result = _result(
        _article("<p>The council met on <time>Tuesday</time> to hear the plan.</p>"),
        ft_metadata={"title": "A Story", "author": "Jane Doe", "published": None},
    )

    assert len(_missing(result)) == 1


def test_a_page_of_the_post_is_left_to_its_own_check(monkeypatch):
    def called(*args):
        raise AssertionError("the Post's text is checked already")

    monkeypatch.setattr(article2md_extract, "_missing_passages", called)
    result = article2md_extract._extract(
        wapo.page(), wapo.URL, wapo.URL, "text/html; charset=utf-8", wapo_direct=True
    )

    assert result["status"] == "ok"


# What is not

LINK = '<a href="https://www.example.org/a">'
SENTENCE = "The plan is out for all to read."


@LAYOUTS
@PLACES
@pytest.mark.parametrize("markup", [
    "<p>CO<sub>2</sub> rose by 10<sup>3</sup> <u>units</u> in a <mark>year</mark>.</p>",
    "<p>Fish &amp; chips &lt;£5&gt;, 5 &times; 3 and <s>that</s> *this* _one_ [sic].</p>",
    "<p>In a page’s source &amp;amp; stands for one sign.</p>",
    f"<p>Both {LINK}the “<em>Tide</em>”</a> and {LINK}the (old) Pier</a> say so.</p>",
    "<p>Mr.&nbsp;Doe’s har\u200bbour and pi&shy;er are old now.</p>",
    f"<p>{SENTENCE}<br>So it is said.<br><br>It is not.</p>",
    "<p>The boat <img src='/b.png' alt='with sails'> came in at noon.</p>",
    f"<blockquote><p>{SENTENCE}</p></blockquote>",
    f"<ul><li>{SENTENCE}<ul><li>And this hangs from it here.</li></ul></li></ul>",
    f"<table><tr><td>{SENTENCE}</td><td>The next | cell has one.</td></tr></table>",
    f"<p>{PROSE[1]}</p>",
    f"<p>It is <a href='https://o.example.org/Wall_(town'>of the wall</a> (at noon). {SENTENCE}</p>",
    "<p>See https://example.com/?a=1&amp;copy=2&amp;section=3 for the plan.</p>",
    "<p>The council <em style='display:none'>of nine</em> voted for the plan.</p>",
], ids=["raised-and-lowered", "signs", "an-entity-written-out", "links", "hard-spaces", "line-breaks",
        "picture", "quotation", "list", "table", "a-repeated-paragraph",
        "half-a-bracket-in-an-address", "an-address-in-print", "hidden-words"])
def test_text_that_came_through_is_not_called_missing(markup, after, layout):
    assert _missing(_result(_article(markup, layout, after))) == []


@LAYOUTS
@PLACES
@pytest.mark.parametrize("markup", [
    f"<aside><p>{SENTENCE}</p></aside>",
    f"<figure><img src='/a.jpg'><figcaption>{SENTENCE}</figcaption></figure>",
    f"<footer><p>{SENTENCE}</p></footer>",
    f"<form><p>{SENTENCE}</p></form>",
    f"<div class='newsletterSignup'><time>{SENTENCE}</time></div>",
    f"<div data-testid='gateway-text'><time>{SENTENCE}</time></div>",
    f"<p style='display:none'>{SENTENCE}</p><p aria-hidden='true'>{SENTENCE}</p>",
    f"<p class='note hidden'>{SENTENCE}</p>",
    "<p><span aria-hidden='true'>T</span><span class='sr-only'>The</span> plan is out "
    "for all to read.</p>",
    "<time>Updated Dec. 3, 2026, 4:15 p.m.</time>",
    "<time>© 2026 The Example Post. All rights reserved.</time>",
    "<time>Sign up for the letter that all the town reads.</time>",
    "<time>Jane Doe writes about harbours for The Tide.</time>",
    f"<time>{LINK}What the surveyors found under the wall.</a></time>",
    "<time>By Jane Doe and John Roe Jr.</time>",
    "<h3><time>What does the plan say of it?</time></h3>",
    "<time>Hear the author read this story:</time>",
    "<time>Harbours and ferries</time><br><time>Not now.</time>",
    "<time>Thursday, December 3, 2026, at 4:15 p.m.</time>",
    "<time>Originally published Dec. 3, 2026, 4:15 p.m.</time>",
    f"<div class='image'><img src='/a.jpg'></div><figcaption>{SENTENCE}</figcaption>",
    f"<div class='gallery'><div class='slide'><p><time>{SENTENCE}</time></p></div></div>",
    f"<div class='credit'><time>{SENTENCE}</time></div>",
    f"<div class='video-embed'><time>{SENTENCE}</time></div>",
    f"<div style='position:absolute;left:-10000px'><time>{SENTENCE}</time></div>",
    "<time>Story continues below this advertisement.</time>",
    "<time>This article is more than 5 years old.</time>",
    "<time>You have 2 free articles left this month.</time>",
    f"<section id='related-stories'><h2>Related Stories</h2><time>{SENTENCE}</time></section>",
], ids=["aside", "caption", "footer", "form", "newsletter-box", "gateway",
        "not-shown", "hidden-by-class", "partly-out-of-sight", "date", "copyright",
        "sign-up", "author-note", "a-line-that-is-one-link", "byline", "heading",
        "lead-in", "labels", "weekday-and-date", "first-date", "caption-outside-its-figure",
        "gallery", "credit", "embed", "off-the-screen", "below-the-advertisement",
        "age-of-the-article", "articles-left", "section-named-after-its-label"])
def test_what_is_no_sentence_of_the_story_is_not_counted(markup, after, layout):
    assert _missing(_result(_article(markup, layout, after))) == []


@pytest.mark.parametrize("label", [
    "<h2>Most Read</h2>", "<div>More from The Tide</div>", "<p>12 Comments</p>",
    "<h3>Editors’ Picks</h3>", "<p>Jane Doe writes about harbours.</p>",
])
def test_what_a_site_sets_after_the_story_is_not_counted(label):
    furniture = f"{label}<div>The ferry stops in winter.</div>"

    assert _missing(_result(_article(furniture, after=[]))) == []
    # The same label in the middle of the story ends nothing.
    assert len(_missing(_result(_article(furniture)))) == 1


END = (
    "<div class='article-end'><p>Have a tip for our desk? Write to us soon.</p>"
    "<p>There was a problem. Please try again in a while.</p></div>"
)


@LAYOUTS
def test_lines_outside_the_box_that_holds_the_story_are_not_counted(layout):
    story = "".join(map(layout, PROSE))
    main = f"<article><header><h1>A Story</h1></header><div class='article-body'>{story}</div>{END}</article>"

    assert _missing(_result(main)) == []


def test_the_next_column_of_the_story_is_not_outside_it():
    lost = "<p>The council met on <time>Tuesday</time> to hear of it.</p>"
    columns = "".join(
        f"<div class='column'>{words}</div>"
        for words in ("".join(map(_paragraph, PROSE)), lost)
    )
    end = END.replace("<p>", "<p><time>").replace("</p>", "</time></p>")
    main = f"<article><h1>A Story</h1>{columns}{end}</article>"

    (note,) = _missing(_result(main))
    assert "1 passage" in note and "The council met on Tuesday" in note


def test_a_label_that_is_a_sentence_ends_nothing():
    lost = "<div>You may ask why that is.</div><p>It was <time>Tuesday</time> when it fell.</p>"

    assert len(_missing(_result(_article(lost, after=[])))) == 1


@pytest.mark.parametrize("section", ["Social Security", "Sharing the Cost"])
def test_a_section_named_after_its_own_heading_is_part_of_the_story(section):
    name = section.lower().replace(" ", "-")
    lost = (f"<section id='{name}'><h2>{section}</h2>"
            "<p>The cheques would shrink by a <time>fifth</time> in 2033.</p></section>")

    assert len(_missing(_result(_article(lost)))) == 1


def test_the_entries_of_a_live_blog_are_part_of_the_story():
    entries = "".join(
        f"<article><h2>Entry {number}</h2><p>{PROSE[number]}</p>"
        f"<p>The council met on <time>Tuesday</time> to hear plan {number}.</p></article>"
        for number in range(3)
    )
    main = f"<article><h1>A Story</h1>{''.join(map(_paragraph, PROSE[3:]))}{entries}</article>"

    (note,) = _missing(_result(main))
    assert "3 passages" in note


@pytest.mark.parametrize("other", [
    "<article class='comment-body'><p>I was there and it was <time>not</time> so.</p></article>",
    "<article class='card'><h2>Another Story</h2><p>The ferry stops in <time>winter</time>.</p></article>",
], ids=["a-reader-s-comment", "a-card"])
def test_the_only_article_element_need_not_be_the_story(other):
    story = "".join(map(_paragraph, PROSE))

    assert _missing(_result(f"<div class='post'><h1>A Story</h1>{story}</div>{other}")) == []


@pytest.mark.parametrize("mark", ["<sup><a href='#n1'>1</a></sup>", " [1]", "*", " ■"])
def test_a_sentence_with_a_footnote_mark_after_it_is_checked(mark):
    lost = f"<p>The council met on <time>Tuesday</time> to hear the plan.{mark}</p>"

    assert len(_missing(_result(_article(lost)))) == 1


def test_signs_nobody_sees_are_left_out_of_the_note():
    lost = "<p>The har&#x200b;bour plan &#x202e;was read on <time>Tuesday</time> to them.</p>"

    (note,) = _missing(_result(_article(lost)))
    assert "The harbour plan was read on Tuesday" in note


def test_what_the_tool_took_out_itself_is_named_once():
    tail = (
        f'<p><a href="{SITE}/by/jane-doe">Jane Doe</a> is a reporter who writes about '
        "harbours for The Tide.</p><h2>Related Content</h2>"
        f'<p><a href="{SITE}/2026/pier">The Pier</a> is the story of a town by the sea.</p>'
    )
    result = _result(_article(tail, after=[]))

    assert result["body"].endswith(PROSE[3])
    assert result["notes"] == [
        "Left out at the end of the text: a note about the author; "
        'a section headed "Related Content".'
    ]


def test_a_page_without_an_article_element_is_checked_too():
    main = _article("<div>The ferry stops in winter.</div>").replace("article>", "section>")

    assert _missing(_result(main)) == [
        f'{MISSING}1 passage of the article. Opening words: "The ferry stops in winter".'
    ]


def test_the_cards_of_other_stories_are_not_checked():
    card = "<article><h2>Another Story</h2><time>The ferry stops in winter.</time></article>"

    assert _missing(_result(card + _article("") + card)) == []
    assert len(_missing(_result(card + _article("<div>The pier is shut.</div>")))) == 1


def test_a_link_whose_address_cannot_be_read_does_not_cost_the_article():
    line = '<p><a href="http://[">The pier</a> is shut for the winter.</p>'
    result = _result(_article(line))

    assert "is shut for the winter." in result["body"]
    assert PROSE[5] in result["body"]
