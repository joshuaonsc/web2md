"""Isolated Trafilatura worker for article2md.

This entry point intentionally imports no MCP server or application modules.
It receives a length-prefixed HTML document on stdin and returns one JSON
object on stdout.
"""

import codecs
import copy
import contextlib
import io
import json
import re
import sys
import unicodedata
import warnings
from collections import Counter
from datetime import datetime, timezone
from email.message import Message
from html import escape as _escape_html, unescape as _unescape_html
from typing import NamedTuple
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
# A link's mark in the text: the first sign, a number, a colon, the link's
# words and the second sign. The first pair that the page does not use is
# taken, so that no word of the page can be read as a mark.
_LINK_SIGNS = ("⟦⟧", "⦃⦄", "⦅⦆", "⟬⟭", "⧼⧽")
# Spaces that are not HTML's white space, the non-breaking one among them.
_HARD_SPACE_RE = re.compile("[\u00a0\u2000-\u200a\u202f\u205f\u3000]")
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
# Tags that run on inside a line of text without being text, and the display
# styles that leave a tag's own way of running on as it is.
_RUNNING_TAGS = _INLINE_TAGS | {"data", "img", "label", "output", "picture", "source", "wbr"}
# Tags that set words apart by their look.
_EMPHASIS_TAGS = {
    "b", "del", "em", "i", "s", "strike", "strong", "sub", "sup", "u",
}
_RUNNING_STYLES = {"contents", "initial", "revert", "unset"}
# Elements whose words are no part of a line of text: controls, drawings and
# what is not shown.
_NO_TEXT_TAGS = _UNSHOWN_TEXT_TAGS | {
    "audio", "button", "canvas", "iframe", "input", "object", "select", "svg",
    "textarea", "video",
}
# Tags whose words the extractor reads on any page.
_READ_TAGS = {
    "blockquote", "dd", "dt", "h1", "h2", "h3", "h4", "h5", "h6", "li", "p",
    "td", "th",
}
# What a page sets beside its text, by the element's tag or by a word in the
# names a publisher gives it.
_BESIDE_TEXT_TAGS = {
    "article", "aside", "dialog", "figcaption", "figure", "footer", "form", "menu",
    "nav",
}
_BESIDE_TEXT_ATTRIBUTES = (
    "id", "class", "aria-label", "aria-labelledby", "data-component", "data-testid",
)
_BESIDE_TEXT_NAME_RE = re.compile(
    r"(?<![a-z0-9])(?:ads?|advert\w*|author|banner|bio|byline|captions?|comments?|"
    r"consent|cookies?|credits?|embed|footer|gallery|gateway|message|meta|"
    r"newsletters?|overlay|paywall|promos?|recirc\w*|recommended|related|"
    r"shar(?:e|ing)|signup|slides?|slideshow|social|sponsor\w*|subscribe|tags|"
    r"trending|truncator|widget)(?![a-z0-9])"
)
_NAME_JOINT_RE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
# How a page marks words that only a screen reader gives out, or nobody sees.
_UNSEEN_RE = re.compile(
    r"(?:^|\s)(?:d-none|hidden|hide|is-hidden)(?=[\s;])|visually-?hidden|sr-only|"
    r"screen-?reader|clip(?:-path)?\s*:|visibility\s*:\s*hidden|"
    r"(?:^|;)\s*(?:height|width)\s*:\s*1px|(?:^|;)\s*display\s*:\s*none|"
    r"(?:^|;)\s*(?:max-)?(?:height|width)\s*:\s*0(?:px)?\s*(?:;|$)|"
    r"(?:^|;)\s*(?:left|text-indent)\s*:\s*-\d{4,}", re.IGNORECASE,
)
# The end of a sentence, or of the words that lead into a quotation or a list.
# A footnote mark or an end sign may follow a full stop, except after a digit,
# where it would be the rest of a number.
_SENTENCE_END_RE = re.compile(
    r"[.!?…:][\"'”’)\]]*$|"
    r"(?<!\d)[.!?…][\"'”’)\]]*(?:\s*(?:\[?\d{1,3}\]?|[*†‡■♦]))+$"
)
# What stands between the names in a row of links or a byline.
_JOINING_WORDS_RE = re.compile(r"(?:[\W_]|\b(?:and|by|or)\b)*", re.IGNORECASE)
# How a line opens that is about using the site, and not part of a story.
_ABOUT_THE_SITE_RE = re.compile(
    r"(?:already (?:a|have)|"
    r"by (?:clicking|continuing|registering|signing up|submitting|subscribing)|"
    r"(?:click|tap) here|download (?:our|the)|follow (?:us|\S+(?: \S+){0,2} on)|"
    r"get (?:more|our|the (?:best|latest))|join (?:our|us)|(?:log|sign) (?:in|up)|"
    r"(?:please|you) (?:agree|log|sign|subscribe)|read (?:also|more)|"
    r"register (?:for|here|now|to)|see also|share (?:on|this|your)|"
    r"story continues|subscribe|this (?:article|story) (?:is more than \d|was saved)|"
    r"this site is protected|you have \d+ (?:free )?(?:articles?|stories)|want (?:more|to (?:get|read|receive|stay)))\b",
    re.IGNORECASE,
)
# The label over links that a site sets beside its articles.
_SITE_LIST_LABEL_RE = re.compile(
    r"(?:about the authors?|(?:[\d,]+ )?comments?$|editors['’] picks|follow us|"
    r"more (?:from|in|on|stories)|most (?:popular|read|viewed)|newsletters?|"
    r"(?:from )?our partners|(?:from |around |from around )the web|paid content|"
    r"ad(?:vertiser)? content|promoted|recommended|related|share (?:on|this)|"
    r"sponsored|subscribe|topics|trending|(?:what to )?read (?:more|next)|"
    r"you (?:may|might))\b", re.IGNORECASE,
)
# Links to these are how a page offers to share a story, to follow the site or
# to fetch its app. They do not make a list one of outside sources.
_SHARING_HOSTS = {
    "apps.apple.com", "bsky.app", "facebook.com", "flipboard.com",
    "getpocket.com", "iheart.com", "instagram.com", "itunes.apple.com", "line.me",
    "linkedin.com", "music.amazon.com", "news.ycombinator.com", "open.spotify.com",
    "overcast.fm", "pca.st", "pinterest.com", "play.google.com", "pocketcasts.com",
    "podcasts.apple.com", "reddit.com", "t.me", "telegram.me", "threads.com",
    "threads.net", "tiktok.com", "tumblr.com", "twitter.com", "wa.me",
    "whatsapp.com", "x.com", "youtube.com",
}
# Lines that end in a full stop and are no sentences: a date and time, and a
# line on copyright.
_DATE_LINE_RE = re.compile(
    r"(?:(?:first |last |originally )?(?:modified|posted|published|updated)|"
    r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.? \d)\b"
    r".{0,60}\b[ap]\.m\.", re.IGNORECASE,
)
_DATE_END_RE = re.compile(r"\b[ap]\.m\.$", re.IGNORECASE)
_COPYRIGHT_RE = re.compile(r"©|\bcopyright 20|\ball rights reserved\b", re.IGNORECASE)
# A passage shorter than this is a label with a full stop.
_MIN_PASSAGE_WORDS = 4
# Of the passages missing from the text the Retrieval Notes quote this many,
# and this many words of each.
_MAX_MISSING_QUOTED = 3
_MISSING_OPENING_WORDS = 8
# The page of one of the site's authors.
_AUTHOR_PAGE_RE = re.compile(
    r"/(?:authors?|by|contributors?|people|profiles?|staff)/", re.IGNORECASE
)
# A page without a marked article is looked over for lost text only if this many
# passages came through and this share of them stands in one element.
_MIN_STORY_PASSAGES = 3
_STORY_SHARE = 2 / 3
# A page beyond these is left alone, for the time it would take. No single story
# comes near them.
_MAX_STORY_LINES = 10_000
_MAX_STORY_CHARS = 500_000
# Tags of the parts of a page that hold no story, and of lists, which are rows of
# links or comments when they hold all that came through.
_OUTSIDE_STORY_TAGS = {"aside", "dialog", "figure", "footer", "header", "nav"}
_LIST_TAGS = {"dl", "ol", "ul"}
# A publisher's names for the element that holds a story's text, for one that
# holds what readers wrote or other stories, and for one post of several.
_TEXT_NAME_RE = re.compile(
    r"(?:article|blog|entry|news|post|story)[-_]*(?:body|content|copy|text)|"
    r"\b(?:body|full|main)[-_]?text|field-body", re.IGNORECASE,
)
_READERS_PART_RE = re.compile(
    r"(?:^|\s)(?:comments?(?!-(?:closed|open))|disqus|recommended|related|replies|"
    r"trending)(?![a-z0-9])", re.IGNORECASE,
)
_POST_NAME_RE = re.compile(
    r"(?:^|\s)(answer|card|comment|entry|item|message|msg|post|reply|response|result|"
    r"review|story|teaser|thread|topic)[-_]?\d*(?=\s|$)", re.IGNORECASE,
)
_POST_KIND_RE = re.compile(r"/(?:Answer|Comment|Question|Review|\w*Article|\w*Posting)$")
_FORUM_DATA_RE = re.compile(
    r'"@type"\s*:\s*(?:\[[^\]]*)?"(?:CollectionPage|DiscussionForumPosting|QAPage|'
    r'SearchResultsPage)"'
)
# What stands with every post or story in a row: its date or its age, a name, or
# a button. It is looked for in short lines.
_STAMP_LINE_RE = re.compile(
    r"\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.? \d|"
    r"\b\d{1,2}(?:st|nd|rd|th)? (?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)|"
    r"\b\d{4}-\d\d-\d\d\b|\b\d{1,2}([/.])\d{1,2}\1\d{2,4}\b|\b\d{1,2}:\d\d\b|"
    r"\b(?:\d+|an?) ?(?:s|sec|seconds?|m|min|minutes?|h|hrs?|hours?|d|days?|w|weeks?|"
    r"months?|y|years?) ago\b|\b(?:today|yesterday)\b|"
    r"^(?:by|posted|written) |\b(?:said|says|writes|wrote):?$|"
    r"^(?:comments?|continue reading|like|permalink|quote|read more|reply|report|share)\b|"
    r"\b\d+ (?:comments?|likes?|points?|posts?|replies|votes?)\b", re.IGNORECASE,
)
# A label that opens what readers wrote, or closes the story.
_READERS_LABEL_RE = re.compile(
    r"(?:(?:\d[\d,]*|no) )?(?:comments?|replies|responses?|thoughts? on|"
    r"comentários?|comentarios?|commentaires?|commenti|kommentare?|reacties)\b|"
    r"(?:filed under|join the (?:conversation|discussion)|keep reading|share|tag(?:s|ged)?|"
    r"up next|what do you think)\b|(?:add|leave|post|write) (?:a|your) (?:comment|reply)\b",
    re.IGNORECASE,
)
# The opening of a short line about a picture or about the post itself.
_ABOUT_THE_POST_RE = re.compile(
    r"(?:categor(?:y|ies)|credits?|filed|illustrations?|images?|photo(?:graph)?(?:s|y)?|"
    r"pictures?|posted|published|sources?|tag(?:s|ged)|updated|videos?|written)"
    r"(?::| (?:as|by|courtesy|from|in|on|under)\b).{0,100}$", re.IGNORECASE,
)
# A label over the outside sources that close a story.
_SOURCES_LABEL_RE = re.compile(
    r"(?:documents|further reading|(?:foot|end)?notes|references|sources)\b", re.IGNORECASE
)
_ADVERTISEMENT_RE = re.compile(
    r"(?:(?:story|article) continues below (?:this )?)?ad(?:vertisement|vertising)?\W*",
    re.IGNORECASE,
)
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


