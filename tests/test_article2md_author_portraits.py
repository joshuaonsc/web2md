"""A picture inside a link marked as the author's is left out.

A byline can show the author's portrait inside a link to the author's page,
marked rel="author". The picture says nothing about the article. Every page
here is made up; the byline is laid out as in a real copy.
"""

import socket

import pytest
from lxml import html as lxml_html

import article2md_extract

URL = "https://news.example.com/2026/a-story"
COPY = "https://archive.is/20261129202200/https://news.example.com/2026/a-story"
AUTHOR_PAGE = "https://archive.is/o/AbCd1/https://news.example.com/staff/jane-doe/"
PORTRAIT = "/AbCd1/0123456789abcdef0123456789abcdef01234567.webp"
PORTRAIT_ADDRESS = "https://archive.is" + PORTRAIT
LEAD = "/AbCd1/89abcdef0123456789abcdef0123456789abcdef.webp"
NAME_LINK = (
    f'<a href="{AUTHOR_PAGE}" rel="author" target="_blank"><span>Jane Doe</span></a>'
)


@pytest.fixture(autouse=True)
def forbid_test_network(monkeypatch):
    def blocked(*args, **kwargs):
        raise AssertionError("article tests must not make network calls")

    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)


def _portrait_link(rel="author"):
    rel = "" if rel is None else f' rel="{rel}"'
    return (
        f'<a href="{AUTHOR_PAGE}"{rel} target="_blank">\n'
        '                    <img currentsourceurl="https://images.example.com/jane-doe.jpg" '
        f'alt="Portrait of Jane Doe" loading="lazy" src="{PORTRAIT}">\n'
        "                  </a>"
    )


def _result(portrait=None, name=NAME_LINK, after=""):
    portrait = _portrait_link() if portrait is None else portrait
    page = (
        '<!doctype html><html><head><meta charset="utf-8"><title>A Story</title>'
        "</head><body><article><header><div>\n          <h1>A Story</h1>\n"
        "            <h2>A made-up subheading that says what the story is about.</h2>\n"
        f"            <div>\n                <span>\n                  {portrait}\n"
        "                </span>\n            <span>\n            <div><span>By</span> "
        f"<span>\n        {name},\n"
        "          <span>a staff writer at A Made-Up Magazine</span>\n          \n"
        "      </span></div>\n\n              </span>\n          </div>\n        </div>"
        "</header>"
        f'<figure><img src="{LEAD}" alt=""><figcaption>Illustration: A. Person'
        "</figcaption></figure>"
        + "".join(
            f"<p>The {nth} paragraph of a made-up story has enough words in it that "
            "an extractor which looks for prose takes it for article text and keeps "
            "it.</p>"
            for nth in ("first", "second", "third")
        )
        + f"{after}</article></body></html>"
    ).encode("utf-8")
    result = article2md_extract._extract(page, COPY, URL, "text/html; charset=utf-8")
    assert result["status"] == "ok"
    return result


def test_the_author_s_portrait_is_left_out():
    body = _result()["body"]

    assert PORTRAIT_ADDRESS not in body
    assert "Portrait of Jane Doe" not in body
    assert "[Jane Doe](https://news.example.com/staff/jane-doe/)" in body
    assert "a staff writer at A Made-Up Magazine" in body
    assert f"[image](https://archive.is{LEAD})" in body


def test_without_the_rule_the_extractor_keeps_the_portrait(monkeypatch):
    # The page above would otherwise give the portrait, so the test before
    # this one shows the rule at work.
    monkeypatch.setattr(article2md_extract, "_drop_author_portraits", lambda tree: None)

    body = _result()["body"]

    assert f"[image: Portrait of Jane Doe]({PORTRAIT_ADDRESS})" in body


@pytest.mark.parametrize("rel", ["Author", "author noopener", " noopener  AUTHOR "])
def test_rel_is_read_as_a_list_of_words_in_any_case(rel):
    assert PORTRAIT_ADDRESS not in _result(portrait=_portrait_link(rel))["body"]


