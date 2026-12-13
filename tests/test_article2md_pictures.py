"""Pictures and captions in an article, through the real extractor.

Every page here is made up. A picture comes out as the plain link
`[image](address)` where it stood, or `[image: description](address)` when the
publisher described it, with its caption as the next paragraph. Pictures that
belong to the page and not to the article are not listed.
"""

import re
import socket

import pytest

pytest.importorskip("trafilatura")

import article2md_extract  # noqa: E402

URL = "https://news.example.com/2026/a-story"
COPY = "https://archive.ph/abc123"
VALLEY = "https://img.example.test/valley.jpg"
IMG = f'<img src="{VALLEY}" alt="A valley">'
CAPTION = "The valley at dawn."
FIGURE = f"<figure>{IMG}<figcaption>{CAPTION}</figcaption></figure>"
FIRST, SECOND, THIRD = (
    f"The {nth} paragraph of a made-up story has enough words in it that an "
    "extractor which looks for prose takes it for article text and keeps it."
    for nth in ("first", "second", "third")
)


@pytest.fixture(autouse=True)
def forbid_test_network(monkeypatch):
    def blocked(*args, **kwargs):
        raise AssertionError("article tests must not make network calls")

    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)


def _page(middle="", *, top="", after="", region="article"):
    opening, closing = (
        (f"<{region}>", f"</{region}>") if region
        else ('<div class="content">', "</div>")
    )
    return (
        '<!doctype html><html><head><meta charset="utf-8">'
        f'<title>A Story</title><link rel="canonical" href="{URL}"></head><body>'
        '<header><img src="/logo.png" alt="The paper"></header>'
        f"{opening}<h1>A Story</h1>{top}<p>{FIRST}</p>{middle}<p>{SECOND}</p>"
        f"<p>{THIRD}</p>{closing}{after}"
        '<footer><img src="/badge.png" alt="An award"></footer></body></html>'
    ).encode("utf-8")


def _body(page):
    result = article2md_extract._extract(page, COPY, URL, "text/html; charset=utf-8")
    assert result["status"] == "ok"
    body = result["body"]
    # What every result has to satisfy, whatever the page.
    assert "picture.invalid" not in body
    assert "![" not in re.sub(r"```.*?```", "", body, flags=re.DOTALL)
    assert not any(line != line.rstrip() for line in body.splitlines() if "[image" in line)
    return body


def _blocks(page):
    return re.split(r"\n{2,}", _body(page))


def _between(page):
    """The blocks between the first paragraph and the second."""
    blocks = _blocks(page)
    return blocks[blocks.index(FIRST) + 1:blocks.index(SECOND)]


def _link(address, description=None):
    if description:
        return f"[image: {description}]({address})"
    return f"[image]({address})"


# IMG carries alt="A valley", which its caption does not repeat.
VALLEY_LINK = _link(VALLEY, "A valley")


@pytest.mark.parametrize("markup, captioned", [
    (FIGURE, True),
    (f'<figure><div class="media">{IMG}</div><figcaption>{CAPTION}</figcaption></figure>', True),
    (f'<figure><a href="https://example.test/big">{IMG}</a><figcaption>{CAPTION}</figcaption></figure>', True),
    (f'<div class="wp-caption">{IMG}<p class="wp-caption-text">{CAPTION}</p></div>', True),
    (f"<p>{IMG}</p>", False),
    (f'<div class="image">{IMG}</div>', False),
    (f'<p><a href="https://example.test/big">{IMG}</a></p>', False),
    (IMG, False),
], ids=["figure", "nested-div", "linked-figure", "wordpress", "alone-in-a-paragraph",
        "alone-in-a-div", "linked", "bare"])
def test_a_picture_is_a_plain_link_where_it_stood(markup, captioned):
    assert _between(_page(markup)) == [VALLEY_LINK] + [CAPTION] * captioned


@pytest.mark.parametrize("region", ["article", "main", None])
def test_a_picture_above_the_first_paragraph_stays_above_it(region):
    blocks = _blocks(_page(top=FIGURE, region=region))
    # The headline "A Story" is not repeated under the title (see
    # test_article2md_headline.py), so the picture opens the text.
    assert blocks[:3] == [VALLEY_LINK, CAPTION, FIRST]


