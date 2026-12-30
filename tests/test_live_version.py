"""Every result names the version of the code that produced it, and says when
the folder has moved on since the server started (web2md_version.py)."""

import asyncio
import os
import re
import shutil
import subprocess
import sys
import types
from pathlib import Path

import pytest

import web2md_version
from web2md_version import at_start, commit_on_disk

REPO = Path(__file__).resolve().parent.parent
THREAD = "https://www.reddit.com/r/python/comments/abc123/title/"
needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


def _git(folder, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull)
    return subprocess.run(
        ["git", "-c", "user.name=secret-person", "-c", "user.email=secret@example.com", *args],
        cwd=folder, env=env, capture_output=True, text=True, check=True).stdout.strip()


def _commit(folder, words):
    (folder / "server.py").write_text(words)
    _git(folder, "add", "server.py", "pyproject.toml", "web2md_project_instructions.txt")
    _git(folder, "commit", "-q", "-m", words)
    return _git(folder, "rev-parse", "HEAD")


def _files(folder):
    folder.mkdir(exist_ok=True)
    (folder / "pyproject.toml").write_text(
        '[project]\nname = "web2md"\nversion = "7.3"\n\n[tool.other]\nversion = "1"\n')
    (folder / "web2md_project_instructions.txt").write_text(
        "Last edited: 2026-01-02 03:04\n\nLast edited: 1999-01-01 00:00\n")
    return folder


@pytest.fixture
def repo(tmp_path):
    folder = _files(tmp_path / "secret-folder")
    _git(folder, "init", "-q", "-b", "secret-branch")
    _commit(folder, "one")
    return folder


@pytest.fixture
def held(monkeypatch):
    """Makes this process one that has loaded the folder's server.py."""
    def load(folder):
        monkeypatch.setitem(sys.modules, "the_server_under_test",
                            types.SimpleNamespace(__file__=str(folder / "server.py")))
    return load


# --- what the line says ---------------------------------------------------------- #

@needs_git
def test_the_line_names_the_version_the_commit_and_the_instructions(repo):
    commit = _git(repo, "rev-parse", "HEAD")
    live = at_start(repo)
    assert live.line() == f"web2md 7.3, commit {commit[:7]}, instructions 2026-01-02 03:04"
    assert live.for_clients() == f"7.3+{commit[:7]}"


@needs_git
@pytest.mark.parametrize("staged", [False, True])
def test_local_changes_are_those_to_tracked_files_when_the_server_starts(repo, staged):
    (repo / "notes.txt").write_text("a file git does not know")
    clean = at_start(repo)
    assert " with local changes" not in clean.line()
    (repo / "server.py").write_text("edited")
    if staged:
        _git(repo, "add", "server.py")
    commit = _git(repo, "rev-parse", "--short=7", "HEAD")
    assert f"commit {commit} with local changes, instructions" in at_start(repo).line()
    assert at_start(repo).for_clients() == f"7.3+{commit}.changed"
    assert " with local changes" not in clean.line()  # started before the edit


@needs_git
def test_a_folder_that_has_moved_on_owes_a_restart_until_it_is_back(repo, held):
    first = _git(repo, "rev-parse", "HEAD")
    held(repo)
    live = at_start(repo)
    second = _commit(repo, "two")
    assert live.line() == (
        f"web2md 7.3, commit {first[:7]}, instructions 2026-01-02 03:04; "
        f"the folder is now at {second[:7]}, a restart is owed")
    assert "restart" not in at_start(repo).line()
    _git(repo, "checkout", "-q", first)
    assert "restart" not in live.line()


@needs_git
def test_an_edit_that_is_not_committed_owes_a_restart_too(repo, held):
    held(repo)
    live = at_start(repo)
    before = live.line()
    (repo / "server.py").write_text("edited")
    assert live.line() == before + "; a restart is owed"
    os.utime(repo / "server.py", (1, 1))
    (repo / "server.py").write_text("one")  # back as it was, at another time
    assert live.line() == before


@needs_git
def test_a_commit_that_changes_no_code_owes_nothing(repo, held):
    held(repo)
    live = at_start(repo)
    (repo / "README.md").write_text("words")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-q", "-m", "words")
    now = _git(repo, "rev-parse", "--short=7", "HEAD")
    assert live.line().endswith(f"; the folder is now at {now}")


@needs_git
def test_changes_the_server_was_started_with_owe_nothing_once_committed(repo, held):
    held(repo)
    (repo / "server.py").write_text("edited")
    live = at_start(repo)
    _commit(repo, "edited")
    assert "restart" not in live.line() and "the folder is now at" in live.line()