def _archive_error(title, sample, challenge_markup, copy=False, copy_date=None,
                   *, saved_timeout=False):
    """("human_check" or "error_page", message) when the page is no article.

    A human-check page is a short page, known by its wording: one phrase near
    the top of a page that carries a check's markup, two phrases anywhere, or
    one phrase that only a bot check uses. The last two are for a saved copy,
    which can itself be a check page whose markup is gone. A page saying the
    visitor was blocked has no markup to go by, so two of its phrases on a
    short page mark it. A page with an article's worth of text is never one:
    an article can quote the wording, and any link address can hold the word
    "challenge".

    The message says where the page was found. Inside a copy it is what the
    site showed the archive when the copy was made: the archive has a copy, and
    another call reads the same one. Without a copy around it the archive
    itself answered with the page. The message holds no address, because the
    server writes its first line to the call log.
    """
    def found(status, held, returned):
        if not copy:
            return status, returned
        dated = f" (archive copy date: {copy_date})" if copy_date else ""
        return (
            status,
            f"the copy saved in archive.is holds {held} in place of the "
            f"article{dated}",
        )

    if copy and saved_timeout:
        return found("error_page", "a capture timeout error page", None)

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
        return found(
            "human_check",
            "a human-check page",
            "archive.is returned a human-check page instead of an article copy",
        )
    if short_page and sum(phrase in whole for phrase in _BLOCK_PAGE_PHRASES) >= 2:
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


def _has_paragraphs(tree):
    """Whether a page holds enough text in <p> tags to be read by them alone."""
    return sum(
        len(words) for paragraph in tree.iter("p") for words in paragraph.itertext()
    ) >= _PARAGRAPH_TEXT_SWITCH


def _keep_captions(tree):
    """Make each picture's caption a block of its own at the end of its figure.

    The extractor drops a <figcaption> as it stands. The block is a paragraph
    on a page that has paragraphs. On a page whose text stands in <div>s, as in
    a copy from the archive, it is a <div>: the extractor reads <div>s as
    paragraphs only while the page holds little text in <p> tags, and captions
    made into paragraphs would be the only such text and end that. The words
    are the publisher's, copied as they stand.
    """
    tag = "p" if _has_paragraphs(tree) else "div"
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


class _Line(NamedTuple):
    """One line of a page's text, broken where a browser would break it."""

    words: str
    unlinked: str  # the words that stand outside its links
    links: list
    block: object  # the element the line stands in


