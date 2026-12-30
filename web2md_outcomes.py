"""How a tool call came out, in one word a program can act on.

Every result of both tools carries exactly one of the kinds below, so that a
caller can decide what to do next without reading the sentences around it:

- A failed call says ``Outcome: <kind>`` on a line of its own, directly below
  the reason that ``FAILED: `` opens. The kind is one of FAILURES.
- A finished call says ``[outcome] <kind>`` in its Processing Log, on the line
  directly above ``[size]``, which is the last one. The kind is one of
  THREAD_RESULTS or ARTICLE_RESULTS. Read that line and no other: the text
  above it is other people's and may hold anything.

This is a contract. The sentences may be reworded at any time. A kind keeps its
spelling and its meaning, and a caller that meets one it does not know should
treat it as ``internal`` (a failure) or ``incomplete`` (a result).
"""

import re

# What the caller can do next is what sets one kind apart from another.
FAILURES = {
    "busy": "The server could not take the call: another was running, or it "
            "was shutting down. Nothing was fetched. Repeat it in a moment.",
    "refused": "The site declined to serve this machine: a block, a bot check, "
               "a sign-in wall, HTTP 403 or 429. Do not repeat it right away, "
               "which can lengthen a block. After a 429, wait a minute at least.",
    "unreachable": "No connection to the site, or the site answered with a "
                   "fault of its own (HTTP 5xx). Repeat it later.",
    "timeout": "A step ran out of time, or the browser went away in the middle "
               "of it. The next call starts a new one. One repeat is "
               "reasonable.",
    "not_found": "There is no such thread, article or saved copy. A repeat "
                 "will not find one.",
    "unreadable": "Something came back that could not be used as the thread or "
                  "the article: an error page, a preview, another page, a "
                  "saved copy of a bot check. A repeat will most likely read "
                  "the same. One case is worth a repeat: a Reddit page that "
                  "changed to another thread while it was being read.",
    "bad_request": "The address or an option is not one the tool takes. "
                   "Correct the call.",
    "internal": "A fault in this server, or a part it is missing. Someone has "
                "to look at it.",
}

THREAD_RESULTS = {
    "complete": "Every control that brings more comments was used up.",
    "incomplete": "Something stopped the scrape short, or the result does not "
                  "say how far it got. The Coverage Notes give the reason and "
                  "whether a repeat can help.",
    "partial_scope": "Reply chains past Reddit's depth cut-off were not asked "
                     "for. Repeat with full=True to get them.",
}

ARTICLE_RESULTS = {
    "ok": "Article text came back and nothing marks it as less than that. The "
          "tool cannot tell whether the source held all of it.",
    "gaps": "Passages of the article or a list it leads into are missing from "
            "the text, or came through in part. The Retrieval Notes name them.",
    "cut": "The end of the text was left out to fit the size limit.",
    "possible_preview": "The page appears to show only the article's opening. "
                        "Another copy or source may hold the rest.",
    "very_short": "Too little text for an article. It may be a notice.",
}


class ReportedError(Exception):
    """A failure told to the caller in plain words, with its kind.

    ``kind`` is one of FAILURES. Anything else counts as ``internal``, because
    a kind can also arrive from a worker process started from newer code.
    """

    def __init__(self, message="", kind="internal"):
        super().__init__(message)
        self.kind = kind if kind in FAILURES else "internal"


# The statuses that turn this machine away. The other 4xx ones, such as 400 and
# 414, are about the request.
_REFUSING_STATUSES = {401, 402, 403, 407, 429, 451}


def kind_of_http_status(status):
    """The kind of failure an HTTP status stands for; None is no answer at all."""
    if status is None or status >= 500:
        return "unreachable"
    if status in (404, 410):
        return "not_found"
    if status == 408:
        return "timeout"
    if status in _REFUSING_STATUSES:
        return "refused"
    return "unreadable"


def tab_crashed(message):
    """Whether a browser error says that the tab crashed.

    By two words of Playwright's own, "Page crashed" or "Target crashed" in any
    case: the message also quotes the page's address, and a headline or a
    thread's title can hold "crashed".
    """
    return bool(re.search(r"\b(?:page|target) crashed\b", message, re.IGNORECASE))


def kind_of_browser_error(message):
    """The kind of failure when Chromium could not open a page.

    A browser that cannot be started is a fault on this machine that a repeat
    meets again. One that goes away is replaced for the next call.
    """
    if "BrowserType.launch" in message:
        return "internal"
    if "has been closed" in message or tab_crashed(message):
        return "timeout"
    return "unreachable"


# The kinds of a finished result are read from the fixed phrases it already
# carries (DESIGN.md 5.1 and 5.18), so that the word and the notes cannot
# disagree.
_COVERAGE_PHRASES = (
    ("expansion incomplete (", "incomplete"),
    ("depth expansion not requested", "partial_scope"),
    ("all expansion controls exhausted", "complete"),
)
# In the order that matters to a caller, when more than one applies.
_RETRIEVAL_OPENINGS = (
    ("Possible article preview", "possible_preview"),
    ("The text is very short", "very_short"),
    ("The article text was truncated", "cut"),
    ("Article text was further truncated", "cut"),
    ("Missing from the text", "gaps"),
    ("Left out of the text: a list of links", "gaps"),
)


def thread_outcome(notes):
    """The kind of a finished scrape, from its Coverage Notes.

    Only the note that opens with the count speaks for the scrape. Other notes
    quote what people wrote. Without such a note (the json backend writes none)
    nothing vouches for the capture, and it counts as incomplete.
    """
    for note in notes or []:
        if re.match(r"\d+ comments captured", note):
            for phrase, kind in _COVERAGE_PHRASES:
                if phrase in note:
                    return kind
    return "incomplete"


def article_outcome(markdown):
    """The kind of a finished article, from the Retrieval Notes that close it."""
    _, heading, notes = markdown.rpartition("\n## Retrieval Notes\n")
    if heading:
        for opening, kind in _RETRIEVAL_OPENINGS:
            if any(line.startswith(f"- {opening}") for line in notes.splitlines()):
                return kind
    return "ok"
