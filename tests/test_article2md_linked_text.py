"""Sentences and lists full of links stay in the text, and rows of links do not.

The extractor takes a short block that is mostly links for a menu and drops it
without a word, so each link that belongs to the text is written as a mark
before the text is picked out. Every page here is made up; the markup follows
real copies' and one newspaper's.
"""

import socket

import pytest
from lxml import html as lxml_html

pytest.importorskip("trafilatura")

import article2md_extract  # noqa: E402

SITE = "https://news.example.com"
URL = f"{SITE}/2026/a-story"
COPY = f"https://archive.is/20261129202200/{URL}"
AWAY = "https://www.example.org"
PROSE = [
    f"The {nth} paragraph of a made-up story has enough words in it that an "
    "extractor which looks for prose takes it for article text and keeps it, "
    "even where the page around it holds a good many other things."
    for nth in ("first", "second", "third", "fourth", "fifth", "sixth")
]


@pytest.fixture(autouse=True)
def forbid_test_network(monkeypatch):
    def blocked(*args, **kwargs):
        raise AssertionError("article tests must not make network calls")

    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)


def _link(words, address=f"{AWAY}/a"):
    return f'<a href="{address}">{words}</a>'


def _written(words, address=f"{AWAY}/a"):
    return f"[{words}]({address})"


# How a page sets its paragraphs: each in wrappers of its own, as in a copy from
# the archive; each in one <div>; two to a column; and as plain paragraphs.
def _wrapped(words):
    return f'<div><div dir="null">{words}</div></div>'


def _in_a_div(words):
    return f'<div style="margin:0px 0px 1em">{words}</div>'


def _in_a_column(words):
    return f"<div><div><p>{PROSE[0]}</p><p>{words}</p></div></div>"


def _paragraph(words):
    return f"<p>{words}</p>"


LAYOUTS = pytest.mark.parametrize(
    "layout", [_wrapped, _in_a_div, _in_a_column, _paragraph],
    ids=["wrapped", "div", "column", "paragraph"],
)


def _page(blocks):
    return (
        '<!doctype html><html><head><meta charset="utf-8"><title>A Story</title>'
        f"</head><body><main><article><h1>A Story</h1><div>{blocks}</div></article>"
        "</main></body></html>"
    ).encode("utf-8")


def _body(middle, layout=_wrapped, after=PROSE[4:]):
    """The text of a page with `middle` between its paragraphs, or at its end."""
    page = _page(
        "".join(map(layout, PROSE[:4])) + middle + "".join(map(layout, after))
    )
    result = article2md_extract._extract(page, COPY, URL, "text/html; charset=utf-8")
    assert result["status"] == "ok"
    return result["body"]


def _between(body):
    """What stands between the paragraphs before and after the middle."""
    return body.split(PROSE[3])[1].split(PROSE[4])[0].strip()


# Sentences

SENTENCES = [
    ("Shares of {} and {} rose 3 percent on Tuesday.", ["Acorn", "Birch"]),
    ("But {}.", ["a 2024 study by the port authority found the opposite"]),
    ("{} and {} declined to comment through their lawyers.", ["Mr. Doe", "Ms. Roe"]),
    ("“{} and {} knew,” the letter said, “and {} did not.”", ["Doe", "Roe", "Poe"]),
    ("What {} and {} want is this:", ["the town", "the port"]),
]


@LAYOUTS
@pytest.mark.parametrize("after", [PROSE[4:], []], ids=["in-the-middle", "at-the-end"])
@pytest.mark.parametrize("sentence, names", SENTENCES, ids=[
    "two-short-links", "nearly-all-link", "opens-with-a-link", "quotation", "colon",
])
def test_a_sentence_of_links_stays(sentence, names, after, layout):
    body = _body(layout(sentence.format(*map(_link, names))), layout, after)

    assert sentence.format(*map(_written, names)) in body
    assert all(words in body for words in PROSE[:4] + after)


