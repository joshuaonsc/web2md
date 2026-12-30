"""Lost sentences are brought back or counted on a page that marks no article too.

Nothing on such a page says which element holds the story. It is worked out from
the text the extractor gave, and where it cannot be told the result is left as it
was. Most of these tests hold that a page of another kind is not touched.
Every page here is made up.
"""

import socket

import pytest

trafilatura = pytest.importorskip("trafilatura")

import article2md_extract  # noqa: E402
import test_article2md_wapo as wapo  # noqa: E402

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
REMARKS = [
    words.replace("paragraph of a made-up story has", "remark by a reader of the story has")
    for words in PROSE
]
MISSING = "Missing from the text, whole or in part: "
TITLE = "<h1>A Story</h1>"


@pytest.fixture(autouse=True)
def forbid_test_network(monkeypatch):
    def blocked(*args, **kwargs):
        raise AssertionError("article tests must not make network calls")

    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)


def _link(words, address=f"{AWAY}/a"):
    return f'<a href="{address}">{words}</a>'


# The extractor drops the first for its links and loses the day out of the second.
LINKED = f"{_link('Mr. Doe')} and {_link('Ms. Roe')} said no."
LINKED_TEXT = f"[Mr. Doe]({AWAY}/a) and [Ms. Roe]({AWAY}/a) said no."
TIMED = "The ferry stops on <time>Tuesday</time> for the winter."


def _lost(number):
    """A sentence that the extractor cuts, wherever on the page it stands."""
    return f"Harbour vote number {number} was held on <time>Tuesday</time>."


def _paragraph(words):
    return f"<p>{words}</p>"


def _wrapped(words):
    return f'<div><div dir="null">{words}</div></div>'


def _styled(words):
    return f'<div style="margin:0px 0px 16px">{words}</div>'


def _loose(words):
    return f"{words}<br><br>"


LAYOUTS = pytest.mark.parametrize(
    "layout", [_paragraph, _wrapped, _styled, _loose],
    ids=["paragraph", "wrapped", "styled", "loose"],
)
HOLDERS = {
    "main": "<main>{title}{story}{after}</main>",
    "role-main": '<div role="main">{title}{story}{after}</div>',
    "role-article": '<div role="article">{title}{story}</div>{after}',
    "post-content": '<div class="post">{title}<div class="post-content">{story}</div>'
                    "{after}</div>",
    "itemprop": '{title}<div itemprop="articleBody">{story}</div>{after}',
    "div": "<div>{title}<div>{story}</div>{after}</div>",
    "cell": "<table><tr><td><a href='/'>Home</a></td><td>{title}{story}</td></tr></table>"
            "{after}",
    "body": "{title}{story}{after}",
}
IN_A_HOLDER = pytest.mark.parametrize("holder", HOLDERS.values(), ids=HOLDERS)


def _html(body, head=""):
    return (
        '<!doctype html><html><head><meta charset="utf-8"><title>A Story</title>'
        f'<link rel="canonical" href="{URL}"><meta name="author" content="Jane Doe">'
        f"{head}</head><body>{body}</body></html>"
    ).encode("utf-8")


def _page(story, holder=HOLDERS["main"], after="", title=TITLE):
    return holder.format(title=title, story=story, after=after)


def _around_it(middle, layout=_paragraph, last=PROSE[4:]):
    return "".join(map(layout, PROSE[:4])) + middle + "".join(map(layout, last))


def _result(body, head="", **source):
    result = article2md_extract._extract(
        _html(body, head), COPY, URL, "text/html; charset=utf-8", **source
    )
    assert result["status"] == "ok"
    return result


def _missing(result):
    return [note for note in result["notes"] if note.startswith(MISSING)]


