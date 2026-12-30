"""DESIGN.md shows a whole result under "What a result looks like". That sample
is this module's output: the real scraper and the server's own assembly, run
on a small made-up thread. The test keeps the two from drifting apart: when
the output's shape changes, the sample in the document has to be made again.

To print a fresh sample:

    python tests/test_design_sample.py

Run in headless Chromium like test_fake_reddit.py; skipped without it.
"""

import io
import re
import sys
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
if __name__ == "__main__":  # run as a script: make the repo importable
    sys.path[:0] = [str(REPO), str(REPO / "tests")]

import server  # noqa: E402
import web2md_outcomes as outcomes  # noqa: E402
import web2md_version  # noqa: E402
from test_fake_reddit import BASE, scrape  # noqa: E402
from test_media_markers import body, image, page, post, text_body  # noqa: E402

THREAD = "https://www.reddit.com/r/test/comments/p1/title/"


def p(words):
    return f"<p>\n      {words}\n    </p>"


def c(cid, author, score, parent, depth, inside):
    return (f'<shreddit-comment thingid="t1_{cid}" parentid="{parent}" depth="{depth}" '
            f'author="{author}" score="{score}">{body(inside)}</shreddit-comment>')


POST = post(f'post-type="text" content-href="{THREAD}" domain="self.test"',
            text_body(p("Two days and one car. Which would you do first?")),
            title="The ridge or the lake first?", author="weekend_planner", count=5)
COMMENTS = [
    c("a", "ridge_first", 41, "t3_p1", 0,
      p("The ridge. Start before seven and you have it to yourself.")),
    c("a1", "lake_person", 12, "t1_a", 1,
      "<blockquote>\n      " + p("Start before seven") + "\n    </blockquote>"
      + p("Two things to know:")
      + "<ul>\n        <li>\n      " + p("the gate opens at six") + "\n    </li>"
        "<li>\n      " + p("the car park is full by eight") + "\n    </li>\n      </ul>"),
    c("a2", "ridge_first", 5, "t1_a1", 2, p("Fair. <s>Seven</s> six, then.")),
    c("b", "mapnerd", 8, "t3_p1", 0, p("The view from the top:") + image("ridge")),
    c("d", "[deleted]", 2, "t3_p1", 0, p("Comment deleted by user")),
]


# A fixed version, so that the sample is the same on every machine and at every
# commit. A folder that is not there has no commit to have moved on to.
VERSION = web2md_version.Version(
    folder=REPO / "no-such-folder", number="2.0", commit="455fa97".ljust(40, "0"),
    changed=False, instructions="2026-12-17 16:20")


def sample_result():
    """The result a client would receive for the made-up thread."""
    md, log, _ = scrape({f"{BASE}/title/": page(POST, *COMMENTS)})
    notes = [line[2:] for line in md.split("## Coverage Notes")[1].splitlines()
             if line.startswith("- ")]
    with mock.patch.object(server, "_VERSION", VERSION):
        log = server._logged(io.StringIO(log))
    result, size = server._with_log(md, log, outcomes.thread_outcome(notes))
    assert len(result) == size
    return result


def sample_in_the_design_notes():
    text = (REPO / "DESIGN.md").read_text()
    section = text[text.index("### What a result looks like"):]
    opened = section.index("````text\n") + len("````text\n")
    return section[opened:section.index("\n````\n", opened)]


def settled(result):
    """A result with what changes from run to run taken out: when it was
    recorded, how long each step took, and the length that follows from both."""
    result = re.sub(r"\*Recorded: [^*]+\*", "*Recorded: WHEN*", result)
    result = re.sub(r"\d+\.\d+s", "N.Ns", result)
    return re.sub(r"\[size\] this result: \d+ characters", "[size] this result: N characters", result)


def test_the_sample_in_the_design_notes_is_what_the_tool_writes():
    assert settled(sample_in_the_design_notes()) == settled(sample_result())


def test_the_sample_gives_its_own_length():
    # Copied whole, so the number on its last line is the sample's own length.
    sample = sample_in_the_design_notes()
    stated = re.search(r"\[size\] this result: (\d+) characters, log included", sample)
    assert stated and int(stated.group(1)) == len(sample)


def test_the_readme_points_at_the_design_notes():
    assert "(DESIGN.md)" in (REPO / "README.md").read_text()
    assert (REPO / "DESIGN.md").is_file()


if __name__ == "__main__":
    print(sample_result())
