"""A list of the site's own pages stays where a sentence of the story leads into it.

The extractor drops short lists of links, and most lists of a site's own pages
are its other stories. A sentence above a list tells which belongs to the
article, along with where the two stand. A heading does not tell. Where a list
goes and the text still points at it, the Retrieval Notes name it. Every page
here is made up, and the ways a page sets its paragraphs are those of
test_article2md_linked_text.py.
"""

import time

import pytest

pytest.importorskip("trafilatura")

import article2md_extract  # noqa: E402
from test_article2md_linked_text import (  # noqa: E402, F401
    AWAY, COPY, LAYOUTS, PROSE, SITE, URL, _in_a_column, _in_a_div, _link, _page,
    _paragraph, _wrapped, _written, forbid_test_network,
)

LEFT_OUT = "Left out of the text: "
TITLES = ["The wall report", "What the ferry men said", "Who will pay for the pier?",
          "Letters to the council", "A plan for the slipway"]
SENTENCE = "The documents are these:"
NEXT = "<h2>The storm</h2>"


def _address(number):
    return f"{SITE}/2026/{number}-paper"


LINKS = [_link(title, _address(number)) for number, title in enumerate(TITLES)]
WRITTEN = [_written(title, _address(number)) for number, title in enumerate(TITLES)]
HEADLINES = [_link(words, _address(number)) for number, words in enumerate((
    "Ferries stop for the winter in May", "Mayor says no to a second slipway",
    "Who paid for the harbour wall?", "Ten soups for a cold night by the sea",
    "The pier fight goes on after the storm",
))]
SHORT = [_link(words, _address(number)) for number, words in enumerate((
    "Ferries stop in May", "Mayor says no again", "Who paid for the wall?",
))]


def _ul(items=LINKS, tag="ul"):
    return f"<{tag}>" + "".join(f"<li>{item}</li>" for item in items) + f"</{tag}>"


def _result(middle, layout=_paragraph, after=PROSE[4:], before=PROSE[:4], **source):
    page = _page("".join(map(layout, before)) + middle + "".join(map(layout, after)))
    result = article2md_extract._extract(
        page, COPY, URL, "text/html; charset=utf-8", **source
    )
    assert result["status"] == "ok"
    return result


def _lines(result):
    return [line for line in result["body"].split("\n") if line.strip()]


def _kept(result, *lines):
    """Whether these lines stand in the text one after the other, with no note on them."""
    text = "\n".join(_lines(result))
    return "\n".join(lines) in text and result["notes"] == []


# What stays

@LAYOUTS
@pytest.mark.parametrize("lead", [
    SENTENCE, "The council has met twice. It has since put out five papers on the pier:",
    "Here are the papers that the council has put out.",
    "The council’s papers are listed below.",
], ids=["colon", "colon-after-another-sentence", "here-are", "listed-below"])
@pytest.mark.parametrize("tag, sign", [("ul", "- "), ("ol", "{}. ")])
def test_a_list_stays_after_a_sentence_that_leads_into_it(tag, sign, lead, layout):
    result = _result(layout(lead) + _ul(tag=tag), layout)

    assert _kept(result, lead, *(
        sign.format(number) + link for number, link in enumerate(WRITTEN, 1)
    ))


@LAYOUTS
def test_a_list_written_as_lines_stays(layout):
    tag = "p" if layout in (_in_a_column, _paragraph) else "div"
    result = _result(
        layout(SENTENCE) + "".join(f"<{tag}>{link}</{tag}>" for link in LINKS), layout
    )

    assert _kept(result, SENTENCE, *WRITTEN)


@LAYOUTS
@pytest.mark.parametrize("count", [2, 5])
def test_a_list_written_with_line_breaks_stays(count, layout):
    result = _result(layout("<br>".join([SENTENCE, *LINKS[:count]])), layout)

    assert _kept(result, SENTENCE, *WRITTEN[:count])


@LAYOUTS
def test_a_list_in_the_sentence_itself_stays(layout):
    sentence = "The council’s papers are these: {}, {} and {}."
    result = _result(layout(sentence.format(*LINKS[:3])), layout)

    assert _kept(result, sentence.format(*WRITTEN[:3]))


@LAYOUTS
def test_words_beside_the_links_stay_with_them(layout):
    items = [f"March: {LINKS[0]}", f"{LINKS[1]}, by the harbour board", f"{LINKS[2]} (in part)"]
    result = _result(layout(SENTENCE) + _ul(items), layout)

    assert _kept(
        result, SENTENCE, f"- March: {WRITTEN[0]}",
        f"- {WRITTEN[1]}, by the harbour board", f"- {WRITTEN[2]} (in part)",
    )