def test_a_picture_inside_a_sentence_stays_inside_it():
    sentence = (
        f"<p>The valley, shown here {IMG} in the early light, stayed closed all "
        "week according to this made-up report on the events.</p>"
    )
    assert _between(_page(sentence)) == [
        f"The valley, shown here {VALLEY_LINK} in the early light, stayed closed "
        "all week according to this made-up report on the events."
    ]


def test_a_very_short_page_keeps_its_picture_and_caption_in_place():
    page = (
        "<!doctype html><html><head><title>A Story</title></head><body>"
        "<article><h1>A Story</h1><p>One short sentence opens the story.</p>"
        f"<figure>\n  {IMG}\n  <figcaption>{CAPTION}</figcaption>\n</figure>"
        "<p>Another short one closes it.</p></article></body></html>"
    ).encode("utf-8")
    assert _blocks(page) == [
        "# A Story", "One short sentence opens the story.", VALLEY_LINK, CAPTION,
        "Another short one closes it.",
    ]


# One picture, several addresses.

@pytest.mark.parametrize("attributes, address", [
    (f'data-src="/abc/pic" src="{VALLEY}"', VALLEY),
    (f'data-original="https://img.example.test/render?id=7" src="{VALLEY}"', VALLEY),
    (f'src="https://img.example.test/render?id=7" data-src-large="{VALLEY}"', VALLEY),
    (f'src="data:image/gif;base64,R0lGODlhAQABAAAAACw=" data-src="{VALLEY}"', VALLEY),
    (f'src="/img/blank.gif" data-srcset="{VALLEY} 800w"', VALLEY),
    ('src="https://img.example.test/render?id=7"', "https://img.example.test/render?id=7"),
    ('src="/pics/valley.jpg"', "https://archive.ph/pics/valley.jpg"),
    ('src="//img.example.test/valley.jpg"', VALLEY),
    ('src="https://img.example.test/valley_(dawn).jpg"',
     "https://img.example.test/valley_%28dawn%29.jpg"),
    ('src="https://img.example.test/la vallée.jpg"',
     "https://img.example.test/la%20vall%C3%A9e.jpg"),
    ('src="https://img.example.test/pixel-9-pro.jpg"',
     "https://img.example.test/pixel-9-pro.jpg"),
    ('srcset="https://img.example.test/w_424,c_limit/valley.jpg 424w, '
     'https://img.example.test/w_848,c_limit/valley.jpg 848w"',
     "https://img.example.test/w_424,c_limit/valley.jpg"),
], ids=["lazy-without-extension", "original-without-extension", "large-variant",
        "data-uri", "blank-gif", "no-extension", "relative", "no-scheme",
        "parentheses", "space-and-accent", "file-called-pixel", "commas-in-srcset"])
def test_a_picture_with_several_addresses_is_listed_once(attributes, address):
    figure = f"<figure><img {attributes}><figcaption>{CAPTION}</figcaption></figure>"
    assert _between(_page(figure)) == [_link(address), CAPTION]


@pytest.mark.parametrize("sources", [
    '<source srcset="https://img.example.test/valley.webp 1x">',
    '<source srcset="/a.webp"/><source srcset="/b.webp"/>',
], ids=["unclosed-source", "closed-sources"])
def test_a_responsive_picture_is_listed_once(sources):
    figure = (
        f"<figure><picture>{sources}{IMG}</picture>"
        f"<figcaption>{CAPTION}</figcaption></figure>"
    )
    assert _between(_page(figure)) == [VALLEY_LINK, CAPTION]


def test_a_picture_whose_only_address_is_on_its_source_is_listed():
    figure = (
        f'<figure><picture><source srcset="{VALLEY} 1x"><img alt="A valley">'
        f"</picture><figcaption>{CAPTION}</figcaption></figure>"
    )
    assert _between(_page(figure)) == [VALLEY_LINK, CAPTION]


def test_a_copy_for_readers_without_scripts_is_not_a_second_picture():
    figure = (
        f'<figure><img class="lazy" data-src="{VALLEY}"><noscript>{IMG}</noscript>'
        f"<figcaption>{CAPTION}</figcaption></figure>"
    )
    assert _between(_page(figure)) == [VALLEY_LINK, CAPTION]