@pytest.mark.parametrize("change", ["edit", "remove"])
def test_an_article_worker_that_changed_is_in_use_without_a_restart(tmp_path, held, change):
    folder = _files(tmp_path / "plain-folder")  # git has no part in this
    (folder / "server.py").write_text("one")
    worker = folder / "article2md_extract.py"
    worker.write_text("one")
    held(folder)
    live = at_start(folder)
    assert ";" not in live.line()
    worker.write_text("two") if change == "edit" else worker.unlink()
    assert live.line().endswith("; newer article code is in use")
    (folder / "server.py").write_text("two")
    assert live.line().endswith("; newer article code is in use, a restart is owed")


@needs_git
def test_nothing_private_is_in_the_line(repo):
    live = at_start(repo)
    _commit(repo, "two")
    (repo / "server.py").write_text("edited")
    for text in (live.line(), at_start(repo).line(), live.for_clients()):
        assert "secret" not in text and "/" not in text and str(repo) not in text


# --- where the commit is read from ------------------------------------------------ #

def _packed(repo):
    _git(repo, "pack-refs", "--all")
    assert not (repo / ".git/refs/heads/secret-branch").exists()
    return repo


def _detached(repo):
    _git(repo, "checkout", "-q", "--detach")
    return repo


def _worktree(repo):
    _git(repo, "worktree", "add", "-q", "-b", "other/branch", "../elsewhere")
    assert (repo.parent / "elsewhere/.git").is_file()
    return repo.parent / "elsewhere"


def _packed_worktree(repo):
    folder = _worktree(repo)
    _git(repo, "pack-refs", "--all")
    return folder


@needs_git
@pytest.mark.parametrize("arrange", [
    lambda repo: repo, _packed, _detached, _worktree, _packed_worktree,
], ids=["branch", "packed", "detached", "worktree", "packed-worktree"])
def test_the_commit_on_disk_is_read_wherever_git_keeps_it(repo, arrange, monkeypatch, held):
    folder = arrange(repo)
    held(folder)
    live = at_start(folder)
    assert live.commit == _git(folder, "rev-parse", "HEAD")
    assert commit_on_disk(folder) == live.commit
    moved = _commit(folder, "two")

    def refuse(*args, **kwargs):
        raise AssertionError("a process was started for a result")

    monkeypatch.setattr(subprocess, "Popen", refuse)
    assert commit_on_disk(folder) == moved
    assert f"now at {moved[:7]}, a restart is owed" in live.line()


# --- what cannot be found out ------------------------------------------------------ #

def _no_git_program(monkeypatch, folder):
    monkeypatch.setenv("PATH", str(folder))


def _no_git_folder(monkeypatch, folder):
    shutil.rmtree(folder / ".git")


def _emptied_git_folder(monkeypatch, folder):
    shutil.rmtree(folder / ".git")
    (folder / ".git").mkdir()


def _worktree_of_a_repository_that_is_gone(monkeypatch, folder):
    shutil.rmtree(folder / ".git")
    (folder / ".git").write_text("gitdir: /nowhere/.git/worktrees/gone\n")


def _hanging_git(monkeypatch, folder):
    program = folder / "bin" / "git"
    program.parent.mkdir()
    program.write_text(f"#!{sys.executable}\nimport time\ntime.sleep(30)\n")
    program.chmod(0o755)
    monkeypatch.setenv("PATH", str(program.parent))
    monkeypatch.setattr(web2md_version, "GIT_SECONDS", 0.5)


@needs_git
@pytest.mark.parametrize("spoil", [
    _no_git_program, _no_git_folder, _emptied_git_folder,
    _worktree_of_a_repository_that_is_gone, _hanging_git])
def test_without_an_answer_from_git_the_commit_is_unknown(monkeypatch, repo, spoil):
    # Another repository around this one must not answer in its place.
    _git(repo.parent, "init", "-q")
    _git(repo.parent, "commit", "-q", "--allow-empty", "-m", "outer")
    spoil(monkeypatch, repo)
    live = at_start(repo)
    assert live.line() == "web2md 7.3, commit unknown, instructions 2026-01-02 03:04"
    assert live.for_clients() == "7.3"


@needs_git
def test_a_repository_with_no_commit_yet_is_unknown(tmp_path):
    folder = _files(tmp_path / "new")
    _git(folder, "init", "-q")
    assert "commit unknown," in at_start(folder).line()


