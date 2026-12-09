"""Numbered lists keep their numbers, and a bulleted list is bulleted with "*".

Every list used to come out as bullets, so "see point 3" pointed at nothing.
A numbered list is now numbered as it is on the page: it starts where the page
says it starts and counts up. Whatever else an item holds (a second paragraph,
a code block, a list of its own) is set in under the item, which is what keeps
an inner list's numbers from being read as the outer list's.

The reply tree is itself a list, bulleted with "-", and a comment's replies
start at the indent its own text stands at. A list someone wrote used the same
bullet, so one that closed a comment ran on into the replies under it. On a
live thread (2026-12-08) a quote followed by the commenter's "- source" line,
which Reddit had made a list of one item, read as a reply to the comment. Such
a list is now bulleted with "*": a different bullet starts a new list, and
every "-" in the tree opens a comment.

The flat list below keeps the line breaks and spaces of live markup
(2026-12-08): each item wrapped in a <p>. Lists inside lists and lists that
start past 1 were not met on the live pages; those fakes are the same markup
arranged the way HTML arranges such things.

Run in headless Chromium like test_media_markers.py; skipped without it.
"""

import pytest

import reddit2md
import reddit2md_playwright as backend
from test_media_markers import (
    TITLE_ONLY_POST, body, comment, extract, page, post, text_body)

THREAD = "https://www.reddit.com/r/test/comments/p1/title/"


def p(words):
    """A paragraph, laid out the way Reddit's source lays one out."""
    return f"<p>\n      {words}\n    </p>"


def li(*inside):
    return "<li>\n      " + "".join(inside) + "\n    </li>"


def ol(*items, attrs=""):
    return f"<ol{attrs}>\n        " + "".join(items) + "\n      </ol>"


def ul(*items):
    return "<ul>\n        " + "".join(items) + "\n      </ul>"


def wrap(inside):
    return body("\n      " + inside + "\n    ")


CODE = "for x in xs:\n    print(x)"

COMMENTS = {
    "numbered": wrap(ol(li(p("PEP8")), li(p("Validate your <code>inputs</code>. Always.")),
                        li(p("Name things for what they do.")))),
    "bullets": wrap(ul(li(p("one")), li(p("two")))),
    "from3": wrap(ol(li(p("third point")), li(p("fourth point")), attrs=' start="3"')),
    "resumed": wrap(ol(li(p("first")), li(p("second"))) + p("An aside between the two.")
                    + ol(li(p("third")), attrs=' start="3"')),
    "long": wrap(ol(*[li(p(f"item {n}")) for n in range(1, 10)],
                    li(p("the tenth"), p("with a second paragraph")), li(p("item 11")))),
    "paragraphs": wrap(ol(li(p("First point."), p("More about the first point.")),
                          li(p("Second point.")))),
    "code": wrap(ol(li(p("Loop like this:"), f"<pre>{CODE}</pre>"), li(p("Then stop.")))),
    "inner": wrap(ol(li(p("Outer one"), ol(li(p("Inner one")), li(p("Inner two")))),
                     li(p("Outer two"), ul(li(p("a bullet")))),
                     li(p("Outer three")))),
    "inbullets": wrap(ul(li(p("A bullet"), ol(li(p("numbered under it")),
                                              li(p("and again")))), li(p("Another bullet")))),
    "between": wrap(p("Before the list.") + ol(li(p("only item"))) + p("After the list.")),
    "stray": wrap("<li>\n      " + p("an item with no list around it") + "\n    </li>"),
    # The comment from the live thread: a quote, then a list of one item.
    "quoted": wrap(
        "<blockquote>\n      "
        + p("Cut the chickens into quarters, and marinade them in the juice of lemons.")
        + "\n    </blockquote>"
        + ul(li(p('Dictionarium domesticum, 1736, by Nathan Bailey. '
                  '<a href="https://archive.org/details/b30505513">'
                  'https://archive.org/details/b30505513</a>')))),
    "closing": wrap(p("Two reasons:") + ul(li(p("it is cheap")), li(p("it is quick")))),
}
# Replies under the two comments whose text ends in a list.
REPLIES = [
    comment("answer", wrap(p("That recipe is not the modern dish.")), parent="t1_quoted", depth=1),
    comment("agreed", wrap(p("Both true.")), parent="t1_closing", depth=1),
    comment("unsure", wrap(p("Quick, yes.")), parent="t1_closing", depth=1),
]
LISTED_POST = post(f'post-type="text" content-href="{THREAD}" domain="self.test"',
                   text_body(p("What I packed:") + ul(li(p("a tent")), li(p("a stove")))))


@pytest.fixture(scope="module")
def scraped():
    comments = [comment(cid, inside) for cid, inside in COMMENTS.items()] + REPLIES
    return extract({"/shapes/": page(TITLE_ONLY_POST, *comments)})["/shapes/"]


@pytest.fixture(scope="module")
def read(scraped):
    return {c["name"][3:]: c["body"] for c in scraped["comments"]}


@pytest.fixture(scope="module")
def markdown(scraped):
    data = backend._build_listing(scraped["post"], scraped["comments"], THREAD)
    return reddit2md.to_md(data)[1].split("## Comments")[1]


