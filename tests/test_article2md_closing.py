"""What a page sets after its article is left out, and the result says so.

Some publishers put links to their other stories, a note about the author and
a block of related stories at the end of the article's own markup, where the
extractor keeps them. Every page here is made up; the markup follows real
copies'.
"""

import socket

import pytest
from lxml import html as lxml_html

import article2md_extract

URL = "https://news.example.com/2026/a-story"
COPY = "https://archive.is/20261129202200/https://news.example.com/2026/a-story"
OUT = "https://archive.is/o/AbCd1/https://news.example.com"
FIRST, SECOND, LAST = (
    f"The {nth} paragraph of a made-up story has enough words in it that an "
    "extractor which looks for prose takes it for article text and keeps it."
    for nth in ("first", "second", "last")
)
CREDIT = "A. Person contributed research."
BIO = (
    "[Jane Doe](https://news.example.com/by/jane-doe) is the harbour "
    "correspondent of The Example Times."
)
NOTE = "Left out at the end of the text: "
SITE = "news.example.com"


@pytest.fixture(autouse=True)
def forbid_test_network(monkeypatch):
    def blocked(*args, **kwargs):
        raise AssertionError("article tests must not make network calls")

    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)


def _related_box(heading="Related"):
    # Laid out as in one copy. The extractor keeps a list of links like this
    # one when its words run past about a hundred characters, as three real
    # headlines do; a shorter list it drops by itself.
    items = "".join(
        "\n        <li>\n          <span>\n            "
        '<svg viewBox="0 0 7 12"><path d="M0 0h7"></path></svg>\n          </span>\n'
        f'          <a href="{OUT}/2026/{slug}">'
        f"\n            <span>\n              {words}\n            </span>\n          </a>"
        "\n        </li>"
        for slug, words in (
            ("other-one", "Another Story About Something Else Entirely"),
            ("other-two", "‘A Quoted Headline on Another Matter of Note’"),
            ("other-three", "A Third Story With <em>Emphasis in the Title</em>?"),
        )
    )
    return (
        f"<section>\n  <div>\n    <h2>{heading}</h2>\n  </div>\n    <ul>{items}\n    </ul>"
        f'\n      <a href="{OUT}/tags/stories">'
        "\n        <span>See All</span>\n      </a>\n</section>"
    )


def _result(tail):
    page = (
        '<!doctype html><html><head><meta charset="utf-8"><title>A Story</title>'
        "</head><body><section><article><header><h1>A Story</h1></header>"
        f"<div><p>{FIRST}</p><p>{SECOND}</p><p>{LAST}</p>{tail}</div>"
        "</article></section></body></html>"
    ).encode("utf-8")
    result = article2md_extract._extract(page, COPY, URL, "text/html; charset=utf-8")
    assert result["status"] == "ok"
    return result


def _teaser(number, words):
    return (
        f'<div><a href="{OUT}/2026/other-{number}"><div><img '
        f'src="/AbCd1/{number * 4}.jpg" alt=""></div><div><div>{words}</div>'
        f"<div>Dec. {number}, 2026</div></div></a></div>"
    )


def _card(number, alt, credit, words):
    return (
        f'<li><div><figure><div><img src="/AbCd1/c{number}.jpg" alt="{alt}"></div>'
        f"<figcaption><span>{credit}</span></figcaption></figure>"
        f'<a href="{OUT}/2026/card-{number}"><h3>{words}</h3></a></div></li>'
    )