def _text_lines(container):
    """The lines of text in an element, in the order of the page.

    A line runs on through the tags inside it, by the test that
    _collapse_white_space applies, and ends at a <br> and where any other tag
    begins or ends.
    """
    from lxml import etree  # _extract() has already reported it if missing

    lines, words, unlinked, links = [], [], [], []
    blocks, open_links = [container], []

    def end_line():
        line = " ".join("".join(words).split())
        if line:
            outside = " ".join("".join(unlinked).split())
            lines.append(_Line(line, outside, list(links), blocks[-1]))
        for held in (words, unlinked, links):
            held.clear()

    def take(text):
        if not text:
            return
        words.append(text)
        if not open_links:
            unlinked.append(text)
        elif open_links[-1] not in links:
            links.append(open_links[-1])

    walk = etree.iterwalk(container, events=("start", "end", "comment", "pi"))
    for event, element in walk:
        if event in {"comment", "pi"}:
            take(element.tail)
            continue
        display = _spacing_style(element).get("display", "inline")
        shown = element.tag not in _NO_TEXT_TAGS and display != "none"
        block = shown and element.tag != "br" and not (
            element.tag in _RUNNING_TAGS
            and (display.startswith("inline") or display in _RUNNING_STYLES)
        )
        if event == "start":
            if not shown:
                walk.skip_subtree()
                continue
            if block or element.tag == "br":
                end_line()
            if block and element is not container:
                blocks.append(element)
            if element.tag == "a":
                open_links.append(element)
            take(element.text)
            continue
        if block:
            end_line()
        if element is container:
            break
        if block:
            blocks.pop()
        if shown and element.tag == "a":
            open_links.pop()
        take(element.tail)
    return lines


def _article_element(tree):
    """The <article> that holds the headline, or the only one on the page."""
    article = _headline_article(tree)
    if article is not None:
        return article
    outer = [
        found for found in tree.iter("article")
        if next(found.iterancestors("article"), None) is None
    ]
    return outer[0] if len(outer) == 1 else None


def _is_unseen(element):
    """Whether a page keeps an element's words from sight, or from screen readers."""
    return (
        element.get("hidden") is not None
        or element.get("aria-hidden") == "true"
        or bool(_UNSEEN_RE.search(f"{element.get('class')};{element.get('style')}"))
    )


def _is_heading_s_id(element, name):
    """Whether an id only repeats the heading inside the element.

    Sections of a text are often named so: "social-security" says nothing about
    the kind of box it is. A heading such as "Related stories" still does.
    """
    heading = next(element.iter("h1", "h2", "h3", "h4", "h5", "h6"), None)
    if heading is None:
        return False
    words = " ".join(heading.text_content().split())
    own, given = (
        re.sub(r"[\W_]+", "-", text.casefold()).strip("-") for text in (words, name)
    )
    return "-" in own and own == given and not (
        _SITE_LIST_LABEL_RE.match(words) or _ABOUT_THE_SITE_RE.match(words)
    )


def _all_of_its_text(element):
    return len(element.text_content())


def _beside_the_text(article, is_read=lambda element: False, size=_all_of_its_text):
    """The elements in an article that hold something other than its text.

    `is_read` tells of an <article> inside this one whether its words are in
    the extracted text: an entry of a live blog is, a card for another story is
    not. The others are known by their tag, by the name the publisher gave them, or by
    being out of sight. A name counts only on an element with less than half of
    the article's words: a larger one is a wrapper around the text, whatever it
    is called.
    """
    found, half = set(), size(article) / 2
    for element in article.iterdescendants():
        if not isinstance(element.tag, str):
            continue
        names = " ".join(
            element.get(name) or "" for name in _BESIDE_TEXT_ATTRIBUTES
            if not (name in ("id", "aria-labelledby")
                    and _is_heading_s_id(element, element.get(name) or ""))
        )
        if (
            element.tag in _BESIDE_TEXT_TAGS
            and not (element.tag == "article" and is_read(element))
        ) or _is_unseen(element) or (
            _BESIDE_TEXT_NAME_RE.search(_NAME_JOINT_RE.sub(" ", names).lower())
            and size(element) < half
        ):
            found.add(element)
    return found


def _article_lines(article, is_read=lambda element: False):
    """The lines of an article's text, without what the page sets beside it."""
    beside = _beside_the_text(article, is_read)
    return [
        line for line in _text_lines(article)
        if line.block not in beside
        and not any(above in beside for above in line.block.iterancestors())
    ]


def _is_prose(line):
    """Whether a line reads as part of the article's text.

    It ends as a sentence does and says something outside its links. A byline,
    a row of links after a label such as "Read more:" and a line about using
    the site do not count.
    """
    outside, label = line.unlinked, line.words.partition(":")[0]
    if len(label) <= _MAX_LABEL_CHARS:
        outside = outside.removeprefix(f"{label}:")
    return bool(
        _SENTENCE_END_RE.search(line.words)
        and not _JOINING_WORDS_RE.fullmatch(outside)
        and not _ABOUT_THE_SITE_RE.match(line.words)
        and not (
            re.match(r"follow\b", line.words, re.IGNORECASE) and line.links
            and all(_is_sharing_host(_host(link.get("href"))) for link in line.links)
        )
    )


def _is_sharing_host(host):
    """Whether a host is one of the services an article is shared or heard on."""
    return any(
        host == sharing or (host or "").endswith("." + sharing)
        for sharing in _SHARING_HOSTS
    )


def _opens_with_an_author(line, site):
    """Whether a line opens with a link to an author's page, as a note on one does."""
    if not line.links:
        return False
    first = line.links[0]
    address = _link_target(first, f"https://{site}/")
    return line.words.startswith(" ".join(first.text_content().split())) and (
        _is_author_link(first)
        or bool(_on_site(address, site) and _AUTHOR_PAGE_RE.search(address))
    )


def _leads_away(link, site):
    """Whether a link leads to another site, one for sharing links not counted."""
    host = _host(link.get("href"))
    return bool(host) and not _on_site(link.get("href"), site) and not (
        _is_sharing_host(host)
    )


def _source_lists(article, lines, site):
    """The article's lists of outside sources, each with the places of its lines.

    Most of such a list's links lead to other sites, and none of its links
    holds a picture or a heading, as a story card's does. A list under a label
    that a site puts over its own links is none.
    """
    lists = {}
    for index, line in enumerate(lines):
        outermost = None
        for above in (line.block, *line.block.iterancestors()):
            if above is article:
                break
            if above.tag in {"ol", "ul"}:
                outermost = above
        if outermost is not None:
            lists.setdefault(outermost, []).append(index)
    found = []
    for outermost, indexes in lists.items():
        links = [link for index in indexes for link in lines[index].links]
        label = lines[indexes[0] - 1].words if indexes[0] else ""
        if (
            sum(_leads_away(link, site) for link in links) * 2 > len(links)
            and all(map(_is_plain_link, links))
            and not (
                len(label) <= _MAX_LABEL_CHARS and _SITE_LIST_LABEL_RE.match(label)
            )
        ):
            found.append((outermost, indexes))
    return found


def _links_in_sentences(article, lines, site, has_paragraphs):
    """The links that stand in sentences, where the extractor reads the words."""
    return [
        link for line in lines
        if _is_prose(line) and not _opens_with_an_author(line, site)
        and _is_read(line.block, article, has_paragraphs)
        and line.links and not _follows_a_block(line)
        for link in line.links
    ]


def _free_signs(tree):
    """The first pair of signs for a link's mark that the page does not use, or None."""
    used = set(_unescape_html("".join(tree.itertext())))
    return next((pair for pair in _LINK_SIGNS if not used & set(pair)), None)


