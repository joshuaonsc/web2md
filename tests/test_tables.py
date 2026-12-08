"""A table stays a table.

It used to come out one cell to a paragraph, with nothing to say which cells
made a row: a fifteen-row parts list was forty-five loose lines. It is now a
Markdown table, a row to a line.

The table below keeps the line breaks and spaces of live markup (2026-12-08):
cells classed "align-left", an empty <tr> left in the table's head. A table
without a heading row, and columns aligned centre or right, were not met on the
live pages; those fakes are the same markup arranged the way HTML arranges it.

Run in headless Chromium like test_media_markers.py; skipped without it.
"""

import pytest

import reddit2md
import reddit2md_playwright as backend
from test_media_markers import TITLE_ONLY_POST, body, comment, extract, image, image_url, page

THREAD = "https://www.reddit.com/r/test/comments/p1/title/"


def p(words):
    """A paragraph, laid out the way Reddit's source lays one out."""
    return f"<p>\n      {words}\n    </p>"


def cell(tag, inside, align="left"):
    return (f'<{tag} class="align-{align}">\n              {inside}\n            '
            f"</{tag}>")


def table(head, *rows):
    """`head` and each row: a list of cells already built with cell()."""
    thead = ("\n      <thead>\n        <tr>\n          " + "".join(head)
             + "\n        </tr>\n        <tr></tr>\n      </thead>\n\n") if head else "\n"
    tbody = "      <tbody>\n        " + "".join(
        "<tr>\n            " + "".join(r) + "\n          </tr>" for r in rows
    ) + "\n      </tbody>\n    "
    return f'<table class="overflow-x-auto">{thead}{tbody}</table>'


def wrap(inside):
    return body("\n      " + inside + "\n    ")


PARTS = table(
    [cell("th", "Type"), cell("th", "Item"), cell("th", "Price")],
    [cell("td", "<strong>CPU</strong>"),
     cell("td", '<a href="https://pcpartpicker.com/product/Pk62FT/a-cpu">A 16-Core Processor</a>'),
     cell("td", "$583.54 @ Amazon")],
    [cell("td", "<strong>Memory</strong>"),
     cell("td", '<a href="https://pcpartpicker.com/product/Ckzp99/some-memory">64 GB (2 x 32 GB)</a>'),
     cell("td", "$949.99 @ Newegg")],
)

COMMENTS = {
    "parts": wrap(p('<a href="https://pcpartpicker.com/list/ct8kbp">PCPartPicker Part List</a>')
                  + PARTS + p("Total: $1533.53")),
    "aligned": wrap(table(
        [cell("th", "Name"), cell("th", "Status", "center"), cell("th", "Price", "right")],
        [cell("td", "Widget"), cell("td", "ok", "center"), cell("td", "$5", "right")])),
    "bars": wrap(table(
        [cell("th", "Command"), cell("th", "Means")],
        [cell("td", "<code>a | b</code>"), cell("td", "pipe a into b")],
        [cell("td", "first line<br>second line"), cell("td", "")])),
    "ragged": wrap(table(
        [cell("th", "A"), cell("th", "B"), cell("th", "C")],
        [cell("td", "1")],
        [cell("td", "1"), cell("td", "2"), cell("td", "3")])),
    "headless": wrap(table(
        [], [cell("td", "x"), cell("td", "y")], [cell("td", "1"), cell("td", "2")])),
    "pictured": wrap(table(
        [cell("th", "Shot"), cell("th", "Of")],
        [cell("td", image("incell")), cell("td", "the desk")])),
    "tablefirst": wrap(PARTS),
    "words": wrap(p("Words, and nothing else.")),
}


@pytest.fixture(scope="module")
def scraped():
    comments = [comment(cid, inside) for cid, inside in COMMENTS.items()]
    return extract({"/shapes/": page(TITLE_ONLY_POST, *comments)})["/shapes/"]


@pytest.fixture(scope="module")
def read(scraped):
    return {c["name"][3:]: c["body"] for c in scraped["comments"]}


