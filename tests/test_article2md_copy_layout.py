"""A copy's page is put in order before the extractor reads it.

The archive sets the saved page inside its own panels and turns the page's
paragraphs into <div>s. Some publishers set the headline, the date and the lead
picture in a header beside the article, and the author's portrait beside the
byline. Every page here is made up; the markup follows real copies'.
"""

import socket

import pytest
from lxml import html as lxml_html

import article2md_extract

URL = "https://news.example.com/politics/2026/12/13/a-story/"
COPY = "https://archive.is/20261214054352/" + URL
OUT = "https://archive.ph/o/AbCd1/https://news.example.com"
TITLE = (
    "A Story From the Harbour That Runs to a Good Length for a Title - "
    "The Example Post"
)
CUT_TITLE = TITLE[:70] + "…"
HEADLINE = "The headline printed on the page says it another way"
STANDFIRST = (
    "The line under the headline of a made-up story says in a sentence what "
    "the story is about."
)
LEAD_CAPTION = (
    "The lead picture of the made-up story, taken at the harbour in April. "
    "(B. Photographer/Example)"
)
LEAD_PICTURE = "[image](https://archive.is/AbCd1/1ead1ead.avif)"
PROSE = [
    f"The {nth} paragraph of a made-up story has enough words in it that an "
    "extractor which looks for prose takes it for article text and keeps it."
    for nth in ("first", "second", "third", "fourth", "fifth", "sixth")
]
LINKED = (
    "The seventh paragraph of the made-up story is the one that holds a link, "
    "to [an earlier story about the harbour and its ample parking]"
    "(https://news.example.com/2019/08/26/an-earlier-story.html)."
)
ARCHIVE_WORDS = (
    "archive.today", "Saved from", "All snapshots", "report bug or abuse",
    "VKontakte", "wiki code", "0% 10%", "archived 14 Dec", "scr.png",
)


@pytest.fixture(autouse=True)
def forbid_test_network(monkeypatch):
    def blocked(*args, **kwargs):
        raise AssertionError("article tests must not make network calls")

    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)


def _caption(number):
    return (
        f"Picture {number} of the made-up story shows the harbour from the "
        "customs house on a grey morning in the week before the vote, with the "
        "ferry berth in front. (A. Photographer/The Example Post)"
    )


def _picture(number):
    return f"[image](https://archive.is/AbCd1/{str(number) * 4}.avif)"


def _figure(number):
    return (
        f'<div><div><figure><div height="400" id="FIG{number}" width="600"><img '
        f'currentsourceurl="https://images.example.com/{number}.jpg" alt="" '
        f'loading="lazy" src="/AbCd1/{str(number) * 4}.avif"></div><figcaption>'
        f"{_caption(number)}</figcaption></figure></div></div>"
    )


def _paragraph(words):
    return f'<div><div dir="null">{words}</div></div>'


def _in_the_archive_s_layout(saved_page, title=TITLE, cut_title=CUT_TITLE):
    """A page as the archive serves a copy of it: inside its own panels."""
    return (
        f'<!doctype html><html><head><meta charset="utf-8"><title>{title}</title>'
        f'<meta property="og:title" content="{cut_title}"><meta property='
        '"og:site_name" content="archive.ph"><meta property="og:url" content='
        '"https://archive.ph/AbCd1"><meta property="article:published_time" '
        'content="2026-12-14T05:43:52Z"></head><body><div itemscope itemtype='
        f'"http://schema.org/ImageObject"><h2 itemprop="name">{cut_title}</h2>'
        '<img itemprop="contentUrl" src="https://archive.ph/AbCd1/abc/scr.png">'
        'archived 14 Dec 2026 05:43:52 UTC</div><center><div id="HEADER"><table>'
        "<tr><td>archive.today webpage capture</td><td>Saved from history 14 Dec "
        "2026 05:43:52 UTC All snapshots from host news.example.com Webpage "
        "Screenshot share download .zip report bug or abuse Buy me a coffee</td>"
        '</tr></table></div><div id="DIVSHARE"><center id="DIVSHARE2"><div>Reddit '
        "VKontakte Twitter Pinboard Livejournal short link long link markdown "
        'html code wiki code</div></center></div><div></div><div id="SOLID"><div '
        f'id="CONTENT">{saved_page}<div>0% 10% 20% 30% 40% 50% 60% 70% 80% 90% '
        "100%</div><script></script></div></div><script></script><noscript>"
        "</noscript><div></div></center></body></html>"
    ).encode("utf-8")