def _is_plain_link(link):
    """Whether a link holds words in one line, and no picture or block of text."""
    words = link.text_content().strip()
    return bool(words) and "\n" not in words and all(
        not isinstance(inside.tag, str)
        or inside.tag in _INLINE_TAGS | _NO_TEXT_TAGS
        for inside in link.iterdescendants()
    )


def _base_address(tree, archived_url):
    """The address that the page's relative links start from."""
    page = archived_url or ""
    try:
        base = urljoin(page, next(iter(tree.xpath("//base/@href")), "").strip())
        return base if urlsplit(base).scheme in {"http", "https"} else page
    except ValueError:
        return page


def _link_target(link, base):
    """The whole address a link leads to, or None for one that stays on the page."""
    href = (link.get("href") or "").strip()
    if not href or re.match(r"#|javascript:", href, re.IGNORECASE):
        return None
    try:
        return urljoin(base, href)
    except ValueError:
        return None


def _is_read(block, article, has_paragraphs):
    """Whether the extractor reads the words that stand in a block.

    On a page of paragraphs it passes over words that stand in a <div> of
    their own and gives only the links among them. Those stay links, so that
    nothing more is lost there.
    """
    while block.tag in _INLINE_TAGS:
        block = block.getparent()
    if block.tag == "div" and not has_paragraphs:
        return True
    while block is not article:
        if block.tag in _READ_TAGS:
            return True
        block = block.getparent()
    return False


def _follows_a_block(line):
    """Whether a line's words come straight after a block, with no <br> between.

    The extractor does not read such loose words. It does find a link among
    them, and reads on from there, so the link has to stay one.
    """
    before = line.links[0]
    while before.getparent() is not None and before is not line.block and (
        before.getparent() is not line.block
    ):
        before = before.getparent()
    for earlier in before.itersiblings(preceding=True):
        if earlier.tag == "br":
            return False
        if isinstance(earlier.tag, str) and earlier.tag not in _RUNNING_TAGS:
            return True
    return False


def _reads_as_menu(box, links):
    """Whether the extractor drops a box for its links, by its own measure."""
    size = len(" ".join(box.text_content().split()))
    last = box.getnext() is None
    limit = (60 if last else 30) if box.tag == "p" else (300 if last else 100)
    if not links or size >= limit:
        return False
    lengths = [
        len(words) for link in links if (words := " ".join(link.text_content().split()))
    ]
    short = sum(length < 10 for length in lengths)
    return (
        not lengths or sum(lengths) > size * 0.8
        or len(lengths) > 1 and short > len(lengths) * 0.8 and sum(lengths) > size * 0.02
        or box.tag == "div" and len(box) >= 3 and size < 100
    )


def _keep_boxes(addresses):
    """Leave links unmarked in a box that would be dropped for the links left over.

    A long link in a sentence can be all that keeps the extractor from taking a
    box with a row of tags or share links in it for a menu.
    """
    boxes = dict.fromkeys(
        box for link in addresses for box in link.iterancestors("div", "ol", "p", "ul")
    )
    changed = True
    while changed:
        changed = False
        for box in boxes:
            links = list(box.iter("a"))
            left = [link for link in links if link not in addresses]
            if len(left) < len(links) and _reads_as_menu(box, left) and (
                not _reads_as_menu(box, links)
            ):
                for link in links:
                    addresses.pop(link, None)
                changed = True


def _move_spaces_out(element):
    """Set spaces at the ends of an element's words outside it.

    The extractor does this for bold and italic words, whose signs are none
    with a space inside them. It cannot see a space that stands behind a mark.
    """
    if len(element) == 0:
        words = (element.text or "").strip()
        if not words:
            if element.text and element.getparent() is not None:
                element.drop_tag()
            return
        start = element.text[:len(element.text) - len(element.text.lstrip())]
        end = element.text[len(element.text.rstrip()):]
        element.text = words
    else:
        first, tail = element.text or "", element[-1].tail or ""
        start = first[:len(first) - len(first.lstrip())]
        end = tail[len(tail.rstrip()):]
        if start:
            element.text = first.lstrip() or None
        if end:
            element[-1].tail = tail.rstrip() or None
    if end:
        element.tail = end + (element.tail or "")
    if start:
        earlier = element.getprevious()
        if earlier is not None:
            earlier.tail = (earlier.tail or "") + start
        else:
            element.getparent().text = (element.getparent().text or "") + start


def _mark_hard_spaces(line, signs):
    """Write the hard spaces in an element's own line as numbers between the signs.

    The extractor turns them into plain spaces in a paragraph that has no tags
    inside it, which is what a paragraph becomes once its links are marked.
    """
    def marked(text):
        return _HARD_SPACE_RE.sub(lambda space: str(ord(space[0])).join(signs), text)

    for element in line.iter():
        if element.text and _own_line(element) is line:
            element.text = marked(element.text)
        if element is not line and element.tail and _own_line(element.getparent()) is line:
            element.tail = marked(element.tail)


def _hide_links(tree, archived_url, site):
    """Set the links in the article's text aside, so that their sentences stay.

    The extractor takes a short block that is mostly links for a menu and drops
    it, whatever it says. Each link in a sentence, and each in a list of
    outside sources, is written here as its words between two signs with a
    number, which _restore_links() turns back into the link. No tag changes
    its kind, because that would change how the extractor reads the page (see
    _keep_captions). Other links stay links, so that menus, share buttons and
    lists of the site's own stories are still known by them.

    Returns a copy of the page with the marks, the two signs, and the links'
    addresses by number. The page itself is left alone: its details are read
    from it afterwards.
    """
    signs = _free_signs(tree)
    if signs is None or _article_element(tree) is None:
        return tree, "", []
    hidden = copy.deepcopy(tree)
    article = _article_element(hidden)
    lines = _article_lines(article)
    links = _links_in_sentences(article, lines, site, _has_paragraphs(hidden))
    for _list, indexes in _source_lists(article, lines, site):
        links += [link for index in indexes for link in lines[index].links]
    return _write_marks(tree, hidden, links, signs, archived_url)


def _write_marks(tree, hidden, links, signs, archived_url):
    """Write these links of `hidden`, a copy of the page, as marks (see _hide_links)."""
    base, has_paragraphs = _base_address(tree, archived_url), _has_paragraphs(hidden)
    addresses = {}
    for link in links:
        address = _link_target(link, base)
        written = any(above.tag in _SPACING_KEPT_TAGS for above in link.iterancestors())
        if address is not None and not written and _is_plain_link(link):
            addresses[link] = address
    for line in dict.fromkeys(map(_own_line, addresses)):
        # The extractor would hang the words that follow on a link without any.
        for link in list(line.iter("a")):
            if not link.text_content().strip() and link.find(".//img") is None and (
                _own_line(link) is line
            ):
                link.drop_tag()
    _keep_boxes(addresses)
    if not addresses:
        return tree, "", []
    for line in dict.fromkeys(map(_own_line, addresses)):
        for element in reversed(list(line.iter("a", *_EMPHASIS_TAGS))):
            if (element in addresses or element.tag != "a") and _own_line(element) is line:
                _move_spaces_out(element)
        _mark_hard_spaces(line, signs)
    opening, closing = signs
    for number, link in enumerate(addresses):
        link.text = f"{opening}{number}:{link.text or ''}"
        if len(link):
            link[-1].tail = f"{link[-1].tail or ''}{closing}"
        else:
            link.text += closing
        link.drop_tag()
    if _has_paragraphs(hidden) != has_paragraphs:
        return tree, "", []  # the marks alone would have the page read otherwise
    return hidden, signs, list(addresses.values())