@needs_git
def test_a_folder_that_can_no_longer_be_read_owes_nothing(repo):
    live = at_start(repo)
    before = live.line()
    for spoiled in ("ref: refs/heads/gone\n", "not a commit\n", "\xff"):
        (repo / ".git/HEAD").write_text(spoiled, encoding="latin-1")
        assert live.line() == before
    shutil.rmtree(repo / ".git")
    assert live.line() == before


def test_a_missing_version_or_stamp_is_unknown(tmp_path):
    assert at_start(tmp_path).line() == "web2md unknown, commit unknown, instructions unknown"


@needs_git
def test_asking_git_ignores_where_its_settings_point_and_leaves_the_repository_alone(
        monkeypatch, repo, tmp_path):
    other = _files(tmp_path / "other")
    _git(other, "init", "-q")
    _commit(other, "another history")
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(other))
    index = repo / ".git/index"
    # A file whose times changed and whose text did not is what makes git want
    # to write its index again.
    os.utime(repo / "server.py", (1, 1))
    before = index.read_bytes(), index.stat().st_mtime_ns
    (repo / ".git/index.lock").touch()  # someone else is at work
    live = at_start(repo)
    assert live.commit == commit_on_disk(repo) and not live.changed
    assert (index.read_bytes(), index.stat().st_mtime_ns) == before


# --- where it is shown -------------------------------------------------------------- #

@pytest.fixture
def server(monkeypatch):
    pytest.importorskip("mcp")
    import server as module

    monkeypatch.setattr(module, "_VERSION", web2md_version.Version(
        Path("/nowhere"), "7.3", "a" * 40, True, "2026-01-02 03:04"))
    return module


SERVER_LINE = ("[server] web2md 7.3, commit aaaaaaa with local changes, "
               "instructions 2026-01-02 03:04")


def _call(server, tool, **arguments):
    from mcp.shared.memory import create_connected_server_and_client_session as connect

    async def run():
        async with connect(server.mcp._mcp_server) as client:
            return await client.call_tool(tool, arguments)

    result = asyncio.run(run())
    return result.isError, result.content[0].text


def test_every_result_opens_its_log_with_the_version(server, monkeypatch):
    import article2md
    import reddit2md

    def build(url, **kwargs):
        print("[article2md] a line", file=sys.stderr)
        return "T", "# T"

    monkeypatch.setattr(article2md, "build_markdown", build)
    monkeypatch.setattr(server, "build_markdown", build)
    for tool, arguments in (
        ("article_to_markdown", {"url": "https://news.example.com/a"}),
        ("reddit_to_markdown", {"url": THREAD, "backend": "json"}),
    ):
        is_error, text = _call(server, tool, **arguments)
        assert not is_error
        assert f"## Processing Log\n```\n{SERVER_LINE}\n[article2md] a line\n[outcome] " in text
        assert text.count("[server]") == 1

    def fail(url, **kwargs):
        print("[article2md] a line", file=sys.stderr)
        raise kwargs.pop("error")

    for tool, module, errors in (
        ("article_to_markdown", article2md,
         [article2md.Article2MdError("no", kind="refused"), RuntimeError("no")]),
        ("reddit_to_markdown", server,
         [reddit2md.Reddit2MdError("no", kind="refused"), RuntimeError("no")]),
    ):
        for error in errors:
            monkeypatch.setattr(module, "build_markdown",
                                lambda url, error=error, **kwargs: fail(url, error=error))
            arguments = {"url": THREAD}
            if module is server:
                arguments["backend"] = "json"
            is_error, text = _call(server, tool, **arguments)
            assert is_error
            assert text.endswith(f"Diagnostic log:\n{SERVER_LINE}\n[article2md] a line\n")


def test_a_client_that_connects_is_given_the_project_s_version():
    pytest.importorskip("mcp")
    import server

    options = server.mcp._mcp_server.create_initialization_options()
    assert options.server_name == "web2md"
    assert options.server_version == server._VERSION.for_clients()
    number = re.search(r'^version = "(.+)"', (REPO / "pyproject.toml").read_text(), re.M)[1]
    assert options.server_version.startswith(number)


def test_the_server_s_first_line_names_the_version(server):
    assert server._listening_line() == (
        f"listening on {server._HOST}:{server._PORT}; "
        + SERVER_LINE.removeprefix("[server] ") + "; "
        + server._who_is_answered(server._HOST, server._TOKEN))