def _page(figures=6, header_beside=True, title=TITLE, cut_title=CUT_TITLE):
    """A copy laid out as one newspaper's: the headline's header stands beside
    the article, and the text's paragraphs are <div>s."""
    link = (
        f'<a href="{OUT}/2019/08/26/an-earlier-story.html" rel="" target="_blank">'
        "an earlier story about the harbour and its ample parking</a>"
    )
    blocks = [
        _paragraph(PROSE[0]), _paragraph(PROSE[1]),
        '<div><div style="display:none"><ad-wrapper><ad-slot id="slot_1">'
        "</ad-slot></ad-wrapper></div></div>",
        _figure(1), _paragraph(PROSE[2]), _figure(2), _paragraph(PROSE[3]), _figure(3),
        _paragraph(LINKED.split("[")[0] + link + "."),
        _figure(4), _paragraph(PROSE[4]), _figure(5), _paragraph(PROSE[5]), _figure(6),
    ]
    text = "".join(
        block for block in blocks
        if not any(block == _figure(number) for number in range(figures + 1, 7))
    )
    header = (
        '<header><div><div><nav aria-label="Section"><div>'
        f'<a href="{OUT}/politics/">Politics</a><a href="{OUT}/harbours/">Harbours'
        '</a></div></nav></div></div><div id="lead-block"><div id="lead-text-'
        f'elems"><div><h1 id="main-content">{HEADLINE}</h1><div>{STANDFIRST}</div>'
        '<div><time datetime="2026-12-13T10:00:00.000Z"><div>December 13, 2026 at '
        "5:00 a.m. EST</div></time></div><div><div><div>9 min</div><div><button>"
        'Summary</button></div></div></div></div></div><div id="lead-art">'
        '<div><figure><div height="401" width="600"><img currentsourceurl="https://'
        'images.example.com/lead.jpg" alt="" loading="lazy" src="/AbCd1/1ead1ead.avif">'
        f"</div></figure></div></div><figcaption>{LEAD_CAPTION}</figcaption></div>"
        "</header>"
    )
    byline = (
        '<div><div><div><div><div><div><div><div><img alt="" src="/AbCd1/'
        'face0face.avif"></div></div><span><div><div><span>By</span> '
        f'<a href="{OUT}/people/jane-doe/" rel="author">Jane Doe</a></div></div>'
        "</span></div></div></div></div></div></div>"
    )
    author_box = (
        '<div id="author-container"><div><img alt="" src="/AbCd1/face0face.avif">'
        "</div><span><div>By Jane Doe</div><span>Jane Doe is a harbour "
        "correspondent for The Example Post, covering the town council and the "
        "ferries.</span></span></div>"
    )
    article = (
        f"<article>{'' if header_beside else header}{byline}<div>{text}</div>"
        f"{author_box}</article>"
    )
    return _in_the_archive_s_layout(
        f'<div><div><nav><a href="{OUT}/">The Example Post</a><a href="{OUT}/sign-in">'
        f"Sign in</a></nav></div><main>{header if header_beside else ''}<div><div>"
        "Harbours</div><div>9 min</div><button>More article actions</button></div>"
        f"{article}</main><footer><div><h2>Company</h2><ul><li><a href=\"{OUT}/about\">"
        f'About The Post</a></li><li><a href="{OUT}/careers">Careers</a></li></ul>'
        "</div></footer></div>",
        title, cut_title,
    )


def _result(page=None):
    result = article2md_extract._extract(
        _page() if page is None else page, COPY, URL, "text/html; charset=utf-8"
    )
    assert result["status"] == "ok"
    return result


def _lines(result):
    return [line for line in result["body"].split("\n") if line]


def _parsed(fragment):
    return lxml_html.fromstring(f"<html><body>{fragment}</body></html>")


def _markup(tree):
    return (tree.body.text or "") + "".join(
        lxml_html.tostring(child, encoding="unicode") for child in tree.body
    )


# Captions and the extractor's two ways of reading a page

def test_a_copy_with_many_captioned_pictures_keeps_its_text_and_its_pictures():
    lines = _lines(_result())

    article = lines[lines.index(PROSE[0]):]
    assert article == [
        PROSE[0], PROSE[1],
        _picture(1), _caption(1), PROSE[2],
        _picture(2), _caption(2), PROSE[3],
        _picture(3), _caption(3), LINKED,
        _picture(4), _caption(4), PROSE[4],
        _picture(5), _caption(5), PROSE[5],
        _picture(6), _caption(6),
    ]


def test_no_picture_of_such_a_copy_is_named_as_left_out():
    assert _result()["notes"] == []


def test_captions_made_into_paragraphs_cost_such_a_copy_its_text(monkeypatch):
    """What the rule is for. The copy's only <p> text would be its captions, and
    past a certain length of it the extractor stops reading <div>s as
    paragraphs. This shows the extractor's own behaviour."""
    monkeypatch.setattr(article2md_extract, "_PARAGRAPH_TEXT_SWITCH", 0)

    body = _result()["body"]

    assert not all(words in body for words in PROSE)


