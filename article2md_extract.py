"""Isolated Trafilatura worker for article2md.

This entry point intentionally imports no MCP server or application modules.
It receives a length-prefixed HTML document on stdin and returns one JSON
object on stdout.
"""

import codecs
import contextlib
import io
import json
import re
import sys
import warnings
from datetime import datetime
from email.message import Message
from urllib.parse import quote, urljoin, urlsplit
from article2md_limits import MAX_ARCHIVE_HTML_BYTES

_MAX_HEADER_BYTES = 16 * 1024
_SAMPLE_CHARS = 4096
_HTML_META_TAG_RE = re.compile(rb"<meta\b[^>]*>", re.IGNORECASE)
_HTML_CHARSET_RE = re.compile(
    rb"\bcharset\s*=\s*['\"]?\s*([a-z0-9._:-]+)", re.IGNORECASE
)
_HTML_META_ATTR_RE = re.compile(
    rb'''\s*([^\s=/>]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?'''
)
_XML_ENCODING_RE = re.compile(
    rb"^\s*<\?xml\b[^>]*?\bencoding\s*=\s*['\"]([^'\"]+)",
    re.IGNORECASE,
)
_ARCHIVE_HOSTS = {"archive.is", "archive.ph", "archive.today"}
# A copy's links go through the archive's own redirect:
# https://archive.is/o/<the copy's code>/<destination>.
_ARCHIVE_REDIRECT_RE = re.compile(
    r"^https?://[^/?#]+/o/[A-Za-z0-9]+/(.+)$", re.IGNORECASE | re.DOTALL
)
_HOST_NAME_RE = re.compile(
    r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+"
    r"(?=[:/?#]|$)",
    re.IGNORECASE,
)
# The wording of pages that ask a visitor to prove they are human, Cloudflare's
# among them. Lower case, and no phrase holds another.
_HUMAN_CHECK_PHRASES = (
    "verify you are human",
    "verifying you are human",
    "are you a robot",
    "checking your browser",
    "complete the captcha",
    "human verification",
    "complete the security check",
    "why do i have to complete a captcha",
    "completing the captcha proves you are a human",
    "what can i do to prevent this in the future",
    "checking if the site connection is secure",
    "needs to review the security of your connection",
    "enable javascript and cookies to continue",
    "ddos protection by cloudflare",
)
# The wording of Cloudflare's pages that say a visitor was blocked. Their
# title, "Attention Required! | Cloudflare", is also its check page's, so it
# counts for neither. Lower case, and no phrase holds another.
_BLOCK_PAGE_PHRASES = (
    "sorry, you have been blocked",
    "you are unable to access",
    "why have i been blocked?",
    "what can i do to resolve this?",
    "using a security service to protect itself",
    "used cloudflare to restrict access",
    "has banned you",
    "you are being rate limited",
)
# The wording of a page that is a bot check and nothing else, so that one
# phrase on a short page is enough. Lower case.
_BOT_CHECK_PHRASES = (
    "please enable js and disable any ad blocker",
)
# A picture's mark: an address on a host that cannot exist (RFC 2606).
_PICTURE_MARK = "https://picture.invalid/{}.jpg"
_PICTURE_MARK_RE = re.compile(
    r"!\[\]\(https://picture\.invalid/(\d+)\.jpg\)(?:[ \t]+$)?", re.MULTILINE
)
_PICTURE_MARK_ADDRESS_RE = re.compile(r"https://picture\.invalid/(\d+)\.jpg")
_PICTURE_FILE_RE = re.compile(
    r"\S\.(?:avif|bmp|gif|hei[cf]|jpe?g|png|webp)\b", re.IGNORECASE
)
_PLACEHOLDER_PICTURE_RE = re.compile(
    r"/(?:blank|dummy|spacer|placeholder|pixel|1x1|transparent)\.\w+$",
    re.IGNORECASE,
)
# Alt text that only says there is a picture, or names its file.
_PICTURE_WORDS = {
    "graphic", "illustration", "image", "img", "null", "photo", "photograph",
    "pic", "picture", "placeholder", "thumbnail", "undefined", "untitled",
}
_PICTURE_FILE_NAME_RE = re.compile(
    r"\S+\.(?:avif|bmp|gif|hei[cf]|jpe?g|png|svg|webp)", re.IGNORECASE
)
# A link or picture link in the extractor's Markdown. Its address may hold one
# pair of round brackets.
_MARKDOWN_LINK = r"!?\[(?:[^\[\]\\]|\\.)*\]\((?:[^()\s]|\([^()\s]*\))*\)"
_MARKDOWN_LINK_RE = re.compile(_MARKDOWN_LINK)
# A line with nothing but links on it, in a list or not.
_LINKS_ONLY_LINE_RE = re.compile(
    rf"^\s*(?:(?:[-*+]|\d+[.)])\s*)?(?:{_MARKDOWN_LINK}[\s|·•,/]*)*$"
)
# A <time> inside one of these, within the article, belongs to something else
# on the page: a sidebar, a menu, a picture, a quoted post or a story card.
_ELSEWHERE_TAGS = {"aside", "nav", "figure", "blockquote", "article"}
_UPDATE_LABEL_RE = re.compile(r"\b(?:updated|modified)\b", re.IGNORECASE)
# The heading of a list of links to other stories at the end of the text, as
# _comparable() gives it. One wording so far, from trial 12.
_RELATED_HEADINGS = {"related"}
# HTML's white space. A browser shows a run of it as one space, and a
# non-breaking space is no part of a run.
_WHITE_SPACE = " \t\n\r\f"
_WHITE_SPACE_RE = re.compile(rf"[{_WHITE_SPACE}]+")
_LINE_BREAK_RE = re.compile(r"[\n\r]")
# Text inside these is shown as it is written, or is not shown at all.
_SPACING_KEPT_TAGS = {
    "code", "listing", "plaintext", "pre", "script", "style", "textarea", "xmp",
}
_SPACING_KEPT_STYLES = {"pre", "pre-wrap", "pre-line", "break-spaces"}
_SPACING_COLLAPSED_STYLES = {"normal", "nowrap"}
# Tags that run on inside a line of text, unless their style says otherwise.
_INLINE_TAGS = {
    "a", "abbr", "acronym", "b", "bdi", "bdo", "big", "cite", "del", "dfn",
    "em", "font", "i", "ins", "mark", "q", "s", "small", "span", "strike",
    "strong", "sub", "sup", "time", "u", "var",
}
_SPACING_STYLE_RE = re.compile(
    r"(?:^|;)\s*(display|white-space)\s*:\s*([a-z-]+)", re.IGNORECASE
)
_MAX_DESCRIPTION_CHARS = 300
# Captioned pictures named in the Retrieval Notes as left out of the text.
_MAX_LEFT_OUT_LISTED = 5
_COMPARABLE_CHARACTERS = str.maketrans(
    {"‘": "'", "’": "'", "“": '"', "”": '"',
     "–": "-", "—": "-"}
)