def test_a_paragraph_beside_such_a_sentence_stays():
    """The extractor drops the whole column, and its other paragraph with it."""
    beside = "The council meets again in March."
    column = (
        f"<div><div><p>{beside}</p><p>{_link('Mr. Doe')} and {_link('Ms. Roe')} "
        "declined to comment.</p></div></div>"
    )

    assert beside in _body(column, _in_a_column)


def test_without_the_marks_the_extractor_drops_the_sentence(monkeypatch):
    """What the marks are for. This shows the extractor's own behaviour."""
    monkeypatch.setattr(
        article2md_extract, "_hide_links", lambda tree, *args: (tree, "", [])
    )

    body = _body(_wrapped(f"{_link('Mr. Doe')} and {_link('Ms. Roe')} said no."))

    assert "said no" not in body
    assert all(words in body for words in PROSE)


# What the marks may not cost: each box here came through before there were any,
# because the extractor counted the long link in it.

FIRST = "The pier has been shut since a storm in the winter took part of the deck."
SECOND = (
    f"The council meets again in March, and {_link('the engineer from Leeds')} will "
    "be there to answer for her report."
)
ICON = '<svg width="9" height="9"></svg>'


@pytest.mark.parametrize("layout", [_wrapped, _in_a_div, _paragraph],
                         ids=["wrapped", "div", "paragraph"])
@pytest.mark.parametrize("row", [
    f"{_link('Harbours', '/t/harbours')} {_link('Ferries', '/t/ferries')}",
    _link(ICON, "https://facebook.com/share") + _link(ICON, "https://x.com/share"),
    _link("Facebook", "https://facebook.com/s") + _link("X", "https://x.com/s"),
    f"Reporting by {_link('Amy Poe', '/by/amy')} and {_link('Lee Roe', '/by/lee')}",
], ids=["tags", "icons", "share-links", "reporters"])
def test_sentences_in_a_box_with_a_row_of_short_links_stay(row, layout):
    box = f"<div>{layout(FIRST)}{layout(SECOND)}<div>{row}</div></div>"
    body = _body(box, layout, after=[])

    assert FIRST in body
    assert f"and {_written('the engineer from Leeds')} will be there" in body


@LAYOUTS
@pytest.mark.parametrize("opening", [
    '<a id="part-2"></a>', '<a href="https://www.example.org/none"></a>',
], ids=["an-anchor", "a-link-without-words"])
def test_a_paragraph_with_links_that_say_nothing_stays_as_it_reads(opening, layout):
    words = f"In its report {_link('the port authority')} said the deck was not safe."
    body = _between(_body(layout(opening + words), layout))

    assert f"In its report {_written('the port authority')} said the deck was not safe." in body


@LAYOUTS
def test_a_paragraph_with_footnotes_in_it_stays(layout):
    body = _body(layout(
        f"In its report {_link('the port authority')} said the deck was not safe, "
        '<a href="#fn1">[1]</a> and in the week after it <a href="#fn2">[2]</a> the '
        "council took the same view."
    ), layout)

    assert f"In its report {_written('the port authority')} said the deck" in body
    assert "council took the same view." in body


@LAYOUTS
def test_a_list_with_one_sentence_among_short_links_stays(layout):
    report = _link("the full report on the state of the pier")
    body = _body(
        f"<ul><li>The council has put {report} on its site.</li>"
        f"<li>{_link('Map', '/map')}</li><li>{_link('Photos', '/photos')}</li></ul>",
        layout,
    )

    assert "The council has put [the full report on the state of the pier](" in body


def test_loose_words_after_a_picture_box_keep_what_they_had():
    # A blog's own markup: one <div>, with line breaks for paragraphs.
    picture = (
        '<div class="separator"><a href="https://www.example.org/big.jpg">'
        '<img src="/AbCd1/1.jpg"></a></div>'
    )
    words = f"The report is long, and {_link('the full text')} is there for all to read."
    page = _page(
        "<div>" + "<br><br>".join(PROSE[:3]) + picture + words + "<br><br>"
        + "<br><br>".join(PROSE[3:]) + "</div>"
    )
    result = article2md_extract._extract(page, COPY, URL, "text/html; charset=utf-8")

    assert f"{_written('the full text')} is there for all to read." in result["body"]