def test_the_captions_of_this_page_are_long_enough_to_matter():
    assert sum(len(_caption(number)) for number in range(1, 7)) > (
        article2md_extract._PARAGRAPH_TEXT_SWITCH
    )


def _caption_tag(own_paragraphs):
    tree = _parsed(
        f"{own_paragraphs}<figure><img src='/a.jpg'><figcaption>A caption."
        "</figcaption></figure>"
    )
    article2md_extract._keep_captions(tree)
    figure = tree.find(".//figure")
    assert figure.find("figcaption") is None
    assert figure[-1].text == "A caption."
    return figure[-1].tag


@pytest.mark.parametrize("own_paragraphs, tag", [
    ("", "div"),
    ("<div>" + "x" * 5000 + "</div>", "div"),
    ("<p>" + "x" * 749 + "</p>", "div"),
    ("<p>" + "x" * 750 + "</p>", "p"),
    ("<p>" + "x" * 400 + "</p><div><p>" + "x" * 350 + "</p></div>", "p"),
    ("<p>" + "x" * 300 + "<b>" + "x" * 300 + "</b>" + "x" * 150 + "</p>", "p"),
], ids=["no-paragraphs", "text-in-divs", "just-under", "just-enough",
        "several-paragraphs", "words-inside-a-tag"])
def test_a_caption_is_a_paragraph_only_on_a_page_of_paragraphs(own_paragraphs, tag):
    assert _caption_tag(own_paragraphs) == tag


def test_the_captions_themselves_do_not_count_as_the_page_s_paragraphs():
    tree = _parsed("".join(
        f"<figure><img src='/{number}.jpg'><figcaption>{'x' * 400}</figcaption></figure>"
        for number in range(4)
    ))

    article2md_extract._keep_captions(tree)

    assert [figure[-1].tag for figure in tree.iter("figure")] == ["div"] * 4


# The header beside the article

def test_the_headline_s_header_is_read_with_the_article():
    result = _result()
    lines = _lines(result)

    assert result["metadata"]["title"] == HEADLINE
    assert lines[0] == STANDFIRST
    assert lines.index(LEAD_PICTURE) < lines.index(PROSE[0])


def test_the_date_printed_in_that_header_is_read():
    assert _result()["metadata"]["published"] == "2026-12-13"


def test_without_the_rule_the_header_s_words_and_date_are_lost(monkeypatch):
    monkeypatch.setattr(article2md_extract, "_adopt_headline_header", lambda tree: None)

    result = _result()

    assert HEADLINE not in result["body"]
    assert STANDFIRST not in result["body"]
    assert result["metadata"]["published"] is None


def test_a_header_inside_the_article_reads_the_same():
    assert _lines(_result(_page(header_beside=False))) == _lines(_result())


def _adopted(fragment):
    tree = _parsed(fragment)
    article2md_extract._adopt_headline_header(tree)
    return _markup(tree)


def test_the_header_moves_to_the_top_of_the_article():
    assert _adopted(
        "<main><header><h1>A Story</h1><time>today</time></header><div>share</div>"
        "<article><p>text</p></article></main>"
    ) == (
        "<main><div>share</div><article><header><h1>A Story</h1><time>today</time>"
        "</header><p>text</p></article></main>"
    )


@pytest.mark.parametrize("written", [
    # the headline is in the article already
    "<main><header><h2>Site</h2></header><article><header><h1>A Story</h1></header>"
    "<p>text</p></article></main>",
    # several articles: a front page
    "<main><header><h1>Stories</h1></header><article><p>one</p></article>"
    "<article><p>two</p></article></main>",
    # no article to move it into
    "<main><header><h1>A Story</h1></header><div><p>text</p></div></main>",
    # the site's header, outside the main content
    "<header><h1>The Example Post</h1></header><main><article><p>text</p></article></main>",
    # a headline that stands in no header
    "<main><h1>A Story</h1><article><p>text</p></article></main>",
    # no main element
    "<div><header><h1>A Story</h1></header><article><p>text</p></article></div>",
    # the headline's header is in the article, under a line of its own
    "<main><article><p>A series</p><header><h1>A Story</h1></header><p>text</p>"
    "</article></main>",
    # the main content stands inside the header
    "<header><main><h1>A Story</h1><article><p>text</p></article></main></header>",
], ids=["in-the-article", "several-articles", "no-article", "site-header",
        "no-header", "no-main", "not-first-in-the-article", "main-in-the-header"])
def test_any_other_page_is_left_as_it_is(written):
    assert _adopted(written) == written


def test_the_first_headline_that_qualifies_decides():
    assert _adopted(
        "<div><h1>A frame's own headline</h1></div><main><header><h1>A Story</h1>"
        "</header><article><p>text</p></article></main>"
    ) == (
        "<div><h1>A frame's own headline</h1></div><main><article><header><h1>A Story"
        "</h1></header><p>text</p></article></main>"
    )


# A caption that stands beside its figure