def _page_signals(tree):
    """Collect wrapper signals from the same parsed tree passed to Trafilatura."""
    title = " ".join(" ".join(tree.xpath("//title//text()")).split())
    visible_text = tree.xpath(
        "//text()[not(ancestor::script) and not(ancestor::style) "
        "and not(ancestor::noscript)]"
    )
    sample = " ".join(" ".join(visible_text).split())[:_SAMPLE_CHARS]
    # A link's address is no part of a check's markup: any story's can hold
    # the word "challenge".
    challenge_markup = any(
        marker in " ".join(
            [str(element.tag)]
            + [
                f"{name} {value or ''}" for name, value in element.attrib.items()
                if not (element.tag == "a" and name == "href")
            ]
        ).lower()
        for element in tree.iter()
        for marker in ("captcha", "challenge", "cf-verify")
    )
    return title, sample, challenge_markup


def _plain(value):
    if value is None:
        return None
    if isinstance(value, (list, tuple)):
        value = ", ".join(str(part).strip() for part in value if str(part).strip())
    value = str(value).strip()
    return value or None


def _host(url):
    try:
        host = urlsplit(url or "").hostname
        if not host:
            return None
        return host.encode("idna").decode("ascii").lower().removeprefix("www.")
    except (UnicodeError, ValueError):
        return None


def _archive_error(title, sample, challenge_markup):
    """("human_check" or "error_page", message) when the page is no article.

    A human-check page is a short page, known by its wording: one phrase near
    the top of a page that carries a check's markup, two phrases anywhere, or
    one phrase that only a bot check uses. The last two are for a saved copy,
    which can itself be a check page whose markup is gone. A page saying the
    visitor was blocked has no markup to go by, so two of its phrases on a
    short page mark it. A page with an article's worth of text is never one:
    an article can quote the wording, and any link address can hold the word
    "challenge".
    """
    opening = f"{title} {sample[:1200]}".lower()
    whole = f"{title} {sample}".lower()
    short_page = len(sample) < _SAMPLE_CHARS
    if short_page and (
        (
            challenge_markup
            and any(phrase in opening for phrase in _HUMAN_CHECK_PHRASES)
        )
        or sum(phrase in whole for phrase in _HUMAN_CHECK_PHRASES) >= 2
        or any(phrase in whole for phrase in _BOT_CHECK_PHRASES)
    ):
        return "human_check", "archive.is returned a human-check page instead of an article copy"
    if short_page and sum(phrase in whole for phrase in _BLOCK_PAGE_PHRASES) >= 2:
        return (
            "error_page",
            "archive.is returned an error page instead of an article copy: "
            "a page saying access was blocked",
        )
    title_lower = title.lower()
    if title_lower in {"404 not found", "not found", "archive error", "error"}:
        return "error_page", f"archive.is returned an error page (title: {title})"
    return None, None


def _archive_timestamp(archived_url):
    try:
        parts = urlsplit(archived_url or "")
    except ValueError:
        return None
    if parts.scheme != "https" or _host(archived_url) not in _ARCHIVE_HOSTS:
        return None
    match = re.match(r"^/(\d{14})(?:/|$)", parts.path)
    return match.group(1) if match else None


