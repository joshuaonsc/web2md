"""Struck-out text, superscripts and spoilers keep their marks.

Reddit shows all three differently from plain words, and they used to come
through as plain words. What a commenter had crossed out read as what they
stood by, "x squared" read as "x2", and text hidden until clicked read like
any other. Each is now written as it is typed on Reddit:

    ~~struck out~~      ^(raised)      >!hidden until clicked!<

The first five fakes keep the markup of live comments (2026-12-09): <s> for
struck-out text, <sup> for superscript, <shreddit-spoiler> for a spoiler, with
the words in the element itself. One of them raises three words in a row, a
<sup> to a word, as Reddit does for "^^I ^^am"; such a run gets one pair of
marks. <del> and <strike>, a superscript inside a superscript, and these marks
inside a list or a table were not met live.

Run in headless Chromium like test_media_markers.py; skipped without it.
"""

import pytest

import reddit2md
import reddit2md_playwright as backend
from test_media_markers import body, comment, extract, page, post, text_body

THREAD = "https://www.reddit.com/r/test/comments/p1/title/"


def p(words):
    """A paragraph, laid out the way Reddit's source lays one out."""
    return f"<p>\n      {words}\n    </p>"


def spoiler(words):
    return f'<shreddit-spoiler embed-obscured="">{words}</shreddit-spoiler>'


COMMENTS = {
    # --- as met live ---
    "struck": p("This is <s>strikethrough</s> text."),
    "raised": p("This sentence contains super<sup>script.</sup>"),
    "hidden": p(spoiler("this should be hidden")),
    "words": p("<sup>test</sup> <sup>abc</sup> <sup>xyz</sup>"),
    "mixed": p(f"I <em>guess</em> this is where {spoiler('you')} can <strong>boldly</strong> "
               "try what <s>no one</s> no man has tried beforee<sup>eeee</sup>"),
    # --- not met live ---
    "older": p("<del>one</del> and <strike>two</strike>"),
    "sum": p("x<sup>2</sup> + y<sup>2</sup> = z<sup>2</sup>"),
    "nested": p("small<sup>print <sup>and smaller</sup></sup> here"),
    "broken": p("<sup>one</sup><br><sup>two</sup>"),
    "apart": p("<sup>one</sup> and <sup>two</sup>"),
    "spaced": p("a<s> b </s>c and d<sup> e </sup>f and" + spoiler(" g ") + "h"),
    "empty": p("nothing<s></s> at<sup> </sup> all" + spoiler("")),
    "dressed": p(spoiler("<strong>bold</strong> and a <a href=\"https://example.com/x\">link</a>")),
    "later": p("My guess:") + p(spoiler("the butler did it")),
    "listed": "<ul>\n        <li>\n      " + p(spoiler("first answer")) + "\n    </li>"
              "<li>\n      " + p("<s>second</s> third") + "\n    </li>\n      </ul>",
    "table": ("<table><thead><tr><th>Guess</th><th>Power</th></tr></thead><tbody><tr>"
              f"<td>{spoiler('Snape')}</td><td>10<sup>3</sup></td></tr></tbody></table>"),
}
MARKED_POST = post(f'post-type="text" content-href="{THREAD}" domain="self.test"',
                   text_body(p(f"I was <s>wrong</s> right, and {spoiler('it ends badly')}.")))


@pytest.fixture(scope="module")
def scraped():
    comments = [comment(cid, body("\n      " + inside + "\n    "))
                for cid, inside in COMMENTS.items()]
    return extract({"/marks/": page(MARKED_POST, *comments)})["/marks/"]


@pytest.fixture(scope="module")
def read(scraped):
    return {c["name"][3:]: c["body"] for c in scraped["comments"]}


@pytest.fixture(scope="module")
def markdown(scraped):
    data = backend._build_listing(scraped["post"], scraped["comments"], THREAD)
    return reddit2md.to_md(data)[1]


# --- as met live -------------------------------------------------------------- #

def test_struck_out_text_is_marked(read):
    assert read["struck"] == "This is ~~strikethrough~~ text."


def test_a_superscript_is_marked(read):
    assert read["raised"] == "This sentence contains super^(script.)"


def test_a_spoiler_is_marked(read):
    assert read["hidden"] == ">!this should be hidden!<"


def test_words_raised_one_at_a_time_are_one_superscript(read):
    assert read["words"] == "^(test abc xyz)"


def test_the_marks_stand_beside_the_ones_already_kept(read):
    assert read["mixed"] == ("I *guess* this is where >!you!< can **boldly** try what "
                             "~~no one~~ no man has tried beforee^(eeee)")


# --- not met live ------------------------------------------------------------- #

def test_the_older_tags_for_struck_out_text_are_marked_too(read):
    assert read["older"] == "~~one~~ and ~~two~~"


def test_superscripts_with_words_between_them_stay_apart(read):
    assert read["sum"] == "x^(2) + y^(2) = z^(2)"
    assert read["apart"] == "^(one) and ^(two)"


def test_a_superscript_inside_a_superscript_is_marked_once(read):
    assert read["nested"] == "small^(print and smaller) here"


def test_superscripts_on_two_lines_are_not_run_together(read):
    assert read["broken"] == "^(one)\n^(two)"


def test_space_inside_an_element_is_left_outside_its_marks(read):
    assert read["spaced"] == "a ~~b~~ c and d ^(e) f and >!g!< h"


def test_an_element_with_nothing_in_it_gets_no_marks(read):
    # The space the empty superscript held is passed through as it stood.
    assert read["empty"] == "nothing at  all"


def test_what_a_spoiler_holds_keeps_its_own_formatting(read):
    assert read["dressed"] == ">!**bold** and a [link](https://example.com/x)!<"


def test_the_marks_are_kept_inside_a_list_and_a_table(read):
    assert read["listed"] == "* >!first answer!<\n* ~~second~~ third"
    assert read["table"] == "| Guess | Power |\n| --- | --- |\n| >!Snape!< | 10^(3) |"


def test_a_posts_text_keeps_them_too(scraped):
    assert scraped["post"]["selftext"] == "I was ~~wrong~~ right, and >!it ends badly!<."


# --- in the finished Markdown ------------------------------------------------- #

def test_a_comment_that_opens_with_a_mark_stays_on_its_authors_line(markdown):
    # None of the three opens a block, unlike a quote, whose ">" is followed
    # by a space and is set off on a line of its own.
    assert "- **u/user_hidden** (3): >!this should be hidden!<\n" in markdown
    assert "- **u/user_words** (3): ^(test abc xyz)\n" in markdown
    assert "- **u/user_older** (3): ~~one~~ and ~~two~~\n" in markdown


def test_a_spoiler_that_opens_a_later_paragraph_is_written_the_same_way(markdown):
    # To a plain Markdown viewer a line that opens with ">" is a quote, and
    # Reddit's own way of writing a spoiler has the same property. The reading
    # model is told the two apart: a quote's ">" is followed by a space.
    assert "- **u/user_later** (3): My guess:\n\n  >!the butler did it!<\n" in markdown


@pytest.mark.parametrize("text", [
    ">!hidden!<", ">!hidden!< and more", "~~struck~~ then kept", "^(small print)"])
def test_none_of_the_marks_sets_a_body_off_from_its_author(text):
    assert backend._set_off(text) == text


def test_no_line_ends_in_a_space(markdown):
    assert [line for line in markdown.split("\n") if line != line.rstrip()] == []