# A page laid out as in another copy: its paragraphs are <div>s, and after the
# text come a labelled box of links, a note about the author, a guide marked
# as supporting content, and rows of other stories.
NEWSPAPER_PAGE = (
    '<!doctype html><html><head><meta charset="utf-8"><title>A Story - The '
    'Example Times</title></head><body><main><article id="story"><header><div>'
    '<h1>A Story</h1></div><div id="article-summary">The line under the headline '
    "of a made-up story says in a sentence what the story is about.</div><div>"
    f'<div><div><span>By </span><a href="{OUT}/by/jane-doe" itemprop="name">Jane '
    "Doe</a></div></div></div><div><time datetime=\"2026-12-13T17:40:07-05:00\">"
    "Dec. 13, 2026</time></div></header><section><div>"
    + "".join(f"<div><div>{words}</div></div>" for words in (FIRST, SECOND, LAST))
    + f"<div><div>{CREDIT}</div></div></div><div><div><div>Harbour Plans</div><div>"
    + _teaser(1, "How the Town Came to Own a Harbour That It Could Not Afford to Keep")
    + _teaser(2, "The Ferry That Left Eleven Years Ago and the Customs House It Closed")
    + _teaser(3, "What the Surveyors Found When They Looked Under the Sea Wall")
    + f'</div></div></div></section><div><div><div><div><a href="{OUT}/by/jane-doe">'
    "Jane Doe</a> is the harbour correspondent of The Example Times. She "
    "previously covered the town council and the ferries.</div></div></div><div>"
    '<div><section role="complementary" aria-labelledby="guide-title" id="guide">'
    '<h2 id="guide-title">More on the Harbour</h2><ul><li><b>The Sea Wall:</b> '
    f'The surveyors will report next month, and <a href="{OUT}/2026/wall">the '
    "board has set money aside</a> for the first repairs to it.</li><li><b>The "
    f'Slipway:</b> It will close for six weeks, <a href="{OUT}/2026/slip">the '
    "harbour master said</a>, while the pontoons are replaced.</li></ul></section>"
    '</div></div><div id="bottom-sheet"><section aria-labelledby="recirculation-'
    'title"><h2 id="recirculation-title">Related Content</h2><div><section><ul>'
    + _card(1, "A pier at low tide, seen from the customs house.",
            "A. Photographer for The Example Times", "The Pier at Low Tide")
    + _card(2, "", "B. Illustrator", "A Town and Its Ferries")
    + '</ul></section><section aria-labelledby="picks"><div><h3 id="picks">'
    "Editors’ Picks</h3></div><ul>"
    + _card(3, "A bowl of soup on a table by a window.", "C. Photographer",
            "Six Soups for a Cold Harbour Night")
    + "</ul></section></div></section></div></div></article></main></body></html>"
).encode("utf-8")


def _newspaper():
    result = article2md_extract._extract(
        NEWSPAPER_PAGE, COPY, URL, "text/html; charset=utf-8"
    )
    assert result["status"] == "ok"
    return result


# What the result says

def test_a_closing_related_list_is_left_out_of_the_text():
    result = _result(_related_box())

    assert result["body"].endswith(LAST)
    for words in ("Related", "Another Story", "Quoted Headline", "Third Story",
                  "See All", "other-one"):
        assert words not in result["body"]
    assert result["notes"] == [NOTE + 'a list of links headed "Related".']


def test_a_list_of_links_under_any_other_heading_goes_as_well():
    result = _result(_related_box("More From This Site"))

    assert result["body"].endswith(LAST)
    assert result["notes"] == [NOTE + 'a list of links headed "More From This Site".']


def test_the_text_of_a_page_like_a_newspaper_s_ends_with_its_article():
    result = _newspaper()

    assert result["body"].endswith(f"{LAST}\n\n{CREDIT}")
    for words in ("Harbour Plans", "Customs House", "harbour correspondent",
                  "More on the Harbour", "Sea Wall", "Related Content",
                  "Photographer", "Editors’ Picks", "[image"):
        assert words not in result["body"]


def test_the_result_names_what_was_left_out_at_the_end():
    assert _newspaper()["notes"] == [
        NOTE + 'a list of links headed "Harbour Plans"; a note about the author; '
        'a section headed "Related Content".'
    ]


def test_without_the_rules_the_extractor_keeps_all_of_it(monkeypatch):
    monkeypatch.setattr(
        article2md_extract, "_drop_closing_furniture",
        lambda body, author=None, site=None: (body, None),
    )
    monkeypatch.setattr(article2md_extract, "_drop_supporting_sections", lambda tree: None)

    body = _newspaper()["body"]

    assert "\nHarbour Plans\n" in body
    assert "[Jane Doe](https://news.example.com/by/jane-doe)is the harbour" in body
    assert "## More on the Harbour\n" in body
    assert "- **The Sea Wall:** The surveyors will report next month" in body
    assert "## Related Content\n" in body
    assert "### Editors’ Picks\n" in body
    assert body.count("[image") == 6