def test_a_picture_used_twice_is_listed_in_both_places():
    other = "https://img.example.test/other.jpg"
    markup = f'<p>{IMG}</p><p><img src="{other}"></p><p>{IMG}</p>'
    assert _between(_page(markup)) == [VALLEY_LINK, _link(other), VALLEY_LINK]


# Captions: the publisher's words, after the figure's last picture.

@pytest.mark.parametrize("caption, words", [
    ("<span>The valley</span> <span>at dawn.</span>", CAPTION),
    ("<span>The valley at dawn.</span><span>Photo: A. Writer</span>",
     "The valley at dawn. Photo: A. Writer"),
    (f"<p>{CAPTION}</p>", CAPTION),
    ('<a href="https://example.test/photographer">A. Writer</a>', "A. Writer"),
    ('<a href="https://example.test/a">A. Writer</a>, <a href="https://example.test/b">CC BY</a>',
     "A. Writer, CC BY"),
    ("The valley<!-- not for print --> at dawn.", CAPTION),
], ids=["spans", "adjacent-spans", "paragraph", "one-link", "two-links", "comment"])
def test_a_caption_is_copied_as_it_stands(caption, words):
    figure = f"<figure>{IMG}<figcaption>{caption}</figcaption></figure>"
    assert _between(_page(figure)) == [VALLEY_LINK, words]


def test_a_caption_written_before_its_picture_comes_after_it():
    figure = f"<figure><figcaption>{CAPTION}</figcaption>{IMG}</figure>"
    assert _between(_page(figure)) == [VALLEY_LINK, CAPTION]


def test_two_pictures_in_one_figure_are_followed_by_their_caption():
    figure = (
        '<figure><img src="https://img.example.test/one.jpg">'
        '<img src="https://img.example.test/two.jpg">'
        f"<figcaption>{CAPTION}</figcaption></figure>"
    )
    assert _between(_page(figure)) == [
        _link("https://img.example.test/one.jpg"),
        _link("https://img.example.test/two.jpg"), CAPTION,
    ]


def test_a_credit_shared_by_two_figures_follows_each_and_leaves_sentences_whole():
    sentence = (
        "Officials told Reuters on Monday that the valley would stay closed "
        "while the work goes on, according to this made-up report."
    )
    one, two = (
        f'<figure><img src="https://img.example.test/{name}.jpg">'
        "<figcaption>Reuters</figcaption></figure>" for name in ("one", "two")
    )
    assert _between(_page(f"{one}<p>{sentence}</p>{two}")) == [
        _link("https://img.example.test/one.jpg"), "Reuters", sentence,
        _link("https://img.example.test/two.jpg"), "Reuters",
    ]


# What is not a picture of the article.

@pytest.mark.parametrize("markup", [
    '<img src="https://tracker.example.test/p.gif?id=1" width="1" height="1">',
    '<img src="https://tracker.example.test/p.gif?id=1" height="1px">',
    '<img src="data:image/gif;base64,R0lGODlhAQABAAAAACw=">',
    '<img src="/img/spacer.gif">',
    "<img alt='no address at all'>",
], ids=["pixel", "one-pixel-high", "inline-data", "spacer", "no-address"])
def test_a_picture_with_nothing_to_show_is_not_listed(markup):
    assert _between(_page(markup)) == []


@pytest.mark.parametrize("region", ["article", None])
def test_pictures_around_the_article_are_not_listed(region):
    card = (
        '<div class="promo-card"><a href="https://news.example.com/other-{0}">'
        '<img src="https://img.example.test/other-{0}.jpg"></a>'
        '<h3><a href="https://news.example.com/other-{0}">Another story</a></h3></div>'
    )
    after = (
        '<div class="related">' + "".join(card.format(n) for n in range(4)) + "</div>"
    )
    blocks = _blocks(_page(FIGURE, after=after, region=region))
    assert [b for b in blocks if "[image" in b] == [VALLEY_LINK]


def test_a_gallery_without_words_keeps_its_pictures():
    gallery = "<ul>" + "".join(
        f'<li><figure><img src="https://img.example.test/{name}.jpg"></figure></li>'
        for name in ("one", "two")
    ) + "</ul>"
    assert _between(_page(gallery)) == [
        _link("https://img.example.test/one.jpg"),
        _link("https://img.example.test/two.jpg"),
    ]