@LAYOUTS
def test_a_list_in_a_list_stays(layout):
    years = _ul([f"From 2025{_ul(LINKS[:2])}", f"From 2026{_ul(LINKS[2:])}"])
    result = _result(layout(SENTENCE) + years, layout)

    assert [line.strip(" -") for line in _lines(result)
            if "From 20" in line or "[" in line] == [
        "From 2025", *WRITTEN[:2], "From 2026", *WRITTEN[2:]
    ]


@LAYOUTS
def test_a_list_under_a_point_of_another_list_stays(layout):
    points = _ul([
        f"It has published its papers:{_ul(LINKS[:3])}",
        "It has met the ferry men twice since the winter.",
        "It has asked the town for money.",
    ])
    body = _result(points, layout)["body"]

    assert all(link in body for link in WRITTEN[:3])


def test_a_point_that_leads_into_the_points_after_it_keeps_them():
    result = _result(_ul(["The council has put out three papers:", *LINKS[:3]]))

    assert _kept(result, "- The council has put out three papers:",
                 *(f"- {link}" for link in WRITTEN[:3]))


@LAYOUTS
def test_a_list_that_leads_partly_elsewhere_stays(layout):
    items = [LINKS[0], _link("The board’s own page", f"{AWAY}/board")]
    result = _result(layout(SENTENCE) + _ul(items), layout)

    assert _kept(result, SENTENCE, f"- {WRITTEN[0]}",
                 f"- {_written('The board’s own page', f'{AWAY}/board')}")


@LAYOUTS
def test_links_of_one_word_stay_after_a_sentence(layout):
    items = [_link(word, _address(word)) for word in ("Map", "Photos")]
    result = _result(layout("The council has put these on its site:") + _ul(items), layout)

    assert _kept(result, "The council has put these on its site:",
                 *(f"- {_written(word, _address(word))}" for word in ("Map", "Photos")))


@LAYOUTS
def test_a_link_without_words_in_a_list_does_not_take_it_away(layout):
    items = [_link("", _address(7)), *LINKS[:2], _link(" ", _address(8))]
    result = _result(layout(SENTENCE) + _ul(items), layout)

    assert _kept(result, SENTENCE, *(f"- {link}" for link in WRITTEN[:2]))


def test_a_link_with_an_address_that_cannot_be_read_does_not_take_the_list_away():
    items = [*LINKS[:2], _link("A lost paper", "http://[")]
    result = _result(_paragraph(SENTENCE) + _ul(items))

    assert all(link in result["body"] for link in WRITTEN[:2])
    assert "A lost paper" in result["body"]


def test_a_list_stays_in_a_section_set_like_the_story_s_others():
    sections = "".join(
        f'<section class="part"><h2>Part {number}</h2><p>{words}</p></section>'
        for number, words in enumerate(PROSE[:3])
    )
    own = f'<section class="part"><h2>The reports so far</h2><p>{SENTENCE}</p>{_ul()}</section>'
    result = _result(sections + own)

    assert _kept(result, SENTENCE, *(f"- {link}" for link in WRITTEN))


@LAYOUTS
@pytest.mark.parametrize("item, wrapper", [
    ("<p>{}</p>", "{}"), ("<div><span>{}</span></div>", "{}"), ("{}", "<div>{}</div>"),
], ids=["paragraphs-in-the-points", "boxes-in-the-points", "a-plain-box-around"])
def test_the_markup_around_a_list_and_its_points_may_vary(item, wrapper, layout):
    result = _result(layout(SENTENCE) + wrapper.format(_ul(map(item.format, LINKS))), layout)

    assert _kept(result, SENTENCE, *(f"- {link}" for link in WRITTEN))


def test_a_column_that_holds_only_the_sentence_and_its_list_stays():
    result = _result(f"<div><div><p>{SENTENCE}</p>{_ul()}</div></div>", _in_a_column)

    assert _kept(result, SENTENCE, *(f"- {link}" for link in WRITTEN))


def test_lines_set_otherwise_after_a_list_are_none_of_it():
    lines = "".join(f"<p>{link}</p>" for link in SHORT)
    promotion = f'<div class="x1">{HEADLINES[0]}</div>'
    result = _result(_wrapped(SENTENCE) + lines + promotion, _wrapped)

    assert all(words in result["body"] for words in ("Ferries stop in May", "Who paid for the wall"))
    assert "Ferries stop for the winter" not in result["body"]


def test_paragraphs_with_a_link_each_are_no_list():
    told = "He told the council in {} that the town would not pay for the wall, nor the board."
    lead = f"In {_link('May', _address(8))} he sent the council these letters:"
    result = _result(
        _paragraph("The mayor went further:") + _paragraph(told.format(LINKS[0]))
        + _paragraph(told.format(LINKS[1])) + _paragraph(lead) + _ul(LINKS[2:])
    )

    assert all(f"- {link}" in result["body"] for link in WRITTEN[2:])


