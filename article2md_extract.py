"""Isolated Trafilatura worker for article2md.

This entry point intentionally imports no MCP server or application modules.
It receives a length-prefixed HTML document on stdin and returns one JSON
object on stdout.
"""

import codecs
import copy
import contextlib
import functools
import io
import json
import re
import sys
import textwrap
import unicodedata
import warnings
from datetime import datetime, timezone
from email.message import Message
from html import escape as _escape_html
from types import SimpleNamespace
from urllib.parse import quote, urljoin, urlsplit
from article2md_limits import MAX_ARCHIVE_HTML_BYTES
from article2md_notices import OTHER_LANGUAGES, REPORTERS, Wording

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
# The same link in parts: its words and its address.
_MARKDOWN_LINK_PARTS_RE = re.compile(
    r"!?\[((?:[^\[\]\\]|\\.)*)\]\(((?:[^()\s]|\([^()\s]*\))*)\)"
)
# A line with nothing but links on it, in a list or not.
_LINKS_ONLY_LINE_RE = re.compile(
    rf"^\s*(?:(?:[-*+]|\d+[.)])\s*)?(?:{_MARKDOWN_LINK}[\s|·•,/]*)*$"
)
# A <time> inside one of these, within the article, belongs to something else
# on the page: a sidebar, a menu, a picture, a quoted post or a story card.
_ELSEWHERE_TAGS = {"aside", "nav", "figure", "blockquote", "article"}
_UPDATE_LABEL_RE = re.compile(r"\b(?:updated|modified)\b", re.IGNORECASE)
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
# A line that opens with a link or a picture, in a list or not.
_LINK_LED_LINE_RE = re.compile(rf"^\s*(?:(?:[-*+]|\d+[.)])\s*)?{_MARKDOWN_LINK}")
_HEADING_LINE_RE = re.compile(r"^#{1,6}\s")
# A short line above a list of links reads as the list's label.
_MAX_LABEL_CHARS = 60
# A text that ends in more labelled lists of links than this is an article of
# lists, and keeps them.
_MAX_CLOSING_LINK_LISTS = 2
# Below this much text in <p> tags the extractor reads a page's <div>s as its
# paragraphs: three times Trafilatura's MIN_EXTRACTED_SIZE.
_PARAGRAPH_TEXT_SWITCH = 750
# The words between the names in a byline.
_BYLINE_JOINERS = {",", "and", ", and", "&"}
_MAX_BYLINE_CHARS = 120
# A byline in plain words has no link to show where a name ends. It counts only
# if every word after "By" could be part of a name, and it stands within a line
# or two of the headline.
_BYLINE_SPLIT_RE = re.compile(r"\s*,\s+and\s+|\s*,\s*|\s+and\s+|\s*&\s*")
_NAME_WORD_RE = re.compile(r"[^\W\d_]+(?:['’.\-][^\W\d_]*)*")
_NAME_PARTICLES = {
    "al", "bin", "da", "das", "de", "del", "della", "den", "der", "di", "dos",
    "du", "el", "ibn", "la", "le", "of", "ten", "ter", "the", "van", "von", "y",
}
_MAX_NAME_WORDS = 5
_MAX_BEFORE_BYLINE_CHARS = 600
_UNSHOWN_TEXT_TAGS = {"noscript", "script", "style", "template"}
# A byline holds little besides its names: "By", a comma, "and".
_BYLINE_SPARE_CHARS = 30
# A longer <h1> than this is not a headline.
_MAX_HEADLINE_CHARS = 300
# A label that says how long an article takes to read or to hear, as
# _comparable() gives it: "9 min read", "listen · 9:36 min".
_READING_TIME_RE = re.compile(
    r"(?:listen(?: to (?:this |the )?(?:article|story))?\s*[·•|:-]?\s*)?"
    r"\d{1,3}(?::\d{2})?\s*min(?:ute)?s?(?:\s*(?:read|listen))?"
)
# The label stands with the headline, among the first blocks of the text.
_OPENING_BLOCKS = 6
# A text under this many characters is hardly an article: a notice, more often.
_SHORT_TEXT_CHARS = 300
_MAX_DESCRIPTION_CHARS = 300
# Captioned pictures named in the Retrieval Notes as left out of the text.
_MAX_LEFT_OUT_LISTED = 5
_COMPARABLE_CHARACTERS = str.maketrans(
    {"‘": "'", "’": "'", "“": '"', "”": '"',
     "–": "-", "—": "-"}
)
# What an error page calls itself in its title, with plain quotes and dashes: a
# name, a status number ("Error 404") or both ("404 - Page Not Found").
_ERROR_NAMES = (
    r"(?:(?:the|this|that) )?(?:requested )?page (?:was |is )?"
    r"(?:not found|unavailable|not available|no longer available)",
    r"(?:(?:the|this|that) )?(?:requested )?page "
    r"(?:cannot|can't|could not|couldn't) be found",
    r"(?:(?:the|this|that) )?(?:requested )?page (?:does not|doesn't|no longer) exists?",
    r"(?:we )?(?:cannot|can't|could not|couldn't) find (?:the|this|that|your) page",
    r"(?:file |url |resource )?not found",
    r"access (?:to this page )?(?:is |has been )?(?:denied|forbidden)",
    r"(?:service|site|website|server) (?:is )?(?:temporarily )?unavailable",
    r"(?:internal )?server error", r"bad gateway", r"gateway time-?out",
    r"request time-?out", r"connection timed out", r"web server is down",
    r"bad request", r"too many requests", r"forbidden", r"unauthori[sz]ed",
    r"unavailable (?:for|due to) legal reasons", r"error",
)
_STATUS_NUMBER = r"(?:http )?(?:error )?[45]\d\d(?: error)?"
_ERROR_JOIN = r"(?: ?[-:,.|] ?| )"
_ERROR_NAME = (
    rf"(?:(?:{_STATUS_NUMBER}{_ERROR_JOIN})?(?:(?:sorry|oops|error)[,.!:]? )?"
    rf"(?:{'|'.join(_ERROR_NAMES)})(?:{_ERROR_JOIN}\(?{_STATUS_NUMBER}\)?)?"
    rf"|{_STATUS_NUMBER}(?:{_ERROR_JOIN}gone)?)"
)
# What a page that asks for consent to cookies calls itself.
_CONSENT_NAME = (
    r"(?:before you (?:continue|proceed)(?: to [^|]{1,40}?)?"
    r"|we (?:value|respect|care about) your privacy"
    r"|(?:manage )?(?:your )?(?:cookies?|consent|privacy)"
    r" (?:consent|settings|preferences|choices|options))"
)


def _standing_alone(name):
    """The pattern of a title that is `name`, alone or beside the site's name.

    A dash or a bar parts the two. A colon does not count, because it is how a
    headline goes on: "Page Not Found: How the Web Forgets".
    """
    part, site = r"(?: - | ?[|·•»] ?)", r"(?:(?! - )[^|·•»]){1,60}"
    return re.compile(
        rf"(?P<first>{name})[.!]?(?:{part}{site})?|{site}{part}(?P<last>{name})[.!]?",
        re.IGNORECASE,
    )