def test_a_numbered_list_keeps_its_numbers(read):
    assert read["numbered"] == (
        "1. PEP8\n2. Validate your `inputs`. Always.\n3. Name things for what they do.")


def test_a_bullet_list_is_bulleted_with_an_asterisk(read):
    assert read["bullets"] == "* one\n* two"


def test_a_list_starts_where_the_page_says_it_starts(read):
    assert read["from3"] == "3. third point\n4. fourth point"


def test_a_list_picked_up_again_after_a_paragraph_carries_on_counting(read):
    assert read["resumed"] == (
        "1. first\n2. second\n\nAn aside between the two.\n\n3. third")


def test_a_second_paragraph_stays_under_its_item(read):
    assert read["paragraphs"] == (
        "1. First point.\n\n   More about the first point.\n2. Second point.")


def test_the_indent_under_an_item_is_as_wide_as_its_number(read):
    lines = read["long"].split("\n")
    assert lines[0] == "1. item 1" and lines[8] == "9. item 9"
    assert lines[9:] == ["10. the tenth", "", "    with a second paragraph", "11. item 11"]


def test_a_code_block_in_an_item_moves_in_with_it_and_keeps_its_own_indentation(read):
    assert read["code"] == (
        "1. Loop like this:\n\n   ```\n   for x in xs:\n       print(x)\n   ```\n2. Then stop.")


def test_a_list_inside_a_list_sits_under_its_item_with_its_own_numbers(read):
    assert read["inner"] == (
        "1. Outer one\n\n   1. Inner one\n   2. Inner two\n"
        "2. Outer two\n\n   * a bullet\n"
        "3. Outer three")


def test_a_numbered_list_inside_bullets(read):
    assert read["inbullets"] == (
        "* A bullet\n\n  1. numbered under it\n  2. and again\n* Another bullet")


def test_a_list_is_set_apart_from_the_paragraphs_around_it(read):
    assert read["between"] == "Before the list.\n\n1. only item\n\nAfter the list."


def test_an_item_with_no_list_around_it_is_a_bullet(read):
    assert read["stray"] == "* an item with no list around it"


def test_a_list_in_a_posts_text_is_bulleted_the_same_way():
    listed = extract({"/listed/": page(LISTED_POST)})["/listed/"]["post"]
    assert listed["selftext"] == "What I packed:\n\n* a tent\n* a stove"


# --- in the finished Markdown ------------------------------------------------ #

def test_a_comment_that_opens_with_a_list_starts_it_on_a_line_of_its_own(markdown):
    # On the author's line the first item would be plain text, and with it gone
    # the rest would not be read as a list either.
    assert ("- **u/user_numbered** (3):\n"
            "\n"
            "  1. PEP8\n"
            "  2. Validate your `inputs`. Always.\n"
            "  3. Name things for what they do.\n") in markdown
    assert "- **u/user_bullets** (3):\n\n  * one\n  * two\n" in markdown


def test_a_comment_that_opens_with_words_stays_on_the_authors_line(markdown):
    assert "- **u/user_between** (3): Before the list.\n\n  1. only item\n\n  After the list.\n" in markdown


def test_nested_lists_keep_their_shape_inside_a_comment(markdown):
    assert ("  1. Outer one\n\n     1. Inner one\n     2. Inner two\n"
            "  2. Outer two\n\n     * a bullet\n  3. Outer three\n") in markdown


def test_a_list_that_closes_a_comment_does_not_run_into_the_replies_under_it(markdown):
    # The list and the reply stand at one indent. A bullet of their own is what
    # keeps the commenter's source line from reading as a reply.
    assert ("- **u/user_quoted** (3):\n"
            "\n"
            "  > Cut the chickens into quarters, and marinade them in the juice of lemons.\n"
            "\n"
            "  * Dictionarium domesticum, 1736, by Nathan Bailey. "
            "[https://archive.org/details/b30505513](https://archive.org/details/b30505513)\n"
            "  - **u/user_answer** (3): That recipe is not the modern dish.\n") in markdown
    assert ("- **u/user_closing** (3): Two reasons:\n"
            "\n"
            "  * it is cheap\n"
            "  * it is quick\n"
            "  - **u/user_agreed** (3): Both true.\n"
            "  - **u/user_unsure** (3): Quick, yes.\n") in markdown


def test_every_dash_bullet_in_the_tree_opens_a_comment(markdown):
    # Holds for every shape of list above. It would not hold for a paragraph
    # that itself begins with a dash and a space, which Reddit only leaves as
    # text when its author escaped the dash; none was met live.
    dashes = [line.lstrip() for line in markdown.split("\n") if line.lstrip().startswith("- ")]
    assert len(dashes) == len(COMMENTS) + len(REPLIES)
    assert all(line.startswith("- **u/") for line in dashes)


@pytest.mark.parametrize("text", [
    "* one\n* two", "- one\n- two", "1. first\n2. second", "12. twelfth"])
def test_a_body_that_opens_with_a_list_is_set_off(text):
    assert backend._set_off(text) == "\n\n" + text


@pytest.mark.parametrize("text", [
    "Plain words.", "Words first.\n\n1. then a list", "-not a list", "1.5 is a number",
    "2026 was the year", "", "*sighs* no.", "**Bold** words first.",
])
def test_other_bodies_are_left_on_the_authors_line(text):
    assert backend._set_off(text) == text
