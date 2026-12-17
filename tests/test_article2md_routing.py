"""Offline tests for selecting exactly one article source by publication."""

import socket
import sys

import pytest

import article2md as article
from test_article2md import _app_with_article_tool, _session

FT = "https://www.ft.com/content/12345678-90ab-4cde-8f01-234567890abc"
WSJ = "https://www.wsj.com/business/example-story-ab123456"
POST = "https://www.washingtonpost.com/business/2026/12/17/example-story/"
OTHER = "https://news.example.com/business/example-story"
TIMES = "https://www.nytimes.com/2026/12/17/business/example-story.html"
METADATA = {"title": "A story", "author": "Jane Sample", "site": "Example", "published": "2026-12-17"}


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def denied(*args, **kwargs):
        raise AssertionError("source-selection tests must not access the network")

    monkeypatch.setattr(socket.socket, "connect", denied)
    monkeypatch.setattr(socket.socket, "connect_ex", denied)
    monkeypatch.setattr(socket, "getaddrinfo", denied)
    monkeypatch.setattr(article, "validate_url", lambda *args, **kwargs: None)


@pytest.mark.parametrize("url, expected", [
    (FT, "ft_app"),
    (FT.replace("www.ft.com", "app.ft.com") + "?sharing=1", "ft_app"),
    (WSJ, "wsj_referrer"),
    (WSJ.replace("www.wsj.com", "wsj.com"), "wsj_referrer"),
    (OTHER, "archive.is"),
    (TIMES, "archive.is"),
    ("https://www.ft.com/markets", "archive.is"),
    ("https://www.wsj.com/", "archive.is"),
    ("https://www.wsj.com.evil.example/business/story", "archive.is"),
    ("https://user@www.wsj.com/business/story", "archive.is"),
    ("https://www.wsj.com:8443/business/story", "archive.is"),
    ("file://www.wsj.com/business/story", "archive.is"),
    (WSJ + "\n/fake", "archive.is"),
])
def test_omitted_vault_selects_one_applicable_source(url, expected):
    assert article._select_vault(url, None, "newest") == expected


def test_post_is_selected_only_when_its_source_is_installed():
    expected = "wapo_crawler" if "wapo_crawler" in article.SUPPORTED_VAULTS else "archive.is"
    assert article._select_vault(POST, None, "newest") == expected


def test_post_is_selected_when_its_source_becomes_available(monkeypatch):
    monkeypatch.setattr(article, "SUPPORTED_VAULTS", (*article.SUPPORTED_VAULTS, "wapo_crawler"))
    assert article._select_vault(POST, None, "newest") == "wapo_crawler"
    assert article._select_vault(POST.replace("www.washingtonpost.com", "washingtonpost.com"),
                                 None, "newest") == "wapo_crawler"


@pytest.mark.parametrize("url", [FT, WSJ, POST, OTHER])
def test_explicit_archive_override_and_archive_copy_request_win(url):
    assert article._select_vault(url, "archive.is", "newest") == "archive.is"
    assert article._select_vault(url, None, "latest_readable") == "archive.is"
    assert article._select_vault(url, None, "20261217120000") == "archive.is"


def test_explicit_incompatible_source_is_still_validated():
    assert article._select_vault(FT, "wsj_referrer", "newest") == "wsj_referrer"
    with pytest.raises(article.Article2MdError, match="unsupported vault"):
        article._select_vault(FT, "unknown", "newest")
    with pytest.raises(article.Article2MdError, match="snapshot selection is only available"):
        article.fetch_article(FT, vault="ft_app", snapshot="latest_readable")


@pytest.mark.parametrize("url, expected", [
    (FT, "ft_app"), (WSJ, "wsj_referrer"), (OTHER, "archive.is"),
    (POST, "wapo_crawler" if "wapo_crawler" in article.SUPPORTED_VAULTS else "archive.is"),
])
def test_fetch_uses_only_the_selected_source(monkeypatch, url, expected):
    calls = []

    def result(source, requested):
        calls.append(source)
        return "The article text.", METADATA, requested, [f"Vault used: {source}."]

    monkeypatch.setattr(article, "_read_ft_app", lambda url, app, cancel: result("ft_app", app))
    monkeypatch.setattr(article, "_read_wsj", lambda url, cancel: result("wsj_referrer", url))
    monkeypatch.setattr(article, "_read_wapo", lambda url, cancel: result("wapo_crawler", url), raising=False)
    monkeypatch.setattr(article, "_read_archive", lambda url, cancel, snapshot: result("archive.is", url))
    fetched = article.fetch_article(url)
    assert calls == [expected]
    assert f"Vault used: {expected}." in fetched["notes"]


def test_failed_direct_source_does_not_automatically_try_archive(monkeypatch):
    def fail(*args):
        raise article.Article2MdError("publisher blocked the request")

    monkeypatch.setattr(article, "_read_wsj", fail)
    monkeypatch.setattr(article, "_read_archive", lambda *args: pytest.fail("archive was attempted"))
    with pytest.raises(article.Article2MdError, match="publisher blocked"):
        article.fetch_article(WSJ)


def test_mcp_omitted_vault_and_explicit_archive_override(monkeypatch):
    calls = []

    def ft(url, app, cancel):
        calls.append("ft_app")
        return "The article text.", METADATA, app, ["Vault used: ft_app."]

    def archive(url, cancel, snapshot):
        calls.append("archive.is")
        return "The archived text.", METADATA, url, ["Vault used: archive.is."]

    monkeypatch.setattr(article, "_read_ft_app", ft)
    monkeypatch.setattr(article, "_read_archive", archive)
    app = _app_with_article_tool()
    direct = _session(app, lambda client: client.call_tool("article_to_markdown", {"url": FT}))
    archived = _session(app, lambda client: client.call_tool(
        "article_to_markdown", {"url": FT, "vault": "archive.is"}
    ))
    assert not direct.isError and "Vault used: ft_app." in direct.content[0].text
    assert not archived.isError and "Vault used: archive.is." in archived.content[0].text
    assert calls == ["ft_app", "archive.is"]


def test_cli_distinguishes_an_omitted_source_from_explicit_archive(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["article2md.py", FT])
    assert article.parse_args().vault is None
    monkeypatch.setattr(sys, "argv", ["article2md.py", FT, "--vault", "archive.is"])
    assert article.parse_args().vault == "archive.is"