def test_the_marks_do_not_change_how_a_short_page_is_read():
    # Past 750 characters of <p> text the extractor reads the page otherwise,
    # and a caption written for the first way was lost.
    caption = "The harbour at dawn, seen from the pier."
    links = " ".join(f"The {_link(f'report {n}')} is out." for n in range(4))
    plain = " ".join(f"The report {n} is out." for n in range(4))
    for length in range(735, 752, 3):
        filler = ("word " * 200)[: length - len(plain) - 1].strip() + "."
        body = article2md_extract._extract(
            _page(f'<p>{links}</p><figure><img src="/AbCd1/1.jpg"><figcaption>{caption}'
                  f"</figcaption></figure><p>{filler}</p>"),
            COPY, URL, "text/html; charset=utf-8",
        )["body"]
        assert caption in body, length


def test_linked_sentences_cost_a_copy_none_of_its_pictures():
    """Made into paragraphs they would be the page's only <p> text, and past a
    certain length of it the extractor stops reading <div>s as paragraphs."""
    figure = (
        '<div><figure><div><img src="/AbCd1/{0}.jpg" alt=""></div><figcaption>'
        "Picture {0} shows the harbour.</figcaption></figure></div>"
    )
    sentence = (
        "Paragraph {} says that {} agreed on Tuesday to a plan for the pier, with "
        "ordinary words to follow and nothing out of the usual in any of them."
    )
    body = _body("".join(
        _wrapped(sentence.format(number, _link("the council"))) + figure.format(number)
        for number in range(12)
    ))

    for number in range(12):
        assert sentence.format(number, _written("the council")) in body
        assert f"[image](https://archive.is/AbCd1/{number}.jpg)" in body


# The words of a link and what stands beside it

REST = " and the council said so on Tuesday."


@pytest.mark.parametrize("layout", [_wrapped, _paragraph], ids=["wrapped", "paragraph"])
@pytest.mark.parametrize("written, expected", [
    (f"un{_link('believ')}able{REST}", f"un{_written('believ')}able{REST}"),
    (f"({_link('here')}), “{_link('there')}”; {_link('A')}/{_link('B')}{REST}",
     f"({_written('here')}), “{_written('there')}”; {_written('A')}/{_written('B')}{REST}"),
    (f"In{_link(' the report ')}it is so{REST}", f"In {_written('the report')} it is so{REST}"),
    (f"In {_link('<em>The Tide</em>')} it is so{REST}",
     f"In {_written('*The Tide*')} it is so{REST}"),
    (f"In <em>{_link('The Tide')}</em> it is so{REST}",
     f"In *{_written('The Tide')}* it is so{REST}"),
    (f"A {_link('report [draft] of *it*')}{REST}",
     "A " + _written(r"report \[draft\] of \*it\*") + REST),
    (f"Stop!{_link('Now')}{REST}", f"Stop! {_written('Now')}{REST}"),
    (f"Mr.&nbsp;Doe’s {_link('own&nbsp;words')}{REST}",
     "Mr.\u00a0Doe’s " + _written("own\u00a0words") + REST),
    (f"The {_link('a &amp; b')} at $5 or {_link('at $10')}{REST}",
     f"The {_written('a & b')} at $5 or {_written('at $10')}{REST}"),
    (f"In <em>{_link('The Tide ')}</em>it is so{REST}",
     f"In *{_written('The Tide')}* it is so{REST}"),
    (f"<strong>What happened:&nbsp;</strong>{_link('The council')} met{REST}",
     f"**What happened:**\u00a0{_written('The council')} met{REST}"),
], ids=["inside-a-word", "punctuation", "spaces-inside", "emphasis-inside",
        "emphasis-around", "brackets-and-stars", "exclamation-mark",
        "non-breaking-space", "entity-and-dollars", "space-at-the-end-of-emphasis",
        "hard-space-at-the-end-of-emphasis"])
