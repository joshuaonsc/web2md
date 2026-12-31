"""Read one dated NYT article from the Mac owner's regular Chrome, by opt-in."""

from email.parser import BytesHeaderParser
from pathlib import Path
import quopri
import re
import signal
import subprocess
import sys
import tempfile
import time

from article2md import Article2MdError, _nyt_chrome_url, _same_nyt_page, validate_url
from article2md_limits import MAX_ARCHIVE_HTML_BYTES
from article2md_nyt import main


# The address and destination are arguments, never AppleScript source. Look up
# only our own window and tab. Leave it open if the user went elsewhere.
_CHROME = r"""
on sameStory(storyURL, expected)
    considering case
        repeat with separator in {"#", "?"}
            set pos to offset of (contents of separator) in storyURL
            if pos > 1 then set storyURL to text 1 thru (pos - 1) of storyURL
        end repeat
        return storyURL is expected
    end considering
end sameStory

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
        set expected to item 4 of argv
        set story to tab id tabID of window id winID
        if action is "close" then
            if my sameStory(URL of story, expected) then close story
            return "closed"
        end if
        repeat 80 times
            delay 0.25
            if not (loading of story) and my sameStory(URL of story, expected) then exit repeat
        end repeat
        delay 3
        if not my sameStory(URL of story, expected) then return "changed"
        if loading of story then return "timeout"
        save story in destination as "single file"
        return "saving"
    end tell
end run
"""