def test_content_marked_as_supporting_is_left_out():
    """Without the rule for it, the guide's prose would stop the others short."""
    result = _newspaper()

    assert "More on the Harbour" not in result["body"]
    assert "More on the Harbour" not in result["notes"][0]


# A list of links that closes the text

LINKS = (
    "- [Another Story](https://news.example.com/a)\n"
    "- [A Second Story](https://news.example.com/b)"
)
CLOSING_LIST = (
    "## Related\n"
    "- \n"
    "                 [Another Story](https://news.example.com/2026/other-one)\n"
    "- \n"
    "                 [A Story With *Emphasis*?](https://news.example.com/2026/other-two)\n"
    "[See All](https://news.example.com/tags/stories)"
)


@pytest.mark.parametrize("tail, heading", [
    (CLOSING_LIST, "Related"),
    (CLOSING_LIST + "\n\n", "Related"),
    ("**Related**\n\n- [Another Story](https://news.example.com/a)", "Related"),
    ("Related:\n\n- [Another Story](https://news.example.com/a)", "Related:"),
    ("### RELATED\n\n1. [Another Story](https://news.example.com/a)\n"
     "2. [A Second Story](https://news.example.com/b)", "RELATED"),
    ("## Related\n\n[Another Story](https://news.example.com/a) | "
     "[A Second Story](https://news.example.com/b)", "Related"),
    ("## Related\n\n- [image: A picture of a pier \\[detail\\]]"
     "(https://archive.is/AbCd1/0123.jpg) [Another Story](https://news.example.com/a)",
     "Related"),
    ("## Related\n\n- [A Disambiguated Story](https://news.example.com/wiki/Story_(2026))",
     "Related"),
    (f"## Related Stories\n\n{LINKS}", "Related Stories"),
    (f"Harbour Plans\n\n[image](https://archive.is/AbCd1/1.jpg)\n\n{LINKS}",
     "Harbour Plans"),
    (f"### Editors’ Picks\n{LINKS}", "Editors’ Picks"),
], ids=["as-extracted", "blank-lines-after", "bold", "colon", "numbered",
        "one-line", "pictures", "brackets-in-address", "other-heading",
        "label-and-pictures", "curly-quote"])
def test_a_labelled_list_of_links_to_the_site_s_own_pages_goes(tail, heading):
    body = f"{FIRST}\n\n{LAST}\n\n{tail}"

    assert article2md_extract._drop_closing_furniture(body, site=SITE) == (
        f"{FIRST}\n\n{LAST}", f'{NOTE}a list of links headed "{heading}".'
    )


@pytest.mark.parametrize("site", [
    "news.example.com", "example.com", "amp.news.example.com",
])
def test_a_part_of_the_site_is_the_site(site):
    body = f"{FIRST}\n\n## More\n\n{LINKS}"

    assert article2md_extract._drop_closing_furniture(body, site=site) == (
        FIRST, f'{NOTE}a list of links headed "More".'
    )


