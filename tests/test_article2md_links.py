"""A link in a saved copy is given its destination, not the archive's redirect.

archive.is sends every link in a copy through its own redirect,
https://archive.is/o/<the copy's code>/<destination>. In the redirect's
address it keeps "https://", leaves "http://" out and writes a "#" as "%23".
Every page here is made up; the forms are those of two real copies.
"""

import socket

import pytest

import article2md_extract

URL = "https://news.example.com/2026/a-story"
COPY = "https://archive.is/20261129202200/https://news.example.com/2026/a-story"
TEXT = (
    "The {nth} paragraph of a made-up story has enough words in it that an "
    "extractor which looks for prose takes it for article text, and it links to "
    "{link} in the middle of a sentence so the link stays in the text."
)


@pytest.fixture(autouse=True)
def forbid_test_network(monkeypatch):
    def blocked(*args, **kwargs):
        raise AssertionError("article tests must not make network calls")

    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)


@pytest.mark.parametrize("href, destination", [
    ("https://archive.is/o/AbCd1/https://www.example.org/report.html",
     "https://www.example.org/report.html"),
    ("https://archive.is/o/AbCd1/matchmaker.example/",
     "http://matchmaker.example/"),
    ("https://archive.is/o/AbCd1/www.example.org:8080/a/b?c=d",
     "http://www.example.org:8080/a/b?c=d"),
    ("https://archive.is/o/AbCd1/https://www.example.org/reel/X1/?share=Ab1==",
     "https://www.example.org/reel/X1/?share=Ab1=="),
    ("https://archive.is/o/AbCd1/https://www.example.org/contact%23data/",
     "https://www.example.org/contact#data/"),
    ("https://archive.ph/o/AbCd1/https://www.example.org/",
     "https://www.example.org/"),
    ("https://archive.today/o/AbCd1/http://www.example.org/",
     "http://www.example.org/"),
    ("/o/AbCd1/https://www.example.org/relative",
     "https://www.example.org/relative"),
], ids=["https", "http-left-out", "port-and-query", "query", "fragment",
        "archive.ph", "archive.today", "relative"])
def test_the_destination_is_read_from_the_redirect(href, destination):
    assert article2md_extract._link_destination(href, COPY) == destination


@pytest.mark.parametrize("href", [
    "https://www.example.org/o/AbCd1/https://elsewhere.example/",
    "https://archive.is/AbCd1#comments",
    "https://archive.is/20261129202200/https://news.example.com/2026/a-story",
    "https://archive.is/o/AbCd1/mailto:someone@example.org",
    "https://archive.is/o/AbCd1/",
    "https://archive.is/o/AbCd1/not a host",
    "#comments",
    "javascript:void(0)",
    "",
    None,
], ids=["other-host", "the-copy-itself", "another-copy", "not-a-web-address",
        "no-destination", "not-a-host", "fragment-only", "script", "empty",
        "missing"])
def test_other_links_are_left_as_they_are(href):
    assert article2md_extract._link_destination(href, COPY) is None


def _body(*links):
    paragraphs = "".join(
        f'<p>{TEXT.format(nth=nth, link=f"<a href={href!r}>{words}</a>")}</p>'
        for nth, (href, words) in zip(("first", "second", "third"), links)
    )
    page = (
        '<!doctype html><html><head><meta charset="utf-8"><title>A Story</title>'
        "</head><body><article><h1>A Story</h1>"
        '<figure><img src="/AbCd1/0123456789abcdef0123456789abcdef01234567.webp" '
        'alt="A made-up picture of a harbour at dawn"></figure>'
        f"{paragraphs}</article></body></html>"
    ).encode("utf-8")
    result = article2md_extract._extract(page, COPY, URL, "text/html; charset=utf-8")
    assert result["status"] == "ok"
    return result["body"]


def test_links_in_the_text_go_to_their_destinations():
    body = _body(
        ("https://archive.is/o/AbCd1/https://www.example.org/report.html",
         "a report"),
        ("https://archive.is/o/AbCd1/matchmaker.example/", "a matchmaker"),
        ("https://archive.is/o/AbCd1/https://www.example.org/faq%23fees/",
         "the fees"),
    )

    assert "[a report](https://www.example.org/report.html)" in body
    assert "[a matchmaker](http://matchmaker.example/)" in body
    assert "[the fees](https://www.example.org/faq#fees/)" in body
    assert "/o/" not in body


def test_the_copy_s_pictures_keep_the_archive_s_address():
    body = _body(("https://archive.is/o/AbCd1/https://www.example.org/", "a site"))

    assert (
        "[image: A made-up picture of a harbour at dawn]"
        "(https://archive.is/AbCd1/0123456789abcdef0123456789abcdef01234567.webp)"
    ) in body


def test_a_link_that_does_not_go_through_the_redirect_is_unchanged():
    body = _body(
        ("https://www.example.org/plain", "a plain link"),
        ("https://archive.is/o/AbCd1/mailto:someone@example.org", "a mailbox"),
    )

    assert "[a plain link](https://www.example.org/plain)" in body
    assert "[a mailbox](https://archive.is/o/AbCd1/mailto:someone@example.org)" in body