def test_loose_lines_after_an_empty_paragraph_stay():
    result = _result(
        f"{_wrapped(SENTENCE)}<div><p></p>{'<br>'.join(LINKS[:3])}</div>", _wrapped
    )

    assert _kept(result, SENTENCE, *WRITTEN[:3])


@LAYOUTS
def test_an_advertisement_between_a_sentence_and_its_list_parts_nothing(layout):
    result = _result(
        layout(SENTENCE) + "<div><div>Advertisement</div></div>" + _ul(), layout
    )

    assert all(f"- {link}" in result["body"] for link in WRITTEN)


@LAYOUTS
def test_a_quotation_with_its_speaker_does_not_take_the_list_away(layout):
    quotation = layout("“We never saw them,” said the harbour master.")
    result = _result(layout(SENTENCE) + _ul() + quotation, layout)

    assert _kept(result, SENTENCE, *(f"- {link}" for link in WRITTEN))


def test_links_in_an_archive_copy_lead_where_they_led():
    items = [_link(title, f"https://archive.is/o/AbCd1/{_address(number)}")
             for number, title in enumerate(TITLES)]
    result = _result(_wrapped(SENTENCE) + _ul(items), _wrapped)

    assert _kept(result, SENTENCE, *(f"- {link}" for link in WRITTEN))


@pytest.mark.parametrize("lead", [
    "Her earlier stories made the same point:", "More documents came to light in May:",
    "The latest papers are these:", "The minutes can be read in full:",
    "Those who want the whole record can start with these:",
    "The paper’s other stories on the pier were these:",
    "The council has known of this for years. These are its papers on the wall:",
])
def test_a_sentence_of_the_author_s_may_speak_of_stories(lead):
    result = _result(_paragraph(lead) + _ul())

    assert _kept(result, lead, *(f"- {link}" for link in WRITTEN))


# At the end of the text

@LAYOUTS
def test_a_short_sentence_that_ends_the_text_stays_and_its_list_is_named(layout):
    result = _result(layout(SENTENCE) + _ul(), layout, after=[])

    assert result["body"].endswith(SENTENCE)
    assert result["notes"] == [f'{LEFT_OUT}a list of links after "The documents are these".']


@LAYOUTS
def test_a_long_sentence_that_ends_the_text_keeps_its_list(layout):
    lead = "Those who want to read the whole of the record for themselves can start here:"
    result = _result(layout(lead) + _ul(), layout, after=[])

    assert _kept(result, lead, *(f"- {link}" for link in WRITTEN))


@LAYOUTS
def test_a_list_that_leads_partly_elsewhere_stays_at_the_end(layout):
    away = _link("A paper of the board", f"{AWAY}/paper")
    result = _result(layout(SENTENCE) + _ul([LINKS[0], away]), layout, after=[])

    assert _kept(result, SENTENCE, f"- {WRITTEN[0]}")


@LAYOUTS
def test_a_list_in_the_sentence_itself_stays_at_the_end(layout):
    sentence = "The papers are these: {} and {}"
    result = _result(layout(sentence.format(*SHORT[:2])), layout, after=[])

    assert "The papers are these: [Ferries stop in May]" in result["body"]


@LAYOUTS
def test_a_sentence_and_list_in_one_block_that_end_the_text_are_named(layout):
    result = _result(layout("<br>".join([SENTENCE, *LINKS[:2]])), layout, after=[])

    assert result["notes"] == [
        f'Left out at the end of the text: a list of links headed "{SENTENCE}".'
    ]


def test_a_text_that_ends_in_lists_under_sentences_loses_only_the_last():
    weeks = "".join(
        _paragraph(f"In week {number} the papers were these:")
        + _ul([_link(f"Paper {number} on the {word}", _address(f"{number}-{word}"))
               for word in ("pier", "wall", "slipway")])
        for number in range(1, 4)
    )
    result = _result(weeks, after=[])

    assert result["body"].count("- [Paper") == 6
    assert result["notes"] == [
        f'{LEFT_OUT}a list of links after "In week 3 the papers were these".'
    ]


# What must still go

def _without_the_rule(monkeypatch):
    monkeypatch.setattr(article2md_extract, "_own_lists", lambda *args: ([], set()))


def _rows(*links):
    return _ul([_link(words, address) for words, address in links])