def test_the_lead_picture_s_caption_follows_it():
    lines = _lines(_result())

    assert lines[lines.index(LEAD_PICTURE) + 1] == LEAD_CAPTION


def _with_captions_adopted(fragment):
    tree = _parsed(fragment)
    article2md_extract._adopt_stray_captions(tree)
    return _markup(tree)


@pytest.mark.parametrize("written, settled", [
    (
        '<div><div><figure><img src="/a.jpg"></figure></div></div><figcaption>A '
        "caption.</figcaption><p>text</p>",
        '<div><div><figure><img src="/a.jpg"><figcaption>A caption.</figcaption>'
        "</figure></div></div><p>text</p>",
    ),
    (
        '<figure><img src="/a.jpg"></figure><!-- note --><figcaption>A caption.'
        "</figcaption>",
        '<figure><img src="/a.jpg"><figcaption>A caption.</figcaption></figure>'
        "<!-- note -->",
    ),
], ids=["after-the-figure-s-block", "after-the-figure"])
def test_a_caption_beside_its_figure_is_given_to_it(written, settled):
    assert _with_captions_adopted(written) == settled


@pytest.mark.parametrize("written", [
    '<figure><img src="/a.jpg"><figcaption>Its own.</figcaption></figure>',
    '<div><figure><img src="/a.jpg"></figure><figure><img src="/b.jpg"></figure></div>'
    "<figcaption>Whose?</figcaption>",
    '<div><figure><img src="/a.jpg"><figcaption>Its own.</figcaption></figure></div>'
    "<figcaption>A second one.</figcaption>",
    "<div><figure><video></video></figure></div><figcaption>Of a film.</figcaption>",
    "<div><p>text</p></div><figcaption>Of nothing.</figcaption>",
    "<div><figcaption>The first thing in its block.</figcaption></div>",
], ids=["inside-its-figure", "two-figures", "figure-has-a-caption",
        "no-picture", "no-figure", "nothing-before"])
def test_any_other_caption_is_left_where_it_is(written):
    assert _with_captions_adopted(written) == written


# The author's portrait beside the byline

def test_the_portrait_beside_the_byline_is_left_out():
    result = _result()

    assert "face0face" not in result["body"]
    assert "face0face" not in " ".join(result["notes"])


def test_without_the_rule_the_extractor_keeps_that_portrait(monkeypatch):
    monkeypatch.setattr(article2md_extract, "_byline_block", lambda link: None)

    assert "[image](https://archive.is/AbCd1/face0face.avif)" in _result()["body"]


def _without_portraits(fragment):
    tree = _parsed(fragment)
    article2md_extract._drop_author_portraits(tree)
    return _markup(tree)


AUTHOR = '<a rel="author" href="/people/alexandra-doe/">Alexandra Doe-Smith</a>'
SECOND_AUTHOR = '<a rel="author" href="/people/max-roe/">Maximilian Roe</a>'


@pytest.mark.parametrize("written, settled", [
    (
        f'<article><div><div><img src="/face.jpg"></div><span>By {AUTHOR}</span></div>'
        "<p>text</p></article>",
        f"<article><div><div></div><span>By {AUTHOR}</span></div><p>text</p></article>",
    ),
    (
        f'<article><div><img src="/a.jpg"><img src="/b.jpg">By {AUTHOR} and '
        f"{SECOND_AUTHOR}</div><p>text</p></article>",
        f"<article><div>By {AUTHOR} and {SECOND_AUTHOR}</div><p>text</p></article>",
    ),
], ids=["one-author", "two-authors"])
def test_a_picture_in_a_block_that_holds_only_the_byline_goes(written, settled):
    assert _without_portraits(written) == settled


@pytest.mark.parametrize("written", [
    # the block holds more than a byline
    f'<article><div><img src="/a.jpg">By {AUTHOR}, who has covered the harbour '
    "since the ferry stopped</div></article>",
    # the article itself is not a byline's block
    f'<article><img src="/a.jpg"><span>By {AUTHOR}</span></article>',
    # a figure is the article's picture
    f'<article><div><figure><img src="/a.jpg"></figure>By {AUTHOR}</div></article>',
    # no link is marked as the author's
    '<article><div><img src="/a.jpg">By <a href="/people/jane-doe/">Jane Doe</a>'
    "</div></article>",
    # a name that is not the author's does not count as the byline's
    f'<article><div><img src="/a.jpg">By {AUTHOR}, with '
    '<a href="/people/max-roe/">Maximilian Roe of the Harbour Desk</a></div></article>',
], ids=["more-than-a-byline", "the-article", "a-figure", "no-author-link",
        "another-link-s-words"])
def test_any_other_picture_stays(written):
    assert _without_portraits(written) == written


# A title the archive cut short