def _archive_source_url(archived_url):
    """Read the original URL embedded in an archive.is snapshot address."""
    try:
        parts = urlsplit(archived_url or "")
    except ValueError:
        return None
    if parts.scheme != "https" or _host(archived_url) not in _ARCHIVE_HOSTS:
        return None
    match = re.match(
        r"^https?://[^/]+/\d{14}/(https?://.+)$",
        archived_url or "",
        re.IGNORECASE,
    )
    if not match:
        return None
    source_url = match.group(1)
    try:
        source_parts = urlsplit(source_url)
    except ValueError:
        return None
    return source_url if source_parts.hostname else None


def _link_destination(href, archived_url):
    """Where a link the archive sends through its redirect leads, or None.

    In the redirect's address the archive keeps "https://" and leaves
    "http://" out, so a destination without a scheme is an http one. It writes
    a "#" as "%23", so that what follows reaches the archive's server. None for
    any other link, and for a destination that is not a web address.
    """
    try:
        address = urljoin(archived_url or "", (href or "").strip())
    except ValueError:
        return None
    if _host(address) not in _ARCHIVE_HOSTS:
        return None
    match = _ARCHIVE_REDIRECT_RE.match(address)
    if not match:
        return None
    destination = match.group(1).replace("%23", "#", 1)
    if re.match(r"https?://[^/?#]", destination, re.IGNORECASE):
        return destination
    if _HOST_NAME_RE.match(destination):
        return "http://" + destination
    return None


def _unwrap_archive_links(tree, archived_url):
    """Give each link the archive sends through its redirect its destination."""
    for link in tree.iter("a"):
        destination = _link_destination(link.get("href"), archived_url)
        if destination:
            link.set("href", destination)


def _same_page(first_url, second_url):
    try:
        first, second = urlsplit(first_url), urlsplit(second_url)
        return (
            _host(first_url) == _host(second_url)
            and first.path.rstrip("/") == second.path.rstrip("/")
            and first.query == second.query
        )
    except ValueError:
        return False


def _copy_date(sample, archived_url=None):
    timestamp = _archive_timestamp(archived_url)
    if timestamp:
        # The 14 digits in a copy's address are its time of saving in UTC; the
        # copy's banner gives the same time, marked UTC.
        try:
            return datetime.strptime(timestamp, "%Y%m%d%H%M%S").strftime(
                "%Y-%m-%d %H:%M:%S UTC"
            )
        except ValueError:
            # An invalid archive timestamp is not a date. Do not substitute a
            # banner date when the address itself supplied timestamp digits.
            return None

    # Require the archive banner's saved-source wording so article publication
    # dates in the page body are not mistaken for the snapshot date.
    match = re.search(
        r"(?:saved|archived)\s+from\s+\S+\s+on\s+"
        r"(20\d{2}[-/.]\d{1,2}[-/.]\d{1,2}"
        r"(?:[ T]\d{1,2}:\d{2}(?::\d{2})?(?:\s*(?:UTC|GMT|Z))?)?)",
        sample,
        re.IGNORECASE,
    )
    if match:
        return match.group(1)

    # Newer archive banners may show only "archived 8 Dec 2026 22:19:30 UTC".
    match = re.search(
        r"\b(?:archived|saved)\s+(\d{1,2}\s+[A-Za-z]{3,9}\s+20\d{2}"
        r"\s+\d{1,2}:\d{2}:\d{2})(?:\s+(UTC|GMT|Z))?\b",
        sample,
        re.IGNORECASE,
    )
    if not match:
        return None
    try:
        date = datetime.strptime(match.group(1), "%d %b %Y %H:%M:%S")
    except ValueError:
        try:
            date = datetime.strptime(match.group(1), "%d %B %Y %H:%M:%S")
        except ValueError:
            return None
    formatted = date.strftime("%Y-%m-%d %H:%M:%S")
    timezone = match.group(2)
    if timezone:
        formatted += " " + ("UTC" if timezone.upper() == "Z" else timezone.upper())
    return formatted


def _metadata(metadata, requested_url, archived_url=None):
    """The article's details, when they are tied to the address asked for.

    Either the page names a source on that host, or the copy's own address
    carries one. The second covers a link copied from a phone, whose page names
    the publisher's main site.
    """
    requested_host = _host(requested_url)
    sources = (
        _host(_plain(getattr(metadata, "url", None))),
        _host(_archive_source_url(archived_url)),
    )
    if requested_host is None or requested_host not in sources:
        return {
            "title": None,
            "author": None,
            "site": None,
            "published": None,
        }, False
    site = _plain(getattr(metadata, "sitename", None))
    if not site or site.lower() in _ARCHIVE_HOSTS:
        # The archive puts its own name where the publication's was. The
        # publisher's host is then the best name there is.
        site = next(
            (host for host in sources if host and host not in _ARCHIVE_HOSTS), None
        )
    return {
        "title": _plain(getattr(metadata, "title", None)),
        "author": _plain(getattr(metadata, "author", None)),
        "site": site,
        "published": None,
    }, True