def test_a_row_of_share_buttons_is_not_a_gallery():
    buttons = "<ul>" + "".join(
        f'<li><a href="https://example.test/{name}"><img src="/icons/{name}.png"></a></li>'
        for name in ("share", "mail")
    ) + "</ul>"
    assert _between(_page(buttons)) == []


# An exclamation mark that touches a link would read as an embedded picture.

@pytest.mark.parametrize("opening", [
    "What a day it was for everyone in the valley!",
    "<span>What a day it was for everyone in the valley!</span>",
    "What a day it was<!-- x --> for everyone in the valley!",
], ids=["text", "span", "after-a-comment"])
def test_an_exclamation_mark_before_a_link_keeps_the_links_words(opening):
    sentence = (
        f'<p>{opening}<a href="https://example.test/more">Read more</a> about what '
        "happened next in this made-up report on the events of the week.</p>"
    )
    assert _between(_page(sentence)) == [
        "What a day it was for everyone in the valley! "
        "[Read more](https://example.test/more) about what happened next in this "
        "made-up report on the events of the week."
    ]


def test_an_exclamation_mark_before_a_picture_does_not_embed_it():
    sentence = (
        f"<p>What a day it was for everyone in the valley!{IMG} The report goes on "
        "for a while after that, as made-up reports do.</p>"
    )
    assert f"valley! {VALLEY_LINK}" in "\n\n".join(_between(_page(sentence)))


def test_a_sample_of_markdown_in_the_article_is_left_alone():
    sample = "<pre><code>![alt](pic.png)\n[a](b) {}</code></pre>"
    assert "```\n![alt](pic.png)\n[a](b) {}\n```" in _body(_page(sample))


# The publisher's description of a picture: its alt text.

@pytest.mark.parametrize("alt, description", [
    ("A red bicycle against a wall", "A red bicycle against a wall"),
    ("A sign [left] reading\n   OPEN", r"A sign \[left\] reading OPEN"),
    ("Back\\slash", r"Back\\slash"),
    ("", None),
    ("   ", None),
    ("Photo", None),
    ("image", None),
    ("IMG_1234.JPG", None),
    ("The valley at dawn", None),
    ("valley", None),
    ("The Valley at Dawn!", None),
    ("A Story", None),
], ids=["described", "brackets-and-line-break", "backslash", "empty", "blank",
        "photo", "image", "file-name", "repeats-the-caption", "a-word-of-the-caption",
        "caption-in-other-case", "repeats-the-title"])
def test_a_picture_carries_the_publishers_description_when_it_adds_something(
        alt, description):
    figure = (
        f'<figure><img src="{VALLEY}" alt="{alt}">'
        f"<figcaption>{CAPTION}</figcaption></figure>"
    )
    assert _between(_page(figure)) == [_link(VALLEY, description), CAPTION]


def test_curly_quotes_do_not_hide_a_description_the_caption_repeats():
    figure = (
        f'<figure><img src="{VALLEY}" alt="The valley\u2019s edge">'
        "<figcaption>The valley's edge, at dawn.</figcaption></figure>"
    )
    assert _between(_page(figure)) == [_link(VALLEY), "The valley's edge, at dawn."]


def test_a_picture_without_a_caption_carries_its_description():
    markup = f'<p><img src="{VALLEY}" alt="A red bicycle against a wall"></p>'
    assert _between(_page(markup)) == [_link(VALLEY, "A red bicycle against a wall")]


def test_a_long_description_is_cut_at_a_word():
    figure = (
        f'<figure><img src="{VALLEY}" alt="{" ".join(["word"] * 100)}">'
        f"<figcaption>{CAPTION}</figcaption></figure>"
    )
    link, caption = _between(_page(figure))
    description = link[len("[image: "):link.index("](")]
    assert description.endswith("\u2026") and len(description) <= 301
    assert set(description[:-1].split()) == {"word"}
    assert caption == CAPTION


def test_a_picture_listed_twice_carries_its_description_in_both_places():
    markup = f'<p><img src="{VALLEY}"></p><p>{IMG}</p>'
    assert _between(_page(markup)) == [VALLEY_LINK, VALLEY_LINK]