def test_a_link_s_words_and_its_neighbours_come_out_as_written(written, expected, layout):
    assert _between(_body(layout(written), layout)) == expected


@pytest.mark.parametrize("address, expected", [
    (f"{AWAY}/a?b=c&amp;d=e#f", f"{AWAY}/a?b=c&d=e#f"),
    (f"{AWAY}/Story_(2026)", f"<{AWAY}/Story_(2026)>"),
    ("/2026/other", "https://archive.is/2026/other"),
    (f"https://archive.is/o/AbCd1/{AWAY}/a", f"{AWAY}/a"),
    ("mailto:desk@example.org", "mailto:desk@example.org"),
], ids=["query-and-fragment", "round-brackets", "relative", "archive-redirect", "mail"])
def test_a_link_leads_where_it_led(address, expected):
    sentence = _wrapped(f"The {_link('report', address)} is out{REST}")

    assert _between(_body(sentence)) == f"The [report]({expected}) is out{REST}"


@pytest.mark.parametrize("base, expected", [
    (f"{SITE}/", f"{SITE}/2026/other"),
    ("http://[", "https://archive.is/2026/other"),
], ids=["an-address", "a-malformed-one"])
def test_a_relative_link_starts_from_the_page_s_base_address(base, expected):
    page = _page("".join(map(_paragraph, [
        *PROSE, f"The {_link('report', '/2026/other')} is out{REST}"
    ]))).replace(b"<title>", f'<base href="{base}"><title>'.encode())

    result = article2md_extract._extract(page, COPY, URL, "text/html; charset=utf-8")

    assert f"The [report]({expected}) is out" in result["body"]


def test_an_address_with_a_bar_does_not_end_a_table_s_cell():
    cell = f"The {_link('report', f'{AWAY}/a|b')} said no to it."
    body = _body(f"<table><tr><td>{cell}</td><td>It is so.</td></tr></table>", _paragraph)

    assert f"| The [report]({AWAY}/a%7Cb) said no to it. | It is so. |" in body


def test_a_link_with_a_picture_in_it_is_left_to_the_picture_rules():
    picture = '<img src="/AbCd1/9.jpg" alt="A pier at low tide">'
    body = _body(_wrapped(f"See {_link(picture)} for {_link('more')}{REST}"))

    assert "[image: A pier at low tide](https://archive.is/AbCd1/9.jpg)" in body
    assert _written("more") in body


@pytest.mark.parametrize("words", [
    "It says ⟦0:nothing⟧ at all", "It says ⟦160⟧ and ⟧ and ⟦ at all",
    "It says &amp;#x27E6;0:nothing⟧ at all",
], ids=["a-mark", "parts-of-marks", "a-sign-written-as-an-entity"])
def test_words_on_the_page_that_look_like_a_mark_are_not_touched(words):
    plain = words.replace("&amp;#x27E6;", "⟦")
    body = _body(_wrapped(f"{words}, {_link('Doe')} and {_link('Roe')} say."))

    assert _between(body) == f"{plain}, {_written('Doe')} and {_written('Roe')} say."


def test_a_page_that_uses_every_sign_keeps_its_links_as_they_are():
    signs = "".join(article2md_extract._LINK_SIGNS)
    body = _body(_wrapped(f"The signs {signs} stand in {_link('this report')}{REST}"))

    assert _between(body) == f"The signs {signs} stand in {_written('this report')}{REST}"


@pytest.mark.parametrize("body, expected", [
    ("One ⟦0:two⟧ three", "One [two](https://www.example.org/a) three"),
    ("One ⟦0:two", "One two"),
    ("two⟧ three", "two three"),
    ("One ⟦0:two\n\nthree⟧ four", "One two\n\nthree four"),
    ("One ⟦0:⟧ two", "One  two"),
    ("One⟦160⟧two⟦160⟧", "One\u00a0two"),
], ids=["whole", "no-end", "no-start", "across-paragraphs", "no-words", "hard-spaces"])
def test_no_mark_reaches_the_result(body, expected):
    assert article2md_extract._restore_links(body, "⟦⟧", [f"{AWAY}/a"]) == expected