def _normalise_publication_date(value):
    value = _plain(value)
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.date().isoformat()
    except ValueError:
        match = re.search(r"(?<!\d)(20\d{2}[-/.]\d{1,2}[-/.]\d{1,2})(?!\d)", value)
        if not match:
            return None
        try:
            parsed = datetime.strptime(
                match.group(1).replace("/", "-").replace(".", "-"),
                "%Y-%m-%d",
            )
        except ValueError:
            return None
        return parsed.date().isoformat()


def _json_ld_publication_dates(value):
    if isinstance(value, dict):
        if value.get("datePublished"):
            yield value["datePublished"]
        for nested in value.values():
            yield from _json_ld_publication_dates(nested)
    elif isinstance(value, list):
        for nested in value:
            yield from _json_ld_publication_dates(nested)


def _belongs_elsewhere(stamp, article, own_addresses):
    """Whether a <time> in the article belongs to something else on the page.

    That is a story card nested in the article, a sidebar, a menu, a figure, a
    quotation, or a link to another page. A link to the article itself is how
    some sites print the date.
    """
    for ancestor in stamp.iterancestors():
        if ancestor is article:
            return False
        if ancestor.tag in _ELSEWHERE_TAGS:
            return True
        if ancestor.tag == "a" and not any(
            _same_page(ancestor.get("href") or "", own) for own in own_addresses
        ):
            return True
    return False


def _printed_publication_date(tree, saved_at, own_addresses):
    """The date printed with the headline, read from the article's <time> tag.

    For a page whose metadata gives no date: an archive.is copy keeps the
    article's markup and drops the publisher's metadata tags and scripts. The
    first <time> with a date in the <article> that holds the headline counts,
    unless it belongs to something else on the page, is labelled as an update,
    or is the copy's own time of saving.
    """
    article = next(
        (found for heading in tree.iter("h1")
         if (found := next(heading.iterancestors("article"), None)) is not None),
        None,
    )
    if article is None:
        return None
    for stamp in article.iter("time"):
        value = (stamp.get("datetime") or "").strip()
        if (
            not value
            or _belongs_elsewhere(stamp, article, own_addresses)
            or (saved_at and re.sub(r"\D", "", value)[:14] == saved_at)
        ):
            continue
        label = " ".join(stamp.xpath("preceding::text()[normalize-space()][1]"))
        if _UPDATE_LABEL_RE.search(f"{label} {stamp.text_content()}"):
            continue
        published = _normalise_publication_date(value)
        if published:
            return published
    return None


def _article_published_date(tree, archived_url=None, requested_url=None):
    """The publication date from the article's metadata, or else from its byline.

    Never a date found in the page's prose. A time that is the copy's own time
    of saving, to the second, describes the copy and not the article, and is
    passed over.
    """
    saved_at = _archive_timestamp(archived_url)
    candidates = []
    published_keys = {
        "article:published_time", "og:published_time", "datepublished",
        "date_published", "pubdate", "publishdate", "dc.date.issued",
    }
    for element in tree.xpath("//meta"):
        key = (element.get("property") or element.get("name") or "").strip().lower()
        if key in published_keys:
            candidates.append(element.get("content"))
    for element in tree.xpath("//*[@itemprop]"):
        itemprops = element.get("itemprop", "").lower().split()
        if "datepublished" in itemprops:
            candidates.append(
                element.get("content") or element.get("datetime")
                or " ".join(element.itertext())
            )
    for script in tree.xpath(
        "//script[translate(@type, 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', "
        "'abcdefghijklmnopqrstuvwxyz')='application/ld+json']"
    ):
        try:
            data = json.loads(script.text or "")
        except (TypeError, ValueError):
            continue
        candidates.extend(_json_ld_publication_dates(data))
    published = next(
        (normalised for candidate in candidates
         if not (saved_at and re.sub(r"\D", "", str(candidate))[:14] == saved_at)
         and (normalised := _normalise_publication_date(candidate))),
        None,
    )
    if published:
        return published
    own_addresses = [
        address for address in (requested_url, _archive_source_url(archived_url))
        if address
    ]
    return _printed_publication_date(tree, saved_at, own_addresses)


def _bom_html_charset(html):
    if html.startswith(codecs.BOM_UTF32_BE) or html.startswith(codecs.BOM_UTF32_LE):
        return "utf-32"
    if html.startswith(codecs.BOM_UTF8):
        return "utf-8"
    if html.startswith(codecs.BOM_UTF16_BE) or html.startswith(codecs.BOM_UTF16_LE):
        return "utf-16"
    return None


def _normalise_charset(charset):
    if not charset:
        return None
    if isinstance(charset, bytes):
        charset = charset.decode("ascii", errors="ignore")
    try:
        return codecs.lookup(str(charset).strip()).name
    except LookupError:
        return None