FURNITURE = {
    "no-label": _ul(HEADLINES),
    "no-label-numbered": _ul(HEADLINES, "ol"),
    "no-label-short": _ul(HEADLINES[:2]),
    "no-label-boxed": f'<div class="x1">{_ul(HEADLINES)}</div>',
    "no-label-lines": "".join(f"<div>{link}</div>" for link in HEADLINES[:3]),
    "no-label-line-breaks": f"<div>{'<br>'.join(HEADLINES[:2])}</div>",
    "a-plain-label": f"<div>Harbour Plans</div>{_ul(HEADLINES)}",
    "a-linked-heading": f'<h2>{_link("The harbour board", _address(9))}</h2>{_ul(HEADLINES)}'
                        + NEXT,
    "one-promotion": f'<p>The paper has this on it: '
                     f'{_link("Ferries stop in May", _address(1))}</p>',
    "a-row-of-names": f'<p>The places in it are these: {_link("Pier", _address(1))}, '
                      f'{_link("Slipway", _address(2))}</p>',
    # With a heading below, the text still points at a list whose label is a heading.
    **{
        f"label-{label}": f"{markup.format(label)}{_ul(HEADLINES)}{NEXT}"
        for label, markup in (
            ("Related Stories", "<h2>{}</h2>"), ("Read more:", "<p>{}</p>"),
            ("More on this story", "<h3>{}</h3>"), ("Most Read", "<h2>{}</h2>"),
            ("Topics in this story:", "<p>{}</p>"), ("In This Article", "<h2>{}</h2>"),
            ("Here are some of our other stories:", "<p>{}</p>"),
            ("Don’t miss these stories:", "<p><strong>{}</strong></p>"),
            ("Read our coverage of the pier:", "<p>{}</p>"),
            ("Stories our readers liked this week:", "<p>{}</p>"),
            ("Editors’ Picks", "<h3>{}</h3>"), ("Up next", "<p><b>{}</b></p>"),
            ("If you liked this story, try these:", "<p>{}</p>"),
            ("The latest", "<h2>{}</h2>"), ("Further reading", "<h2>{}</h2>"),
            ("What we’re reading", "<h3>{}</h3>"), ("Harbour news", "<h3>{}</h3>"),
            ("The day’s top stories:", "<p>{}</p>"), ("From our archive:", "<p>{}</p>"),
        )
    },
    **{
        f"{name}-{place}": lead + row + NEXT
        for name, row in {
            "topics": _rows(("Harbours and ferries", f"{SITE}/topic/harbours"),
                            ("The town council", f"{SITE}/topic/council")),
            "sections": _rows(("World", f"{SITE}/world"), ("Business", f"{SITE}/business"),
                              ("Opinion", f"{SITE}/opinion")),
            "authors": _rows(("Jane van der Doe", f"{SITE}/by/jane"),
                             ("John Roe the Younger", f"{SITE}/by/john")),
            "marked-authors": _ul([f'<a rel="author" href="/desk/{number}">{name}</a>'
                                   for number, name in enumerate(("Jane van der Doe",
                                                                  "John Roe the Younger"))]),
            "share": _rows(*((f"Send the story by {name}", f"https://www.{name.lower()}.com/s")
                             for name in ("Facebook", "WhatsApp", "LinkedIn"))),
            "tools": _rows(("Send it by mail", "mailto:?subject=a"),
                           ("Print this story now", "javascript:print()")),
            "contents": _rows(("How the pier was built", "#built"),
                              ("The storm and the wall", "#storm")),
            "contents-by-address": _rows(("How the pier was built", f"{URL}#built"),
                                         ("The storm and the wall", f"{URL}#storm")),
            "pages": _rows(*((str(page), f"{URL}?page={page}") for page in range(1, 5))),
            "breadcrumbs": _rows(("Home", f"{SITE}/"), ("Harbours", f"{SITE}/harbours"),
                                 ("The pier in full", f"{SITE}/harbours/pier")),
        }.items()
        for place, lead in (
            ("alone", ""), ("headed", "<h2>The harbour</h2>"),
            ("after-a-sentence", "<p>The harbour in full is here:</p>"),
        )
    },
    "cards-with-pictures": "<h2>Related</h2>" + _ul([
        f'<a href="{_address(1)}"><img src="/AbCd1/1.jpg">The pier at low tide</a>',
        f'<a href="{_address(2)}"><img src="/AbCd1/2.jpg">The wall at high tide</a>',
    ]),
}


@LAYOUTS
@pytest.mark.parametrize("after", [PROSE[4:], []], ids=["in-the-middle", "at-the-end"])
@pytest.mark.parametrize("furniture", FURNITURE.values(), ids=FURNITURE)
def test_what_the_site_sets_into_a_story_is_treated_as_before(
    furniture, after, layout, monkeypatch
):
    result = _result(furniture, layout, after)
    _without_the_rule(monkeypatch)
    before = _result(furniture, layout, after)

    assert (result["body"], result["notes"]) == (before["body"], before["notes"])