def test_the_page_s_details_are_read_from_a_page_without_marks():
    tree = lxml_html.fromstring(_page(_wrapped(f"{_link('Doe')} and {_link('Roe')} say.")))
    before = lxml_html.tostring(tree)

    marked, signs, addresses = article2md_extract._hide_links(
        tree, COPY, "news.example.com"
    )

    assert lxml_html.tostring(tree) == before
    assert addresses == [f"{AWAY}/a"] * 2
    assert f"{signs[0]}0:Doe{signs[1]} and {signs[0]}1:Roe{signs[1]} say." in (
        marked.text_content()
    )


# Lists of links

def _list(addresses, tag="ul"):
    return f"<{tag}>" + "".join(
        f"<li>{_link(f'Report {number} on the vote', address)}</li>"
        for number, address in enumerate(addresses, 1)
    ) + f"</{tag}>"


REPORTS = [f"{AWAY}/1", "https://data.example.net/2", f"{AWAY}/3"]


@LAYOUTS
@pytest.mark.parametrize("after", [PROSE[4:], []], ids=["in-the-middle", "at-the-end"])
@pytest.mark.parametrize("tag, sign", [("ul", "- "), ("ol", "{}. ")])
def test_a_list_of_outside_sources_stays_under_its_heading(tag, sign, after, layout):
    body = _body(f"<h2>Sources</h2>{_list(REPORTS, tag)}", layout, after)

    assert "## Sources\n\n" + "\n".join(
        sign.format(number) + _written(f"Report {number} on the vote", address)
        for number, address in enumerate(REPORTS, 1)
    ) in body


def test_a_list_with_one_link_to_the_site_among_outside_sources_stays():
    body = _body(f"<h2>Sources</h2>{_list([*REPORTS, f'{SITE}/2026/other'])}")

    assert body.count(" on the vote](") == 4


# What must still go


@LAYOUTS
@pytest.mark.parametrize("after", [PROSE[4:], []], ids=["in-the-middle", "at-the-end"])
@pytest.mark.parametrize("furniture", [
    f"<h2>More</h2>{_list([f'{SITE}/2026/{number}' for number in range(4)])}",
    f"<h2>Related Stories</h2>{_list(REPORTS)}",
    f"<div>More from our partners</div>{_list(REPORTS)}",
    "<ul>" + "".join(
        f"<li>{_link(name, address)}</li>" for name, address in (
            ("Facebook", "https://www.facebook.com/sharer.php?u=a"),
            ("X", "https://twitter.com/intent/tweet?url=a"),
            ("WhatsApp", "https://api.whatsapp.com/send?text=a"),
            ("Email", "mailto:?subject=a"), ("Copy link", "#"),
        )
    ) + "</ul>",
    f"<ul><li>{_link('App Store', 'https://apps.apple.com/a')}</li>"
    f"<li>{_link('Google Play', 'https://play.google.com/a')}</li></ul>",
    f"<div>{_link('Harbours', f'{SITE}/harbours')} | {_link('Ferries', f'{SITE}/ferries')}</div>",
    f"<div>Topics: {_link('Harbours', f'{SITE}/h')}, {_link('Ferries', f'{SITE}/f')}.</div>",
    f"<div>By {_link('Jane Doe', f'{SITE}/by/a')} and {_link('John Roe Jr.', f'{SITE}/by/b')}</div>",
    f"<div>{_link('Jane Doe', f'{SITE}/by/a')} covers ports for {_link('The Tide', SITE)}.</div>",
    f"<div>Read more: {_link('Who will pay for the old pier?', f'{SITE}/2026/pier')}</div>",
    f"<div>{_link('What the surveyors found under the sea wall.', f'{SITE}/2026/wall')}</div>",
    "<div>Follow us on " + ", ".join(
        _link(name, f"https://{name.lower()}.com/a") for name in ("Facebook", "X")
    ) + ".</div>",
    "<div>Follow The Example Post Opinion section on " + ", ".join(
        _link(name, f"https://www.{name.lower()}.com/a") for name in ("Facebook", "TikTok", "X")
    ) + ".</div>",
    f"<div>{_link('Jane Doe', '/authors/jane-doe')} covers ports for {_link('The Tide', '/t')}.</div>",
    f"<div>From the Web</div>{_list(REPORTS)}",
    "<ul>" + "".join(f"<li>{_link(name, address)}</li>" for name, address in (
        ("Apple Podcasts", "https://podcasts.apple.com/a"), ("iHeart", "https://www.iheart.com/a"),
        ("Amazon Music", "https://music.amazon.com/a"), ("Pocket Casts", "https://pca.st/a"),
    )) + "</ul>",
    f"<div>Sign up for {_link('The Tide', f'{SITE}/tide')}, {_link('our letter', f'{SITE}/l')}.</div>",
    f"<div>{_link('Log in', f'{SITE}/in')} or {_link('subscribe', f'{SITE}/up')} to go on.</div>",
    '<div class="newsletter-box"><div>'
    f"{_link('The Tide', f'{SITE}/t')} and {_link('The Pier', f'{SITE}/p')} come daily.</div></div>",
], ids=["the-site-s-own-stories", "related-stories-elsewhere", "partners", "share-row",
        "apps", "sections", "topics", "byline", "author-note", "read-more", "teaser",
        "follow-us", "follow-a-section", "author-note-from-the-root", "from-the-web",
        "podcast-apps", "newsletter", "log-in", "a-box-named-newsletter"])