def _document_html_charset(html):
    """Return the declared charset, if a valid XML or HTML declaration exists."""
    prefix = html[:4096]
    xml_declaration = _XML_ENCODING_RE.search(prefix)
    if xml_declaration:
        return _normalise_charset(xml_declaration.group(1))
    for tag in _HTML_META_TAG_RE.findall(prefix):
        attributes = {}
        for match in _HTML_META_ATTR_RE.finditer(tag[5:-1]):
            name = match.group(1).decode("ascii", errors="ignore").lower()
            value = next(
                (part for part in match.groups()[1:] if part is not None), b""
            )
            attributes[name] = value
        if "charset" in attributes:
            return _normalise_charset(attributes["charset"])
        if (
            attributes.get("http-equiv", b"").strip().lower() == b"content-type"
        ):
            content_charset = _HTML_CHARSET_RE.search(attributes.get("content", b""))
            if content_charset:
                return _normalise_charset(content_charset.group(1))
    return None


def _response_charset(content_type):
    if not content_type:
        return None
    header = Message()
    header["content-type"] = content_type
    charset = header.get_content_charset()
    if not charset:
        return None
    return _normalise_charset(charset)


def _detected_html_charset(html):
    """Prefer UTF-8, then use requests' installed charset detector."""
    try:
        html.decode("utf-8")
        return "utf-8"
    except UnicodeDecodeError:
        pass

    try:
        from charset_normalizer import from_bytes

        match = from_bytes(html[:100_000]).best()
    except ImportError:
        match = None
    if match and match.encoding:
        try:
            return codecs.lookup(match.encoding).name
        except LookupError:
            pass
    # Windows-1252 is the HTML-compatible fallback for undecorated legacy
    # pages when the optional detector cannot identify a more specific codec.
    return "windows-1252"


def _parse_html_tree(html, content_type, lxml_html):
    # Match browser precedence: BOM, HTTP charset, document declaration,
    # followed by UTF-8-first detection. Decode with Python's codec registry
    # and re-encode so lxml only needs to understand UTF-8. A byte that does
    # not fit costs one character, as in a browser, and not the article. A stale
    # XML declaration must not override the encoding we selected above.
    encoding = (
        _bom_html_charset(html)
        or _response_charset(content_type)
        or _document_html_charset(html)
        or _detected_html_charset(html)
    )
    decoded = html.decode(encoding, errors="replace")
    decoded = re.sub(
        r"^\ufeff?\s*<\?xml\b.*?\?>",
        "",
        decoded,
        count=1,
        flags=re.IGNORECASE | re.DOTALL,
    )
    parser = lxml_html.HTMLParser(encoding="utf-8")
    return lxml_html.fromstring(decoded.encode("utf-8"), parser=parser)


def _picture_address(image, archived_url):
    """The one address to give for a picture, or None when it has none.

    Lazy loading and responsive markup leave several addresses on one picture.
    The first that names a picture file wins, then the first of any kind. A
    placeholder such as blank.gif never does.
    """
    values = [
        image.get(name)
        for name in ("data-src", "data-lazy-src", "data-original", "src")
    ]
    values += [
        value for name, value in image.attrib.items()
        if name.startswith("data-src") and "srcset" not in name
    ]
    holders = [image] + [
        source
        for picture in image.iterancestors("picture")
        for source in picture.iter("source")
    ]
    # A srcset address ends at the first space, and may itself hold commas.
    values += [
        value.split()[0].rstrip(",")
        for holder in holders
        for name, value in holder.attrib.items()
        if "srcset" in name and value.strip()
    ]

    addresses = []
    for value in values:
        if not value or not value.strip():
            continue
        try:
            address = urljoin(archived_url, value.strip())
            parts = urlsplit(address)
        except ValueError:
            continue
        if (
            parts.scheme in {"http", "https"}
            and not _PLACEHOLDER_PICTURE_RE.search(parts.path)
        ):
            addresses.append(address)
    if not addresses:
        return None
    address = next(
        (address for address in addresses if _PICTURE_FILE_RE.search(address)),
        addresses[0],
    )
    # Parentheses are escaped so that a plain Markdown link stays unambiguous.
    return quote(address, safe=":/?#[]@!$&'*+,;=%-._~")


def _comparable(words):
    """Words as a reader compares them.

    Case, curly quotes, dashes, Markdown's emphasis marks, spacing and the
    punctuation at either end make no difference.
    """
    words = (words or "").translate(_COMPARABLE_CHARACTERS)
    words = re.sub(r"[*_`\\]", "", words)
    return " ".join(words.casefold().split()).strip(" .,:;!?")


def _shortened(words):
    """Words cut at a word when they run past _MAX_DESCRIPTION_CHARS."""
    if len(words) <= _MAX_DESCRIPTION_CHARS:
        return words
    cut = words[:_MAX_DESCRIPTION_CHARS]
    return (cut.rsplit(" ", 1)[0] if " " in cut else cut).rstrip(" ,;:") + "…"


def _picture_description(alt, caption):
    """The publisher's description of a picture, its alt text, or None.

    None when there is none, when it only says that there is a picture or names
    the file, and when the picture's caption already says it. A long one is cut
    at a word.
    """
    words = " ".join((alt or "").split())
    plain = _comparable(words)
    if (
        not plain
        or plain in _PICTURE_WORDS
        or _PICTURE_FILE_NAME_RE.fullmatch(words)
        or re.search(rf"(?<!\w){re.escape(plain)}(?!\w)", _comparable(caption))
    ):
        return None
    return _shortened(words)