@LAYOUTS
@pytest.mark.parametrize("following", [
    "<p>“No. We never saw them, and we never will.”</p>",
    "<blockquote><p>We never saw them, and we never will.</p></blockquote>",
    "<ul><li>It never saw them.</li><li>It never will.</li></ul>",
    "<table><tr><td>Papers seen</td><td>None</td></tr></table>",
], ids=["quotation", "block-quotation", "list", "table"])
def test_a_box_between_a_sentence_and_what_it_leads_into_goes(following, layout, monkeypatch):
    middle = layout("The council put it simply:") + _ul(HEADLINES) + following
    result = _result(middle, layout)
    _without_the_rule(monkeypatch)
    before = _result(middle, layout)

    assert (result["body"], result["notes"]) == (before["body"], before["notes"])


def _same_as_before(middle, layout, monkeypatch, before=PROSE[:4], after=PROSE[4:]):
    """The result of a page, which must be the one it gave without the rule."""
    result = _result(middle, layout, after, before)
    _without_the_rule(monkeypatch)
    old = _result(middle, layout, after, before)
    assert (result["body"], result["notes"]) == (old["body"], old["notes"])
    return result


@pytest.mark.parametrize("lead", [
    "<h2>The reports so far</h2>", "<div><h3>What the council wrote</h3></div>",
    "<p><b>The reports so far</b></p>", "<p><strong>The reports so far:</strong></p>",
    "<p><b>The documents are these</b>:</p>", "<p><b>What did the council know?</b></p>",
], ids=["h2", "h3-in-a-wrapper", "bold", "bold-with-a-colon", "bold-before-a-colon",
        "bold-question"])
def test_a_list_under_a_heading_or_a_line_in_bold_goes(lead):
    # A site sets its own lists under words like these too.
    above_text, above_a_heading = _result(lead + _ul()), _result(lead + _ul() + NEXT)

    assert not any(title in above_text["body"] + above_a_heading["body"] for title in TITLES)
    assert above_text["notes"] == []
    [note] = above_a_heading["notes"]
    assert note.startswith(f"{LEFT_OUT}a list of links headed ")


def test_a_label_of_a_few_words_with_a_colon_keeps_no_list(monkeypatch):
    result = _same_as_before(_paragraph("The papers:") + _ul(), _paragraph, monkeypatch)

    assert "The wall report" not in result["body"]


@pytest.mark.parametrize("lead", [
    "Before you go, read these:", "Have a story to share with the paper:",
    "This story is part of a series:", "What you need to know today:",
    "Subscribers can also read these:", "Take our quiz on harbours:",
])
def test_a_list_after_a_sentence_in_the_paper_s_voice_goes_and_is_named(lead):
    result = _result(_paragraph(lead) + _ul(HEADLINES))

    assert "Ferries stop" not in result["body"]
    assert len(result["notes"]) == 1 and result["notes"][0].startswith(LEFT_OUT)


@LAYOUTS
@pytest.mark.parametrize("middle, named", [
    ('<div class="z"><p>The harbour board put these out for all:</p></div>'
     + _ul(HEADLINES[:3]), "The harbour board put these out for all"),
    ('<div class="b"><p>The harbour board has more to say on all of this and on the pier.</p>'
     f"<p>The papers of the board are these:</p>{_ul(HEADLINES[:3])}</div>",
     "The papers of the board are these"),
    (f"<h2>The storm</h2><p>{PROSE[0]}</p>" + '<div class="b"><ul><li>'
     f"The board has published papers:{_ul(HEADLINES[:3])}</li></ul></div>",
     "The board has published papers"),
], ids=["a-line-set-unlike-the-story", "a-box-with-prose-of-its-own", "a-point-in-a-box"])
def test_a_list_led_by_a_sentence_that_is_not_the_story_s_goes(middle, named, layout):
    if layout is _wrapped or layout is _in_a_div:
        middle = middle.replace("<p>", "<div>").replace("</p>", "</div>")
    result = _result(middle, layout)

    assert "Ferries stop" not in result["body"]
    assert result["notes"] == [f'{LEFT_OUT}a list of links after "{named}".']


def test_a_box_that_a_site_sets_again_and_again_is_no_part_of_the_story():
    lead = "The harbour board has put out these papers on the pier, the wall and the slipway:"
    box = f'<div class="x1"><p>{lead}</p>{_ul(HEADLINES[:3])}</div>'
    result = _result("".join(box + _paragraph(PROSE[1]) for _ in range(4)))

    assert "Ferries stop" not in result["body"]


@pytest.mark.parametrize("item", [
    "<h3>{}</h3>", "{}<div>May 5</div>", "<div>Opinion</div>{}",
], ids=["heading", "date-line", "label-line"])
def test_cards_in_the_run_of_the_story_go(item):
    cards = _ul(map(item.format, HEADLINES[:3]))
    result = _result(f"{_paragraph(SENTENCE)}<div>{cards}</div>")

    assert "Ferries stop" not in result["body"]