def _restore_links(body, signs, addresses):
    """Write each marked link as a Markdown link, the way the extractor does.

    Spaces at the ends of a link's words stay outside the link. A mark that
    came through in part is taken out, and its words stay as plain text.
    """
    if not addresses:
        return body
    opening, closing = map(re.escape, signs)

    def link(match):
        words = re.sub(
            r"\\.|[\[\]]",
            lambda found: found[0] if len(found[0]) == 2 else "\\" + found[0],
            match[3],
        )
        address = addresses[int(match[1])]
        if match.string.startswith("|", match.string.rfind("\n", 0, match.start()) + 1):
            address = address.replace("|", "%7C")  # it would end the table's cell
        if re.search(r"[ <>()]", address):
            address = re.sub(r"([\\<>])", r"\\\1", address)
            address = f"<{address}>"
        return f"{match[2]}[{words}]({address}){match[4]}"

    space = rf"{opening}(\d+){closing}"
    body = re.sub(rf"^(?:{space})+|(?:{space})+$", "", body, flags=re.MULTILINE)
    body = re.sub(space, lambda number: chr(int(number[1])), body)
    body = re.sub(
        rf"{opening}(\d+):(\s*)([^\n{opening}{closing}]*?\S)(\s*){closing}", link, body
    )
    return re.sub(rf"{opening}\d+:|[{opening}{closing}]", "", body)


def _is_passage(line, names, site):
    """Whether a line is a passage of the article that its text should hold.

    It is prose that says something of the story. A heading, a note about one
    of the authors, a date and a line on copyright are passed over.
    """
    return bool(
        _is_prose(line)
        and len(line.words.split()) >= _MIN_PASSAGE_WORDS
        and not re.fullmatch(r"h[1-6]", line.block.tag)
        and not _is_author_note(line, names, site)
        and _plain_byline(line.words) is None
        and not _DATE_LINE_RE.fullmatch(line.words)
        and not (_DATE_END_RE.search(line.words) and any(
            " ".join(time.text_content().split()) == line.words
            for time in line.block.iter("time")
        ))
        and not _COPYRIGHT_RE.search(line.words)
    )


def _is_author_note(line, names, site):
    """Whether a line opens with one of the article's authors, or a link to one."""
    words = _comparable(line.words)
    return _opens_with_an_author(line, site) or any(
        words.startswith(f"{name} ") for name in names
    )


def _partly_unseen(article):
    """The elements whose lines have words out of sight among the others."""
    found = set()
    for element in article.iterdescendants(*_INLINE_TAGS):
        if _is_unseen(element) and element.text_content().strip():
            while element.tag in _INLINE_TAGS:
                element = element.getparent()
                found.add(element)
    return found


def _outside_the_text(article, came):
    """A test for lines that stand outside the element that holds the text.

    A block beside that element and built like it, the next column of the
    text, is not outside.
    """
    if not came:
        return lambda line: False
    chains = [[block, *block.iterancestors()] for block in came]
    holder = next(
        element for element in chains[0] if all(element in chain for chain in chains)
    )

    def outside(line):
        own = [line.block, *line.block.iterancestors()]
        if holder in own:
            return False
        held = [holder, *holder.iterancestors()]
        shared = next(element for element in own if element in held)
        if shared is line.block:
            return True
        one, other = own[own.index(shared) - 1], held[held.index(shared) - 1]
        return (one.tag, one.get("class")) != (other.tag, other.get("class"))

    return outside


def _read_words(text):
    """The extractor's text as a line of the page is looked up in it."""
    # An address with a bracket in it is written between < and >.
    text = re.sub(r"\]\(<(?:\\.|[^<>\\\n])*>\)", "]", text)
    return _wapo_plain_comparison(re.sub(r"(?<!\\)</?(?:su[bp]|u)>", "", text))


def _line_words(words):
    """A line of the page as it is looked up in the extractor's text."""
    return _wapo_plain_comparison(re.sub(
        r"&#?\w+;", lambda reference: _unescape_html(reference[0]), words
    ))


def _author_names(author):
    """The full names among a page's authors, for telling a note about one of them."""
    return [
        _comparable(name) for name in re.split(r"\s*[;,]\s*|\s+and\s+", author or "")
        if " " in name.strip()
    ]


def _missing_passages(article, extracted, body, author, site):
    """The passages of an article that its text does not hold as the page has them.

    They are looked for in the extractor's own text, so that what the rules here
    take out of it afterwards is not called missing. The finished text shows
    where the article ends: after its last passage, a label such as "Most Read"
    or a note about the author opens what the site sets there, and nothing from
    there on counts. A line that is partly out of sight does not count either,
    because the extractor may rightly cut those words.
    """
    def is_read(element):
        return any(
            _line_words(line.words) in whole for line in _text_lines(element)
            if len(line.words.split()) >= _MIN_PASSAGE_WORDS and _is_prose(line)
        )

    names = _author_names(author)
    whole, finished = _read_words(extracted), _read_words(body)
    lines, partly_unseen = _article_lines(article, is_read), _partly_unseen(article)
    passages = {
        index: _line_words(line.words)
        for index, line in enumerate(lines)
        if _is_passage(line, names, site) and line.block not in partly_unseen
    }
    came = [lines[i].block for i, words in passages.items() if words in whole]
    if not came and article.find(".//h1") is None:
        return []  # a comment or a card, and the story stands elsewhere
    last = max((i for i, words in passages.items() if words in finished), default=None)
    outside = _outside_the_text(article, came)
    end = len(lines) if last is None else next(
        (index for index in range(last + 1, len(lines))
         if outside(lines[index]) or _is_author_note(lines[index], names, site)
         or len(lines[index].words) <= _MAX_LABEL_CHARS
         and _SITE_LIST_LABEL_RE.match(lines[index].words)
         and not _SENTENCE_END_RE.search(lines[index].words)),
        len(lines),
    )
    return [
        lines[index].words for index, words in passages.items()
        if index < end and words not in whole
    ]


class _Story(NamedTuple):
    """Where the story stands on a page that marks no article.

    `lines` are the lines of the whole page, and the other fields hold places
    among them.
    """

    holder: object  # the element that holds the story
    boxes: set  # that element and those in it that passages in the text stand in
    lines: list
    text: list  # the story's lines, without what stands beside them
    passages: dict  # the passages of the page, and the words to look each up by
    read: list  # the story's passages that are in the text


def _around(line):
    """The element a line stands in and all above it."""
    return (line.block, *line.block.iterancestors())


def _build(element):
    """An element's tag, class and style. Blocks of one kind are built alike.

    A copy from the archive has no classes left and a style on nearly every
    element. Numbers in a class mostly count the blocks.
    """
    names = " ".join(sorted((element.get("class") or "").split()))
    return element.tag, re.sub(r"\d+", "#", names), element.get("style") or ""


def _path(block, holder):
    """How the elements from a holder down to a block are built."""
    path = []
    while block is not holder:
        path.append(_build(block))
        block = block.getparent()
    return tuple(reversed(path))


def _without_styles(path):
    return tuple((tag, names) for tag, names, _style in path)


def _names(element):
    return f"{element.get('id') or ''} {element.get('class') or ''}"