@pytest.mark.parametrize("rel", [None, "noopener noreferrer", "bookmark", "authors"])
def test_a_picture_in_any_other_link_stays(rel):
    body = _result(portrait=_portrait_link(rel))["body"]

    assert f"[image: Portrait of Jane Doe]({PORTRAIT_ADDRESS})" in body


def test_the_name_in_the_same_link_stays():
    body = _result(
        portrait="",
        name=(
            f'<a href="{AUTHOR_PAGE}" rel="author"><img alt="Portrait of Jane Doe" '
            f'src="{PORTRAIT}"> Jane Doe</a>'
        ),
    )["body"]

    assert PORTRAIT_ADDRESS not in body
    assert "[Jane Doe](https://news.example.com/staff/jane-doe/)" in body


@pytest.mark.parametrize("byline", [
    '<div><span>{portrait}</span><span>By {name}</span></div>',
    "<p>{portrait}By {name}, a staff writer</p>",
], ids=["spans", "paragraph"])
def test_a_link_left_empty_takes_no_words_with_it(byline):
    # Were the emptied link kept, the extractor would write the words after it
    # as that link's: "[By](address)".
    page = (
        '<!doctype html><html><head><meta charset="utf-8"><title>A Story</title>'
        "</head><body><article><header><h1>A Story</h1>"
        + byline.format(
            portrait=(
                f'<a rel="author" href="{AUTHOR_PAGE}"><img src="{PORTRAIT}" '
                'alt="Portrait of Jane Doe"></a>'
            ),
            name=f'<a rel="author" href="{AUTHOR_PAGE}">Jane Doe</a>',
        )
        + "</header>"
        + "".join(
            f"<p>The {nth} paragraph of a made-up story has enough words in it that "
            "an extractor which looks for prose takes it for article text and keeps "
            "it.</p>"
            for nth in ("first", "second", "third")
        )
        + "</article></body></html>"
    ).encode("utf-8")

    body = article2md_extract._extract(page, COPY, URL, "text/html; charset=utf-8")["body"]

    assert "By [Jane Doe](https://news.example.com/staff/jane-doe/)" in body
    assert body.count("](https://news.example.com/staff/jane-doe/)") == 1


def test_a_captioned_portrait_is_not_named_among_the_pictures_left_out():
    # The portrait is taken out before the pictures are numbered, so it is never
    # counted as a picture that the text lost.
    result = _result(
        portrait="",
        after=(
            f'<figure><a rel="author" href="{AUTHOR_PAGE}"><img alt="Jane Doe" '
            f'src="{PORTRAIT}"></a><figcaption>Jane Doe writes about made-up '
            "places for A Made-Up Magazine.</figcaption></figure>"
        ),
    )

    assert PORTRAIT_ADDRESS not in result["body"]
    assert result["notes"] == []


def test_an_emptied_link_goes_and_the_words_after_it_stay():
    tree = lxml_html.fromstring(
        '<div><span>By</span> <a rel="author" href="/staff/jane-doe/"><picture>'
        '<source srcset="/jane-doe.webp"><img src="/jane-doe.jpg"></picture></a>'
        ' Jane Doe, a staff writer</div>'
    )

    article2md_extract._drop_author_portraits(tree)

    assert tree.find(".//a") is None
    assert tree.find(".//img") is None
    assert tree.find(".//source") is None
    assert " ".join(tree.text_content().split()) == "By Jane Doe, a staff writer"


def test_an_author_link_without_a_picture_is_left_as_it_is():
    tree = lxml_html.fromstring(
        '<div>By <a rel="author" href="/staff/jane-doe/"></a> Jane Doe</div>'
    )

    article2md_extract._drop_author_portraits(tree)

    assert tree.find(".//a") is not None