def test_a_title_the_archive_cut_short_is_given_whole():
    """On a page without a printed headline, where the title is all there is."""
    page = _in_the_archive_s_layout(
        "<div><main><div>" + "".join(map(_paragraph, PROSE)) + "</div></main></div>"
    )

    assert _result(page)["metadata"]["title"] == TITLE


@pytest.mark.parametrize("title, page_title, whole", [
    ("A long title that the archive cut sho…", "A long title that the archive cut short",
     "A long title that the archive cut short"),
    ("A long title that the archive cut sho...", "A long title that the archive cut short",
     "A long title that the archive cut short"),
    ("A title - The Example Po…", "A title - The Example Post", "A title - The Example Post"),
    # not a cut copy of the page's title
    ("A title that trails off…", "Another title altogether", "A title that trails off…"),
    ("A title that trails off…", "A title that trails off", "A title that trails off…"),
    ("A title that trails off…", "", "A title that trails off…"),
    ("A title that trails off…", None, "A title that trails off…"),
    ("…", "A title", "…"),
    # not cut
    ("A title", "A title - The Example Post", "A title"),
    (None, "A title", None),
], ids=["ellipsis", "three-dots", "cut-in-the-site-s-name", "another-title",
        "nothing-more-to-give", "no-page-title", "page-title-unknown",
        "only-an-ellipsis", "whole-already", "no-title"])
def test_only_a_cut_copy_of_the_page_s_title_is_completed(title, page_title, whole):
    assert article2md_extract._whole_title(title, page_title) == whole


# The headline printed on the page

def test_the_printed_headline_is_the_title():
    result = _result()

    assert result["metadata"]["title"] == HEADLINE
    assert HEADLINE not in result["body"]


def test_without_the_rule_the_page_s_other_title_leads(monkeypatch):
    monkeypatch.setattr(article2md_extract, "_printed_headline", lambda tree: None)

    result = _result()

    assert result["metadata"]["title"] == TITLE
    assert _lines(result)[0] == f"# {HEADLINE}"


@pytest.mark.parametrize("fragment, headline", [
    ("<article><h1>A Story</h1><p>text</p></article>", "A Story"),
    ("<article><header><div><h1>\n   A <em>Story</em>\n  Told </h1></div></header>"
     "</article>", "A Story Told"),
    ("<h1>The Example Post</h1><article><h1>A Story</h1></article>", "A Story"),
    ("<article><h1><img src='/logo.png'></h1><h1>A Story</h1></article>", "A Story"),
    ("<article><h1>A Story</h1><h1>Another</h1></article>", "A Story"),
    # no headline in an article
    ("<h1>A Story</h1><article><p>text</p></article>", None),
    ("<main><h1>A Story</h1><p>text</p></main>", None),
    ("<article><h2>A Story</h2><p>text</p></article>", None),
    ("<article><h1> </h1><p>text</p></article>", None),
    # a whole paragraph set as a heading is no headline
    ("<article><h1>" + "word " * 61 + "</h1></article>", None),
], ids=["plain", "spread-over-tags-and-lines", "after-the-site-s-name",
        "after-a-logo", "the-first-of-two", "beside-the-article", "no-article",
        "second-level", "blank", "too-long"])
def test_the_headline_is_the_first_h1_with_words_in_an_article(fragment, headline):
    assert article2md_extract._printed_headline(_parsed(fragment)) == headline


def test_a_headline_of_three_hundred_characters_still_counts():
    words = ("word " * 60).strip()
    assert len(words) == 299

    assert article2md_extract._printed_headline(
        _parsed(f"<article><h1>{words}!</h1></article>")
    ) == f"{words}!"


# A label that says how long the article is

def test_the_reading_time_beside_the_headline_is_left_out():
    assert "9 min" not in _lines(_result())


def test_without_the_rule_the_extractor_keeps_that_label(monkeypatch):
    monkeypatch.setattr(article2md_extract, "_drop_reading_time", lambda body: body)

    assert "9 min" in _lines(_result())


@pytest.mark.parametrize("label", [
    "9 min", "9 min read", "12 minute read", "3 minutes", "1 min.", "**5 min read**",
    "Listen · 9:36 min", "Listen to this article · 7:05 min", "LISTEN: 12 MIN",
    "4 min listen", "Listen 21 min",
])
def test_a_label_of_that_kind_goes_from_the_top_of_the_text(label):
    body = f"A line under the headline.\n\n{label}\n\n{PROSE[0]}\n\n{PROSE[1]}"

    assert article2md_extract._drop_reading_time(body) == (
        f"A line under the headline.\n\n{PROSE[0]}\n\n{PROSE[1]}"
    )


def test_the_label_can_be_the_sixth_block_and_no_later():
    sixth = "\n\n".join(PROSE[:5]) + "\n\n9 min read\n\n" + PROSE[5]
    seventh = "\n\n".join(PROSE) + "\n\n9 min read\n\n" + PROSE[0]

    assert article2md_extract._drop_reading_time(sixth) == "\n\n".join(PROSE)
    assert article2md_extract._drop_reading_time(seventh) == seventh


