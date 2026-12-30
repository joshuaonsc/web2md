"""The code keeps to what Python 3.10 reads, the oldest version it is said to
run on (README.md, pyproject.toml). The tests themselves run on one version.
"""

import io
import sys
import tokenize
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
FILES = sorted([*REPO.glob("*.py"), *REPO.glob("tests/*.py")])


def _newer_f_strings(source):
    """Lines on which an f-string does what Python takes only from 3.12 on.

    Before that, the part in braces could hold no backslash, no comment, no
    line break and no quote of the kind that encloses the string.
    """
    enclosing, found = [], set()
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type == tokenize.FSTRING_END:
            enclosing.pop()
        elif token.type == tokenize.FSTRING_MIDDLE:
            continue
        else:
            if enclosing and (
                "\\" in token.string or token.type == tokenize.COMMENT
                or any(quote in token.string for quote in enclosing)
                or token.type == tokenize.NL and len(enclosing[-1]) == 1
            ):
                found.add(token.start[0])
            if token.type == tokenize.FSTRING_START:
                enclosing.append(token.string.lstrip("rRfF"))
    return sorted(found)


needs_the_tokens = pytest.mark.skipif(
    sys.version_info < (3, 12), reason="an older Python refuses the file itself")


@needs_the_tokens
@pytest.mark.parametrize("path", FILES, ids=lambda path: path.name)
def test_no_f_string_needs_a_newer_python(path):
    assert _newer_f_strings(path.read_text(encoding="utf-8")) == []


@needs_the_tokens
@pytest.mark.parametrize("source, lines", [
    ('f"{a["b"]}"', [1]),
    ("f\"{a['b']} {c!r:>{width}}\"", []),
    ('f"{chr(10).join(a)}\\n"', []),
    ('f"{\'\\n\'.join(a)}"', [1]),
    ('f"""{\na["b"]}"""', []),
    ('f"{f"{a}"}"', [1]),
])
def test_what_counts_as_newer(source, lines):
    assert _newer_f_strings(source) == lines