@pytest.mark.parametrize("body", [
    # nothing above the list says what it is
    f"{FIRST}\n\n{LINKS}",
    f"{FIRST}\n\nThis short line ends a sentence.\n\n{LINKS}",
    f"{FIRST}\n\n- A list item, and no label\n\n{LINKS}",
    f"{FIRST}\n\n> A quoted line\n\n{LINKS}",
    f"{FIRST}\n\n{'A label that runs on and on, far past sixty characters in all '}\n\n{LINKS}",
    # pictures alone can be the article's own
    f"{FIRST}\n\n## The Harbour in Pictures\n\n[image](https://archive.is/AbCd1/1.jpg)"
    "\n\n[image: A pier at low tide.](https://archive.is/AbCd1/2.jpg)",
    # words stand in or after the list
    f"{FIRST}\n\n## Sources\n\n- [A Report](https://news.example.com/a), published in March",
    f"{FIRST}\n\n## Sources\n\n{LINKS}\n\nTags: stories",
    f"{FIRST}\n\n## Related\n\nA paragraph after the heading.\n\n{LAST}",
    # no list
    f"{FIRST}\n\n## Related",
    # no text would stay above
    f"## More\n\n{LINKS}",
    f"\n\nHarbour Plans\n\n{LINKS}",
    # a list of sources leads to other sites
    f"{FIRST}\n\n## Sources\n\n- [A Report](https://reports.example.org/a)\n"
    "- [A Second Report](https://data.example.net/b)",
    f"{FIRST}\n\n## Sources\n\n{LINKS}\n- [A Report](https://reports.example.org/a)",
    f"{FIRST}\n\n## Sources\n\n- [A Report](https://badnews.example.com/a)",
    f"{FIRST}\n\n## Sources\n\n- [A Report](/a-relative-address)",
], ids=["no-label", "a-sentence-above", "a-list-item-above", "a-quotation-above",
        "a-long-line-above", "pictures-only", "words-beside-a-link",
        "words-after-the-list", "text-after-the-heading", "heading-alone",
        "nothing-above", "only-blank-lines-above", "other-sites", "one-other-site",
        "a-site-with-a-longer-name", "no-site-in-the-address"])
def test_anything_else_stays(body):
    assert article2md_extract._drop_closing_furniture(body, site=SITE) == (body, None)


@pytest.mark.parametrize("site", [None, "", "example.org", "ews.example.com"])
def test_no_list_goes_when_the_site_is_not_the_links_own(site):
    body = f"{FIRST}\n\n## More\n\n{LINKS}"

    assert article2md_extract._drop_closing_furniture(body, site=site) == (body, None)


def _lists(count):
    return "\n\n".join(
        f"## Week {number}\n\n{LINKS}" for number in range(1, count + 1)
    )


def test_two_such_lists_in_a_row_both_go():
    assert article2md_extract._drop_closing_furniture(
        f"{FIRST}\n\n{_lists(2)}", site=SITE
    ) == (
        FIRST,
        f'{NOTE}a list of links headed "Week 1"; a list of links headed "Week 2".',
    )


def test_a_text_that_ends_in_more_lists_than_that_is_left_whole():
    """It is an article of lists: a round-up of the week's stories."""
    body = f"{FIRST}\n\n{_lists(3)}\n\n{BIO}"

    assert article2md_extract._drop_closing_furniture(
        body, "Jane Doe", SITE
    ) == (body, None)


# A section headed "Related ..."

ROWS = (
    "- [image: A pier at low tide.](https://archive.is/AbCd1/c1.jpg) A. Photographer "
    "### The Pier at Low Tide\n"
    "- [image](https://archive.is/AbCd1/c2.jpg) B. Illustrator"
)


@pytest.mark.parametrize("section, heading", [
    (f"## Related Content\n\n{ROWS}", "Related Content"),
    (f"## Related Content\n\n{ROWS}\n\n### Editors’ Picks\n\n{ROWS}", "Related Content"),
    (f"# Related\n{ROWS}", "Related"),
    (f"### RELATED: more from the harbour\n\n{ROWS}", "RELATED: more from the harbour"),
    ("## Related\n\n- [A Report](https://news.example.com/a), published in March",
     "Related"),
], ids=["rows-of-pictures", "a-heading-inside", "top-level", "longer-heading",
        "words-after-a-link"])
def test_a_closing_section_headed_related_goes(section, heading):
    body = f"{FIRST}\n\n{LAST}\n\n{section}"

    assert article2md_extract._drop_closing_furniture(body) == (
        f"{FIRST}\n\n{LAST}", f'{NOTE}a section headed "{heading}".'
    )


@pytest.mark.parametrize("section", [
    f"## Related Content\n\n{ROWS}\n\nA sentence that follows the rows.",
    f"## Related Content\n\nA sentence under the heading.\n\n{ROWS}",
    f"## More Content\n\n{ROWS}",
    f"## Unrelated Content\n\n{ROWS}",
    f"Related Content\n\n{ROWS}",
    f"## Relatedly\n\n{ROWS}",
], ids=["words-after", "words-before", "another-heading", "another-word",
        "not-a-heading", "a-longer-word"])
