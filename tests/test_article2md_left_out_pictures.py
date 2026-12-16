"""A captioned picture the text left out is named in the Retrieval Notes.

Every page here is made up. The extractor keeps the block of text it takes for
the article, and a picture outside that block is not in the result. When the
picture has a caption, a line in the Retrieval Notes gives the caption and the
picture's address.
"""

import socket
import time

import pytest

pytest.importorskip("trafilatura")

import article2md  # noqa: E402
import article2md_extract  # noqa: E402

URL = "https://news.example.com/2026/a-story"
COPY = "https://archive.ph/20261208221930/https://news.example.com/2026/a-story"
LEAD = "https://images.example/lead.jpg"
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


def _figure(address=LEAD, caption=None, alt=""):
    words = "" if caption is None else f"<figcaption>{caption}</figcaption>"
    return f'<figure><img src="{address}" alt="{alt}">{words}</figure>'


def _result(before="", inside=""):
    """The extractor's answer for a page with `before` ahead of the article."""
    page = (
        '<!doctype html><html><head><meta charset="utf-8">'
        f'<title>A Story Title</title><link rel="canonical" href="{URL}"></head>'
        f'<body><div class="hero">{before}</div><article><h1>A Story Title</h1>'
        f"{inside}<p>{FIRST}</p><p>{SECOND}</p><p>{THIRD}</p></article></body></html>"
    ).encode("utf-8")
    result = article2md_extract._extract(page, COPY, URL, "text/html; charset=utf-8")
    assert result["status"] == "ok"
    return result


def _note(caption, address=LEAD):
    return f'Left out of the text: a captioned picture, "{caption}" ({address}).'


def test_a_captioned_picture_outside_the_text_is_named():
    result = _result(_figure(caption="The valley at dawn. Photo: A. Writer"))

    assert "[image" not in result["body"]
    assert result["notes"] == [_note("The valley at dawn. Photo: A. Writer")]


@pytest.mark.parametrize("before", [
    _figure(),
    _figure(caption=" \n "),
    _figure(alt="A valley at dawn"),
    f'<img src="{LEAD}" alt="A valley at dawn">',
], ids=["no-caption", "blank-caption", "described-but-no-caption", "no-figure"])
def test_a_picture_without_a_caption_is_not_named(before):
    assert _result(before)["notes"] == []


def test_a_captioned_picture_in_the_text_is_not_named():
    result = _result(inside=_figure(caption="The valley at dawn."))

    assert f"[image]({LEAD})" in result["body"]
    assert result["notes"] == []


def test_a_picture_shown_twice_is_named_once_with_the_caption_either_copy_has():
    result = _result(_figure() + _figure(caption="The valley at dawn."))

    assert result["notes"] == [_note("The valley at dawn.")]


def test_a_picture_that_is_also_in_the_text_is_not_named():
    result = _result(
        _figure(caption="The valley at dawn."),
        inside=_figure(caption="The valley at dawn, again."),
    )

    assert f"[image]({LEAD})" in result["body"]
    assert result["notes"] == []


@pytest.mark.parametrize("count, last", [
    (5, None),
    (6, "Left out of the text: 1 more captioned picture, not listed."),
    (8, "Left out of the text: 3 more captioned pictures, not listed."),
])
def test_left_out_pictures_are_named_in_page_order_up_to_five(count, last):
    figures = "".join(
        _figure(f"https://images.example/{n}.jpg", f"Picture number {n}.")
        for n in range(1, count + 1)
    )

    notes = _result(figures)["notes"]

    assert notes[:5] == [
        _note(f"Picture number {n}.", f"https://images.example/{n}.jpg")
        for n in range(1, 6)
    ]
    assert notes[5:] == ([last] if last else [])


def test_the_caption_reads_as_it_would_in_the_text():
    caption = 'The valley <em>at dawn</em> . Photo: <a href="/p">A. Writer</a>'

    assert _result(_figure(caption=caption))["notes"] == [
        _note("The valley at dawn. Photo: A. Writer")
    ]


def test_a_long_caption_is_cut_at_a_word():
    caption = "A caption that runs on and on about the valley at dawn. " * 8

    (note,) = _result(_figure(caption=caption))["notes"]
    words = note.split('"')[1]

    assert words.endswith("…") and len(words) <= 301
    assert caption.startswith(words[:-1])


def test_the_address_is_the_pictures_own_resolved_against_the_copy():
    (note,) = _result(_figure("/media/lead (1).jpg", "The valley."))["notes"]

    assert note == _note("The valley.", "https://archive.ph/media/lead%20%281%29.jpg")


def test_the_notes_follow_the_line_on_link_and_image_addresses(monkeypatch):
    note = _note("The valley at dawn.")
    monkeypatch.setattr(article2md, "validate_url", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        article2md, "_fetch_archive_html",
        lambda url, cancel_event=None, **kwargs: (
            b"<html></html>", COPY, time.monotonic() + 60, "text/html"
        ),
    )
    monkeypatch.setattr(
        article2md, "_extract_archive_content",
        lambda *args, **kwargs: {
            "body": "Text.",
            "metadata": {"title": "A Story Title", "author": None, "site": None,
                         "published": None},
            "copy_date": "2026-12-08 22:19:30 UTC", "metadata_verified": True,
            "notes": [note],
        },
    )

    article = article2md.fetch_article(URL)
    _, markdown = article2md.to_md(article)

    assert article["notes"][2] == "Archive copy date: 2026-12-08 22:19:30 UTC."
    assert article["notes"][3].startswith("Link and image URLs")
    assert article["notes"][4:] == [note]
    assert f"\n- {note}" in markdown


@pytest.mark.parametrize("result, expected", [
    ({"notes": ["A line."]}, ["A line."]),
    ({}, []),
    ({"notes": None}, []),
    ({"notes": "A line."}, []),
    ({"notes": ["A line.", 2]}, []),
], ids=["lines", "none-given", "null", "not-a-list", "not-all-words"])
def test_only_a_list_of_lines_from_the_extractor_reaches_the_notes(result, expected):
    assert article2md._extraction_notes(result) == expected