@pytest.mark.parametrize("box", ["{}", '<div class="x1">{}</div>'], ids=["in-the-run", "boxed"])
@pytest.mark.parametrize("shown", [
    '<figure><img src="/AbCd1/1.jpg"><figcaption>The wall in May.</figcaption></figure>',
    '<p><img src="/AbCd1/1.jpg"></p>', '<iframe src="https://video.example.org/1"></iframe>',
    '<video src="/AbCd1/1.mp4"></video>',
    '<blockquote class="embed"><p>We have shut the pier.</p></blockquote>',
], ids=["figure", "picture", "frame", "video", "embedded-post"])
def test_a_list_below_what_a_sentence_shows_is_not_the_sentence_s(shown, box, monkeypatch):
    lead = _paragraph("He sent the council this on Tuesday:")
    result = _same_as_before(
        lead + shown + box.format(_ul(HEADLINES[:2])), _paragraph, monkeypatch
    )

    assert "Ferries stop" not in result["body"]


def test_a_list_below_a_film_under_a_heading_is_not_named(monkeypatch):
    film = '<h2>The wall on film</h2><iframe src="https://video.example.org/1"></iframe>'
    _same_as_before(film + _ul(HEADLINES[:2]) + NEXT, _paragraph, monkeypatch)


@pytest.mark.parametrize("box", ["{}", '<div class="x1">{}</div>'], ids=["in-the-run", "boxed"])
@pytest.mark.parametrize("label, words", [
    ("Das könnte Sie auch interessieren:",
     "Der Absatz einer erfundenen Geschichte hat genug Wörter, dass ein Programm ihn für den "
     "Text des Artikels hält und behält, auch wenn um ihn herum vieles andere steht."),
    ("Lea también estas otras noticias:",
     "El párrafo de una historia inventada tiene bastantes palabras para que un programa lo "
     "tome por el texto del artículo, aunque a su alrededor haya muchas otras cosas."),
], ids=["german", "spanish"])
def test_a_page_in_another_language_is_not_searched(label, words, box, monkeypatch):
    story = [f"{number}. {words}" for number in range(1, 7)]
    middle = _paragraph(label) + box.format(_ul(HEADLINES[:2]))
    result = _same_as_before(middle, _paragraph, monkeypatch, story[:4], story[4:])

    assert "Ferries stop" not in result["body"]


# What came through without the rule

QUOTED = "<blockquote>" + "".join(
    f"<p>{words.replace('paragraph', 'letter')}</p>" for words in PROSE[:3]
) + "</blockquote>"


@pytest.mark.parametrize("count", [4, 14, 16])
def test_a_list_never_costs_a_story_that_stands_in_boxes(count):
    # With the list's <p>s among the others, the extractor would read those alone.
    items = [f"<div><p>{_link(f'The report of week {number}', _address(number))}</p></div>"
             for number in range(count)]
    body = _result(QUOTED + _wrapped(SENTENCE) + _ul(items), _wrapped)["body"]

    assert all(words in body for words in PROSE)


@pytest.mark.parametrize("count", [9, 12])
def test_a_list_never_costs_a_sentence_of_links(count):
    # The marks add to the text in <p>s, and a page can tip over by them alone.
    said = [_link("Mr. Doe"), _link("Ms. Roe")], [_written("Mr. Doe"), _written("Ms. Roe")]
    quoted = QUOTED.replace("</blockquote>", f"<p>He said {'no ' * count}more.</p></blockquote>")
    result = _result(
        _wrapped("{} and {} declined to comment.".format(*said[0])) + quoted
        + _wrapped(SENTENCE) + _ul(f"<p>{link}</p>" for link in HEADLINES[:3]),
        _wrapped,
    )

    assert "{} and {} declined to comment.".format(*said[1]) in result["body"]


def test_a_list_does_not_tear_a_sentence_of_links_in_two():
    said = "{} and {} declined to comment on the matter."
    names = "Mr. Doe of the harbour board", "Ms. Roe of the town council"
    quoted = f"<blockquote><p>{'He said no. ' * 47}</p></blockquote>"
    result = _result(
        _in_a_div(said.format(*map(_link, names))) + quoted + _in_a_div(SENTENCE)
        + _ul(f"<p>{link}</p>" for link in HEADLINES), _in_a_div, PROSE[2:3], PROSE[:2],
    )

    assert said.format(*map(_written, names)) in _lines(result)