_ERROR_TITLE_RE = _standing_alone(_ERROR_NAME)
_CONSENT_TITLE_RE = _standing_alone(_CONSENT_NAME)
# What an error page tells its visitor, as _comparable() gives it. No phrase
# holds another.
_ERROR_PAGE_PHRASES = (
    "page you are looking for",
    "page you're looking for",
    "page you were looking for",
    "page you requested",
    "page you have requested",
    "requested page",
    "requested url",
    "requested resource",
    "page could not be found",
    "page couldn't be found",
    "page cannot be found",
    "page can't be found",
    "page does not exist",
    "page doesn't exist",
    "page no longer exists",
    "lost this page",
    "nothing was found at this location",
    "you don't have permission",
    "you do not have permission",
    "attempting to access this website",
    "server is temporarily unable",
    "server encountered an",
    "origin web server",
    "press & hold to confirm",
)
# The wording of a request for consent, in the same form.
_CONSENT_PHRASES = (
    "access information on",
    "our partners",
    "we use cookies",
    "such as cookies",
    "cookies and similar",
    "accept all",
    "reject all",
    "legitimate interest",
    "personalised advertising",
    "personalized advertising",
    "personalized ads",
    "personalised ads",
    "precise geolocation",
    "withdraw your consent",
)
# How a byline opens: "By" and a capital, or "By" alone before a linked name.
_BYLINE_OPENING_RE = re.compile(r"(?:By|BY)(?::?\s+[^\W\d_a-z]|:?$)")
# An error page or a consent page says no more than this outside its links.
_MAX_NOTICE_WORDS = 150
# The same for a language written without spaces, where a paragraph counts as
# one word.
_MAX_NOTICE_CHARS = 1000
# A page with no more words than this besides its title's is only its title:
# a bare server error adds the server's name.
_MAX_SPARE_WORDS = 5
_MAX_SPARE_CHARS = 60
# With a longer title the reason would run past the 160 characters of it that
# server.py writes to the call log.
_MAX_QUOTED_TITLE_CHARS = 33
# The English wording as one entry beside those of the other languages.
_LANGUAGES = (
    Wording(
        fault="error",
        sorry="sorry|oops",
        error_titles=_ERROR_NAMES,
        error_text=_ERROR_PAGE_PHRASES,
        consent_titles=(_CONSENT_NAME,),
        consent_text=_CONSENT_PHRASES,
        waiting="just a moment",
        check_text=_HUMAN_CHECK_PHRASES,
        block_text=_BLOCK_PAGE_PHRASES,
        months="january february march april may june july august september october november "
               "december jan feb mar apr jun jul aug sep sept oct nov dec",
    ),
    *OTHER_LANGUAGES,
)
# Marks that are not shown: soft hyphens, joiners, and the marks that turn the
# direction of the text. Spanish opens a phrase with the last two signs.
_UNSHOWN_MARKS_RE = re.compile("[\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff¡¿]")
_ACCENTS_RE = re.compile("[\u0300-\u036f]")
# Letters whose accent is part of their shape, and further forms of the dash.
_FOLDED_LETTERS = str.maketrans({
    "ı": "i", "ł": "l", "ø": "o", "đ": "d", "æ": "ae", "œ": "oe",
    "‐": "-", "―": "-", "−": "-",
})
# Chinese and Japanese are written without spaces. A site may still set one
# beside a word in Latin letters or a number.
_UNSPACED = "\u3005-\u3007\u3041-\u30ff\u3400-\u9fff"
_UNSPACED_RE = re.compile(f"[{_UNSPACED}]")
_LOOSE_SPACE_RE = re.compile(rf"(?<=[{_UNSPACED}]) (?=\w)|(?<=\w) (?=[{_UNSPACED}])")
# What parts the site's name from the rest of a title, and what a site's name
# does not hold. Chinese sites use the low line.
_TITLE_PART_RE = re.compile(r" [-‐‑–—―−－] | ?[|│｜·•»_＿] ?")
_SITE_PART_RE = re.compile(r" [-‐‑–—―−－] |[|│｜·•»]")
_MAX_SITE_NAME_CHARS = 60
# How a news agency's report opens: "BERLIN (dpa) -", "(ANSA) - ROMA",
# "(서울=연합뉴스)", "【ベルリン共同】". The agency's name is one word, or in capitals.
_AGENCY = r"(?:[^\W\d_][\w./]{1,20}|[A-Z][A-Z ]{1,20})"
_DATELINE_RE = re.compile(
    rf"[^\W\d_a-z][^()]{{0,60}}\({_AGENCY}\) ?[-:]|\({_AGENCY}\) ?- ?[^\W\d_]"
    r"|[(【\[][^()【】\[\]]{1,20}(?:=|共同|時事|ロイター|聯合ニュース)[^()【】\[\]]{0,20}[)】\]]"
)
# A date or a reporter's name stands this near the start of its line. As a link
# the name is all there is.
_LINE_OPENING_CHARS = 80
_MAX_REPORTER_LINK_CHARS = 12
# No page has more headlines than this to look below.
_MAX_HEADLINES = 5
# A request for consent can run to twice the length of a notice, and then has to
# use this many of its phrases, where a short one needs two.
_LONG_CONSENT_PHRASES = 4


def _folded(words):
    """Words in the form in which the wording of all languages is compared.

    Case, accents, full-width forms, curly quotes, dashes and marks that are
    not shown make no difference. Turkish has two letters i and German two ways
    to write ß in capitals, and each pair becomes one. The patterns of the
    tables go through here as well, so both sides are changed alike.
    """
    words = unicodedata.normalize("NFKD", _UNSHOWN_MARKS_RE.sub("", words)).casefold()
    words = unicodedata.normalize("NFC", _ACCENTS_RE.sub("", words))
    words = words.translate(_COMPARABLE_CHARACTERS).translate(_FOLDED_LETTERS)
    return _LOOSE_SPACE_RE.sub("", " ".join(words.split()))


def _printed_date(months, english_months):
    """The pattern of a date in words or in numbers, in _folded() text.

    A date with a time in UTC does not count: servers print one on their error
    pages.
    """
    day, year = r"(?:0?[1-9]|[12]\d|3[01])", r"(?:19|20)\d\d"
    machine = (
        r"[t ,]{0,3}\d{1,2}:\d\d(?::\d\d)?(?:\.\d+)? ?(?:utc|gmt|z\b|[+-]\d\d)"
    )
    return re.compile(
        rf"(?:(?<!\d){day}(?:\.|er|st|nd|rd|th|o)? ?(?:de |di |of )?(?:{months})\b"
        rf"|\b(?:{english_months})\.? {day}(?:st|nd|rd|th)?(?!\d))(?!\.?,? ?{year}{machine})"
        rf"|(?<![\d.]){year}(?P<ymd>[-/.]) ?\d\d?(?P=ymd) ?{day}(?!\d)(?!{machine})"
        rf"|(?<![\d.])\d\d?(?P<dmy>[-/.]) ?\d\d?(?P=dmy) ?{year}(?!\d)(?!{machine})"
        r"|(?<!\d)\d\d?月\d\d?日|(?<!\d)\d\d?월 ?\d\d?일|(?<!\d)\d\d?日[電电]"
        r"|(?<!\d)\d\d?/\d\d? ?\([月火水木金土日]\)"
    )


@functools.lru_cache(maxsize=None)
def _notice_tables():
    """The wording of all languages, as patterns and phrases for _folded() text.

    Made on first use, because most pages are too long to be a notice and never
    need it. A list of phrases has one entry for each language, so that phrases
    are counted within one language and never across two.
    """
    def either(field):
        values = (getattr(language, field) for language in _LANGUAGES)
        return _folded("|".join(
            value if isinstance(value, str) else "|".join(value) for value in values if value
        ))

    def phrases(field):
        return tuple(
            tuple(tuple(map(_folded, phrase.split("|"))) for phrase in getattr(language, field))
            for language in _LANGUAGES
        )

    fault = either("fault")
    number = (
        rf"[(\[【]?(?:http(?: status)? )?(?:(?:{fault}) ?:? ?)?[45]\d\d"
        rf"(?:[- ]?(?:{fault}))?[)\]】]?"
    )
    join = r"(?: ?[-:,.|!/。、] ?| ?)"
    error = (
        rf"(?:(?:{number}{join})?(?:(?:{either('sorry')}|{fault})(?: ?[,.!:。、]+ ?| ?)){{0,2}}"
        rf"(?:{either('error_titles')})(?:{join}{number})?|{number}(?:{join}gone)?)"
    )
    return SimpleNamespace(
        error_title=re.compile(error),
        consent_title=re.compile(either("consent_titles")),
        # The company's title ends in three dots, which a headline seldom does.
        waiting_title=re.compile(rf"(?:{either('waiting')}) ?\.\.\."),
        error_text=phrases("error_text"),
        consent_text=phrases("consent_text"),
        check_text=phrases("check_text"),
        block_text=phrases("block_text"),
        # Read in the page's own spelling, where a capital can tell a name.
        by=re.compile(rf"(?:{either('by')})(?=[ :]|$)", re.IGNORECASE),
        author=re.compile(rf"(?:{either('author')}) ?(?P<ends>[:/|=・]|$)"),
        date=_printed_date(
            either("months").replace(" ", "|"), _LANGUAGES[0].months.replace(" ", "|")
        ),
    )


def _most_said(text, tables):
    """The most phrases of any one language that stand in _folded() `text`."""
    return max(
        sum(any(form in text for form in phrase) for phrase in phrases)
        for phrases in tables
    )


def _named_part(title, name):
    """The part of a title that is the pattern `name`, and the site's name beside it.

    The name stands alone or beside the site's name. A dash or a bar parts the
    two. A colon does not count, because it is how a headline goes on: "Page Not
    Found: How the Web Forgets". Both are "" when no part fits.
    """
    title = _UNSHOWN_MARKS_RE.sub("", title).strip()
    parts = [(title, "")]
    for mark in _TITLE_PART_RE.finditer(title):
        before, after = title[:mark.start()], title[mark.end():]
        parts += [(before, after), (after, before)]
    for part, site in parts:
        # What is left beside the name is one part, and no longer than a name.
        if len(site) <= _MAX_SITE_NAME_CHARS and not _SITE_PART_RE.search(site):
            part = part.rstrip(" .!…。！｡")
            if name.fullmatch(_folded(part)):
                return part, site
    return "", ""