def test_the_label_can_be_the_first_block():
    assert article2md_extract._drop_reading_time(f"9 min read\n\n{PROSE[0]}") == PROSE[0]


@pytest.mark.parametrize("body", [
    f"Nine minutes into the vote, the hall emptied.\n\n{PROSE[0]}",
    f"It takes 9 min to walk the sea wall.\n\n{PROSE[0]}",
    f"9 min to midnight\n\n{PROSE[0]}",
    f"Listen\n\n{PROSE[0]}",
    f"2026 min\n\n{PROSE[0]}",
    f"By A. Writer\n9 min read\n\n{PROSE[0]}",
    "\n\n".join(PROSE) + "\n\n9 min\n\n" + PROSE[0],
    f"{PROSE[0]}\n\n9 min",
    "9 min",
], ids=["a-sentence", "inside-a-sentence", "more-words-after", "no-number",
        "a-year-s-worth", "sharing-a-block", "below-the-opening",
        "nothing-after", "nothing-else"])
def test_anything_else_is_not_such_a_label(body):
    assert article2md_extract._drop_reading_time(body) == body


def test_only_the_first_such_label_goes():
    body = f"9 min read\n\nListen · 9:36 min\n\n{PROSE[0]}"

    assert article2md_extract._drop_reading_time(body) == (
        f"Listen · 9:36 min\n\n{PROSE[0]}"
    )


# A text too short to be an article

SHORT = "The text is very short: {} characters. A saved copy can hold a notice in place of the article."


def test_a_text_of_a_few_words_is_said_to_be_very_short():
    assert _result(NO_ARTICLE)["notes"] == [SHORT.format(51)]


def test_an_article_s_text_is_not():
    assert _result()["notes"] == []


@pytest.mark.parametrize("body, note", [
    ("x" * 299, SHORT.format(299)),
    ("x" * 300, None),
    ("\n\n" + "x" * 299 + "  \n", SHORT.format(299)),
    ("x", SHORT.format(1)),
    ("x" * 5000, None),
], ids=["just-under", "just-enough", "edges-not-counted", "one-character", "long"])
def test_the_line_is_drawn_at_three_hundred_characters(body, note):
    assert article2md_extract._short_text_note(body) == note


# The archive's own panels

NO_ARTICLE = _in_the_archive_s_layout(
    "<div><div><p>We are checking a few things before letting you in.</p></div></div>",
    "news.example.com", "news.example.com",
)


def test_a_copy_without_an_article_gives_the_page_s_words_and_no_more():
    """The extractor falls back on whatever the page holds. That used to be the
    archive's banner and its share panel."""
    assert _result(NO_ARTICLE)["body"] == (
        "We are checking a few things before letting you in."
    )


def test_without_the_rule_the_archive_s_panels_come_out_as_text(monkeypatch):
    monkeypatch.setattr(
        article2md_extract, "_drop_archive_panels", lambda tree, archived_url: None
    )

    body = _result(NO_ARTICLE)["body"]

    assert "VKontakte" in body


def test_none_of_the_archive_s_words_are_in_an_article_s_text():
    result = _result()

    for words in ARCHIVE_WORDS:
        assert words not in result["body"]
    assert result["copy_date"] == "2026-12-14 05:43:52 UTC"


def _without_panels(page, archived_url=COPY):
    tree = article2md_extract._parse_html_tree(
        page, "text/html; charset=utf-8", lxml_html
    )
    article2md_extract._drop_archive_panels(tree, archived_url)
    return tree


def test_only_the_saved_page_is_left_in_the_body():
    tree = _without_panels(_in_the_archive_s_layout("<div><p>The page.</p></div>"))

    assert lxml_html.tostring(tree.body, encoding="unicode") == (
        '<body><center><div id="SOLID"><div id="CONTENT"><div><p>The page.</p></div>'
        "<script></script></div></div></center></body>"
    )
    assert tree.findtext(".//head/title") == TITLE


def test_a_frame_the_archive_s_browser_could_not_load_goes():
    tree = _without_panels(_in_the_archive_s_layout(
        '<div><p>The page.</p><div><div id="t"><div id="main-frame-error"><h1>'
        "images.example.com is blocked</h1><p>This page has been blocked by "
        "Chromium</p></div></div></div></div>"
    ))

    assert "is blocked" not in tree.text_content()
    assert "The page." in tree.text_content()
    assert tree.find(".//h1") is None