def _chrome(action, *args):
    try:
        result = subprocess.run(
            ["/usr/bin/osascript", "-", action, *args], input=_CHROME,
            capture_output=True, text=True, check=False, timeout=35 if action == "save" else 15,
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
        raise Article2MdError("Google Chrome could not access the NYT tab", kind="internal")
    return result.stdout.strip()


def _save(address, path):
    ids = _chrome("open", address)
    if not re.fullmatch(r"[0-9]+ [0-9]+", ids):
        raise Article2MdError("Google Chrome did not identify the new tab", kind="internal")
    tab = (*ids.split(), address.partition("?")[0])
    try:
        outcome = _chrome("save", *tab, str(path))
        if outcome == "changed":
            raise Article2MdError("The Chrome tab left the requested NYT article", kind="unreadable")
        if outcome == "timeout":
            raise Article2MdError("Chrome did not finish loading the NYT article", kind="timeout")
        if outcome != "saving":
            raise Article2MdError("Google Chrome could not save the NYT article", kind="internal")
        # Save is asynchronous. Chrome renames the completed download, but on
        # some versions the destination can appear while it is still growing.
        previous = 0
        for _ in range(80):
            time.sleep(0.25)
            size = path.stat().st_size if path.exists() else 0
            if size and size == previous:
                return
            previous = size
        raise Article2MdError("Chrome did not finish saving the NYT article", kind="timeout")
    finally:
        try:
            _chrome("close", *tab)
        except Article2MdError:
            pass  # The tab or window may have been closed already.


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


def _read_snapshot(stream, address):
    """Verify both addresses and decode only the first HTML part, never the assets."""
    container = _headers(stream)
    boundary = container.get_boundary()
    if not boundary or container.get_content_type() != "multipart/related":
        raise ValueError("missing MHTML boundary")
    marker = b"--" + boundary.encode("ascii")
    line = stream.readline(1024)
    if line in (b"\r\n", b"\n"):
        line = stream.readline(1024)
    if line.rstrip() != marker:
        raise ValueError("missing first part")
    part = _headers(stream)
    source = part.get("Content-Location")
    if (source not in (address, address.partition("?")[0])
            or container.get_all("Snapshot-Content-Location") != [source]
            or part.get_all("Content-Location") != [source]):
        raise Article2MdError("Chrome saved a different page from the NYT article", kind="unreadable")
    if (part.get_content_type() != "text/html"
            or part.get("Content-Transfer-Encoding", "").lower() != "quoted-printable"):
        raise ValueError("unexpected Chrome document type")
    raw = bytearray()
    while len(raw) <= MAX_ARCHIVE_HTML_BYTES * 4:
        line = stream.readline(65536)
        if not line:
            raise ValueError("incomplete MHTML")
        if line.startswith(b"--") and line.rstrip() in (marker, marker + b"--"):
            data = quopri.decodestring(raw)
            if len(data) <= MAX_ARCHIVE_HTML_BYTES:
                return source, data
            break
        raw.extend(line)
    raise Article2MdError("Chrome saved an article too large to read", kind="unreadable")


_HIDDEN_STYLE = re.compile(
    r"(?:^|;)\s*(?:display\s*:\s*none|visibility\s*:\s*hidden)\s*(?:!\s*important\s*)?(?:;|$)",
    re.IGNORECASE,
)


def _article_html(data, address):
    """Return just the identified article and public metadata from a private session."""
    try:
        from lxml import etree, html
    except ImportError as exc:
        raise Article2MdError("Chrome article extraction requires lxml", kind="internal") from exc
    try:
        page = html.document_fromstring(data, parser=html.HTMLParser(encoding="utf-8", no_network=True))
    except etree.LxmlError as exc:
        raise Article2MdError("Chrome saved unreadable article HTML", kind="unreadable") from exc

    if page.xpath('//iframe[contains(@src,".captcha-delivery.com/")]'
                  ' | //script[contains(@src,".captcha-delivery.com/")]'):
        raise Article2MdError("NYT returned a publisher verification page", kind="refused")
    if page.xpath('//input[@type="password"] | //*[@id="gateway-content"]'):
        raise Article2MdError("NYT returned a sign-in or subscription page", kind="refused")
    # Chrome can omit scripts (including paid-access JSON-LD) when saving.
    # Check for the truncator even if the marker itself is hidden.
    if page.xpath('//article//section[@name="articleBody"]'
                  '//*[starts-with(@data-testid,"optimistic-truncator-")]'):
        raise Article2MdError("Chrome displayed only a possible NYT article preview", kind="unreadable")
    for node in page.xpath('//body//*[@hidden or @aria-hidden="true" or @inert or @contenteditable]'
                           ' | //script | //style | //noscript | //iframe | //form | //nav | //button'
                           ' | //input | //template | //textarea | //select | //aside | //dialog'
                           ' | //body//meta | //*[starts-with(@data-testid,"Dropzone-")'
                           ' or starts-with(@data-testid,"RelatedLinksBlock-")]'):
        node.drop_tree()
    for node in page.xpath('//body//*[@style]'):
        if _HIDDEN_STYLE.search(node.get("style")):
            node.drop_tree()
    bodies = page.xpath('//main//article//section[@name="articleBody"]')
    if not bodies:
        text = " ".join(page.text_content().split()).lower()
        if any(phrase in text for phrase in (
            "please enable js and disable any ad blocker", "verify you are human",
            "are you a robot", "complete the captcha", "access denied",
        )):
            raise Article2MdError("NYT returned a publisher verification page", kind="refused")
        raise Article2MdError("Chrome did not display a NYT article body", kind="unreadable")
    if len(bodies) != 1:
        raise Article2MdError("Chrome displayed more than one NYT article body", kind="unreadable")
    body = bodies[0]
    article = next(body.iterancestors("article"))
    headings = article.xpath(".//h1[normalize-space()]")
    links = page.xpath('/html/head/link[@rel="canonical"]/@href')
    if (len(links) != 1 or not links[0].startswith("https://")
            or not _same_nyt_page(links[0], address) or len(headings) != 1):
        raise Article2MdError("Chrome did not identify the requested NYT article", kind="unreadable")
    paragraphs = body.xpath('.//p[normalize-space() and not(ancestor::figure)]')
    if not paragraphs:
        raise Article2MdError("Chrome displayed no NYT article text", kind="unreadable")
    if len(paragraphs) <= 2 and sum(len(p.text_content().split()) for p in paragraphs) <= 100:
        raise Article2MdError("Chrome displayed only a possible NYT article preview", kind="unreadable")

    root = html.fromstring("<html><head></head><body><main><article></article></main></body></html>")
    head, story = root.find("head"), root.find("body/main/article")
    # Chrome omits the JSON-LD. On the Times page the printed name is in
    # "byl", while "article:author" can be a link to a reporter's profile.
    bylines = page.xpath('/html/head/meta[@name="byl"]/@content')
    if len(bylines) == 1 and not page.xpath('/html/head/meta[@name="author"]'):
        byline = " ".join(bylines[0].split())
        if byline.startswith("By ") and len(byline) <= 300:
            head.append(html.Element("meta", name="author", content=byline[3:]))
    for node in page.xpath('/html/head/title | /html/head/link[@rel="canonical"] | /html/head/meta'):
        key = node.get("name") or node.get("property") or ""
        if node.tag != "meta" or key in {
            "author", "description", "article:published_time",
            "og:title", "og:description", "og:url", "og:site_name",
        }:
            node.tail = None
            head.append(node)
    lead = article.xpath('./header//p[@id="article-summary"] | ./header//figure')
    for node in [headings[0], *lead, body]:
        node.tail = None
        story.append(node)
    # The extractor needs link, picture and structural attributes, never
    # handler code or arbitrary data attributes from a signed-in page.
    etree.strip_tags(root, etree.Comment)
    for node in root.iter():
        for key in list(node.attrib):
            if key not in {"name", "content", "rel", "property", "href", "src", "srcset", "alt",
                           "data-src", "data-testid", "title", "class", "id", "datetime"}:
                del node.attrib[key]
    result = html.tostring(root, encoding="unicode")
    if len(result.encode("utf-8")) > MAX_ARCHIVE_HTML_BYTES:
        raise Article2MdError("Chrome saved an article too large to read", kind="unreadable")
    return result


def render(url):
    if sys.platform != "darwin":
        raise Article2MdError(
            "WEB2MD_NYT_BROWSER=chrome requires macOS and Google Chrome", kind="internal"
        )
    address = _nyt_chrome_url(url)
    validate_url(address)
    try:
        with tempfile.TemporaryDirectory(prefix="web2md-nyt-") as folder:
            path = Path(folder) / "article.mhtml"
            _save(address, path)
            with path.open("rb") as stream:
                source, data = _read_snapshot(stream, address)
        return {"url": source, "html": _article_html(data, source)}
    except (ValueError, OSError) as exc:
        raise Article2MdError("Could not read Chrome's NYT page", kind="unreadable") from exc


def _cancel(signum, frame):
    # Unwind tab and temporary-directory cleanup on ordinary parent cancellation.
    raise SystemExit(128 + signum)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, _cancel)
    main(render)
