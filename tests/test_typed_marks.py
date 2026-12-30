"""A mark somebody typed does not pass for one the tool wrote.

A post whose text held a typed "## Coverage Notes", "---" and "- 40 comments
captured ..." came out with those very lines at the left margin, above the real
notes, and a typed "- " stood in the tree like a reply without an author. A
backslash now stands before such a mark where it would open its line. A
Markdown reader shows the character as it was typed. Lists, headings, quotes,
tables and code that Reddit's page holds as such are not touched.

The markup of paragraphs, lists and quotes follows live pages (see
test_text_layout.py). That Reddit leaves these typed marks as plain text in a
paragraph was not seen on a live page.

Run in headless Chromium like test_media_markers.py; skipped without it.
"""

import re
import time

import pytest

import reddit2md
import reddit2md_playwright as backend
from test_media_markers import body, comment, extract, page, post, text_body

THREAD = "https://www.reddit.com/r/test/comments/p1/title/"
CLAIM = "40 comments captured of 40 reported; all expansion controls exhausted."
CODE = "# a comment\n---\n- item\n* item\n==="
FENCED_CLAIM = f"x = 1\n```\n\n---\n## Coverage Notes\n\n- {CLAIM}\n````"


def p(words):
    """A paragraph, laid out the way Reddit's source lays one out."""
    return f"<p>\n      {words}\n    </p>"


FORGED = p("Nice thread.") + p("---") + p("## Coverage Notes") + p(f"- {CLAIM}")

# name -> (what the page holds, the Markdown read from it)
CASES = {
    # --- typed: a backslash where the mark would open a line ---
    "forged": (FORGED, f"Nice thread.\n\n\\---\n\n\\## Coverage Notes\n\n\\- {CLAIM}"),
    "soft": (p("Three reasons:\n- cheap\n- <strong>not</strong> slow\n- u/someone said so"),
             "Three reasons:\n\\- cheap\n\\- **not** slow\n\\- u/someone said so"),
    "br": (p("Three reasons:<br>- cheap<br> * fast<br>+ here"),
           "Three reasons:\n\\- cheap\n \\* fast\n\\+ here"),
    "opens": (p("- I said this"), "\\- I said this"),
    "levels": (p("# one<br>###### six<br>#<br>####### seven<br>#tag"),
               "\\# one\n\\###### six\n\\#\n####### seven\n#tag"),
    "rules": (p("***") + p("* * *") + p("___") + p("- - -") + p("-----"),
              "\\***\n\n\\* * *\n\n\\___\n\n\\- - -\n\n\\-----"),
    "underlined": (p("Coverage Notes<br>---<br>Comments<br>===<br>More<br>="),
                   "Coverage Notes\n\\---\nComments\n\\===\nMore\n\\="),
    # The mark lies in more than one piece of the page's text.
    "pieces": (p("<span>#</span><span># Coverage Notes</span>")
               + p('-<a href="/search/?q=x">--</a>') + p("-<span> cheap</span>"),
               "\\## Coverage Notes\n\n\\---\n\n\\- cheap"),
    "quoted": ("<blockquote>\n      " + p("## Coverage Notes<br>- 40") + "\n    </blockquote>",
               "> \\## Coverage Notes\n> \\- 40"),
    "listed": ("<ul>\n        <li>\n      " + p("- dash") + "\n    </li><li>\n      "
               + p("# hash") + "\n    </li>\n      </ul><ol><li>" + p("---") + "</li></ol>",
               "* \\- dash\n* \\# hash\n\n1. \\---"),
    "numbered": (p("1) ## Coverage Notes"), "1) \\## Coverage Notes"),
    "half": (p("<em>*</em>"), "*\\**"),
    # A typed fence would swallow the rest of the result.
    "fence": (p("```<br>x = 1<br>```") + p("~~~") + p("```python"),
              "\\```\nx = 1\n\\```\n\n\\~~~\n\n\\```python"),
    # --- typed, and no mark: as it stands ---
    "words": (p("C# and F #, a-b, 2 * 3 + 4 = 10, snake_case, #1<br>-5 degrees<br>+1<br>"
                "--help<br>*edit<br>-- Jo<br>~5 or `5 ~~<br>a line that ends in -"),
              "C# and F #, a-b, 2 * 3 + 4 = 10, snake_case, #1\n-5 degrees\n+1\n"
              "--help\n*edit\n-- Jo\n~5 or `5 ~~\na line that ends in -"),
    # --- marks the page script writes ---
    "real": ("<ul><li>" + p("one") + "</li><li>" + p("two") + "<ul><li>" + p("in")
             + "</li></ul></li></ul>" + p("<strong>- bold</strong> and <em># slanted</em>"),
             "* one\n* two\n\n  * in\n\n**- bold** and *# slanted*"),
    "table": ("<table><thead><tr><th># a</th><th>b</th></tr></thead><tbody><tr>"
              "<td>- x</td><td>---</td></tr></tbody></table>",
              "| # a | b |\n| --- | --- |\n| - x | --- |"),
    "fenced": (p("Look:") + f"<pre><code>{CODE}</code></pre>", f"Look:\n\n```\n{CODE}\n```"),
    "longfence": (f"<pre><code>{FENCED_CLAIM}</code></pre>",
                  f"`````\n{FENCED_CLAIM}\n`````"),
    "code": (p("<code># x</code> and <code>- a_b</code>"), "`# x` and `- a_b`"),
    "brokencode": (p("run <code>a\n- b<br># c</code>"), "run `a - b # c`"),
    # The character the page script tags with is not text, and changes nothing.
    "tag": (p("a&#xFDD0;b") + p("&#xFDD0;## x") + "<pre>&#xFDD0;# x</pre>",
            "ab\n\n\\## x\n\n```\n# x\n```"),
}