@pytest.mark.parametrize("archived_url", [
    "https://news.example.com/2026/a-story", "", None,
    "https://archive.example.com/20261214054352/https://news.example.com/a",
], ids=["publisher", "empty", "none", "another-archive"])
def test_a_page_that_is_not_the_archive_s_is_left_alone(archived_url):
    page = _in_the_archive_s_layout("<div><p>The page.</p></div>")
    before = lxml_html.tostring(
        article2md_extract._parse_html_tree(page, "text/html; charset=utf-8", lxml_html)
    )

    assert lxml_html.tostring(_without_panels(page, archived_url)) == before


@pytest.mark.parametrize("page", [
    b'<html><body><div id="HEADER">banner</div><div id="CONTENT"><p>text</p></div>'
    b"</body></html>",
    b'<html><body><div>beside</div><div id="SOLID"><div id="CONTENT"><p>text</p></div>'
    b"</div></body></html>",
    b'<html><body><div id="HEADER">banner</div><div id="SOLID"><p>text</p></div>'
    b"</body></html>",
], ids=["no-frame-around-the-page", "no-banner", "no-page"])
def test_a_page_without_the_archive_s_layout_is_left_alone(page):
    before = lxml_html.tostring(
        article2md_extract._parse_html_tree(page, "text/html; charset=utf-8", lxml_html)
    )

    assert lxml_html.tostring(_without_panels(page)) == before


def test_a_block_of_the_saved_page_is_not_taken_for_the_ruler():
    tree = _without_panels(_in_the_archive_s_layout(
        "<div><p>The page.</p></div><div>Up 40% on the year</div><div>100%</div>"
    ))

    assert "Up 40% on the year" in tree.text_content()
    assert tree.text_content().count("100%") == 0


# The author, from the byline

def _byline_page(byline, before="", rel=""):
    return (
        '<!doctype html><html><head><meta charset="utf-8"><title>A Story</title>'
        f"</head><body><main>{before}<article><header><h1>A Story</h1>{byline}"
        "</header>" + "".join(f"<div><div>{words}</div></div>" for words in PROSE[:4])
        + "</article></main></body></html>"
    ).encode("utf-8")


def _author(byline, **layout):
    return _result(_byline_page(byline, **layout))["metadata"]["author"]


NAME = f'<a href="{OUT}/by/jane-doe" itemprop="name">Jane Doe</a>'
OTHER = f'<a href="{OUT}/by/john-roe">John Roe</a>'
THIRD = f'<a href="{OUT}/by/ann-poe">Ann Poe</a>'


@pytest.mark.parametrize("byline, author", [
    (f"<div><div><span>By </span>{NAME}</div></div>", "Jane Doe"),
    (f"<div>By {NAME}</div>", "Jane Doe"),
    (f"<div>BY {NAME}</div>", "Jane Doe"),
    (f"<div>By: {NAME}</div>", "Jane Doe"),
    (f"<div><span>By</span> {NAME} and {OTHER}</div>", "Jane Doe, John Roe"),
    (f"<div>By {NAME}, {OTHER} and {THIRD}</div>", "Jane Doe, John Roe, Ann Poe"),
    (f"<div>By {NAME}, {OTHER}, and {THIRD}</div>", "Jane Doe, John Roe, Ann Poe"),
    (f"<div>By {NAME} &amp; {OTHER}</div>", "Jane Doe, John Roe"),
    (f"<div>By {NAME} in Harbourtown</div>", "Jane Doe"),
    (f"<div>By {NAME}, with reporting by {OTHER}</div>", "Jane Doe"),
], ids=["as-in-the-copy", "plain", "capitals", "colon", "two", "three",
        "three-with-a-comma", "ampersand", "words-after", "another-s-part"])
def test_the_names_linked_after_by_are_the_author(byline, author):
    assert _author(byline) == author


@pytest.mark.parametrize("byline", [
    f"<div>{NAME}</div>",
    f"<div>Written by {NAME}</div>",
    f"<div>The plan was drawn up by {NAME}</div>",
    f"<div>by {NAME}</div>",
    f"<div>Photographs By {NAME}</div>",
    "<div>By " + '<a href="/x"></a>' + "</div>",
    f"<div>By {NAME}, who has covered the harbour and the town council and the "
    "ferries and the customs house and the sea wall since the ferry stopped</div>",
    f"<aside><div>By {NAME}</div></aside>",
    f"<figure><div>By {NAME}</div></figure>",
], ids=["no-by", "by-is-not-the-first-word", "a-sentence", "small-b",
        "another-credit", "empty-link", "a-long-line", "in-an-aside", "in-a-figure"])
def test_anything_else_is_not_a_byline(byline):
    assert _author(byline) is None


# A byline in plain words: no link shows where a name ends

SEPARATOR = '<span aria-hidden="true"> \u2022 </span>'