def _caption_words(caption):
    """A <figcaption>'s words as a reader sees them.

    Spaced once, and with no space before a comma, full stop or closing
    bracket where a tag ended.
    """
    words = " ".join(" ".join(caption.xpath(".//text()")).split())
    return re.sub(r" (?=[,.)](?:\s|$))", "", words)


def _drop_author_portraits(tree):
    """Take out the pictures inside a link marked as the author's.

    A link with rel="author" goes to the author's page, so a picture inside it
    is the author's portrait, which is part of the byline. A link left with no
    words goes as well.
    """
    for link in list(tree.iter("a")):
        if "author" not in (link.get("rel") or "").casefold().split():
            continue
        images = list(link.iter("img"))
        for image in images:
            image.drop_tree()
        if (
            images
            and not link.text_content().strip()
            and link.getparent() is not None
        ):
            link.drop_tree()


def _mark_pictures(tree, archived_url):
    """Give each picture a numbered mark for an address.

    Returns the real address, the description and the caption of each, by
    number. A marked picture is still a picture to the extractor, which decides
    whether and where it belongs in the text. Pictures without an address, and
    those one pixel wide or high, are taken out. A picture that appears twice
    keeps the first description and the first caption either copy has.
    """
    numbers, descriptions, captions = {}, [], []
    for image in list(tree.iter("img")):
        unseen = any(
            re.fullmatch(r"[01](?:px)?", (image.get(side) or "").strip())
            for side in ("width", "height")
        )
        address = None if unseen else _picture_address(image, archived_url)
        if address is None:
            if image.getparent() is not None:
                image.drop_tree()
            continue
        number = numbers.setdefault(address, len(numbers))
        figure = next(image.iterancestors("figure"), None)
        caption = (
            " ".join(filter(None, map(_caption_words, figure.iter("figcaption"))))
            if figure is not None else ""
        )
        description = _picture_description(image.get("alt"), caption)
        if number == len(descriptions):
            descriptions.append(description)
            captions.append(caption)
        else:
            descriptions[number] = descriptions[number] or description
            captions[number] = captions[number] or caption
        image.attrib.clear()
        image.set("src", _PICTURE_MARK.format(number))
    return list(zip(numbers, descriptions, captions))


def _keep_captions(tree):
    """Make each picture's caption a paragraph at the end of its figure.

    The extractor drops a <figcaption> that is not marked up as a paragraph. The
    words are the publisher's, copied as they stand.
    """
    for caption in list(tree.iter("figcaption")):
        figure = next(caption.iterancestors("figure"), None)
        if figure is None or figure.find(".//img") is None:
            continue
        words = _caption_words(caption)
        caption.drop_tree()
        if words:
            paragraph = figure.makeelement("p")
            paragraph.text = words
            figure.append(paragraph)


def _keep_wordless_galleries(tree):
    """Turn a list that holds only figures into plain blocks.

    The extractor drops a list without words, which is how some galleries are
    built.
    """
    for items in list(tree.iter("ul", "ol")):
        if (
            items.find(".//figure//img") is not None
            and not items.text_content().strip()
        ):
            for element in list(items.iter("ul", "ol", "li")):
                element.tag = "div"


def _part_exclamation_marks(tree):
    """Put a space between "!" and a link or picture that touches it.

    Joined, the two are Markdown's sign for an embedded picture.
    """
    from lxml import etree  # _extract() has already reported it if missing

    last = ""
    for event, element in etree.iterwalk(tree, events=("start", "end", "comment")):
        if event == "start":
            if element.tag in {"a", "img"} and last == "!":
                before, parent = element.getprevious(), element.getparent()
                if before is not None:
                    before.tail = (before.tail or "") + " "
                elif parent is not None:
                    parent.text = (parent.text or "") + " "
            words = element.text
        else:
            words = element.tail
        if words:
            last = words[-1]


def _spacing_style(element):
    """What an element's own style attribute says of display and white-space."""
    return {
        name.lower(): value.lower()
        for name, value in _SPACING_STYLE_RE.findall(element.get("style") or "")
    }