def test_links_that_are_no_part_of_the_text_are_treated_as_before(
    furniture, after, layout, monkeypatch
):
    body = _body(furniture, layout, after)
    monkeypatch.setattr(
        article2md_extract, "_hide_links", lambda tree, *args: (tree, "", [])
    )

    assert body == _body(furniture, layout, after)


@pytest.mark.parametrize("beside", [1, 3])
def test_a_story_that_goes_on_outside_its_article_keeps_the_rest(beside):
    """The links would make the <article> alone long enough for the extractor."""
    rest = PROSE[1:1 + beside]
    page = (
        "<!doctype html><title>A Story</title><main><article><h1>A Story</h1>"
        f"<p>{PROSE[0]}</p><p>Sources</p>{_list([AWAY] * 3)}</article><div>"
        + "".join(f"<p>{words}</p>" for words in rest) + "</div></main>"
    )
    found = article2md_extract._extract(page.encode(), COPY, URL, "text/html; charset=utf-8")

    assert all(words in found["body"] for words in [PROSE[0], *rest])


def test_a_copyright_line_with_links_is_no_text():
    line = f"Copyright 2026 The Example Post. {_link('Terms')} and {_link('Privacy')}."

    assert "Copyright" not in _body(_paragraph(line), _paragraph, [])


def test_a_line_with_a_great_many_links_goes_unmarked_and_keeps_its_words(monkeypatch):
    """Each mark copies its line, so thousands in one line would take too long."""
    monkeypatch.setattr(article2md_extract, "_MAX_MARKS_IN_A_LINE", 3)
    marks = []
    write = article2md_extract._write_marks

    def noted(*args, **kwargs):
        found = write(*args, **kwargs)
        marks.append(len(found[2]))
        return found

    monkeypatch.setattr(article2md_extract, "_write_marks", noted)
    for count, marked in ((3, 3), (4, 0)):
        text = " ".join(
            f"The {_link(f'{n}th', f'{AWAY}/{n}')} pier is open again after the long repairs "
            "that the council had promised to the town for years." for n in range(count))
        body = _body(_paragraph(text), _paragraph)
        assert all(f"[{n}th]({AWAY}/{n}) pier" in body for n in range(count))
        assert marks[-1] == marked


def test_an_address_that_cannot_be_read_costs_no_article():
    broken = f"{_link('Mr. Doe', 'http://[bad')} and {_link('Ms. Roe')} said no."

    assert all(words in _body(_paragraph(broken), _paragraph) for words in PROSE)