@pytest.mark.parametrize("byline, author", [
    ("<div>By Jane Doe</div>", "Jane Doe"),
    ("<p><span>By </span><span>Jane Doe</span></p>", "Jane Doe"),
    ("<div><div><span>By </span><span>Jane Doe</span></div></div>", "Jane Doe"),
    ('<div><span style="display:block">By Jane Doe</span>'
     '<span style="display:block">Harbourtown Correspondent</span></div>', "Jane Doe"),
    ("<div>BY Jane Doe</div>", "Jane Doe"),
    ("<div>By: Jane Doe</div>", "Jane Doe"),
    ("<div>By Jane Doe and John Roe</div>", "Jane Doe, John Roe"),
    ("<div>By Jane Doe, John Roe and Ann Poe</div>", "Jane Doe, John Roe, Ann Poe"),
    ("<div>By Jane Doe, John Roe, and Ann Poe</div>", "Jane Doe, John Roe, Ann Poe"),
    ("<div>By Jane Doe &amp; John Roe</div>", "Jane Doe, John Roe"),
    ("<div>By Jean de la Fontaine</div>", "Jean de la Fontaine"),
    ("<div>By Mary-Ann O\u2019Hara Jr.</div>", "Mary-Ann O\u2019Hara Jr."),
    ("<div>By J.K. Doe</div>", "J.K. Doe"),
    ("<div>By The Harbour Gazette</div>", "The Harbour Gazette"),
    (f"<p>{STANDFIRST}</p><div>By Jane Doe</div>", "Jane Doe"),
    ("<script>var page = '" + "x" * 900 + "';</script><div>By Jane Doe</div>",
     "Jane Doe"),
], ids=["a-line-of-its-own", "by-in-its-own-span", "as-in-a-copy",
        "a-line-by-its-style", "capitals", "colon", "two", "three",
        "three-with-a-comma", "ampersand", "particles",
        "hyphen-apostrophe-suffix", "initials", "a-publication",
        "under-the-standfirst", "after-a-script"])
def test_a_byline_in_plain_words_is_the_author(byline, author):
    assert _author(byline) == author


@pytest.mark.parametrize("byline", [
    "<div>By the time the council met, the plan was settled</div>",
    "<div>By Jane Doe in Harbourtown</div>",
    "<div>By Jane Doe, who covers the harbour</div>",
    "<div>By Tuesday Evening The Council Had Met Twice</div>",
    "<div>By Jane Doe | Photographs by John Roe</div>",
    f"<p><span>By <!-- -->Jane Doe</span>{SEPARATOR}<span>Art by John Roe</span></p>",
    "<div>Photographs <span>By Jane Doe</span></div>",
    "<div><span>By Monday</span> morning the council had met and settled it.</div>",
    "<div>By the Numbers</div>",
    "<div>By Jane Doe: A Life</div>",
    "<div>By Jane Doe 3rd</div>",
    "<div>by Jane Doe</div>",
    "<div>Words By Jane Doe</div>",
    "<div>By</div>",
    "<aside><div>By Jane Doe</div></aside>",
    "<figure><div>By Jane Doe</div></figure>",
    '<div><a href="https://elsewhere.example/a-story">By Jane Doe</a></div>',
], ids=["a-sentence", "words-after-the-name", "a-clause-after-the-name",
        "too-many-words", "another-credit-on-the-line", "beside-another-credit",
        "the-end-of-another-credit", "the-first-words-of-a-sentence", "a-label",
        "a-title", "a-number", "small-b",
        "by-is-not-the-first-word", "by-alone", "in-an-aside", "in-a-figure",
        "a-link-to-another-page"])
def test_a_line_that_says_more_than_by_and_names_is_no_byline(byline):
    assert _author(byline) is None


def _byline_placed(above="", below=""):
    """A made-up page with a line above its headline and one below its text."""
    return (
        '<!doctype html><html><head><meta charset="utf-8"><title>A Story</title>'
        f"</head><body><main><article><header>{above}<h1>A Story</h1></header>"
        + "".join(f"<div><div>{words}</div></div>" for words in PROSE)
        + f"{below}</article></main></body></html>"
    ).encode("utf-8")


def test_a_plain_byline_counts_only_a_line_or_two_under_the_headline():
    line = "<div>By Monday Morning</div>"

    assert _result(_byline_placed(above=line))["metadata"]["author"] is None
    assert _result(_byline_placed(below=line))["metadata"]["author"] is None
    assert _author(line) == "Monday Morning"


def test_linked_names_are_read_before_a_byline_in_plain_words():
    assert _author(f"<div>By John Roe</div><div>By {NAME}</div>") == "Jane Doe"


def test_a_byline_outside_the_headline_s_article_does_not_count():
    assert _author("", before=f"<div>By {NAME}</div>") is None


def test_an_author_the_extractor_finds_itself_stays():
    marked = f'<a href="{OUT}/people/ann-poe/" rel="author">Ann Poe</a>'

    assert _author(f"<div>{marked}</div><div>By {NAME}</div>") == "Ann Poe"