def test_any_other_section_stays(section):
    body = f"{FIRST}\n\n{LAST}\n\n{section}"

    assert article2md_extract._drop_closing_furniture(body) == (body, None)


# A note about the author

@pytest.mark.parametrize("author", [
    "Jane Doe", "jane doe", "John Roe, Jane Doe", "John Roe; Jane Doe",
    "John Roe and Jane Doe",
])
def test_a_closing_paragraph_that_opens_with_the_author_s_linked_name_goes(author):
    body = f"{FIRST}\n\n{LAST}\n\n{BIO}"

    assert article2md_extract._drop_closing_furniture(body, author) == (
        f"{FIRST}\n\n{LAST}", f"{NOTE}a note about the author."
    )


@pytest.mark.parametrize("author, closing", [
    (None, BIO),
    ("", BIO),
    ("John Roe", BIO),
    ("Jane Doe", "Jane Doe is the harbour correspondent of The Example Times."),
    ("Jane Doe", f"The harbour correspondent is {BIO}"),
    ("Jane Doe", f"{BIO}\n\n{LAST}"),
], ids=["no-author", "empty-author", "another-name", "name-not-linked",
        "name-not-first", "not-the-last-paragraph"])
def test_any_other_closing_paragraph_stays(author, closing):
    body = f"{FIRST}\n\n{closing}"

    assert article2md_extract._drop_closing_furniture(body, author) == (body, None)


def test_a_note_for_each_of_two_authors_goes():
    second = BIO.replace("Jane Doe", "John Roe").replace("jane-doe", "john-roe")
    body = f"{FIRST}\n\n{LAST}\n\n{BIO}\n\n{second}"

    assert article2md_extract._drop_closing_furniture(body, "Jane Doe, John Roe") == (
        f"{FIRST}\n\n{LAST}",
        f"{NOTE}a note about the author; a note about the author.",
    )


def test_the_author_s_linked_name_under_a_label_goes_with_its_label():
    body = f"{FIRST}\n\nWritten by\n\n[Jane Doe](https://news.example.com/by/jane-doe)"

    assert article2md_extract._drop_closing_furniture(body, "Jane Doe", SITE) == (
        FIRST, f'{NOTE}a list of links headed "Written by".'
    )


def test_what_went_is_named_in_the_order_it_stood():
    body = (
        f"{FIRST}\n\n{LAST}\n\nHarbour Plans\n\n{LINKS}\n\n{BIO}\n\n"
        f"## Related Content\n\n{ROWS}"
    )

    assert article2md_extract._drop_closing_furniture(body, "Jane Doe", SITE) == (
        f"{FIRST}\n\n{LAST}",
        f'{NOTE}a list of links headed "Harbour Plans"; a note about the author; '
        'a section headed "Related Content".',
    )


# Content marked as supporting

def _without_supporting_sections(fragment):
    tree = lxml_html.fromstring(f"<html><body>{fragment}</body></html>")
    article2md_extract._drop_supporting_sections(tree)
    return "".join(
        lxml_html.tostring(child, encoding="unicode") for child in tree.body
    )


@pytest.mark.parametrize("role", [
    "complementary", "Complementary", "region complementary",
])
def test_an_element_with_an_aside_s_role_goes(role):
    assert _without_supporting_sections(
        f'<p>one</p><section role="{role}"><h2>More</h2><p>two</p></section><p>three</p>'
    ) == "<p>one</p><p>three</p>"


@pytest.mark.parametrize("role", ["main", "group", "list", "complementaryish", ""])
def test_an_element_with_any_other_role_stays(role):
    written = f'<p>one</p><section role="{role}"><p>two</p></section><p>three</p>'

    assert _without_supporting_sections(written) == written


def test_the_words_after_a_supporting_section_stay():
    assert _without_supporting_sections(
        '<div>one <span role="complementary">two</span> three</div>'
    ) == "<div>one  three</div>"