def _collapse_white_space(tree):
    """Write each run of spaces and line breaks in a line of text as one space.

    A browser shows it that way. A copy's markup is indented, and the extractor
    keeps the line breaks and spaces it finds inside a line of text. Text the
    page shows as written keeps its spacing: code, and anything styled to keep
    it.

    Where two pieces of text meet across a tag that runs on in the line, and
    each brings a space, one of the two spaces goes. It is taken from the piece
    that lies deeper in the markup, so the words stay apart whatever the
    extractor removes afterwards. Next to any other tag a line ends. A run
    there stays, as one line break if it held one, because the extractor goes
    by it to keep two lines apart.
    """
    from lxml import etree  # _extract() has already reported it if missing

    # For each open element: whether its text is shown as written, and whether
    # the element runs on in the line.
    open_elements = [(False, False)]
    # The text just before, if it ends in a space: its element, "text" or
    # "tail", and whether a line break stood in that last run.
    before = None
    line_start = True  # no words yet since the last tag that ends a line

    def holder(element, part):
        return element if part == "text" else element.getparent()

    def inside(inner, outer):
        return inner is not None and any(
            outer is above for above in inner.iterancestors()
        )

    def end_line():
        nonlocal before, line_start
        if before is not None and before[2]:
            element, part, _broken = before
            setattr(element, part, getattr(element, part)[:-1] + "\n")
        before, line_start = None, True

    def settle(element, part):
        nonlocal before, line_start
        words = getattr(element, part)
        if not words:
            return
        if open_elements[-1][0]:
            before, line_start = None, False
            return
        first_run = _WHITE_SPACE_RE.match(words)
        last_run = _WHITE_SPACE_RE.search(words, len(words.rstrip(_WHITE_SPACE)))
        opens_broken = bool(first_run and _LINE_BREAK_RE.search(first_run.group()))
        ends_broken = bool(last_run and _LINE_BREAK_RE.search(last_run.group()))
        words = _WHITE_SPACE_RE.sub(" ", words)
        if line_start and opens_broken:
            words = "\n" + words[1:]
        elif before is not None and words.startswith(" "):
            first, second = holder(*before[:2]), holder(element, part)
            if first is second or inside(second, first):
                words = words[1:]
                if not words:
                    before = (*before[:2], before[2] or ends_broken)
            elif inside(first, second):
                setattr(before[0], before[1], getattr(*before[:2])[:-1] or None)
        setattr(element, part, words or None)
        if words:
            before = (element, part, ends_broken) if words.endswith(" ") else None
            if words.strip(" \n"):
                line_start = False

    for event, element in etree.iterwalk(
        tree, events=("start", "end", "comment", "pi")
    ):
        if event == "start":
            style = _spacing_style(element)
            spacing = style.get("white-space", "")
            runs_on = (
                element.tag in _INLINE_TAGS
                and style.get("display", "inline") == "inline"
            )
            if not runs_on:
                end_line()
            open_elements.append((
                element.tag in _SPACING_KEPT_TAGS
                or spacing in _SPACING_KEPT_STYLES
                or (
                    open_elements[-1][0]
                    and spacing not in _SPACING_COLLAPSED_STYLES
                ),
                runs_on,
            ))
            settle(element, "text")
            continue
        if event == "end" and not open_elements.pop()[1]:
            end_line()
        settle(element, "tail")


def _prepare_page(tree, archived_url):
    """Settle links, pictures and captions in the page, before the extractor reads it.

    Of the pictures, nothing has to be recognised in the finished Markdown
    afterwards, except the marks set here. Returns each picture's real address,
    description and caption by number, for _left_out_pictures() and
    _write_picture_links().
    """
    _unwrap_archive_links(tree, archived_url)
    _drop_author_portraits(tree)
    pictures = _mark_pictures(tree, archived_url)
    _keep_captions(tree)
    _keep_wordless_galleries(tree)
    _part_exclamation_marks(tree)
    _collapse_white_space(tree)
    return pictures


def _left_out_pictures(body, pictures):
    """Retrieval Notes lines naming the captioned pictures the text left out.

    The extractor keeps the block of text it takes for the article, and a
    picture outside that block is not in the result. A lead picture set apart
    from the text is the usual case. Pictures without a caption are passed
    over: most of what is left out is portraits, badges and thumbnails of other
    stories. The body still holds the marks when this runs.
    """
    kept = {int(number) for number in _PICTURE_MARK_ADDRESS_RE.findall(body)}
    left_out = [
        (address, caption)
        for number, (address, _description, caption) in enumerate(pictures)
        if caption and number not in kept
    ]
    lines = [
        f'Left out of the text: a captioned picture, "{_shortened(caption)}" '
        f"({address})."
        for address, caption in left_out[:_MAX_LEFT_OUT_LISTED]
    ]
    more = len(left_out) - _MAX_LEFT_OUT_LISTED
    if more > 0:
        lines.append(
            f"Left out of the text: {more} more captioned "
            f"picture{'s' if more > 1 else ''}, not listed."
        )
    return lines


def _write_picture_links(body, pictures, title=None):
    """Replace each mark with a plain link, the form the Reddit side uses.

    A picture the publisher described is written [image: description](address).
    A description that only repeats the title is left out.
    """
    headline = _comparable(title)

    def link(match):
        address, description, _caption = pictures[int(match.group(1))]
        if not description or _comparable(description) == headline:
            return f"[image]({address})"
        words = re.sub(r"([\\\[\]])", r"\\\1", description)
        return f"[image: {words}]({address})"

    return _PICTURE_MARK_RE.sub(link, body)