def _is_named_as_text(element):
    """Whether a publisher's name for an element says that it holds a story's text."""
    return "articleBody" in (element.get("itemprop") or "").split() or bool(
        _TEXT_NAME_RE.search(_names(element))
    )


def _kind(line, holder):
    """The boxes a passage stands in below a holder, by their build.

    For one in a list or a quotation they are those around it.
    """
    kind = []
    for build in _path(line.block, holder):
        if build[0] in _LIST_TAGS | {"blockquote"}:
            break
        if build[0] in {"div", "section"}:
            kind.append(build)
    return tuple(kind)


def _main_kind(read, holder):
    """The kind that most of these passages are of, as the holder sees them."""
    return Counter(_kind(line, holder) for line, _words in read).most_common(1)[0][0]


def _smallest_with_most(element, read):
    """The smallest element in this one that holds most of these passages.

    None when they stand there twice, as on a page with a copy to print.
    """
    held, total = {}, len({words for _line, words in read})
    for line, words in read:
        for above in _around(line):
            held.setdefault(above, set()).add(words)
    inner = [element]
    while len(inner) == 1:
        element = inner[0]
        inner = [
            child for child in element if len(held.get(child, ())) >= total * _STORY_SHARE
        ]
    return None if inner else element


def _story_holder(page, read):
    """The element that holds the story, by where the passages in the text stand.

    `read` pairs each of those passages' lines with its words. The holder is the
    smallest element with most of them in it, and then with most of those that
    stand there in boxes of one kind, so that neither one from a header nor the
    comments under the story widen it. An element that the publisher marks as
    the text of the story is taken in its place. None when the holder is a part
    of the page kept for other things.
    """
    read = [
        (line, words) for line, words in read
        if not any(above.tag in _OUTSIDE_STORY_TAGS for above in _around(line))
    ]
    holder, main = None, read
    while main:
        found = _smallest_with_most(page if holder is None else holder, main)
        if found is None:
            return None
        if found is holder:
            break
        holder = found
        main = [(line, words) for line, words in read if holder in _around(line)]
        kind = _main_kind(main, holder)
        main = [(line, words) for line, words in main if _kind(line, holder) == kind]
    if holder is None:
        return None
    if holder is not page and holder.get("class") and any(
        other is not holder and _build(other) == _build(holder)
        and any(other in _around(line) for line, _words in read)
        for other in holder.getparent()
    ):
        holder = holder.getparent()  # the story stands in columns
    marked = [
        element for element in page.iter()
        if "articleBody" in (element.get("itemprop") or "").split()
        or element.get("role") == "article"
    ]
    if len(marked) == 1 and (
        sum(marked[0] in _around(line) for line, _words in read) * 2 > len(read)
    ):
        holder = marked[0]
    apart = holder.tag in _LIST_TAGS or any(
        above.tag not in {"body", "html"} and _READERS_PART_RE.search(_names(above))
        for above in (holder, *holder.iterancestors())
    )
    return None if apart else holder


def _standing_alike(places, lines, holder):
    """Those of the passages in the text that are the story's, by how they stand.

    One that stands like no other may have strayed in, and so may those in boxes
    of another kind. A list or a quotation is the story's where it stands in the
    same boxes.
    """
    if not places:
        return []
    main = _main_kind([(lines[place], None) for place in places], holder)
    paths = {place: _path(lines[place].block, holder) for place in places}
    built = Counter(paths.values())

    def is_of_the_kind(place):
        kind = _kind(lines[place], holder)
        return kind == main or kind == main[:len(kind)] and any(
            tag in _LIST_TAGS | {"blockquote"} for tag, _names, _style in paths[place]
        )

    return [place for place in places if built[paths[place]] > 1 and is_of_the_kind(place)]


def _find_story(tree, body, author, requested_url):
    """The story on a page that marks no article, or None when it cannot be told.

    Nothing on such a page says which element holds the story. It is worked out
    from the passages that came through, and any sign that they are several
    stories, a thread or a list of links leaves the page alone.
    """
    page = next(tree.iter("body"), tree)
    lines = _text_lines(page)
    if len(lines) > _MAX_STORY_LINES or len(body) > _MAX_STORY_CHARS or any(
        _FORUM_DATA_RE.search(script.text or "") for script in tree.iter("script")
    ):
        return None
    names, site, finished = _author_names(author), _host(requested_url), _read_words(body)
    passages = {
        place: _line_words(line.words) for place, line in enumerate(lines)
        if _is_passage(line, names, site) and not _ABOUT_THE_POST_RE.match(line.words)
    }
    came = [place for place, words in passages.items() if words in finished]
    # A story follows its headline.
    start = next((place for place, line in enumerate(lines) if line.block.tag == "h1"), -1)
    holder = _story_holder(
        page, [(lines[place], passages[place]) for place in came if place > start]
    )
    if holder is None:
        return None

    within, sizes = set(holder.iter()), Counter()
    inside = [place for place, line in enumerate(lines) if line.block in within]
    for place in inside:
        for element in _around(lines[place]):
            sizes[element] += len(lines[place].words)
    beside = _beside_the_text(holder, size=lambda element: sizes[element])
    beside.update(table for table in holder.iterdescendants("table"))
    text = [
        place for place in inside
        if place > start and beside.isdisjoint(_around(lines[place]))
    ]
    read = _standing_alike(sorted(set(came) & set(text)), lines, holder)
    if not read:
        return None

    def boxes(places):
        return {
            above for place in places for above in _around(lines[place]) if above in within
        }

    around_all = boxes(read)
    end = next((
        place for place in text if place > read[0]
        and _opens_another_part(lines[place], around_all)
    ), len(lines))
    inside, text, read = (
        [place for place in places if place < end] for places in (inside, text, read)
    )
    story = _Story(holder, boxes(read), lines, text, passages, read)
    known = len({passages[place] for place in read})
    if (
        known < _MIN_STORY_PASSAGES
        or known * 2 < len({passages[place] for place in came if place < end})
        # What stands between the headline and the holder is more likely the story.
        or start >= 0 and sum(
            start < place < inside[0] for place in passages
        ) >= _MIN_STORY_PASSAGES
        or not _is_one_story(story, inside, requested_url)
    ):
        return None
    return story


def _opens_another_part(line, boxes):
    """Whether a label among the story's boxes opens the comments or other stories."""
    return (
        len(line.words) <= _MAX_LABEL_CHARS
        and bool(_SITE_LIST_LABEL_RE.match(line.words) or _READERS_LABEL_RE.match(line.words))
        and not _SENTENCE_END_RE.search(line.words)
        and (line.block in boxes or line.block.getparent() in boxes)
    )


def _is_stamp(line):
    """Whether a short line is a date, a name or a button, as every post has them."""
    return len(line.words) <= _MAX_LABEL_CHARS and (
        bool(_STAMP_LINE_RE.search(line.words))
        or any(" ".join(time.text_content().split()) == line.words
               for time in line.block.iter("time"))
    )


def _kind_of_post(box):
    """What a publisher's name for a box says it is, if that is one post of several."""
    kind = _POST_KIND_RE.search(box.get("itemtype") or "")
    name = _POST_NAME_RE.search(_names(box)) if box.tag != "p" else None
    return kind[0] if kind else name[1].lower() if name else None


