"""Text comes out as it was written, not as Reddit's page source lays it out.

Reddit breaks its markup over lines and indents it:

    <p>
          First paragraph.
        </p><p>
          Second paragraph.
        </p>

Copied as it stood, that indentation reached the Markdown: every paragraph
after the first began with six spaces (157 of 330 lines of text on five live
pages), which a Markdown reader shows as a code block. The fakes below keep the
line breaks and spaces of the live markup (2026-12-08) exactly; only the words
are changed. Code blocks, which Reddit writes inside <pre>, must keep every
space.

Run in headless Chromium like test_media_markers.py; skipped without it.
"""

import pytest

import reddit2md
import reddit2md_playwright as backend
from test_media_markers import TITLE_ONLY_POST, body, comment, extract, page, post, text_body


def p(words):
    """A paragraph, laid out the way Reddit's source lays one out."""
    return f"<p>\n      {words}\n    </p>"


CODE = "def drawn(a, b):\n    return random.randint(a, b)\n\nwhile True:\n    time.sleep(2)"

COMMENTS = {
    "plain": comment("plain", body("\n      " + p("Only one paragraph.") + "\n    ")),
    "three": comment("three", body(
        "\n      " + p("First paragraph.") + p("Second paragraph.")
        + p("Third, with a <a href=\"https://example.com/x\">link</a> and <em>stress</em>.")
        + "\n    ")),
    "code": comment("code", body(
        "\n      " + p("Look:") + f"<pre>{CODE}</pre>" + p("That is the whole of it.")
        + "\n    ")),
    "quote": comment("quote", body(
        "\n      <blockquote>\n      " + p("What was said before.") + "\n    </blockquote>"
        + p("The reply to it.") + "\n    ")),
    "codefirst": comment("codefirst", body(
        "\n      " + f"<pre>{CODE}</pre>" + p("That is all it takes.") + "\n    ")),
    "nested": comment("nested", body(
        "\n      " + p("Above.") + "<blockquote>\n      <blockquote>\n      "
        + p("Quoted twice.") + "\n    </blockquote>\n    </blockquote>" + p("Below.")
        + "\n    ")),
    "list": comment("list", body(
        "\n      <ol>\n        <li>\n      " + p("PEP8") + "\n    </li><li>\n      "
        + p("Validate your <code>inputs</code>. Always.") + "\n    </li>\n      </ol>"
        + p("After the list.") + "\n    ")),
    "breaks": comment("breaks", body(
        "\n      <p>\n      One line<br>the next line<br>and the last\n    </p>\n    ")),
    "table": comment("table", body(
        "\n      " + p("Parts:") + "<table>\n      <thead>\n        <tr>\n          "
        "<th>\n              Type\n            </th><th>\n              Price\n            </th>"
        "\n        </tr>\n        <tr></tr>\n      </thead>\n\n      <tbody>\n        <tr>\n"
        "            <td>\n                <strong>CPU</strong>\n              </td>"
        "<td>\n                $583.54\n              </td>\n          </tr>\n      </tbody>"
        "\n    </table>" + p("Total above.") + "\n    ")),
}

POST = post(
    'post-type="text" domain="self.test"',
    text_body("\n      " + p("The post opens here.") + f"<pre>{CODE}</pre>"
              + p("And it closes here.") + "\n    "),
)


@pytest.fixture(scope="module")
def read():
    scraped = extract({"/layout/": page(POST, *COMMENTS.values())})["/layout/"]
    out = {c["name"][3:]: c["body"] for c in scraped["comments"]}
    out["post"] = scraped["post"]["selftext"]
    out["scraped"] = scraped
    return out


def prose_lines(text):
    """The lines of `text` that are not inside a code block."""
    fenced, lines = False, []
    for line in text.split("\n"):
        if line.lstrip("> ").startswith("```"):
            fenced = not fenced
        elif not fenced:
            lines.append(line)
    return lines


def test_a_single_paragraph_is_just_its_words(read):
    assert read["plain"] == "Only one paragraph."


def test_later_paragraphs_start_at_the_margin_like_the_first(read):
    assert read["three"] == (
        "First paragraph.\n\nSecond paragraph.\n\n"
        "Third, with a [link](https://example.com/x) and *stress*.")


def test_a_code_block_keeps_every_space_of_its_indentation(read):
    assert read["code"] == f"Look:\n\n```\n{CODE}\n```\n\nThat is the whole of it."
    assert "\n    return random.randint(a, b)\n" in read["code"]


def test_the_paragraph_after_a_quote_is_not_indented(read):
    assert read["quote"] == "> What was said before.\n\nThe reply to it."


def test_a_quote_inside_a_quote_keeps_its_marks_and_loses_the_indentation(read):
    assert read["nested"] == "Above.\n\n> > Quoted twice.\n\nBelow."


def test_list_items_and_the_paragraph_after_them(read):
    assert read["list"] == (
        "1. PEP8\n2. Validate your `inputs`. Always.\n\nAfter the list.")