def _word_count(words):
    """How many words a list holds, where some languages part none by spaces.

    Two Chinese or Japanese characters say about as much as an English word.
    """
    return sum(max(1, len(_UNSPACED_RE.findall(word)) // 2) for word in words)


def _own_texts(page):
    """What a page says outside its links, buttons, menus and footers."""
    return page.xpath(
        ".//text()[normalize-space()][ancestor::body][not(ancestor::a[@href] "
        "or ancestor::nav or ancestor::footer or ancestor::aside or ancestor::button "
        "or ancestor::script or ancestor::style or ancestor::noscript)]"
    )


def _notice_lengths(texts):
    """How many times the length of a short notice these texts have, rounded up."""
    words = unicodedata.normalize("NFC", " ".join(texts)).split()
    return max(
        -(-_word_count(words) // _MAX_NOTICE_WORDS),
        -(-sum(map(len, words)) // _MAX_NOTICE_CHARS),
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


def _saved_page(tree, archived_url):
    """The element that holds the page a copy saved, or None when this is no copy.

    A copy sets the saved page inside the archive's banner, its share panel and
    a ruler.
    """
    if _host(archived_url) not in _ARCHIVE_HOSTS:
        return None
    content = next(iter(tree.xpath("//*[@id='SOLID']/*[@id='CONTENT']")), None)
    if content is None or not tree.xpath("//*[@id='HEADER']"):
        return None
    return content


def _failure_reason(held, returned, copy, copy_date):
    """Say where a page that is no article was found: in a copy, or in its place."""
    if not copy:
        return returned
    dated = f" (archive copy date: {copy_date})" if copy_date else ""
    return (
        f"the copy saved in archive.is holds {held} in place of the "
        f"article{dated}"
    )


def _archive_error(title, sample, challenge_markup, copy=False, copy_date=None,
                   *, saved_timeout=False, page=None):
    """("human_check" or "error_page", message) when the page is no article.

    A human-check page is a short page, known by its wording: one phrase near
    the top of a page that carries a check's markup, two phrases anywhere, or
    one phrase that only a bot check uses. The last two are for a saved copy,
    which can itself be a check page whose markup is gone. A page saying the
    visitor was blocked has no markup to go by, so two of its phrases on a
    short page mark it. A page with an article's worth of text is never one:
    an article can quote the wording, and any link address can hold the word
    "challenge". When `page` is given, a page that says more than two notices
    do outside its links is never one either. The wording of other languages is
    read more carefully, by _check_or_block_elsewhere().

    The message says where the page was found. Inside a copy it is what the
    site showed the archive when the copy was made: the archive has a copy, and
    another call reads the same one. Without a copy around it the archive
    itself answered with the page. The message holds no address, because the
    server writes its first line to the call log.
    """
    def found(status, held, returned):
        return status, _failure_reason(held, returned, copy, copy_date)

    if copy and saved_timeout:
        return found("error_page", "a capture timeout error page", None)

    opening = f"{title} {sample[:1200]}".lower()
    whole = f"{title} {sample}".lower()
    short_page = len(sample) < _SAMPLE_CHARS
    check_page = short_page and (
        (
            challenge_markup
            and any(phrase in opening for phrase in _HUMAN_CHECK_PHRASES)
        )
        or sum(phrase in whole for phrase in _HUMAN_CHECK_PHRASES) >= 2
        or any(phrase in whole for phrase in _BOT_CHECK_PHRASES)
    )
    block_page = short_page and sum(phrase in whole for phrase in _BLOCK_PAGE_PHRASES) >= 2
    if short_page and page is not None:
        if not (check_page or block_page):
            check_page, block_page = _check_or_block_elsewhere(page, title)
        elif _notice_lengths(_own_texts(page)) > 2:
            check_page = block_page = False
    if check_page:
        return found(
            "human_check",
            "a human-check page",
            "archive.is returned a human-check page instead of an article copy",
        )
    if block_page:
        return found(
            "error_page",
            "a page saying access was blocked",
            "archive.is returned an error page instead of an article copy: "
            "a page saying access was blocked",
        )
    title_lower = title.lower()
    if title_lower in {"404 not found", "not found", "archive error", "error"}:
        return found(
            "error_page",
            f"an error page (title: {title})",
            f"archive.is returned an error page (title: {title})",
        )
    return None, None


def _check_or_block_elsewhere(page, title):
    """Whether a page is a check page or a block page in any known language.

    Two answers, for the two kinds. The page has to be as short as a notice and
    show no sign of an article, and two phrases of one language have to stand in
    what it says itself. Cloudflare's check page is also known by its title,
    "Just a moment..." in the visitor's language, beside the company's name.
    """
    texts = _own_texts(page)
    if _notice_lengths(texts) > 1:
        return False, False
    tables = _notice_tables()
    said = _folded(" ".join([title, *texts]))
    check_page = _most_said(said, tables.check_text) >= 2 or (
        tables.waiting_title.fullmatch(_folded(title)) is not None
        and "cloudflare" in page.text_content().lower()
    )
    block_page = _most_said(said, tables.block_text) >= 2
    if (check_page or block_page) and _signed_or_dated_elsewhere(page, from_top=True):
        return False, False
    return check_page, block_page


def _below(headline, axis="following"):
    """The times and the pieces of text that stand closely under a headline.

    They end at a heading that is a link: from there on the bylines and times
    are other stories'. With the axis "descendant" it is the opening of the
    element itself.
    """
    passed = 0
    for node in headline.xpath(
        f"{axis}::time | {axis}::text()[normalize-space()]"
        f" | {axis}::*[self::h2 or self::h3 or self::h4]"
        "[ancestor::a or descendant::a[@href]]"
    ):
        if not isinstance(node, str):
            if node.tag != "time":
                return
        elif _text_holder(node).tag in _UNSHOWN_TEXT_TAGS:
            continue
        else:
            passed += len(" ".join(node.split()))
        yield node
        if passed > _MAX_BEFORE_BYLINE_CHARS:
            return


def _signed_or_dated(tree):
    """Whether a byline or a time stands under a headline, as an article's does.

    A looser look than the one that reads the author, because a miss here could
    refuse an article. "By" has to lead to a capital, since a request for
    consent can open with "By clicking". Without an <h1>, the first <h2> is the
    headline.
    """
    return any(
        not isinstance(node, str) or _BYLINE_OPENING_RE.match(" ".join(node.split()))
        for headline in list(tree.iter("h1")) or list(tree.iter("h2"))[:1]
        for node in _below(headline)
    )


def _headlines(page, site):
    """The headings that can be a page's headline: each <h1>, or else the first <h2>.

    A heading that only gives the site's name is the masthead, which can carry
    the day's date.
    """
    def besides_the_site(tag):
        return [
            line for line in page.iter(tag) if _folded(line.text_content()) != _folded(site)
        ]

    return besides_the_site("h1")[:_MAX_HEADLINES] or besides_the_site("h2")[:1]


def _signed_or_dated_elsewhere(page, site="", *, from_top=False):
    """Whether a page shows the signs an article has in any known language.

    Besides those of _signed_or_dated(), a byline in another language counts,
    and so does a date in plain words or numbers near the start of a line, as in
    "BERLIN, 20. August -". Such a date counts until a line speaks as an error or
    a consent page does: a list of other stories can follow, or the time of the
    visit. An English notice is not asked for these signs, because a topic's
    link such as "Di Maria" reads as an Italian byline.

    With `from_top` the signs may also stand above the headline, where some papers
    print the date. A masthead's date counts too then.
    """
    tables = _notice_tables()
    # A page without a heading for it has its headline somewhere in its opening.
    openings = [list(_below(headline)) for headline in _headlines(page, site)]
    if from_top or not openings:
        openings.append(list(_below(next(page.iter("body"), page), "descendant")))
    for below in openings:
        spoken = False
        for node, following in zip(below, [*below[1:], ""]):
            if not isinstance(node, str):
                return True
            words, holder = _line_words(node), _text_holder(node)
            following = _line_words(following) if isinstance(following, str) else ""
            if _BYLINE_OPENING_RE.match(words) or _opens_a_byline(words, following, holder):
                return True
            plain = _folded(words)
            spoken = spoken or any(
                _most_said(plain, wording)
                for wording in (tables.error_text, tables.consent_text)
            )
            if (
                not spoken and tables.date.search(plain[:_LINE_OPENING_CHARS])
                and not holder.xpath("ancestor-or-self::a[@href]")
            ):
                return True
    return False


def _line_words(text):
    """A piece of the page's text in its own case, with plain dashes and quotes."""
    text = unicodedata.normalize("NFKC", _UNSHOWN_MARKS_RE.sub("", text))
    return " ".join(text.translate(_COMPARABLE_CHARACTERS).split())


def _opens_a_byline(words, following, holder):
    """Whether a line opens as a byline does in a language other than English.

    "Von", "Par", "Di" and their like also open sentences and stand in names, so
    what could be a person's name has to come next, in the line or in the text
    after it. It has two words, or one after a capital. A story's link can open
    with such a word too, and there the name has to be all that follows. In
    lower case the word has to open its line, unlike that of "the front page of
    The Example Post", which stands after a link. A label such as "Text" can
    also belong to a button, so alone on its line it needs the name after it.
    """
    tables = _notice_tables()
    in_link = bool(holder.xpath("ancestor-or-self::a[@href]"))
    name = " ".join(following.split()[:2]).strip(" ,;:|")
    lead = tables.by.match(words)
    if lead and not words[:1].isupper():
        line = _own_line(holder)
        if line is not None and not _line_words(line.text_content()).startswith(words):
            lead = None
    if lead:
        rest = words[lead.end():].strip(" :")
        if in_link:
            return _is_name(rest)
        if rest:
            name = " ".join(rest.split()[:2]).strip(" ,;:|")
        return _is_name(name) and (" " in name or words[:1].isupper())
    if in_link:
        return len(words) <= _MAX_REPORTER_LINK_CHARS and words.endswith(
            tuple(REPORTERS.split("|"))
        )
    label = tables.author.match(_folded(words))
    if label and (
        # Chinese, Japanese and Korean have no capitals to tell a name by.
        label["ends"] or words.upper() == words.lower() or (" " in name and _is_name(name))
    ):
        return True
    return bool(re.search(REPORTERS, words[:_LINE_OPENING_CHARS]) or _DATELINE_RE.match(words))


def _notice_page(tree, title, body, author, published):
    """An error or consent page's two descriptions for _failure_reason(), or None.

    For a page whose title says what it is with the site's name or a status
    number beside it. Articles are written about such pages and can carry the
    same words as their headline, so the title only raises the question. The
    page has to have no author, no date and few words, and the text taken from
    it has to speak as such a page does, or add nothing to the title.
    """
    plain_title = title.translate(_COMPARABLE_CHARACTERS)
    error = _ERROR_TITLE_RE.fullmatch(plain_title)
    if not error and not _CONSENT_TITLE_RE.fullmatch(plain_title):
        return None
    if author or published or _signed_or_dated(tree):
        return None
    words = _comparable(" ".join(_own_texts(tree))).split()
    if len(words) > _MAX_NOTICE_WORDS or sum(map(len, words)) > _MAX_NOTICE_CHARS:
        return None
    text = _comparable(_MARKDOWN_LINK_PARTS_RE.sub(r"\1", body))
    if not error:
        if sum(phrase in text for phrase in _CONSENT_PHRASES) < 2:
            return None
        return _consent_reason()
    spare = set(words) - set(_comparable(title).split())
    only_title = (
        len(spare) <= _MAX_SPARE_WORDS
        and sum(map(len, spare)) <= _MAX_SPARE_CHARS
        and len(text.split()) <= _MAX_NOTICE_WORDS
        and not _PICTURE_MARK_RE.search(body)
    )
    if not only_title and not any(phrase in text for phrase in _ERROR_PAGE_PHRASES):
        return None
    part = "first" if error["first"] else "last"
    return _error_reason(title[error.start(part):error.end(part)])


def _notice_page_elsewhere(tree, title, body):
    """The same two descriptions for a page in any known language, or None.

    No trial has met such a page outside English, so more signs spare an
    article here: see _signed_or_dated_elsewhere(). Below its title the page has
    to use a phrase of an error page or add nothing. It can also give the
    error's number in its title and a name for it in the headline, or the other
    way round. A page that asks for consent has to use two phrases, and four if
    it is longer than a notice.
    """
    # An article's worth of text, or a title longer than a headline, is no
    # notice's, and most pages end here.
    if len(title) > _MAX_HEADLINE_CHARS or len(
        _MARKDOWN_LINK_RE.sub("", body)
    ) > _SAMPLE_CHARS:
        return None
    texts = _own_texts(tree)
    lengths = _notice_lengths(texts)
    if lengths > 2:
        return None
    tables = _notice_tables()
    name, site = _named_part(title, tables.error_title)
    asks_for_consent = not name
    if asks_for_consent:
        name, site = _named_part(title, tables.consent_title)
    if not name or _signed_or_dated_elsewhere(tree, site):
        return None
    plain_name = _plain_line(name)
    # A headline that repeats the title says nothing more than it does.
    text = " ".join(
        line for line in map(
            _plain_line, _MARKDOWN_LINK_PARTS_RE.sub(r"\1", body).split("\n")
        ) if line != plain_name
    )
    if asks_for_consent:
        needed = 2 if lengths < 2 else _LONG_CONSENT_PHRASES
        return _consent_reason() if _most_said(text, tables.consent_text) >= needed else None
    if lengths > 1:
        return None
    # A sentence that goes on after the error's number is about the error, as in
    # a glossary: "Der Fehler 404 ist ein Statuscode".
    number = re.search(r"[45]\d\d", plain_name)
    if number and any(
        re.search(rf"(?<!\d){number[0]} ?[^\W\d_]", line)
        and not tables.error_title.fullmatch(line)
        for line in map(_plain_line, body.split("\n"))
    ):
        return None
    spare = set(_plain_line(" ".join(texts)).split()) - set(_plain_line(title).split())
    only_title = (
        _word_count(spare) <= _MAX_SPARE_WORDS
        and sum(map(len, spare)) <= _MAX_SPARE_CHARS
        and _word_count(text.split()) <= _MAX_NOTICE_WORDS
        and not _PICTURE_MARK_RE.search(body)
    )
    # An article's headline is its title. An error page can have another name for
    # the error there, one of the two with its number: "404" and "Page not found".
    named_twice = any(
        tables.error_title.fullmatch(line) and line != plain_name
        and re.search(r"[45]\d\d", line + plain_name)
        for line in (_plain_line(heading.text_content()) for heading in _headlines(tree, site))
    )
    if only_title or named_twice or _most_said(text, tables.error_text):
        return _error_reason(name)
    return None


def _plain_line(line):
    """A line of the page or of its Markdown, as a title is compared with it."""
    return _folded(_comparable(line.lstrip("# "))).rstrip("。")


def _consent_reason():
    held = "a page asking for consent to cookies"
    return held, f"archive.is returned an error page instead of an article copy: {held}"


def _error_reason(name):
    """The two descriptions of an error page. The site's name stays out of them:
    it can be the site's address."""
    quoted = textwrap.shorten(name, _MAX_QUOTED_TITLE_CHARS, placeholder="…")
    if quoted == "…":
        # A title without spaces is all one word to textwrap.
        quoted = name[:_MAX_QUOTED_TITLE_CHARS - 1] + "…"
    held = f"an error page (title: {quoted})"
    return held, f"archive.is returned {held}"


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


def _saved_timeout(content):
    """Match the archive's whole timeout notice, ignoring its percentage ruler."""
    words = content.xpath(
        ".//text()[not(ancestor::script or ancestor::style or ancestor::noscript)]"
    )
    return bool(re.fullmatch(
        r"Error: Task timed-out after [0-9]+ seconds? of inactivity\.?(?:\s*\d{1,3}%)*",
        " ".join(" ".join(words).split()), re.IGNORECASE,
    ))


def _matches_source(source, requested):
    """Match the publisher address, including its query, in either archive spelling."""
    # An archive lookup quotes the query delimiters as part of its path.
    original = requested.partition("#")[0]
    def key(address):
        parts = urlsplit(address)
        return parts.scheme, parts.netloc.lower(), parts.path, parts.query

    try:
        return key(source) in {
            key(original), key(quote(original, safe=":/%")), key(quote(requested, safe=":/%")),
        }
    except ValueError:
        return False


def _snapshot_details(tree, archived_url, requested_url):
    """Check the wrapper before discarding it. A short link supplies its date in
    the archive's canonical address. Never take a history link from the story.
    """
    headers = tree.xpath("//*[@id='HEADER' and not(ancestor::*[@id='SOLID'])]")
    if len(headers) != 1:
        return None
    header = headers[0]
    addresses = [archived_url, *tree.xpath("/html/head/link[@rel='canonical']/@href")]
    stamp = None
    for address in addresses:
        try:
            parts = urlsplit(address)
        except ValueError:
            return None
        if parts.scheme != "https" or parts.netloc.lower() not in _ARCHIVE_HOSTS:
            return None
        if address == archived_url and re.fullmatch(r"/[A-Za-z0-9]{5}", parts.path):
            continue
        # Keep an unescaped query string with the publisher URL.
        match = re.fullmatch(
            r"https://[^/]+/([0-9]{14}|[0-9]{4}\.[0-9]{2}\.[0-9]{2}-[0-9]{6})/(https?://.+)",
            address, re.IGNORECASE,
        )
        if not match or not _matches_source(match[2], requested_url):
            return None
        value = match[1].replace(".", "").replace("-", "")
        if stamp and stamp != value:
            return None
        stamp = value
    if not stamp or any(
        not _matches_source(value, requested_url)
        for value in header.xpath(".//input[@name='q' and not(ancestor::*[@id='SOLID'])]/@value")
    ):
        return None
    try:
        when = datetime.strptime(stamp, "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    # A request for a particular time can silently return a nearby copy.
    # Where the archive gives its own epoch in milliseconds, check that too.
    for millis in header.xpath(".//input[@name='t' and not(ancestor::*[@id='SOLID'])]/@value"):
        if not re.fullmatch(r"[0-9]{12,13}", millis) or int(millis) // 1000 != when.timestamp():
            return None
    prior = None
    for link in header.xpath(".//a[@href and not(ancestor::*[@id='SOLID'])]"):
        if "".join(link.text_content().split()) == "←prior":
            prior = link.get("href").strip()
            break
    return {"stamp": stamp, "prior": prior}


def _possible_preview(tree, requested_url=None):
    """Measure article prose before the extractor mixes in surrounding text."""
    paid_meta = any(
        (meta.get("name") or meta.get("property") or "").lower()
        in {"article.access", "cxenseparse:wsj-access"}
        and (meta.get("content") or "").strip().lower() == "paid"
        for meta in tree.iter("meta")
    )
    access_values = set()
    if _host(requested_url) == "nytimes.com":
        access_values = {
            node["isAccessibleForFree"]
            for node in _structured_articles(tree, requested_url)
            if type(node.get("isAccessibleForFree")) is bool
        }
        if _nyt_truncation_marker(tree):
            return True
    times_paid = access_values == {False}
    if not paid_meta and not times_paid:
        return False
    if times_paid:
        paragraphs = tree.xpath(
            "//article//section[@name='articleBody']//p"
            "[not(ancestor::aside or ancestor::figure or ancestor::nav)]"
        )
    else:
        paragraphs = tree.xpath("//article//p[@data-type='paragraph']") or tree.xpath(
            "//article//p[not(ancestor::aside or ancestor::figure or ancestor::nav)]"
        )
    prose = []
    for paragraph in paragraphs:
        words = paragraph.xpath(
            ".//text()[not(ancestor::style or ancestor::script or ancestor::noscript)]"
        )
        text = " ".join(" ".join(words).split())
        if text:
            prose.append(text)
        if len(prose) > 2:
            return False
    return bool(prose) and len(" ".join(prose).split()) <= 100


def _nyt_truncation_marker(tree):
    """Whether NYT placed its optimistic truncator inside the article body."""
    return bool(tree.xpath(
        "//article//section[@name='articleBody']"
        "//*[@data-testid and starts-with(@data-testid, 'optimistic-truncator-')]"
    ))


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


def _whole_title(title, page_title):
    """The page's own title, when the title that came out is a cut copy of it.

    The archive writes the page's title into the copy's details, and cuts a
    long one short with an ellipsis.
    """
    if title and page_title and title.endswith(("…", "...")):
        stem = title.rstrip(".…").rstrip()
        if stem and len(page_title) > len(stem) and page_title.startswith(stem):
            return page_title
    return title


def _structured_articles(tree, requested_url):
    """Yield structured article data whose addresses identify the requested page."""
    if not requested_url:
        return
    try:
        expected = urlsplit(requested_url)
        expected_port = expected.port
    except (TypeError, ValueError):
        return
    for script in tree.xpath("/html/head/script[@type]"):
        if (script.get("type") or "").split(";", 1)[0].strip().casefold() != "application/ld+json":
            continue
        try:
            data = json.loads(script.text or "")
        except (TypeError, ValueError, RecursionError):
            continue
        nodes = data if isinstance(data, list) else [data]
        if isinstance(data, dict) and isinstance(data.get("@graph"), list):
            nodes = [*nodes, *data["@graph"]]
        for node in nodes:
            if not isinstance(node, dict):
                continue
            types = node.get("@type")
            types = types if isinstance(types, list) else [types]
            if not any(t in {"Article", "NewsArticle", "ReportageNewsArticle"} for t in types if isinstance(t, str)):
                continue
            addresses = [node.get("url"), node.get("@id"), node.get("mainEntityOfPage")]
            identities = []
            for address in addresses:
                if isinstance(address, dict):
                    address = address.get("@id") or address.get("url")
                if not isinstance(address, str) or not address.strip():
                    continue
                try:
                    absolute = urljoin(requested_url, address)
                    found = urlsplit(absolute)
                    identities.append(
                        found.scheme in {"http", "https"} and not found.username
                        and not found.password and found.port == expected_port
                        and _same_page(absolute, requested_url)
                    )
                except ValueError:
                    identities.append(False)
            if identities and all(identities):
                yield node


def _structured_author_candidates(tree, requested_url):
    """Yield bylines only from structured article data for the requested page."""
    for node in _structured_articles(tree, requested_url):
        people = node.get("author")
        people = people if isinstance(people, list) else [people]
        names = []
        for person in people:
            if isinstance(person, dict):
                kind = person.get("@type")
                kind = kind if isinstance(kind, list) else [kind]
                if any(kind) and "Person" not in kind:
                    break
                person = person.get("name")
            if not isinstance(person, str) or not person.strip():
                break
            names.append(" ".join(person.split()))
        else:
            if names:
                yield "; ".join(names)


def _author_punctuation(tree, author, requested_url=None):
    """Keep an agreeing publisher's author spelling when normalization lost punctuation."""
    if tree is None or not author:
        return author
    candidates = {
        " ".join((meta.get("content") or "").split())
        for meta in tree.xpath("/html/head/meta[@name]")
        if (meta.get("name") or "").strip().casefold() == "author"
        and (meta.get("content") or "").strip()
    }
    candidates.update(_structured_author_candidates(tree, requested_url))
    if len(candidates) != 1:
        return author
    (candidate,) = candidates
    if len(candidate) > _MAX_BYLINE_CHARS or not all(
        char.isalnum() or char.isspace() or unicodedata.category(char).startswith("M")
        or char in ".,'’‘-‐‑–—;&"
        for char in candidate
    ):
        return author

    def letters(value):
        normalized = unicodedata.normalize("NFKC", value).casefold()
        return "".join(char for char in normalized if char.isalnum())

    key = letters(author)
    return candidate if key and letters(candidate) == key else author


def _metadata(metadata, requested_url, archived_url=None, page_title=None, *, tree=None):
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
        "title": _whole_title(_plain(getattr(metadata, "title", None)), page_title),
        "author": _author_punctuation(
            tree, _plain(getattr(metadata, "author", None)), requested_url
        ),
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


def _headline_article(tree):
    """The <article> that holds the page's headline, or None."""
    return next(
        (found for heading in tree.iter("h1")
         if (found := next(heading.iterancestors("article"), None)) is not None),
        None,
    )


def _printed_headline(tree):
    """The headline printed on the page: the first <h1> with words in an article.

    A publisher can give a page another title for the browser's tab and for
    search results. The headline is what a reader of the page sees.
    """
    for heading in tree.iter("h1"):
        if next(heading.iterancestors("article"), None) is not None:
            words = " ".join(heading.text_content().split())
            if words:
                return words if len(words) <= _MAX_HEADLINE_CHARS else None
    return None


def _byline_author(tree):
    """The names after the word "By" in the article that holds the headline.

    For a page whose details name no author: a copy from the archive keeps the
    byline and drops the publisher's metadata. Linked names are read first.
    Only a short line counts, so that a sentence which opens with "By" and a
    link is not taken for one. A byline in plain words is read after that (see
    _plain_byline_author).
    """
    article = _headline_article(tree)
    if article is None:
        return None
    for link in article.iter("a"):
        lead = link.xpath("preceding::text()[normalize-space()][1]")
        line = link.getparent()
        if (
            not lead
            or " ".join(lead[0].split()).rstrip(":") not in {"By", "BY"}
            or line is None
            or len(" ".join(line.text_content().split())) > _MAX_BYLINE_CHARS
            or _belongs_elsewhere(link, article, ())
        ):
            continue
        names, name = [], link
        while name is not None and name.tag == "a":
            words = " ".join(name.text_content().split())
            if not words:
                break
            names.append(words)
            if " ".join((name.tail or "").split()).casefold() not in _BYLINE_JOINERS:
                break
            name = name.getnext()
        if names:
            return ", ".join(names)
    return _plain_byline_author(article)


def _is_name(words):
    """Whether `words` could be one name: a few words, each of them a name's."""
    parts = words.split()
    return (
        0 < len(parts) <= _MAX_NAME_WORDS
        and parts[0][:1].isupper()
        and all(
            _NAME_WORD_RE.fullmatch(part)
            and (part[:1].isupper() or part.casefold() in _NAME_PARTICLES)
            for part in parts
        )
    )


def _plain_byline(words):
    """The names in a line that is the word "By" and names, and nothing more."""
    lead, _, rest = words.partition(" ")
    if lead.rstrip(":") not in {"By", "BY"}:
        return None
    names = _BYLINE_SPLIT_RE.split(rest.strip())
    return names if all(_is_name(name) for name in names) else None


def _text_holder(text):
    """The element a piece of text stands in."""
    element = text.getparent()
    return element.getparent() if text.is_tail else element


def _own_line(element):
    """The element that makes up the line `element` stands in.

    That is `element` itself, or the nearest one above it that does not run on
    inside a line of text, by the same test as _collapse_white_space applies.
    """
    while element is not None:
        runs_on = (
            element.tag in _INLINE_TAGS
            and _spacing_style(element).get("display", "inline") == "inline"
        )
        if not runs_on:
            return element
        element = element.getparent()
    return None


def _plain_byline_author(article):
    """The names of a byline in plain words, a line or two under the headline.

    Some pages print the author's name without a link. Nothing then shows where
    the name ends, so the byline has to be a line of its own that is "By" and
    names and nothing more. A line that says more is passed over, and so is one
    further down the page, where a sentence or a subheading may open with "By".
    """
    headline = next(article.iter("h1"), None)
    if headline is None:
        return None
    texts = [
        text for text in article.xpath(".//text()[normalize-space()]")
        if _text_holder(text).tag not in _UNSHOWN_TEXT_TAGS
    ]
    in_headline = [
        index for index, text in enumerate(texts)
        if any(element is headline for element in
               (_text_holder(text), *_text_holder(text).iterancestors()))
    ]
    if not in_headline:
        return None
    between = 0
    for text in texts[in_headline[-1] + 1:]:
        words = " ".join(text.split())
        if words.split(" ", 1)[0].rstrip(":") in {"By", "BY"}:
            element = _text_holder(text)
            elsewhere = (
                element.tag == "a"
                or element.tag in _ELSEWHERE_TAGS
                or _belongs_elsewhere(element, article, ())
            )
            while not elsewhere and element is not None and element is not article:
                line = " ".join(element.text_content().split())
                if len(line) > _MAX_BYLINE_CHARS:
                    break
                names = _plain_byline(line)
                whole = _own_line(element)
                if names and whole is not None and (
                    " ".join(whole.text_content().split()) == line
                ):
                    return ", ".join(names)
                element = element.getparent()
        between += len(words)
        if between > _MAX_BEFORE_BYLINE_CHARS:
            break
    return None


def _printed_publication_date(tree, saved_at, own_addresses):
    """The date printed with the headline, read from the article's <time> tag.

    For a page whose metadata gives no date: an archive.is copy keeps the
    article's markup and drops the publisher's metadata tags and scripts. The
    first <time> with a date in the <article> that holds the headline counts,
    unless it belongs to something else on the page, is labelled as an update,
    or is the copy's own time of saving.
    """
    article = _headline_article(tree)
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
    if _host(requested_url) == "nytimes.com":
        # A saved page can carry JSON-LD for related stories as well as the
        # article being read. Use a Times date only when its Article node
        # identifies the requested page, as with the paid marker and byline.
        # If matching nodes disagree on the publication day, ignore their
        # JSON-LD dates rather than making the document order decisive.
        nyt_dates = [
            normalised
            for node in _structured_articles(tree, requested_url)
            if node.get("datePublished")
            and (normalised := _normalise_publication_date(node["datePublished"]))
        ]
        if len(set(nyt_dates)) == 1:
            candidates.append(nyt_dates[0])
    else:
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


def _is_author_link(link):
    return "author" in (link.get("rel") or "").casefold().split()


def _byline_block(link):
    """The largest block around an author's link that holds only the byline.

    That is the names and a few words such as "By" and "and". None when the
    words beside the name already run longer than that.
    """
    block = None
    for ancestor in link.iterancestors():
        if ancestor.tag in {"article", "main", "body", "html"}:
            break
        names = sum(
            len(" ".join(name.text_content().split()))
            for name in ancestor.iter("a") if _is_author_link(name)
        )
        words = len(" ".join(ancestor.text_content().split()))
        if words - names > _BYLINE_SPARE_CHARS:
            break
        block = ancestor
    return block


def _drop_author_portraits(tree):
    """Take out the author's portrait, which is part of the byline.

    A link with rel="author" goes to the author's page. A picture inside it is
    the portrait, and so is a picture that stands with it in a block holding
    nothing but the byline. A link left with no words goes as well.
    """
    for link in list(tree.iter("a")):
        if not _is_author_link(link):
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
            continue
        block = _byline_block(link)
        if block is not None:
            for image in list(block.iter("img")):
                if next(image.iterancestors("figure"), None) is None:
                    image.drop_tree()


def _adopt_stray_captions(tree):
    """Give a caption that stands beside its figure to that figure.

    A <figcaption> belongs inside its <figure>. Where a page sets it after the
    block that holds the figure, the two are joined here, so that the caption
    follows its picture and is named with it.
    """
    for caption in list(tree.iter("figcaption")):
        if next(caption.iterancestors("figure"), None) is not None:
            continue
        before = caption.getprevious()
        while before is not None and not isinstance(before.tag, str):
            before = before.getprevious()
        if before is None:
            continue
        figures = [before] if before.tag == "figure" else list(before.iter("figure"))
        if (
            len(figures) == 1
            and figures[0].find(".//img") is not None
            and figures[0].find(".//figcaption") is None
        ):
            figures[0].append(caption)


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
    """Make each picture's caption a block of its own at the end of its figure.

    The extractor drops a <figcaption> as it stands. The block is a paragraph
    on a page that has paragraphs. On a page whose text stands in <div>s, as in
    a copy from the archive, it is a <div>: the extractor reads <div>s as
    paragraphs only while the page holds little text in <p> tags, and captions
    made into paragraphs would be the only such text and end that. The words
    are the publisher's, copied as they stand.
    """
    own_paragraph_text = sum(
        len(words) for paragraph in tree.iter("p") for words in paragraph.itertext()
    )
    tag = "p" if own_paragraph_text >= _PARAGRAPH_TEXT_SWITCH else "div"
    for caption in list(tree.iter("figcaption")):
        figure = next(caption.iterancestors("figure"), None)
        if figure is None or figure.find(".//img") is None:
            continue
        words = _caption_words(caption)
        caption.drop_tree()
        if words:
            block = figure.makeelement(tag)
            block.text = words
            figure.append(block)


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


def _drop_archive_panels(tree, archived_url):
    """Leave the page the archive saved, without the archive's own panels.

    A copy sets the saved page inside the archive's banner, its share panel and
    a ruler. The extractor passes them over when the page holds an article and
    falls back on them when it holds none. A frame the archive's browser could
    not load holds that browser's error page, and goes too.
    """
    content = _saved_page(tree, archived_url)
    if content is None:
        return
    for child in list(content):
        if isinstance(child.tag, str) and re.fullmatch(
            r"(?:\d{1,3}%\s*)+", child.text_content().strip()
        ):
            content.remove(child)
    kept = content
    while kept.tag != "body" and kept.getparent() is not None:
        parent = kept.getparent()
        for sibling in list(parent):
            if sibling is not kept:
                parent.remove(sibling)
        kept = parent
    for frame in tree.xpath("//*[@id='main-frame-error']"):
        if frame.getparent() is not None:
            frame.drop_tree()


def _adopt_headline_header(tree):
    """Move the header that holds the headline into the article beside it.

    Some pages set the headline, the line under it, the date and the lead
    picture in a <header> next to the <article> that holds the text, inside one
    <main>. The extractor reads the article element, and the date is looked
    for where the headline is.
    """
    for heading in tree.iter("h1"):
        if next(heading.iterancestors("article"), None) is not None:
            return
        header = next(heading.iterancestors("header"), None)
        main = next(heading.iterancestors("main"), None)
        if header is None or main is None:
            continue
        articles = list(main.iter("article"))
        if len(articles) == 1 and any(main is above for above in header.iterancestors()):
            articles[0].insert(0, header)
        return


def _drop_supporting_sections(tree):
    """Take out what the page marks as standing beside its main content.

    role="complementary" is the role of an <aside>, which the extractor leaves
    out by its tag.
    """
    for element in tree.xpath("//*[@role]"):
        if (
            "complementary" in element.get("role").casefold().split()
            and element.getparent() is not None
        ):
            element.drop_tree()


def _prepare_page(tree, archived_url, *, is_ft=False):
    """Settle the page's structure, links, pictures and captions, before the extractor reads it.

    Of the pictures, nothing has to be recognised in the finished Markdown
    afterwards, except the marks set here. Returns each picture's real address,
    description and caption by number, for _left_out_pictures() and
    _write_picture_links().
    """
    if not is_ft:
        _drop_archive_panels(tree, archived_url)
        _unwrap_archive_links(tree, archived_url)
    _adopt_headline_header(tree)
    _drop_supporting_sections(tree)
    _drop_author_portraits(tree)
    _adopt_stray_captions(tree)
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


def _closing_label(line):
    """A heading's words, or a short line's that reads as a label, or None."""
    words = line.strip()
    if _HEADING_LINE_RE.match(words):
        return re.sub(r"[*_`]", "", words.lstrip("#")).strip() or None
    if (
        words
        and len(words) <= _MAX_LABEL_CHARS
        and not _MARKDOWN_LINK_RE.search(words)
        and not re.match(r"(?:[-*+>|]|\d+[.)])\s", words)
        and words[-1] not in ".!?…\"”’)"
    ):
        return re.sub(r"[*_`]", "", words).strip() or None
    return None


def _on_site(address, site):
    """Whether an address is on a site, or on a part of it."""
    host = _host(address)
    return bool(host and site) and (
        host == site or host.endswith("." + site) or site.endswith("." + host)
    )


def _closing_link_list(lines, site):
    """Where a labelled list of links that closes the text begins, and what it is.

    Every line of the list holds nothing but links and pictures. At least one
    is a link, because a row of pictures alone can be the article's own, and
    every link leads to the publisher's own site, as links to its other
    stories do: a list of sources leads elsewhere.
    """
    index, links = len(lines), []
    while index and _LINKS_ONLY_LINE_RE.match(lines[index - 1]):
        index -= 1
        links += [
            address
            for words, address in _MARKDOWN_LINK_PARTS_RE.findall(lines[index])
            if words != "image" and not words.startswith("image: ")
        ]
    if not links or not index or not all(_on_site(link, site) for link in links):
        return None
    label = _closing_label(lines[index - 1])
    if label is None:
        return None
    return index - 1, f'a list of links headed "{label}"'


def _closing_related_section(lines):
    """Where a closing section headed "Related ..." begins, and what it is.

    After its heading come only further headings and lines that open with a
    link or a picture, which is how a row of other stories reads.
    """
    for index in range(len(lines) - 1, -1, -1):
        if not _HEADING_LINE_RE.match(lines[index].strip()):
            continue
        heading = _closing_label(lines[index])
        if not heading or not re.match(r"related\b", _comparable(heading)):
            continue
        rest = [line for line in lines[index + 1:] if line.strip()]
        if rest and all(
            _HEADING_LINE_RE.match(line.strip()) or _LINK_LED_LINE_RE.match(line)
            for line in rest
        ):
            return index, f'a section headed "{heading}"'
        return None
    return None


def _closing_author_note(lines, author):
    """Where a closing paragraph that opens with the author's linked name begins."""
    names = {
        _comparable(name)
        for name in re.split(r"\s*[;,]\s*|\s+and\s+", author or "") if name.strip()
    }
    index = len(lines)
    while index and not lines[index - 1].strip():
        index -= 1
    if not index or not names:
        return None
    start = index - 1
    while start and lines[start - 1].strip():
        start -= 1
    opening = re.match(r"\[((?:[^\[\]\\]|\\.)*)\]\(", lines[start].lstrip())
    if opening and _comparable(opening.group(1)) in names:
        return start, "a note about the author"
    return None


def _drop_reading_time(body):
    """Take out a label near the top that only says how long the article is.

    "9 min read" and "Listen · 9:36 min" stand with the headline on the page
    and belong to its controls.
    """
    for count, block in enumerate(re.finditer(r"[^\n]+(?:\n[^\n]+)*", body)):
        if count == _OPENING_BLOCKS:
            break
        if _READING_TIME_RE.fullmatch(_comparable(block.group())):
            before = body[:block.start()].rstrip("\n")
            after = body[block.end():].lstrip("\n")
            if not after.strip():
                return body
            return f"{before}\n\n{after}" if before else after
    return body


def _short_text_note(body, *, is_ft=False):
    """A line for the Retrieval Notes when the text is too short for an article.

    The extractor returns whatever words a page holds. When a copy holds a
    notice and no article, those few words are all there is.
    """
    length = len(body.strip())
    if length >= _SHORT_TEXT_CHARS:
        return None
    if is_ft:
        return f"The text is very short: {length} characters. Check for a notice or preview."
    return (
        f"The text is very short: {length} characters. A saved copy can hold a "
        "notice in place of the article."
    )


def _drop_closing_furniture(body, author=None, site=None):
    """Take out what a page sets after its article, inside the article's own markup.

    That is a note about the author, a list of links to the site's own pages
    under a heading or a label, and a section headed "Related ...". Each goes
    only from the very end of the text, and only while text stays above it. A
    text that ends in more than two such lists of links is an article of lists
    and is left whole. Returns the text and a line for the Retrieval Notes that
    names what went, or None.
    """
    lines, gone, lists = body.split("\n"), [], 0
    while True:
        links = _closing_link_list(lines, site)
        found = (
            links
            or _closing_author_note(lines, author)
            or _closing_related_section(lines)
        )
        if not found or not any(line.strip() for line in lines[:found[0]]):
            break
        lines = lines[:found[0]]
        gone.insert(0, found[1])
        lists += bool(links)
    if not gone or lists > _MAX_CLOSING_LINK_LISTS:
        return body, None
    return (
        "\n".join(lines).rstrip(),
        "Left out at the end of the text: " + "; ".join(gone) + ".",
    )


def _wapo_same_article(address, requested_url):
    """Verify an absolute or publisher-relative address before using its data."""
    if not isinstance(address, str) or not address.strip():
        return False
    try:
        expected = urlsplit(requested_url)
        found = urlsplit(urljoin(requested_url, address))
        return (
            expected.scheme == found.scheme == "https"
            and expected.netloc.lower() in {"washingtonpost.com", "www.washingtonpost.com"}
            and found.netloc.lower() in {"washingtonpost.com", "www.washingtonpost.com"}
            and found.path.rstrip("/") == expected.path.rstrip("/")
            and (not found.query or found.query == expected.query)
        )
    except (TypeError, ValueError):
        return False


def _wapo_plain_comparison(value):
    """Compare article words through Markdown's link and punctuation changes."""
    value = value or ""
    kept, index = [], 0
    while index < len(value):
        if value[index:index + 2] == "](":
            end, depth = index + 2, 1
            while end < len(value) and depth:
                if value[end] == "\\" and end + 1 < len(value):
                    end += 2
                    continue
                if value[end] == "(":
                    depth += 1
                elif value[end] == ")":
                    depth -= 1
                end += 1
            if not depth:
                kept.append("]")
                index = end
                continue
        kept.append(value[index])
        index += 1
    value = unicodedata.normalize("NFKC", "".join(kept)).casefold()
    return "".join(char for char in value if char.isalnum())


def _wapo_article_tree(tree, requested_url, lxml_html):
    """Build an article from the Post's ID-checked, unrestricted page data."""
    canonical = tree.xpath("/html/head/link[@rel='canonical']/@href")
    scripts = tree.xpath("//script[@id='__NEXT_DATA__']/text()")
    if len(canonical) != 1 or not _wapo_same_article(canonical[0], requested_url) or len(scripts) != 1:
        raise ValueError("the Washington Post page did not identify the requested article")
    try:
        data = json.loads(scripts[0])["props"]["pageProps"]["globalContent"]
    except (KeyError, TypeError, ValueError):
        raise ValueError("the Washington Post page did not contain verifiable article data") from None
    if (not isinstance(data, dict) or data.get("type") != "story"
            or not isinstance(data.get("_id"), str) or not data["_id"]
            or not _wapo_same_article(data.get("canonical_url"), requested_url)):
        raise ValueError("the Washington Post page did not identify the requested article")
    if data.get("restricted") is True:
        raise ValueError("the Washington Post returned a restricted article preview")
    if data.get("restricted") is not False:
        raise ValueError("the Washington Post did not say whether the article was restricted")
    elements = data.get("content_elements")
    if not isinstance(elements, list) or not elements:
        raise ValueError("the Washington Post page contained no article content")

    root = lxml_html.Element("html")
    head = tree.find("head")
    if head is None:
        raise ValueError("the Washington Post page did not contain article metadata")
    root.append(copy.deepcopy(head))
    body = lxml_html.Element("body")
    root.append(body)
    main = lxml_html.Element("main")
    body.append(main)
    article = lxml_html.Element("article")
    main.append(article)
    header = lxml_html.Element("header")
    article.append(header)
    headings = tree.xpath("//h1")
    if len(headings) == 1:
        header.append(copy.deepcopy(headings[0]))
    elif isinstance(data.get("headlines"), dict) and isinstance(data["headlines"].get("basic"), str):
        title = lxml_html.Element("h1")
        title.text = data["headlines"]["basic"]
        header.append(title)
    subheadings = tree.xpath('//*[@data-testid="subheadline"]')
    if len(subheadings) == 1:
        header.append(copy.deepcopy(subheadings[0]))

    expected, omitted, missing_images, source_text_count = [], 0, 0, 0

    def append_text(tag, value, *, caption=False):
        nonlocal source_text_count
        if not isinstance(value, str):
            raise ValueError("the Washington Post returned invalid article text")
        try:
            fragment = lxml_html.fragment_fromstring(value, create_parent="div")
        except (ValueError, TypeError, lxml_html.etree.LxmlError):
            raise ValueError("the Washington Post returned invalid article text") from None
        for unwanted in fragment.xpath(".//script|.//style|.//iframe|.//form|.//object|.//embed"):
            unwanted.drop_tree()
        for link in fragment.xpath(".//a[@href]"):
            href = link.get("href")
            try:
                target = urlsplit(urljoin(requested_url, href))
                safe = (not any(ord(char) < 32 or ord(char) == 127 for char in href)
                        and target.scheme in {"http", "https"} and bool(target.hostname)
                        and not target.username and not target.password)
            except (TypeError, ValueError):
                safe = False
            if not safe:
                del link.attrib["href"]
        node = lxml_html.Element(tag)
        node.text = fragment.text
        for child in list(fragment):
            node.append(child)
        article.append(node)
        words = " ".join(node.itertext())
        if _wapo_plain_comparison(words):
            expected.append(words)
            if not caption:
                source_text_count += 1

    for element in elements:
        if not isinstance(element, dict):
            raise ValueError("the Washington Post returned invalid article data")
        kind = element.get("type")
        if kind == "text":
            append_text("p", element.get("content"))
        elif kind == "header":
            level = element.get("level")
            append_text("h" + str(level if type(level) is int and 2 <= level <= 4 else 2),
                        element.get("content"))
        elif kind == "image":
            address = element.get("url")
            try:
                if (not isinstance(address, str) or address != address.strip()
                        or any(ord(char) < 32 or ord(char) == 127 for char in address)):
                    raise ValueError("invalid image URL")
                parts = urlsplit(address)
                _ = parts.port  # Reject a malformed or out-of-range port.
                valid = (parts.scheme in {"http", "https"} and bool(parts.hostname)
                         and parts.username is None and parts.password is None
                         and not any(char.isspace() for char in parts.netloc))
            except (TypeError, ValueError):
                valid = False
            if not valid:
                missing_images += 1
                caption = element.get("caption") or element.get("credits_caption_display")
                if isinstance(caption, str) and caption.strip():
                    append_text("p", _escape_html(caption), caption=True)
                continue
            figure = lxml_html.Element("figure")
            image = lxml_html.Element("img", src=address)
            if isinstance(element.get("alt_text"), str):
                image.set("alt", element["alt_text"])
            figure.append(image)
            caption = element.get("caption") or element.get("credits_caption_display")
            if isinstance(caption, str) and caption.strip():
                text = lxml_html.Element("figcaption")
                text.text = caption
                figure.append(text)
            article.append(figure)
        elif kind in {"inline-ad", "rail-ad", "subscribe-cta"}:
            continue
        elif kind == "custom_embed" and element.get("subtype") == "magnet":
            continue
        elif (kind == "link_list" and isinstance(element.get("title"), str)
              and re.search(r"^\s*(?:sign up|subscribe)\b.*\bnewsletter\b", element["title"], re.I)):
            continue
        elif kind == "oembed_response":
            raw = element.get("raw_oembed")
            if isinstance(raw, dict) and isinstance(raw.get("html"), str) and raw["html"].strip():
                append_text("blockquote", raw["html"])
            else:
                omitted += 1
        else:
            omitted += 1
    if not source_text_count:
        raise ValueError("the Washington Post page contained no article text")
    notes = []
    if missing_images:
        notes.append(f"Left out of the text: {missing_images} picture(s) without a usable image link.")
    if omitted:
        notes.append(f"The publisher included {omitted} embedded element(s) that were not included in the text.")
    credits = data.get("credits") if isinstance(data.get("credits"), dict) else {}
    bylines = credits.get("by") if isinstance(credits.get("by"), list) else []
    authors = [entry.get("name").strip() for entry in bylines
               if isinstance(entry, dict) and isinstance(entry.get("name"), str)
               and entry["name"].strip()]
    published = _normalise_publication_date(data.get("first_publish_date"))
    if not published:
        published = _normalise_publication_date(data.get("publish_date"))
    return root, expected, notes, "; ".join(authors), published


def _extract(html, archived_url, requested_url, content_type=None, *, ft_metadata=None,
             inspect_snapshot=False, wsj_direct=False, wapo_direct=False,
             nyt_direct=False):
    """Use the same text and picture rules for a saved page and a rendered FT article."""
    is_ft = ft_metadata is not None
    source = ("ft_app" if is_ft else "Wall Street Journal" if wsj_direct
              else "Washington Post" if wapo_direct
              else "The New York Times" if nyt_direct else "archive.is")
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
            "error": f"could not inspect the {source} response",
        }
    copy_date = None
    evidence_url = archived_url
    preview = False
    details = {}
    expected_wapo, wapo_notes, wapo_author, wapo_published = [], [], "", None
    if not is_ft:
        title, sample, challenge_markup = _page_signals(tree)
        saved = _saved_page(tree, archived_url)
        if inspect_snapshot and saved is not None:
            snapshot = _snapshot_details(tree, archived_url, requested_url)
            if not snapshot:
                return {"status": "unverified_copy"}
            details["snapshot"] = snapshot
            # A short link remains the base for relative links and images.
            # Only use the verified long form for the copy date and metadata.
            evidence_url = f"https://archive.is/{snapshot['stamp']}/{requested_url}"
        copy_date = _copy_date(sample, evidence_url)
        status, message = _archive_error(
            title, sample, challenge_markup,
            copy=saved is not None, copy_date=copy_date,
            saved_timeout=(
                saved is not None and "timed-out" in sample.lower() and _saved_timeout(saved)
            ),
            # The archive's banner has a date of its own.
            page=tree if saved is None else saved,
        )
        if status:
            if wsj_direct or wapo_direct or nyt_direct:
                description = "a human-check page" if status == "human_check" else "an error page"
                message = f"the {source} returned {description} instead of an article"
            return {"status": status, "error": message, **details}
        if wsj_direct:
            try:
                expected = urlsplit(requested_url)
                canonical = tree.xpath("/html/head/link[@rel='canonical']/@href")
                addresses = [urlsplit(value) for value in canonical]
                valid = bool(addresses) and all(
                    item.scheme == "https"
                    and item.netloc.lower() in {"wsj.com", "www.wsj.com"}
                    and item.path.rstrip("/") == expected.path.rstrip("/")
                    and (not item.query or item.query == expected.query)
                    for item in addresses
                )
            except ValueError:
                valid = False
            if not valid or not tree.xpath("//article"):
                return {"status": "error_page", "error": (
                    "the Wall Street Journal page did not identify the requested article"
                )}
        if nyt_direct:
            try:
                expected = urlsplit(requested_url)
                canonical = tree.xpath("/html/head/link[@rel='canonical']/@href")
                addresses = [urlsplit(urljoin(requested_url, value)) for value in canonical]
                valid = bool(addresses) and all(
                    item.scheme == "https"
                    and item.netloc.lower() in {"nytimes.com", "www.nytimes.com"}
                    and item.path.rstrip("/") == expected.path.rstrip("/")
                    and (not item.query or item.query == expected.query)
                    for item in addresses
                )
            except ValueError:
                valid = False
            if not valid or not tree.xpath("//article//section[@name='articleBody']"):
                return {"status": "error_page", "error": (
                    "The New York Times page did not identify the requested article"
                )}
        if wapo_direct:
            try:
                tree, expected_wapo, wapo_notes, wapo_author, wapo_published = _wapo_article_tree(
                    tree, requested_url, lxml_html
                )
            except ValueError as exc:
                return {"status": "error_page", "error": str(exc)}
        else:
            preview = _possible_preview(tree)

    page_title = " ".join(" ".join(tree.xpath("//head/title//text()")).split())
    if not is_ft and not preview and _host(requested_url) == "nytimes.com":
        preview = _possible_preview(tree, requested_url)
    pictures = _prepare_page(tree, archived_url, is_ft=is_ft)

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
            if not is_ft:
                metadata = trafilatura.extract_metadata(tree, default_url=archived_url)
        except (ValueError, TypeError, UnicodeError, etree.LxmlError) as e:
            return {
                "status": "parser_error",
                "error_type": type(e).__name__,
                "error": f"could not extract article content from the {source} page",
                "stderr": stderr_capture.getvalue(),
                "stdout_chars": len(stdout_capture.getvalue()),
            }

    if is_ft:
        # These fields came from the same ID-checked article as the body.
        article_metadata = {
            "title": _plain(ft_metadata.get("title")),
            "author": _plain(ft_metadata.get("author")),
            "published": _normalise_publication_date(ft_metadata.get("published")),
            "site": "Financial Times",
        }
        metadata_verified = True
    else:
        article_metadata, metadata_verified = _metadata(
            metadata, requested_url, evidence_url, page_title, tree=tree
        )
        if metadata_verified:
            article_metadata["title"] = (
                _printed_headline(tree) or article_metadata["title"]
            )
            if not article_metadata["author"]:
                article_metadata["author"] = _byline_author(tree)
            if wapo_direct:
                article_metadata["site"] = "The Washington Post"
                if wapo_author:
                    article_metadata["author"] = wapo_author
            if nyt_direct:
                article_metadata["site"] = "The New York Times"
    # A page read from its publisher had to identify the article already. A page
    # that gave no text or a likely preview is reported as that.
    if body and not (is_ft or preview or wsj_direct or wapo_direct or nyt_direct):
        author = _plain(getattr(metadata, "author", None))
        published = _article_published_date(tree, evidence_url, requested_url)
        notice = _notice_page(tree, page_title, body, author, published)
        if not (notice or author or published):
            notice = _notice_page_elsewhere(tree, page_title, body)
        if notice:
            return {
                "status": "error_page",
                "error": _failure_reason(*notice, saved is not None, copy_date),
                "stderr": stderr_capture.getvalue(),
                "stdout_chars": len(stdout_capture.getvalue()),
                **details,
            }
    notes = list(wapo_notes)
    if body:
        notes.extend(_left_out_pictures(body, pictures))
        if preview:
            if _host(requested_url) == "nytimes.com" and _nyt_truncation_marker(tree):
                notes.append(
                    "Possible article preview: the New York Times page includes "
                    "its optimistic-truncator markup inside the article body."
                )
            else:
                notes.append(
                    "Possible article preview: the page marks the article as paid "
                    "and shows at most two short paragraphs of article text."
                )
            details["possible_preview"] = True
        # The title is None here unless it is tied to the article, which is
        # also when the result's header shows it.
        body = _write_picture_links(body, pictures, article_metadata["title"])
        body = _drop_repeated_headline(body, article_metadata["title"])
        body = _drop_reading_time(body)
        body, closing = _drop_closing_furniture(
            body, article_metadata["author"], _host(requested_url)
        )
        if closing:
            notes.append(closing)
        short = _short_text_note(body, is_ft=is_ft)
        if short:
            notes.append(short)
    if wapo_direct:
        combined = _wapo_plain_comparison(body)
        cursor = 0
        for text in expected_wapo:
            expected = _wapo_plain_comparison(text)
            position = combined.find(expected, cursor)
            if position < 0:
                return {"status": "error_page", "error": (
                    "the Washington Post article could not be extracted without dropping text"
                )}
            cursor = position + len(expected)
    if metadata_verified and not is_ft:
        article_metadata["published"] = _article_published_date(
            tree, evidence_url, requested_url
        ) or wapo_published
    archive_source = None if is_ft else _archive_source_url(evidence_url)
    return {
        **details,
        "status": "ok",
        "body": body,
        "metadata": article_metadata,
        "metadata_verified": metadata_verified,
        "archive_source_mismatch": bool(
            archive_source and not _same_page(archive_source, requested_url)
        ),
        "copy_date": copy_date,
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
            html, request["archived_url"], request["requested_url"], content_type,
            ft_metadata=request.get("ft_metadata"),
            inspect_snapshot=request.get("inspect_snapshot", False),
            wsj_direct=request.get("wsj_direct", False),
            wapo_direct=request.get("wapo_direct", False),
            nyt_direct=request.get("nyt_direct", False),
        )
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as e:
        print(f"invalid extractor request: {type(e).__name__}", file=sys.stderr)
        return 2
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False).encode("utf-8"))
    sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