def _is_a_row_of_posts(story, inside):
    """Whether boxes built alike each open with a short line, as with a name.

    A heading that opens a section of a story is told by its tag.
    """
    opened, seen = Counter(), set()
    for place in inside:
        line = story.lines[place]
        if any(above.tag in {"aside", "figure", "nav"} for above in _around(line)):
            continue
        for box in _around(line):
            if box is story.holder:
                break
            if box in story.boxes and box not in seen and box.tag != "p" and (
                place not in story.passages and len(line.words) <= _MAX_LABEL_CHARS
                and not re.fullmatch(r"h[1-6]", line.block.tag)
                and not _SENTENCE_END_RE.search(line.words)
            ):
                opened[_path(box, story.holder)] += 1
            seen.add(box)
    return max(opened.values(), default=0) > 1


def _is_parted_by_names(story):
    """Whether short lines built alike stand between the passages again and again.

    Where posts or stories follow each other without a box, each still opens with
    a name or ends in a button, in whatever language. A short line that closes
    like a sentence can be the story's, and so can a heading.
    """
    lines, parting = story.lines, Counter()
    first, last = (story.text.index(story.read[end]) for end in (0, -1))
    for before, place, after in zip(
        story.text[first:last], story.text[first + 1:], story.text[first + 2:]
    ):
        line = lines[place]
        if (
            place not in story.passages and len(line.words) <= _MAX_LABEL_CHARS
            and (before in story.passages or after in story.passages)
            and re.search(r"[^\W\d_]", line.words)
            and not re.fullmatch(r"h[1-6]", line.block.tag)
            and not _SENTENCE_END_RE.search(line.words)
            and not _ADVERTISEMENT_RE.fullmatch(line.words)
            and not any(above.tag in {"aside", "figure", "nav"} for above in _around(line))
        ):
            parting[_path(line.block, story.holder)] += 1
    return max(parting.values(), default=0) > 2


def _is_led_by_a_link(lines, place):
    """Whether a passage reads as a note on a link: before it, over it or around it."""
    line = lines[place]
    opening = " ".join(line.links[0].text_content().split()) if line.links else ""
    return bool(
        opening and line.words.startswith(opening)
        or len(line.unlinked) * 2 < len(line.words)
        or place and lines[place - 1].links and not lines[place - 1].unlinked
    )


def _is_one_story(story, inside, requested_url):
    """Whether what a holder holds is one story, and no row of posts or of links.

    Each post, comment or story in a row brings a title, a date, a name or a
    button of its own, in the same markup every time. On a page of links most
    passages stand by one. `inside` holds the places of all the holder's lines.
    """
    lines, read, base = story.lines, story.read, f"https://{_host(requested_url)}/"
    stamps = {}
    for place in inside:
        line = lines[place]
        if read[0] < place < read[-1] and re.fullmatch(r"h[1-6]", line.block.tag):
            address = _link_target(line.links[0], base) if (
                line.links and not line.unlinked and line.block.getparent() in story.boxes
            ) else None
            if line.block.tag == "h1" or address and not _same_page(address, requested_url):
                return False
        if place not in story.passages and _is_stamp(line) and not any(
            above.tag in {"aside", "figure", "nav"} for above in _around(line)
        ):
            before = stamps.setdefault(_build(line.block), place)
            if any(before < passage < place for passage in read):
                return False
    posts = Counter(
        kind for box in story.boxes
        if box is not story.holder and (kind := _kind_of_post(box))
    )
    rows = [
        sum(bool(cell.text_content().strip()) for cell in row)
        for row in story.holder.iter("tr")
    ] if story.holder.tag in {"table", "tbody", "tr"} else []
    own = [place for place in story.text if place in story.passages]
    return (
        max(posts.values(), default=0) < 2
        and sum(cells > 1 for cells in rows) < 2
        and sum(_is_led_by_a_link(lines, place) for place in own) * 3 <= len(own)
        and not _is_a_row_of_posts(story, inside)
        and not _is_parted_by_names(story)
        and not _stands_among_its_like(story)
    )


def _stands_among_its_like(story):
    """Whether elements like the holder have at least half as much to say as it has.

    They are the next posts of a thread or the next stories of a list, of which
    the extractor may read the first alone.
    """
    named = next((above for above in (story.holder, *story.holder.iterancestors())
                  if above.get("class") and above.tag not in {"body", "html"}), None)
    if named is None:
        return False
    own, kind = set(story.text) | set(_next_columns(story)), _build(named)[:2]
    others = sum(
        named not in _around(story.lines[place])
        and any(_build(above)[:2] == kind for above in _around(story.lines[place]))
        for place in story.passages if place not in own
    )
    return others * 2 >= len(story.read)


def _next_columns(story):
    """The places of the passages in the boxes that carry on where the holder ends.

    Such a box stands beside the holder under the same name, one for a story's
    text, and a passage opens it. A post by somebody else or the next story
    opens with a name or a title. The extractor reads the first box alone.
    """
    found, holder, passed = [], story.holder, False
    if not _is_named_as_text(holder):
        return found
    for place, line in enumerate(story.lines):
        around = _around(line)
        if holder in around:
            passed = True
            continue
        if not passed or any(above.tag in _BESIDE_TEXT_TAGS for above in around) or (
            _ADVERTISEMENT_RE.fullmatch(line.words)
        ):
            continue
        column = next(
            (above for above in around if above.getparent() is holder.getparent()), None
        )
        if (
            column is None or not _is_named_as_text(column)
            or _build(column)[:2] != _build(holder)[:2] or place not in story.passages
        ):
            break
        found.append(place)
    return found


def _is_a_plain_box(box, line):
    """Whether a box without a name or a style holds this line and nothing else."""
    return (
        not any(element.get(name) for element in box.iter("blockquote", "div", "p", "section")
                for name in ("class", "id", "style"))
        and next(box.iter("button", "iframe", "img", "input", "svg", "video"), None) is None
        and [other.words for other in _text_lines(box)] == [line.words]
    )


def _is_a_list_of_sentences(box, story, place):
    """Whether every line of a list is a passage, and none of them a note on a link."""
    first = last = place
    while box in _around(story.lines[first - 1]):
        first -= 1
    while last + 1 < len(story.lines) and box in _around(story.lines[last + 1]):
        last += 1
    return first > 0 and all(
        each in story.passages for each in range(first, last + 1)
    ) and not any(
        _is_led_by_a_link(story.lines, each) for each in range(first, last + 1)
    )