def _left_alone(body, head=""):
    """Whether a page gives what it gives where no story is looked for."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(article2md_extract, "_find_story", lambda *args: None)
        before = _result(body, head)
    return _result(body, head) == before


@IN_A_HOLDER
@LAYOUTS
@pytest.mark.parametrize("last", [PROSE[4:], []], ids=["in-the-middle", "at-the-end"])
def test_a_sentence_of_links_stays(holder, layout, last):
    result = _result(_page(_around_it(layout(LINKED), layout, last), holder))
    # Loose words straight in a <main> were never dropped, only broken at the links.
    text = " ".join(result["body"].replace(")", ") ").split())

    assert LINKED_TEXT.replace(")", ") ").replace("  ", " ") in text
    assert all(words in result["body"] for words in PROSE[:4] + last)
    assert _missing(result) == []


@IN_A_HOLDER
@LAYOUTS
@pytest.mark.parametrize("last", [PROSE[4:], []], ids=["in-the-middle", "at-the-end"])
def test_a_cut_sentence_is_counted(holder, layout, last):
    result = _result(_page(_around_it(layout(TIMED), layout, last), holder))

    assert _missing(result) == [
        f'{MISSING}1 passage of the article. Opening words: '
        '"The ferry stops on Tuesday for the winter".'
    ]


def test_without_the_step_both_are_lost_in_silence(monkeypatch):
    monkeypatch.setattr(article2md_extract, "_find_story", lambda *args: None)
    result = _result(_page(_around_it(_wrapped(LINKED) + _wrapped(TIMED), _wrapped)))

    assert "Doe" not in result["body"] and "Tuesday" not in result["body"]
    assert result["notes"] == []


@IN_A_HOLDER
def test_a_sentence_in_a_bare_div_among_paragraphs_is_counted(holder):
    result = _result(_page(_around_it("<div>The ferry stops in winter.</div>"), holder))

    # A table's cell comes out whole, so nothing is lost there.
    assert ("The ferry stops in winter." in result["body"]) is (holder == HOLDERS["cell"])
    assert _missing(result) == ([] if holder == HOLDERS["cell"] else [
        f'{MISSING}1 passage of the article. Opening words: "The ferry stops in winter".'
    ])


@IN_A_HOLDER
def test_the_opening_sentence_is_kept_or_counted(holder):
    linked = _result(_page(_wrapped(LINKED) + _around_it("", _wrapped), holder))
    timed = _result(_page(_wrapped(TIMED) + _around_it("", _wrapped), holder))

    assert LINKED_TEXT in linked["body"]
    assert _missing(linked) == []
    assert len(_missing(timed)) == 1


def test_a_list_of_outside_sources_stays():
    sources = "<ul>" + "".join(
        f"<li>{_link(f'Harbour paper {number}', f'{AWAY}/{number}')}</li>" for number in range(4)
    ) + "</ul>"
    result = _result(_page(_around_it(sources, _wrapped)))

    assert all(f"- [Harbour paper {number}]({AWAY}/{number})" in result["body"]
               for number in range(4))


@pytest.mark.parametrize("name", ["post-content", "entry-content", "article-body"])
def test_the_second_half_of_a_split_story_is_counted(name):
    half = '<div class="{}">{}</div>'.format
    result = _result(
        "<main>" + TITLE + half(name, "".join(map(_paragraph, PROSE[:3])))
        + '<div class="ad">Advertisement</div>'
        + half(name, "".join(map(_paragraph, PROSE[3:]))) + "</main>"
    )

    assert PROSE[3] not in result["body"]
    assert _missing(result)[0].startswith(f"{MISSING}3 passages of the article.")


def test_columns_of_one_kind_are_one_story():
    column = '<div class="col">{}</div>'.format
    result = _result(
        "<main>" + TITLE + column("".join(map(_paragraph, PROSE)))
        + column(_paragraph(PROSE[0].replace("first", "last")) + _paragraph(TIMED)) + "</main>"
    )

    assert len(_missing(result)) == 1


@pytest.mark.parametrize("stray", [
    f'<div class="notice"><p>{PROSE[0].replace("first", "stray")}</p></div>',
    f'<header><p>{PROSE[0].replace("first", "stray")}</p></header>',
], ids=["notice", "header"])
def test_a_passage_from_elsewhere_does_not_widen_the_story(stray):
    other = f'<div class="notice"><p>{_lost(1)}</p></div>'
    whole, cut = (
        _result(stray + other + _page(_around_it(middle)) + other)
        for middle in ("", _paragraph(TIMED))
    )

    assert _missing(whole) == []
    assert _missing(cut)[0].startswith(f"{MISSING}1 passage of the article.")


# What stands on a page beside its story, each part with a sentence that the
# extractor cuts or drops.
COMMENT = "<b>fan{0}</b> <span>{0} days ago</span><p>{1}</p><p>{2}</p>"
BESIDE = {
    "comments": '<div class="comments"><h2>Comments</h2>' + "".join(
        f'<div class="comment">{COMMENT.format(n, _lost(n), REMARKS[n])}</div>' for n in range(1, 5)
    ) + "</div>",
    "comments-without-names": "<div><h3>4 comments</h3>" + "".join(
        f"<div>{COMMENT.format(n, _lost(n), REMARKS[n])}</div>" for n in range(1, 5)
    ) + "</div>",
    "comments-in-a-list": "<h2>Leave a reply</h2><ol>" + "".join(
        f"<li>{COMMENT.format(n, _lost(n), REMARKS[n])}</li>" for n in range(1, 5)
    ) + "</ol>",
    "other-stories": "<div><h2>More stories</h2>" + "".join(
        f'<div><h3><a href="/{n}">Harbour story {n}</a></h3><p>{_lost(n)}</p></div>'
        for n in range(4)
    ) + "</div>",
    "teasers-without-a-label": "".join(
        f'<div><a href="/{n}"><img src="/{n}.jpg"></a><p>{_lost(n)}</p></div>' for n in range(4)
    ),
    "footer": f"<footer><p>{_lost(1)}</p><p>© 2026 The Tide. All rights reserved.</p></footer>",
    "form": f'<form action="/s"><p>{_lost(1)}</p><input name="m"><button>Go</button></form>',
    "aside": f"<aside><p>{_lost(1)}</p></aside>",
    "after-a-rule": f"<hr><p>{_lost(1)}</p>",
    "a-named-note": f'<p class="bio">{_lost(1)}</p>',
    "a-table": "<table>" + "".join(
        f"<tr><td>{n}</td><td>{_lost(n)}</td></tr>" for n in range(4)
    ) + "</table>",
}
AMONG = {
    "a-named-box": f'<div class="promo"><p>{_lost(1)}</p></div>',
    "a-styled-box": f'<div style="border:1px solid"><p>{_lost(1)}</p></div>',
    "a-box-with-a-button": f"<div><p>{_lost(1)}</p><button>Sign up</button></div>",
    "a-picture": f'<figure><img src="/p.jpg"><figcaption>{_lost(1)}</figcaption></figure>',
    "a-table": BESIDE["a-table"],
    "a-hidden-paragraph": f'<p style="display:none">{_lost(1)}</p>',
}


@IN_A_HOLDER
@pytest.mark.parametrize("beside", BESIDE.values(), ids=BESIDE)
@pytest.mark.parametrize("layout", [_paragraph, _wrapped], ids=["paragraph", "wrapped"])
def test_what_stands_after_a_story_is_no_part_of_it(holder, beside, layout):
    assert _left_alone(_page(_around_it("", layout), holder, beside))


@IN_A_HOLDER
@pytest.mark.parametrize("among", AMONG.values(), ids=AMONG)
@pytest.mark.parametrize("layout", [_paragraph, _wrapped], ids=["paragraph", "wrapped"])
def test_what_a_site_sets_among_the_paragraphs_is_no_part_of_the_story(holder, among, layout):
    assert _left_alone(_page(_around_it(among, layout), holder))


def test_a_sentence_is_kept_while_the_comments_stay_as_they_were():
    body = _page(_around_it(_wrapped(LINKED), _wrapped), after=BESIDE["comments"] + (
        f'<div class="more"><h2>More stories</h2><p>{_link("Mr. Poe")} and '
        f'{_link("Ms. Poe")} said no.</p></div>'
    ))
    result = _result(body)

    assert LINKED_TEXT in result["body"]
    assert "Poe" not in result["body"]
    assert _missing(result) == []


def _each(form):
    return "".join(form.format(n=n, prose=words, lost=_lost(n)) for n, words in enumerate(PROSE))


# Pages that hold no story, or several. Each has passages in its text and others
# that the extractor cut.
OTHER_PAGES = {
    "home-page-of-cards": _each(
        "<article><h2><a href='/{n}'>Story {n}</a></h2><p>{prose}</p><p>{lost}</p></article>"
    ),
    "home-page-of-headings": _each("<h2><a href='/{n}'>Story {n}</a></h2><p>{prose}</p>"
                                   "<p>{lost}</p>"),
    "several-stories": _each("<h1>Story {n}</h1><p>{prose}</p><p>{lost}</p>"),
    "stories-with-bylines": _each("<div><h2>Story {n}</h2><p>By Jo Poe</p><p>{prose}</p>"
                                  "<p>{lost}</p></div>"),
    "live-blog": _each('<div class="entry"><h3>Update {n}</h3><time>{n}:20 p.m.</time>'
                       "<p>{prose}</p><p>{lost}</p></div>"),
    "timeline": "<ul>" + _each("<li><time>Dec. {n}</time><p>{prose}</p><p>{lost}</p></li>")
                + "</ul>",
    "forum": _each('<div class="post"><b>fan{n}</b><div>{prose}</div><div>{lost}</div></div>'),
    "forum-without-names": _each("<div><div>fan{n}</div><div>{prose}</div><div>{lost}</div></div>"),
    "forum-in-a-table": "<table>" + _each("<tr><td>fan{n}</td><td>{prose}<br><br>{lost}</td></tr>")
                        + "</table>",
    "reviews": _each('<div class="review"><div>{n} of 5</div><p>{prose}</p><p>{lost}</p></div>'),
    "list-of-links": "<ul>" + _each(
        "<li><a href='https://www.example.org/{n}'>Harbour {n}</a> {prose}</li>"
        "<li><a href='https://www.example.org/x{n}'>Harbour paper {n} of the town</a> old.</li>"
    ) + "</ul>",
    "gallery": _each('<div class="slide"><img src="/{n}.jpg"><p>{prose}</p>'
                     "<p>Photo by Jo Poe for The Lamp on <time>Tuesday</time>.</p></div>"),
    "table": "<table>" + _each("<tr><td>Town {n}</td><td>{prose}</td><td>{lost}</td></tr>")
             + "</table>",
    "short-page": f"<p>{PROSE[0]}</p><p>{TIMED}</p>",
}


@IN_A_HOLDER
@pytest.mark.parametrize("page", OTHER_PAGES.values(), ids=OTHER_PAGES)
def test_a_page_of_another_kind_is_left_alone(holder, page):
    assert _left_alone(_page(page, holder))
    assert _left_alone(_page(page, holder, title="<h1>The Tide</h1><p>News of the harbour.</p>"))


FLAT = "<{0}>Hans {1}</{0}><p>{2}</p><p>{3}</p>"


@pytest.mark.parametrize("label", ["", "<h2>Meinungen</h2>"], ids=["bare", "labelled"])
@pytest.mark.parametrize("tag", ["p", "div", "b"])
def test_posts_without_boxes_are_told_by_their_names_in_any_language(tag, label):
    posts = "".join(FLAT.format(tag, n, REMARKS[n], _lost(n)) for n in range(4))

    assert _left_alone(_page(_around_it(""), after=label + posts))


@pytest.mark.parametrize("label", ["Kommentare", "3 commentaires", "Comentarios", "Reacties"])
def test_a_label_over_the_comments_closes_the_story(label):
    posts = "".join(FLAT.format("h4", n, REMARKS[n], _lost(n)) for n in range(4))
    after = f"<h2>{label}</h2>{posts}"

    assert _left_alone(_page(_around_it(""), after=after))
    assert len(_missing(_result(_page(_around_it(_paragraph(TIMED)), after=after)))) == 1


def test_short_lines_that_a_story_can_have_do_not_hide_a_loss():
    lines = ["<h2>The Pier</h2>", "<p>* * *</p>", "<p>Advertisement</p>", "<p>“No,” he said.</p>"]
    story = "".join(
        _paragraph(words) + lines[(number + turn) % 4]
        for turn in range(3) for number, words in enumerate(PROSE[2 * turn:2 * turn + 2])
    )
    result = _result(_page(story + _paragraph(TIMED) + _paragraph(REMARKS[0]) + _paragraph(
        REMARKS[1])))

    assert len(_missing(result)) == 1


def test_a_page_that_says_it_is_a_thread_is_left_alone():
    story = _page(_around_it(_paragraph(TIMED)))
    data = '<script type="application/ld+json">{{"@type": "{}"}}</script>'.format

    assert _left_alone(story, data("DiscussionForumPosting"))
    assert not _left_alone(story, data("NewsArticle"))


def test_a_page_of_whole_text_is_read_once(monkeypatch):
    read, extract = [], trafilatura.extract
    monkeypatch.setattr(
        trafilatura, "extract", lambda *args, **kwargs: read.append(1) or extract(*args, **kwargs)
    )

    assert _missing(_result(_page(_around_it("", _wrapped)))) == []
    assert len(read) == 1
    assert _missing(_result(_page(_around_it(_wrapped(TIMED), _wrapped)))) != []
    assert len(read) == 2
    assert LINKED_TEXT in _result(_page(_around_it(_wrapped(LINKED), _wrapped)))["body"]
    assert len(read) == 4


def test_the_first_text_stands_when_the_second_reading_fails(monkeypatch):
    read, extract = [], trafilatura.extract

    def fail_at_the_second(*args, **kwargs):
        read.append(1)
        if len(read) == 2:
            raise ValueError("made up")
        return extract(*args, **kwargs)

    monkeypatch.setattr(trafilatura, "extract", fail_at_the_second)
    result = _result(_page(_around_it(_wrapped(LINKED), _wrapped)))

    assert len(read) == 2
    assert all(words in result["body"] for words in PROSE)
    assert "Doe" not in result["body"]
    assert _missing(result) == [
        f'{MISSING}1 passage of the article. Opening words: "Mr. Doe and Ms. Roe said no".'
    ]


@pytest.mark.parametrize(("after", "expected"), [
    ("One.\n\nMr. Doe said no.\n\nTwo.", True),
    ("One.\n\nTwo.\n\nMr. Doe said no.", True),
    ("One.\n\nTwo.", False),
    ("One.\n\nMr. Doe said no.", False),
    ("One.\n\nMr. Doe said no.\n\nTwo.\n\nSign up here.", False),
    ("Two.\n\nMr. Doe said no.\n\nOne.", False),
    ("One.\n\nMr. Doe said no. Sign up here.\n\nTwo.", False),
], ids=["between", "after", "nothing-new", "one-gone", "furniture", "moved", "furniture-in-line"])
def test_a_second_text_is_taken_only_for_the_story_s_own_lines(after, expected):
    wanted = [article2md_extract._line_words("Mr. Doe said no.")]

    assert article2md_extract._only_brings_back("One.\n\nTwo.", after, wanted) is expected


@pytest.mark.parametrize("lone", [
    f'<article class="comment"><b>fan</b><p>{_lost(1)}</p></article>',
    f'<article><h2><a href="/2">Another Story</a></h2><p>{_lost(1)}</p></article>',
], ids=["comment", "card"])
def test_a_page_whose_one_article_is_something_else_stays_as_it_was(lone, monkeypatch):
    monkeypatch.setattr(article2md_extract, "_find_story", lambda *args: pytest.fail("looked"))

    assert _missing(_result(_page(_around_it(_paragraph(TIMED)), after=lone))) == []


def test_a_page_with_an_article_is_not_searched(monkeypatch):
    monkeypatch.setattr(article2md_extract, "_find_story", lambda *args: pytest.fail("looked"))
    story = f"<article>{TITLE}{_around_it(_wrapped(LINKED) + _wrapped(TIMED), _wrapped)}</article>"
    result = _result(story)

    assert LINKED_TEXT in result["body"]
    assert len(_missing(result)) == 1


def test_the_app_and_the_post_have_their_own_ways(monkeypatch):
    monkeypatch.setattr(article2md_extract, "_find_story", lambda *args: pytest.fail("looked"))

    _result(_page(_around_it(_paragraph(TIMED))), ft_metadata={
        "title": "A Story", "author": "Jane Doe", "published": "2026-11-29",
    })
    result = article2md_extract._extract(
        wapo.page(), wapo.URL, wapo.URL, "text/html; charset=utf-8", wapo_direct=True
    )
    assert result["status"] == "ok"


def test_a_very_large_page_is_left_alone(monkeypatch):
    story = _page(_around_it(_paragraph(TIMED)))
    monkeypatch.setattr(article2md_extract, "_MAX_STORY_LINES", 5)
    assert _left_alone(story)
    monkeypatch.setattr(article2md_extract, "_MAX_STORY_LINES", 10_000)
    monkeypatch.setattr(article2md_extract, "_MAX_STORY_CHARS", 100)
    assert _left_alone(story)


@pytest.mark.parametrize("tag", ["article", "main"])
def test_an_address_that_cannot_be_read_costs_no_article(tag):
    broken = f'<p>{_link("Mr. Doe", "http://[bad")} and {_link("Ms. Roe")} said no.</p>'
    result = _result(f"<{tag}>{TITLE}{_around_it(broken)}</{tag}>")

    assert all(words in result["body"] for words in PROSE)