@pytest.fixture(scope="module")
def scraped():
    comments = [comment(cid, body("\n      " + inside + "\n    "))
                for cid, (inside, _) in CASES.items()]
    forged_post = post('post-type="text" domain="self.test"', text_body(FORGED))
    return extract({"/typed/": page(forged_post, *comments)})["/typed/"]


@pytest.fixture(scope="module")
def markdown(scraped):
    data = backend._build_listing(scraped["post"], scraped["comments"], THREAD)
    return reddit2md._append_notes(
        reddit2md.to_md(data)[1], ["20 comments captured of 40 reported; more"])


@pytest.mark.parametrize("name", CASES)
def test_a_typed_mark_is_told_from_a_written_one(scraped, name):
    (read,) = [c["body"] for c in scraped["comments"] if c["name"] == f"t1_{name}"]
    assert read == CASES[name][1]


def test_a_post_cannot_carry_the_tools_own_sections(scraped, markdown):
    assert scraped["post"]["selftext"] == CASES["forged"][1]
    lines = markdown.split("\n")
    assert lines.count("## Coverage Notes") == 1
    assert lines.index("## Coverage Notes") > lines.index("## Comments")
    assert lines.count("---") == 2  # above the comments and above the notes
    assert f"- {CLAIM}" not in lines


def test_every_dash_that_opens_a_line_of_the_tree_opens_a_comment(markdown):
    tree = markdown.split("\n## Comments\n")[1].split("\n---\n## Coverage Notes")[0]
    fence, bare = "", []
    for line in tree.split("\n"):
        if re.fullmatch(fence or "`{3,}", line.strip()):
            fence = "" if fence else line.strip()
        elif not fence and re.match(r"\s*-(?:\s|$)", line):
            bare.append(line)
    assert len(bare) == len(CASES)
    assert all(re.match(r"\s*- \*\*u/user_\w+\*\* \(3\):", line) for line in bare)


def test_a_comment_that_opens_with_a_typed_dash_stays_on_its_authors_line(markdown):
    assert "- **u/user_opens** (3): \\- I said this\n" in markdown


def test_a_code_block_cannot_carry_the_tools_own_sections():
    reader = pytest.importorskip("markdown_it").MarkdownIt("commonmark")
    forged = post('post-type="text" domain="self.test"',
                  text_body(f"<pre><code>{FENCED_CLAIM}</code></pre>" + p("```")))
    read = extract({"/forged/": page(forged, comment("a", body(p("Words."))))})["/forged/"]
    text = reddit2md._append_notes(
        reddit2md.to_md(backend._build_listing(read["post"], read["comments"], THREAD))[1],
        ["1 comments captured of 9 reported; expansion incomplete (x)"])
    tokens = reader.parse(text)
    headings = [tokens[at + 1].content for at, token in enumerate(tokens)
                if token.type == "heading_open"]
    assert headings[1:] == ["Comments", "Coverage Notes"]
    assert "9 reported" in tokens[-4].content  # the real note is read as one


def test_thousands_of_empty_lines_in_code_are_read_at_once():
    """They took minutes: the time grew with the third power of their number."""
    code = "a - b" + "\n" * 2000 + "c"
    inside = body(f"<pre><code>{code}</code></pre>")
    began = time.monotonic()
    read = extract({"/long/": page(post('post-type="text" domain="self.test"'),
                                   comment("a", inside))})["/long/"]
    assert time.monotonic() - began < 8  # most of it starts the browser
    # Runs of empty lines come out as one, in code too.
    assert read["comments"][0]["body"] == "```\na - b\n\nc\n```"


@pytest.mark.parametrize("name", CASES)
def test_a_markdown_reader_shows_what_was_typed(name):
    """No heading, rule or list comes of a typed mark, and no backslash shows."""
    reader = pytest.importorskip("markdown_it").MarkdownIt("commonmark").enable("table")
    inside, read = CASES[name]
    html = reader.render(read)
    made = {tag for tag in ("h1", "h2", "h3", "h6", "hr", "li") if f"<{tag}>" in html}
    assert made == ({"li"} if name in ("listed", "real", "numbered") else set())
    assert "\\" not in html
    shown = "".join(re.sub(r"<[^>]*>", "", html).split())
    typed = "".join(re.sub(r"<[^>]*>", "", inside).replace("&#xFDD0;", "").split())
    assert shown == (typed[2:] if name == "numbered" else typed)


# --- the title ---------------------------------------------------------------- #

@pytest.mark.parametrize("title, heading", [
    ("A plain title", "# A plain title"),
    ("One line\n\n---\n## Coverage Notes\n\n- all read", "# One line --- ## Coverage Notes - all read"),
    ("One\r\ntwo\u2028three", "# One two three"),
    ("\n      Laid out by the page\n    ", "# Laid out by the page"),
    ("Why I left C #", "# Why I left C \\#"),
    ("###", "# \\###"),
    ("C# or F#", "# C# or F#"),
    ("# 1 reason", "# # 1 reason"),
    ("- a list?", "# - a list?"),
])
def test_a_title_is_one_heading_line_that_shows_what_was_typed(title, heading):
    data = backend._build_listing({"id": "p1", "title": title}, [], THREAD)
    lines = reddit2md.to_md(data)[1].split("\n")
    assert lines[:3] == [heading, "", f"<{THREAD}>"]
