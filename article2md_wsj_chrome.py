"""Read a single WSJ article in the Mac owner's regular Chrome, by explicit opt-in.

Chrome's Save Page command captures rendered HTML without remote debugging,
JavaScript from Apple Events, or reading the browser's profile on disk.
"""

from email.parser import BytesHeaderParser
from pathlib import Path
import quopri
import re
import signal
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit

from article2md import Article2MdError, _same_wsj_page, _wsj_chrome_url, validate_url
from article2md_limits import MAX_ARCHIVE_HTML_BYTES
from article2md_wsj import _is_preview, main


# All variable data is passed as arguments. Only touch the tab we created.
# Chrome may redirect /articles/ to a section URL with the same full slug.
# Check the saved address and canonical link again before returning any text.
_SAVE = r"""
on matchesArticle(address, suffix)
    considering case
        if address does not start with "https://www.wsj.com/" then return false
        set pos to offset of "?" in address
        if pos > 0 then set address to text 1 thru (pos - 1) of address
        return address ends with suffix or address ends with (suffix & "/")
    end considering
end matchesArticle

on run argv
    set action to item 1 of argv
    if action is not "open" and application "Google Chrome" is not running then return "changed"
    if action is "save" then set destination to POSIX file (item 5 of argv)
    tell application "Google Chrome"
        if action is "open" then
            set win to make new window
            set story to active tab of win
            set ids to (id of win as text) & " " & (id of story as text)
            set URL of story to item 2 of argv
            return ids
        end if
        set winID to item 2 of argv as integer
        set tabID to item 3 of argv as integer
        set suffix to item 4 of argv
        set story to tab id tabID of window id winID
        if action is "close" then
            if my matchesArticle(URL of story, suffix) then close story
            return "closed"
        end if
        repeat 60 times
            delay 0.25
            if not (loading of story) and my matchesArticle(URL of story, suffix) then exit repeat
        end repeat
        -- Allow the article scripts to replace the initial preview.
        delay 3
        if not my matchesArticle(URL of story, suffix) then return "changed"
        save story in destination as "single file"
        set previousSize to 0
        repeat 80 times
            delay 0.25
            try
                set currentSize to size of (info for destination)
                if currentSize > 0 and currentSize = previousSize then return "saved"
                set previousSize to currentSize
            end try
        end repeat
        return "timeout"
    end tell
end run
"""