def _lost_passages(story, extracted):
    """The places of the story's passages that its text lacks.

    A passage counts where it stands like those that came through. Between two
    of them it may also be loose words or stand in a plain box of its own, or in
    a paragraph with another name. Before the first and after the last, where a
    site sets what is no part of the story, only the passages that follow on
    without another line or a rule between them count, and a plain box only when
    the holder is named as the story's text. Nothing is lost where more is
    missing than came through: the story is not what it was taken for.
    """
    lines, holder = story.lines, story.holder
    whole, unseen = _read_words(extracted), _partly_unseen(holder)
    first, last = (story.text.index(story.read[end]) for end in (0, -1))
    came = {
        place for place in story.text
        if place in story.passages and story.passages[place] in whole
    }
    alike = {_path(lines[place].block, holder) for place in story.read}
    # In a copy from the archive the paragraphs before a picture or an
    # advertisement can have a style of their own.
    unstyled = {_without_styles(path) for path in alike}
    others = {
        _path(lines[place].block, holder) for place in story.text[first:last]
        if place in came
    }
    alike.update(path for path in others if _without_styles(path) in unstyled)
    lists = {}

    def is_lost(place, between=False):
        if place not in story.passages or place in came:
            return False
        line = lines[place]
        if line.block in unseen:
            return False
        if _path(line.block, holder) in alike:
            return True
        if not between and not _is_named_as_text(holder):
            return False
        box = line.block
        while box not in story.boxes and box.getparent() not in story.boxes:
            box = box.getparent()
        if box.tag in {"ol", "ul"} and box not in lists:
            lists[box] = _is_a_list_of_sentences(box, story, place)
        return (
            box in story.boxes or between and box.tag == "p" or lists.get(box, False)
            or _is_a_plain_box(box, line)
        )

    def opens_after_a_rule(place):
        box = lines[place].block
        while box not in story.boxes and box.getparent() not in story.boxes:
            box = box.getparent()
        return box is not holder and next(box.itersiblings(preceding=True), box).tag == "hr"

    lost = [place for place in story.text[first:last] if is_lost(place, True)]
    for run, headings in ((story.text[:first][::-1], True), (story.text[last + 1:], False)):
        for place in run:
            if is_lost(place) and (headings or not opens_after_a_rule(place)):
                lost.append(place)
            elif place not in came and not (
                headings and re.fullmatch(r"h[2-6]", lines[place].block.tag)
            ):
                break
    if len(lost) > len(story.read):
        return []
    return sorted(lost) + [
        place for place in _next_columns(story) if story.passages[place] not in whole
    ]


def _lost_source_lists(story, extracted, site):
    """The places of the lines in the story's lists of outside sources that were lost.

    Such a list stands among the story's passages, or after them under a label
    that says what it is.
    """
    found, whole = [], _read_words(extracted)
    lines = [story.lines[place] for place in story.text]
    for outermost, indexes in _source_lists(story.holder, lines, site):
        places = [story.text[index] for index in indexes]
        label = lines[indexes[0] - 1].words if indexes[0] else ""
        if (
            outermost.getparent() in story.boxes
            and places[0] > story.read[0]
            and (places[-1] < story.read[-1] or _SOURCES_LABEL_RE.match(label))
            and not any(_line_words(story.lines[place].words) in whole for place in places)
        ):
            found += places
    return found


def _mark_lost(tree, story, passages, sources, archived_url, site):
    """Set the links in these lines of a story aside, as _hide_links() does."""
    signs = _free_signs(tree)
    within = [
        story.lines[place] for place in passages if story.holder in _around(story.lines[place])
    ]
    # Where words in a <div> came through, the paragraphs are somebody else's.
    has_paragraphs = _has_paragraphs(tree) and all(
        story.lines[place].block.tag != "div" for place in story.read
    )
    links = _links_in_sentences(story.holder, within, site, has_paragraphs)
    links += [link for place in sources for link in story.lines[place].links]
    if signs is None or not links:
        return tree, "", []
    hidden = copy.deepcopy(tree)
    twins = dict(zip(tree.iter(), hidden.iter()))
    return _write_marks(tree, hidden, [twins[link] for link in links], signs, archived_url)


def _only_brings_back(before, after, wanted):
    """Whether a text is another one with some of these words added and nothing changed."""
    def lines(text):
        return [
            line for each in text.split("\n")
            if (line := re.sub(r"^\s*(?:[-*+]|\d+[.)])\s", "", each).strip())
        ]

    kept, position, brought = lines(before), 0, False
    for line in lines(after):
        expected = kept[position] if position < len(kept) else ""
        if expected and line == expected:
            position += 1
            continue
        whole = words = _read_words(line)
        for passage in wanted:
            words = words.replace(passage, "")
        if words == whole:
            return False
        brought = True
        if not words:
            continue
        # A table's cell is one line, whatever stands in it.
        same = next((
            index for index, sign in enumerate(expected) if line[index:index + 1] != sign
        ), len(expected))
        if words != _read_words(expected) or not line.endswith(expected[same:]):
            return False
        position += 1
    return brought and position == len(kept)


def _bring_back(tree, story, text, archived_url, site, read_text):
    """The page's text with the passages in it that the extractor dropped for their links.

    On a page without a marked article the story is known only once its text
    has been read. Where passages of it are missing, their links are set aside
    and the page is read again. The second text is taken if all it does is
    bring lines of the story back.
    """
    passages = _lost_passages(story, text)
    sources = _lost_source_lists(story, text, site)
    marked, signs, addresses = _mark_lost(
        tree, story, passages, sources, archived_url, site
    )
    if not addresses:
        return text
    again = _restore_links(read_text(marked) or "", signs, addresses)
    wanted = sorted(
        {_line_words(story.lines[place].words) for place in passages + sources} - {""},
        key=len, reverse=True,
    )
    return again if _only_brings_back(text, again, wanted) else text


def _missing_text_note(passages):
    """A line for the Retrieval Notes that counts the missing passages, or None."""
    if not passages:
        return None
    openings = []
    for passage in passages[:_MAX_MISSING_QUOTED]:
        words = "".join(
            sign for sign in passage if unicodedata.category(sign) not in {"Cc", "Cf", "Co"}
            or sign.isspace()
        ).split()
        opening = _shortened(" ".join(words[:_MISSING_OPENING_WORDS])).rstrip(" .,:;…")
        openings.append(
            f'"{opening}{"…" if len(words) > _MISSING_OPENING_WORDS else ""}"'
        )
    more = len(passages) - len(openings)
    if more:
        openings.append(f"and {more} more")
    return (
        f"Missing from the text, whole or in part: {len(passages)} "
        f"passage{'s' if len(passages) > 1 else ''} of the article. "
        f"Opening words: {'; '.join(openings)}."
    )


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
    marked, signs, addresses = _hide_links(tree, archived_url, _host(requested_url))

    def read_text(page):
        return trafilatura.extract(
            page,
            url=archived_url,
            output_format="markdown",
            include_comments=False,
            include_tables=True,
            include_images=True,
            include_formatting=True,
            include_links=True,
        )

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
            body = read_text(marked)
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
    notes = list(wapo_notes)
    if body:
        body = _restore_links(body, signs, addresses)
        article, story = _article_element(tree), None
        # The Post's page and the app's name their article, or it is not looked for.
        if article is None and not is_ft and not wapo_direct:
            closed, _note = _drop_closing_furniture(
                body, article_metadata["author"], _host(requested_url)
            )
            story = _find_story(
                tree, closed, article_metadata["author"], requested_url
            )
        if story is not None:
            with warnings.catch_warnings(), contextlib.redirect_stdout(
                stdout_capture
            ), contextlib.redirect_stderr(stderr_capture), contextlib.suppress(
                # The text that was read first still holds.
                ValueError, TypeError, UnicodeError, etree.LxmlError
            ):
                warnings.simplefilter("ignore")
                body = _bring_back(
                    tree, story, body, archived_url, _host(requested_url), read_text
                )
        extracted = body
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
        lost = []
        # The Post's text is held against its source below, and fails if it lacks any.
        if article is not None and not wapo_direct:
            lost = _missing_passages(
                article, extracted, body,
                article_metadata["author"], _host(requested_url),
            )
        elif story is not None:
            lost = [story.lines[place].words for place in _lost_passages(story, extracted)]
        missing = _missing_text_note(lost)
        if missing:
            notes.append(missing)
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