def test_a_part_of_a_list_does_not_stay():
    # With the marks, the extractor reads this page another way and drops the short item.
    entries = (
        f"{NEXT}<time>1h ago</time><p>{PROSE[1]} {PROSE[3][:100]}</p>",
        _ul([_link("The harbour board", _address(9))]) + _paragraph(SENTENCE)
        + _ul(f"<div><p>{link}</p></div>" for link in (
            _link("Ferries stop for the winter", _address(1)),
            _link("The pier fight goes on after the storm of the winter", _address(2)),
        )),
        _paragraph(PROSE[2]),
    )
    body = _result("".join(
        f'<section class="post">{entry}</section>' for entry in entries
    ), before=PROSE[:1], after=[])["body"]

    assert ("Ferries stop" in body) == ("The pier fight" in body)


@LAYOUTS
def test_points_without_a_list_around_them_stay(layout):
    result = _result(layout(SENTENCE) + "".join(f"<li>{link}</li>" for link in LINKS), layout)

    assert all(link in result["body"] for link in WRITTEN)
    assert result["notes"] == []


def test_a_page_without_a_passage_is_read(monkeypatch):
    points = _ul(["The council has put out three papers:", *LINKS[:3]])
    rights = ["© 2026 The Tide and the owners of its pictures."]
    _same_as_before(points, _paragraph, monkeypatch, before=[], after=rights)


def test_an_error_in_the_reading_with_lists_leaves_the_article(monkeypatch):
    hide = article2md_extract._hide_links

    def fails_with_lists(tree, archived_url, site, own=()):
        if own:
            raise ValueError("made up")
        return hide(tree, archived_url, site, own)

    monkeypatch.setattr(article2md_extract, "_hide_links", fails_with_lists)
    result = _result(_paragraph(SENTENCE) + _ul())

    assert result["status"] == "ok"
    assert PROSE[0] in result["body"] and "Ferries stop" not in result["body"]


def test_a_page_of_very_many_parts_is_read_as_before(monkeypatch):
    monkeypatch.setattr(article2md_extract, "_MAX_ELEMENTS_FOR_LISTS", 20)
    _same_as_before(_paragraph(SENTENCE) + _ul(), _paragraph, monkeypatch)


def test_a_long_run_of_numbered_headings_takes_no_time():
    headings = "".join(
        f"<h3>{number}. {_link(f'The harbour of town {number}', _address(number))}</h3>"
        for number in range(400)
    )
    began = time.process_time()
    body = _result(headings)["body"]

    assert body.count("### ") == 400
    assert time.process_time() - began < 5


def test_a_row_of_numbers_after_a_full_stop_takes_no_time():
    row = "Points by week for Doe Jr. " + " ".join(map(str, range(10, 50))) + " and then none"
    began = time.process_time()

    assert not article2md_extract._SENTENCE_END_RE.search(row)
    assert time.process_time() - began < 1
    for end in ("It was so.1", "It was so.[12]", "It was so. 3 4 ■", "It was so.”12"):
        assert article2md_extract._SENTENCE_END_RE.search(end)
    assert not article2md_extract._SENTENCE_END_RE.search("It cost $4.123")


# What the notes name

BOX = '<div class="x1"><{0}>{1}</{0}>{2}</div>'


@LAYOUTS
@pytest.mark.parametrize("box, named", [
    (BOX.format("h3", "Harbour Plans", _ul(HEADLINES[:3])) + NEXT, 'headed "Harbour Plans"'),
    (BOX.format("h3", "Part 1. The harbour plans", _ul(HEADLINES[:3])) + NEXT,
     'headed "Part 1. The harbour plans"'),
    (BOX.format("p", "The harbour board recommends these to all:", _ul(HEADLINES)),
     'after "The harbour board recommends these to all"'),
    (f'<p>{SENTENCE}</p><div class="x1">{_ul(HEADLINES[:2])}</div>',
     'after "The documents are these"'),
    (f"<p><b>Harbour Plans</b></p>{_ul(HEADLINES[:3])}<p><b>The storm that broke it</b></p>",
     'headed "Harbour Plans"'),
], ids=["a-headed-box", "a-numbered-heading", "a-sentence-in-a-box", "a-box-after-a-sentence",
        "headings-in-bold"])
def test_a_list_that_the_text_still_points_at_is_named(box, named, layout):
    if layout is _wrapped or layout is _in_a_div:
        # A few paragraphs would not be read on a page whose text stands in <div>s.
        box = box.replace("<p>", "<div>").replace("</p>", "</div>")
    result = _result(box, layout)

    assert result["notes"] == [f"{LEFT_OUT}a list of links {named}."]


CARD = f'<div class="x1"><a href="{_address(1)}"><h3>Ferries stop for the winter</h3></a></div>'


@LAYOUTS
@pytest.mark.parametrize("between", ["", "<h3>How it fell</h3>", "<p>By Jane Roe</p>"],
                         ids=["text", "a-heading-under-it", "a-short-line"])