def _chrome(action, *args):
    try:
        result = subprocess.run(
            ["/usr/bin/osascript", "-", action, *args],
            input=_SAVE, capture_output=True, text=True,
            timeout=45 if action == "save" else 15, check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise Article2MdError("Timed out waiting for Google Chrome", kind="timeout") from exc
    except OSError as exc:
        raise Article2MdError("Could not start macOS browser integration", kind="internal") from exc
    if "-1743" in result.stderr:
        raise Article2MdError(
            "Allow the server's launcher to control Google Chrome in macOS Privacy & Security, "
            "under Automation", kind="internal",
        )
    if result.returncode:
        raise Article2MdError("Google Chrome could not access the WSJ tab", kind="internal")
    return result.stdout.strip()


def _save(address, path):
    ids = _chrome("open", address)
    if not re.fullmatch(r"[0-9]+ [0-9]+", ids):
        raise Article2MdError("Google Chrome did not identify the new tab", kind="internal")
    suffix = "/" + urlsplit(address).path.rstrip("/").rsplit("/", 1)[-1]
    tab = (*ids.split(), suffix)
    try:
        outcome = _chrome("save", *tab, str(path))
        if outcome == "changed":
            raise Article2MdError("The Chrome tab left the requested WSJ article", kind="unreadable")
        if outcome == "timeout":
            raise Article2MdError("Google Chrome did not finish saving the article", kind="timeout")
        if outcome != "saved":
            raise Article2MdError("Google Chrome could not save the WSJ article", kind="internal")
    finally:
        try:
            _chrome("close", *tab)
        except Article2MdError:
            # The user may have closed the tab or quit Chrome in the meantime.
            pass


def _headers(stream):
    raw = bytearray()
    while len(raw) < 16384:
        line = stream.readline(16384)
        if line in (b"\r\n", b"\n"):
            return BytesHeaderParser().parsebytes(bytes(raw))
        if not line:
            break
        raw.extend(line)
    raise ValueError("invalid MHTML headers")


def _matches(url, address):
    try:
        return (isinstance(url, str) and url.startswith("https://")
                and _same_wsj_page(_wsj_chrome_url(url), address))
    except Article2MdError:
        return False


def _read_snapshot(stream, address):
    """Only decode Chrome's first HTML part. Ignore subordinate frames and assets."""
    container = _headers(stream)
    boundary = container.get_boundary()
    if not boundary or container.get_content_type() != "multipart/related":
        raise ValueError("missing MHTML boundary")
    marker = b"--" + boundary.encode("ascii")
    line = stream.readline(1024)
    if line in (b"\r\n", b"\n"):  # Blink includes an empty MIME preamble.
        line = stream.readline(1024)
    if line.rstrip() != marker:
        raise ValueError("missing first part")
    part = _headers(stream)
    source = part.get("Content-Location")
    if (not _matches(source, address) or source != container.get("Snapshot-Content-Location")
            or not source.startswith("https://www.wsj.com/")):
        raise Article2MdError("Chrome saved a different page from the WSJ article", kind="unreadable")
    if (part.get_content_type() != "text/html"
            or part.get("Content-Transfer-Encoding", "").lower() != "quoted-printable"):
        raise ValueError("unexpected Chrome document type")
    raw = bytearray()
    while len(raw) <= MAX_ARCHIVE_HTML_BYTES * 4:
        line = stream.readline(65536)
        if not line:
            raise ValueError("incomplete MHTML")
        if line.startswith(b"--") and line.rstrip() in (marker, marker + b"--"):
            html = quopri.decodestring(raw)
            if len(html) <= MAX_ARCHIVE_HTML_BYTES:
                return source, html
            break
        raw.extend(line)
    raise Article2MdError("Chrome saved an article too large to read", kind="unreadable")


def _article_html(data, address):
    """Keep only the identified story and its public metadata from a personal session."""
    try:
        from lxml import etree, html
    except ImportError as exc:
        raise Article2MdError("Chrome article extraction requires lxml", kind="internal") from exc
    try:
        page = html.document_fromstring(data, parser=html.HTMLParser(no_network=True))
    except etree.LxmlError as exc:
        raise Article2MdError("Chrome saved unreadable article HTML", kind="unreadable") from exc
    check = page.xpath('boolean(//iframe[contains(@src,".captcha-delivery.com/")])')
    login = page.xpath('boolean(//input[@type="password"])')
    for node in page.xpath('//body//*[@hidden or @aria-hidden="true"] | //script | //style'
                           ' | //noscript | //iframe | //form | //nav | //button | //input'
                           ' | //template | //textarea | //select'):
        node.drop_tree()
    articles = page.xpath('//main//article[.//p[@data-type="paragraph"]]')
    if not articles:
        text = " ".join(page.text_content().split()).lower()
        if len(text) < 1500 and (check or any(phrase in text for phrase in (
            "please enable js and disable any ad blocker", "verify you are human",
            "are you a robot", "complete the captcha",
        ))):
            raise Article2MdError("WSJ returned a publisher verification page", kind="refused")
        if login:
            raise Article2MdError("WSJ returned a sign-in page", kind="refused")
        raise Article2MdError("Chrome did not display a WSJ article body", kind="unreadable")
    if len(articles) != 1:
        raise Article2MdError("Chrome displayed more than one WSJ article body", kind="unreadable")
    article = articles[0]
    links = page.xpath('/html/head/link[@rel="canonical"]/@href')
    headings = page.xpath("//main//h1")
    if len(links) != 1 or not _matches(links[0], address) or len(headings) != 1:
        raise Article2MdError("Chrome did not identify the requested WSJ article", kind="unreadable")
    # WSJ sets the headline and subheading above the article on these pages.
    # Bring over only the labelled subheading, never its surrounding panels.
    deks = page.xpath('//main//h2[not(ancestor::article) and contains(@class,"NormalDek")]')
    # Apply the same exclusions as the isolated reader, while retaining any
    # container holding an actual paragraph of the story.
    for node in article.xpath(
        './/*[@data-testid="author-module-wrapper" or @data-testid="author-module-bio"'
        ' or @data-testid="timestamp-text" or contains(@class, "series-nav__inset-container")]'
        ' | .//p[contains(@class,"PrintheadlineBlurb") or starts-with(normalize-space(.), "Copyright ©")]'
    ):
        if not node.xpath('descendant-or-self::p[@data-type="paragraph"]'):
            node.drop_tree()
    paragraphs = [p.text_content().strip() for p in article.xpath('.//p[@data-type="paragraph"]')]
    words = sum(len(p.split()) for p in paragraphs)
    count = page.xpath(
        'string(//meta[@name="article:word_count" or @property="article:word_count"]/@content)'
    )
    if not words or _is_preview({
        "declared": int(count) if re.fullmatch("[0-9]{1,8}", count) else None,
        "dataUrl": links[0], "words": words, "paragraphs": sum(bool(p) for p in paragraphs),
        "paid": page.xpath('string(//meta[@name="article.access"]/@content)').lower() == "paid",
    }, address):
        raise Article2MdError("Chrome displayed only a possible WSJ article preview", kind="unreadable")

    root = html.fromstring("<html><head></head><body><main></main></body></html>")
    head, main_element = root.find("head"), root.find("body/main")
    for node in page.xpath('/html/head/title | /html/head/link[@rel="canonical"] | /html/head/meta'):
        key = node.get("name") or node.get("property") or ""
        if node.tag != "meta" or key in {
            "author", "description", "article.access", "article:published_time",
            "article:author", "og:title", "og:description", "og:url", "og:site_name",
        }:
            node.tail = None
            head.append(node)
    if article not in headings[0].iterancestors():
        header = html.Element("header")
        for node in headings + (deks if len(deks) == 1 else []):
            node.tail = None
            header.append(node)
        article.insert(0, header)
    article.tail = None
    main_element.append(article)
    result = html.tostring(root, encoding="unicode")
    if len(result.encode("utf-8")) > MAX_ARCHIVE_HTML_BYTES:
        raise Article2MdError("Chrome saved an article too large to read", kind="unreadable")
    return result


def render(url):
    if sys.platform != "darwin":
        raise Article2MdError(
            "WEB2MD_WSJ_BROWSER=chrome requires macOS and Google Chrome", kind="internal"
        )
    address = _wsj_chrome_url(url)
    validate_url(address)
    try:
        with tempfile.TemporaryDirectory(prefix="web2md-wsj-") as folder:
            path = Path(folder) / "article.mhtml"
            _save(address, path)
            with path.open("rb") as stream:
                source, data = _read_snapshot(stream, address)
        return {"url": source, "html": _article_html(data, source)}
    except (ValueError, OSError) as exc:
        raise Article2MdError("Could not read Chrome's WSJ page", kind="unreadable") from exc


def _cancel(signum, frame):
    # The parent sends SIGTERM on cancellation. Unwind the private directory
    # and the tab's finally block before exiting the worker.
    raise SystemExit(128 + signum)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, _cancel)
    main(render)