def _drop_repeated_headline(body, title):
    """Take the headline out of the top of the text when it repeats the title.

    article2md.to_md() puts the title above the text, and the page's own
    headline usually opens the text with the same words. A section name or a
    date can stand above the headline, so the first three blocks are compared.
    Without a title the headline stays: it is then the only one there is.
    """
    headline = _comparable(title)
    if not headline:
        return body
    for count, block in enumerate(re.finditer(r"[^\n]+(?:\n[^\n]+)*", body)):
        if count == 3:
            break
        if _comparable(block.group().lstrip("#")) == headline:
            before = body[:block.start()].rstrip("\n")
            after = body[block.end():].lstrip("\n")
            if not after.strip():
                return body
            return f"{before}\n\n{after}" if before else after
    return body


def _drop_closing_related_links(body):
    """Take out a list of links headed "Related" that closes the text.

    Some publishers put links to their other stories at the end of the
    article's own markup, where the extractor keeps them. The list goes only
    when nothing but links follows its heading, and when text stays above it.
    """
    lines = body.split("\n")
    for index in range(len(lines) - 1, -1, -1):
        if _comparable(lines[index].lstrip("#")) in _RELATED_HEADINGS:
            before = "\n".join(lines[:index]).rstrip()
            after = "\n".join(lines[index + 1:])
            if before.strip() and _MARKDOWN_LINK_RE.search(after):
                return before
            return body
        if not _LINKS_ONLY_LINE_RE.match(lines[index]):
            return body
    return body


def _extract(html, archived_url, requested_url, content_type=None):
    try:
        from lxml import etree
        from lxml import html as lxml_html
    except ImportError:
        return {
            "status": "missing",
            "stderr": "",
            "stdout_chars": 0,
        }
    try:
        tree = _parse_html_tree(html, content_type, lxml_html)
    except (
        etree.LxmlError, ValueError, AssertionError, TypeError,
        LookupError, UnicodeError,
    ) as e:
        return {
            "status": "parser_error",
            "error_type": type(e).__name__,
            "error": "could not inspect the archive.is response",
        }
    title, sample, challenge_markup = _page_signals(tree)
    status, message = _archive_error(title, sample, challenge_markup)
    if status:
        return {"status": status, "error": message}

    pictures = _prepare_page(tree, archived_url)

    stdout_capture, stderr_capture = io.StringIO(), io.StringIO()
    with warnings.catch_warnings(), contextlib.redirect_stdout(
        stdout_capture
    ), contextlib.redirect_stderr(stderr_capture):
        warnings.simplefilter("ignore")
        try:
            import trafilatura
        except ImportError:
            return {
                "stderr": stderr_capture.getvalue(),
                "stdout_chars": len(stdout_capture.getvalue()),
                "status": "missing",
            }
        try:
            body = trafilatura.extract(
                tree,
                url=archived_url,
                output_format="markdown",
                include_comments=False,
                include_tables=True,
                include_images=True,
                include_formatting=True,
                include_links=True,
            )
            metadata = trafilatura.extract_metadata(tree, default_url=archived_url)
        except (ValueError, TypeError, UnicodeError, etree.LxmlError) as e:
            return {
                "status": "parser_error",
                "error_type": type(e).__name__,
                "error": "could not extract article content from the archive.is page",
                "stderr": stderr_capture.getvalue(),
                "stdout_chars": len(stdout_capture.getvalue()),
            }

    article_metadata, metadata_verified = _metadata(
        metadata, requested_url, archived_url
    )
    notes = []
    if body:
        notes = _left_out_pictures(body, pictures)
        # The title is None here unless it is tied to the article, which is
        # also when the result's header shows it.
        body = _write_picture_links(body, pictures, article_metadata["title"])
        body = _drop_repeated_headline(body, article_metadata["title"])
        body = _drop_closing_related_links(body)
    if metadata_verified:
        article_metadata["published"] = _article_published_date(
            tree, archived_url, requested_url
        )
    archive_source = _archive_source_url(archived_url)
    return {
        "status": "ok",
        "body": body,
        "metadata": article_metadata,
        "metadata_verified": metadata_verified,
        "archive_source_mismatch": bool(
            archive_source and not _same_page(archive_source, requested_url)
        ),
        "copy_date": _copy_date(sample, archived_url),
        "notes": notes,
        "stderr": stderr_capture.getvalue(),
        "stdout_chars": len(stdout_capture.getvalue()),
    }


def main():
    try:
        header = sys.stdin.buffer.readline(_MAX_HEADER_BYTES + 1)
        if len(header) > _MAX_HEADER_BYTES or not header.endswith(b"\n"):
            raise ValueError("invalid request header")
        request = json.loads(header)
        length = request["html_length"]
        if type(length) is not int or length < 1 or length > MAX_ARCHIVE_HTML_BYTES:
            raise ValueError("invalid HTML length")
        html = sys.stdin.buffer.read(length)
        if len(html) != length:
            raise ValueError("incomplete HTML body")
        content_type = request.get("content_type")
        if content_type is not None and not isinstance(content_type, str):
            raise ValueError("invalid content type")
        result = _extract(
            html, request["archived_url"], request["requested_url"], content_type
        )
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as e:
        print(f"invalid extractor request: {type(e).__name__}", file=sys.stderr)
        return 2
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False).encode("utf-8"))
    sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
