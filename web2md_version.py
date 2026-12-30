"""Which version of the code is answering.

The server keeps the code it was started with, while the article workers are
read from disk on every call. After an update without a restart the two run
together, and a trial of a fix tries the code from before it. So every result
names the version the server started with, and says what has changed in the
folder since: its commit, the code the server holds, or the code read anew.

The line travels with every result, so it holds a version number, commit ids
and a date. It never holds a path, a branch, or the name of a machine or a
person. What cannot be found out is "unknown", and nothing here can fail a call.
"""

import hashlib
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

UNKNOWN = "unknown"
GIT_SECONDS = 3  # `git status` takes well under a second here

_COMMIT_RE = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
_NUMBER_RE = re.compile(r'^version\s*=\s*"([\w.+-]+)"', re.M)
_EDITED_RE = re.compile(r"\ALast edited: (\d{4}-\d\d-\d\d \d\d:\d\d)$", re.M)


@dataclass(frozen=True)
class Version:
    """What the server was started from."""

    folder: Path
    number: str         # from pyproject.toml
    commit: str | None  # the whole id, or None when git could not say
    changed: bool       # whether tracked files differed from that commit
    instructions: str   # the "Last edited" stamp of the project instructions
    code: dict = field(default_factory=dict)  # each .py file's content, as a hash

    def line(self):
        """For the server's window and the log of every result."""
        commit = self.commit[:7] if self.commit else UNKNOWN
        text = f"web2md {self.number}, commit {commit}"
        if self.changed:
            text += " with local changes"
        text += f", instructions {self.instructions}"
        since = []
        now = commit_on_disk(self.folder)
        if self.commit and now and now != self.commit:
            since.append(f"the folder is now at {now[:7]}")
        # By content, and not by commit or by time: a commit can change nothing
        # but a document, and a checkout touches files it does not change.
        edited = {name for name, content in self.code.items()
                  if _content(self.folder / name) != content}
        held = {name for name in edited if _is_held(self.folder / name)}
        if edited - held:
            since.append("newer article code is in use")
        if held:
            since.append("a restart is owed")
        return text + ("; " + ", ".join(since) if since else "")

    def for_clients(self):
        """For the version a client is given when it connects."""
        if not self.commit:
            return self.number
        return f"{self.number}+{self.commit[:7]}" + (".changed" if self.changed else "")


def at_start(folder):
    """The version of the code in `folder`; called once, when the server starts."""
    commit, changed = _ask_git(folder)
    return Version(
        folder=folder,
        number=_found_in(folder / "pyproject.toml", _NUMBER_RE),
        commit=commit,
        changed=changed,
        instructions=_found_in(folder / "web2md_project_instructions.txt", _EDITED_RE),
        code={path.name: _content(path) for path in folder.glob("*.py")},
    )


def _content(path):
    """A file's content as a hash, or None when it cannot be read."""
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def _is_held(path):
    """Whether this process has loaded the file.

    A change to such a file does nothing until the server is started again. The
    other files are the article workers, which each call runs from disk.
    """
    loaded = [getattr(module, "__file__", None) for module in list(sys.modules.values())]
    return any(
        file and os.path.basename(file) == path.name
        and os.path.realpath(file) == os.path.realpath(path)
        for file in loaded
    )


def _found_in(path, pattern):
    try:
        found = pattern.search(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return UNKNOWN
    return found[1] if found else UNKNOWN


def _ask_git(folder):
    """(commit id or None, whether tracked files differ from it)."""
    # Whatever GIT_... settings the server was started with may point at another
    # repository. The two set here keep git from looking for one in the folders
    # above, and from taking a lock while someone else works in this one.
    env = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    env["GIT_CEILING_DIRECTORIES"] = str(folder.resolve().parent)
    env["GIT_OPTIONAL_LOCKS"] = "0"
    try:
        answer = subprocess.run(
            ["git", "status", "--porcelain=v2", "--branch", "--untracked-files=no"],
            cwd=folder, env=env, stdin=subprocess.DEVNULL, capture_output=True,
            text=True, errors="replace", timeout=GIT_SECONDS, check=True,
        ).stdout.splitlines()
    except (OSError, subprocess.SubprocessError):
        return None, False
    # Lines about the commit and the branch open with "#", and every other line
    # is a file that differs.
    ids = [line.split()[-1] for line in answer if line.startswith("# branch.oid ")]
    if not ids or not _COMMIT_RE.fullmatch(ids[0]):
        return None, False
    return ids[0], any(not line.startswith("#") for line in answer)


def commit_on_disk(folder):
    """The id of the commit `folder` is at now, or None when that cannot be read.

    Every result asks, so this reads two or three small files of git's own
    and starts no process.
    """
    try:
        own = folder / ".git"
        if own.is_file():  # a worktree: the file names the folder that is its own
            own = folder / _text(own).removeprefix("gitdir:").strip()
        shared = own
        if (own / "commondir").is_file():
            shared = own / _text(own / "commondir")
        head = _text(own / "HEAD")
        if head.startswith("ref:"):
            ref = head.removeprefix("ref:").strip()
            head = _text(shared / ref) if (shared / ref).is_file() else _packed(shared, ref)
    except (OSError, ValueError):
        return None
    return head if _COMMIT_RE.fullmatch(head) else None


def _packed(shared, ref):
    """The id git keeps for `ref` in the one file it packs settled branches into."""
    for line in _text(shared / "packed-refs").splitlines():
        commit, _, name = line.partition(" ")
        if name == ref:
            return commit
    return ""


def _text(path):
    return path.read_text(encoding="utf-8").strip()