@pytest.mark.parametrize("box", [
    f'<div class="x1">{_ul(HEADLINES[:3])}</div>', CARD, CARD * 2,
    f'<div class="x1">{_link("Listen to this part of the story", _address(1))}</div>',
    f'<div class="x1">{_link("Jane van der Doe for The Tide", _address(1))}</div>',
], ids=["headlines", "card", "cards", "button", "credit"])
def test_a_box_between_a_heading_and_its_text_is_not_named(box, between, layout, monkeypatch):
    _same_as_before(f"<h2>The wall that fell</h2>{box}{between}", layout, monkeypatch)


def test_a_box_between_a_line_in_bold_italics_and_its_text_is_not_named(monkeypatch):
    lead = _in_a_div("<b><i>The wall that fell</i></b>")
    result = _same_as_before(
        f'{lead}<div class="x1">{_ul(HEADLINES[:3])}</div>', _in_a_div, monkeypatch
    )

    assert "***The wall that fell***" in result["body"]


@LAYOUTS
@pytest.mark.parametrize("box", [
    CARD, f'<div class="x1">{_link("Listen to the mayor", _address(1))}</div>',
], ids=["card", "button"])
def test_one_link_after_a_sentence_is_no_list(box, layout, monkeypatch):
    _same_as_before(layout("The mayor put it in this way:") + box, layout, monkeypatch)


@pytest.mark.parametrize("line", [
    f'<p><a href="{URL}#e{{0}}">{{0}} hours ago</a></p>',
    f'<div class="a"><a href="{URL}#e{{0}}">Copy link to post</a></div>',
    f'<div class="a"><a href="{SITE}/journalist/jane-roe">Jane Roe</a></div>',
], ids=["time", "button", "author"])
def test_the_entries_of_a_live_blog_are_not_named(line, monkeypatch):
    entries = "".join(
        f'<div class="post"><h2>The wall in hour {number}</h2>{line.format(number)}'
        f"<p>{words}</p></div>" for number, words in enumerate(PROSE, 1)
    )
    _same_as_before(entries, _paragraph, monkeypatch)


@LAYOUTS
@pytest.mark.parametrize("item", [
    '<img src="/AbCd1/pdf.png">{}', '{}<img src="/AbCd1/pdf.png">',
    "{}<div>PDF, 2 MB, 14 pages, 3 maps</div>", "<div>From the harbour desk</div>{}",
    '{}<span style="display:block">By the harbour desk</span>', "{} <time>May 5</time>",
], ids=["picture-before", "picture-after", "line-after", "line-before", "line-in-a-span", "date"])
def test_a_list_that_is_in_the_text_is_not_named(item, layout):
    result = _result(layout(SENTENCE) + _ul(map(item.format, SHORT)), layout)

    assert "Ferries stop in May" in result["body"]
    assert result["notes"] == []


def test_lines_with_a_number_inside_them_are_found_in_the_text():
    lines = [_paragraph(f"Part {number}. {link}") for number, link in enumerate(SHORT, 1)]
    result = _result(_paragraph("The papers of the council are these:") + "".join(lines))

    assert "Ferries stop in May" in result["body"]
    assert result["notes"] == []


def test_several_lists_are_named_in_one_line():
    boxes = "".join(
        BOX.format("p", f"The papers of week {number} are these:", _ul(HEADLINES[:3]))
        + _paragraph(PROSE[1]) for number in range(1, 6)
    )

    assert _result(boxes)["notes"] == [
        f'{LEFT_OUT}a list of links after "The papers of week 1 are these"; a list of links '
        'after "The papers of week 2 are these"; a list of links after "The papers of week 3 '
        'are these"; and 2 more.'
    ]


def test_a_long_sentence_is_named_by_its_opening_words():
    lead = "The council met twice. It has since put five papers on the pier on its site:"
    result = _result(BOX.format("p", lead, _ul(HEADLINES)))

    assert result["notes"] == [
        f'{LEFT_OUT}a list of links after "It has since put five papers on the…".'
    ]


def test_a_financial_times_article_is_checked_too():
    result = _result(BOX.format("p", SENTENCE, _ul(HEADLINES[:3])), ft_metadata={
        "title": "A Story", "author": "Jane Doe", "published": None,
    })

    assert result["notes"] == [f'{LEFT_OUT}a list of links after "The documents are these".']


def test_a_list_whose_heading_is_gone_too_is_not_named():
    # The extractor takes a heading with nothing after it out of the text.
    result = _result(f"<h2>Harbour Plans</h2>{_ul(HEADLINES)}", after=[])

    assert "Harbour Plans" not in result["body"]
    assert result["notes"] == []