@pytest.fixture(scope="module")
def markdown(scraped):
    data = backend._build_listing(scraped["post"], scraped["comments"], THREAD)
    return reddit2md.to_md(data)[1].split("## Comments")[1]


def test_a_table_is_a_markdown_table_with_a_row_to_a_line(read):
    assert read["parts"] == (
        "[PCPartPicker Part List](https://pcpartpicker.com/list/ct8kbp)\n\n"
        "| Type | Item | Price |\n"
        "| --- | --- | --- |\n"
        "| **CPU** | [A 16-Core Processor](https://pcpartpicker.com/product/Pk62FT/a-cpu) "
        "| $583.54 @ Amazon |\n"
        "| **Memory** | [64 GB (2 x 32 GB)](https://pcpartpicker.com/product/Ckzp99/some-memory) "
        "| $949.99 @ Newegg |\n\n"
        "Total: $1533.53")


def test_the_empty_row_reddit_leaves_in_the_head_is_not_a_row(read):
    assert read["parts"].count("\n| ") == 4  # heading, rule, two rows
    assert "|  |" not in read["parts"]


def test_the_rule_carries_each_columns_alignment(read):
    assert read["aligned"] == (
        "| Name | Status | Price |\n| --- | :-: | --: |\n| Widget | ok | $5 |")


def test_a_bar_inside_a_cell_is_escaped_and_a_cell_stays_on_one_line(read):
    assert read["bars"] == (
        "| Command | Means |\n| --- | --- |\n"
        "| `a \\| b` | pipe a into b |\n"
        "| first line second line |  |")


def test_a_short_row_is_filled_out_to_the_width_of_the_table(read):
    assert read["ragged"] == (
        "| A | B | C |\n| --- | --- | --- |\n| 1 |  |  |\n| 1 | 2 | 3 |")


def test_a_table_with_no_heading_row_gets_an_empty_one(read):
    # Markdown needs a heading row; none of the table's own rows is made into one.
    assert read["headless"] == "|  |  |\n| --- | --- |\n| x | y |\n| 1 | 2 |"


def test_a_picture_in_a_cell_is_marked_there_and_counted_once(scraped, read):
    assert read["pictured"] == (
        f"| Shot | Of |\n| --- | --- |\n| [image]({image_url('incell')}) | the desk |")
    (pictured,) = [c for c in scraped["comments"] if c["name"] == "t1_pictured"]
    assert pictured["media"] == {"image": 1}


# --- in the finished Markdown ------------------------------------------------ #

def test_a_table_inside_a_comment_lines_up_under_the_comment(markdown):
    assert ("- **u/user_parts** (3): [PCPartPicker Part List](https://pcpartpicker.com/list/ct8kbp)\n"
            "\n"
            "  | Type | Item | Price |\n"
            "  | --- | --- | --- |\n"
            "  | **CPU** | ") in markdown


def test_a_comment_that_opens_with_a_table_starts_it_on_a_line_of_its_own(markdown):
    assert ("- **u/user_tablefirst** (3): \n"
            "\n"
            "  | Type | Item | Price |\n"
            "  | --- | --- | --- |\n") in markdown


def test_a_comment_that_opens_with_words_stays_on_the_authors_line(markdown):
    assert "- **u/user_words** (3): Words, and nothing else.\n" in markdown
    assert markdown.count("- **u/user_parts** (3): [PCPartPicker Part List]") == 1


def test_a_body_that_opens_with_a_table_is_set_off():
    text = "| A | B |\n| --- | --- |\n| 1 | 2 |"
    assert backend._set_off(text) == "\n\n" + text


@pytest.mark.parametrize("text", [
    "Plain words.", "Words first.\n\n| A |\n| --- |", "> a quote", "```\ncode\n```",
    "[image](https://i.redd.it/a.jpeg)", "|no space", "[no text captured]", "",
])
def test_other_bodies_are_left_on_the_authors_line(text):
    assert backend._set_off(text) == text