def test_line_breaks_inside_a_paragraph_are_kept(read):
    assert read["breaks"] == "One line\nthe next line\nand the last"


def test_a_table_starts_at_the_margin_too(read):
    # Its cells used to sit under fourteen to sixteen spaces each. (How a table
    # is drawn is test_lists_and_tables.py's subject.)
    assert read["table"] == (
        "Parts:\n\n| Type | Price |\n| --- | --- |\n| **CPU** | $583.54 |\n\nTotal above.")


def test_the_post_body_is_treated_the_same(read):
    assert read["post"] == (
        f"The post opens here.\n\n```\n{CODE}\n```\n\nAnd it closes here.")


def test_no_line_of_text_anywhere_starts_with_a_space(read):
    for name in list(COMMENTS) + ["post"]:
        indented = [line for line in prose_lines(read[name]) if line[:1] in (" ", "\t")]
        assert indented == [], (name, indented)


def test_in_the_markdown_a_later_paragraph_sits_under_the_first_word(read):
    # Two spaces in from the bullet is the list item's own column. Anything
    # further in, four spaces or more, is where Markdown starts a code block.
    scraped = read["scraped"]
    data = backend._build_listing(
        scraped["post"], scraped["comments"],
        "https://www.reddit.com/r/test/comments/p1/title/")
    _, md = reddit2md.to_md(data)
    assert "- **u/user_three** (3): First paragraph.\n\n  Second paragraph.\n\n  Third, with" in md
    assert "- **u/user_code** (3): Look:\n\n  ```\n  def drawn(a, b):\n" in md
    # The code block travels with its comment, and its own indentation with it.
    assert "  ```\n  def drawn(a, b):\n      return random.randint(a, b)\n" in md
    comments_part = md.split("## Comments")[1]
    assert not [line for line in prose_lines(comments_part)
                if line.startswith("   ") and not line.lstrip().startswith("- **u/")]


def test_the_post_body_in_the_markdown_starts_every_paragraph_at_the_margin(read):
    scraped = read["scraped"]
    data = backend._build_listing(
        scraped["post"], [], "https://www.reddit.com/r/test/comments/p1/title/")
    _, md = reddit2md.to_md(data)
    head = md.split("## Comments")[0]
    assert "\nThe post opens here.\n" in head and "\nAnd it closes here.\n" in head
    assert "\n    return random.randint(a, b)\n" in head


def test_spaces_that_are_part_of_a_sentence_are_left_alone():
    # Only the spaces around a line break in the page source are layout. A
    # space between two words, or between a word and a link, is writing.
    scraped = extract({"/s/": page(TITLE_ONLY_POST, comment("s", body(
        "\n      <p>\n      Two  spaces, then <a href=\"https://example.com/\">a link</a> "
        "and <strong>bold</strong> text.\n    </p>\n    ")))})["/s/"]
    assert scraped["comments"][0]["body"] == (
        "Two  spaces, then [a link](https://example.com/) and **bold** text.")


# --- a comment that opens with a quote or a code block ----------------------- #

@pytest.fixture(scope="module")
def markdown(read):
    scraped = read["scraped"]
    data = backend._build_listing(
        scraped["post"], scraped["comments"],
        "https://www.reddit.com/r/test/comments/p1/title/")
    return reddit2md.to_md(data)[1]


def test_a_comment_that_opens_with_a_quote_starts_it_on_a_line_of_its_own(markdown):
    # On the author's line the ">" is a character, not a quote.
    assert ("- **u/user_quote** (3):\n"
            "\n"
            "  > What was said before.\n"
            "\n"
            "  The reply to it.\n") in markdown


def test_a_comment_that_opens_with_code_starts_it_on_a_line_of_its_own(markdown):
    assert ("- **u/user_codefirst** (3):\n"
            "\n"
            "  ```\n"
            "  def drawn(a, b):\n"
            "      return random.randint(a, b)\n") in markdown
    assert "  ```\n\n  That is all it takes.\n" in markdown


def test_a_quote_or_code_further_down_changes_nothing_about_the_first_line(markdown):
    assert "- **u/user_nested** (3): Above.\n\n  > > Quoted twice.\n\n  Below.\n" in markdown
    assert "- **u/user_code** (3): Look:\n" in markdown


@pytest.mark.parametrize("text", [
    "> a quote", "> a quote\n\nand a reply", "> > quoted twice", "```\ncode\n```",
])
def test_a_body_that_opens_with_a_quote_or_code_is_set_off(text):
    assert backend._set_off(text) == "\n\n" + text


@pytest.mark.parametrize("text", [
    "Plain words.", "Words, then:\n\n> a quote", ">no space is not our quote",
    "`inline code` first", "2 > 1", "",
])
def test_a_body_that_opens_with_words_is_left_on_the_authors_line(text):
    assert backend._set_off(text) == text


def test_no_line_of_the_markdown_ends_in_a_space(markdown):
    # A comment set below its author's line used to leave "(3): " behind it.
    assert [line for line in markdown.split("\n") if line != line.rstrip()] == []
