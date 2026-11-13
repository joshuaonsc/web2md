"""CLI behaviour when reddit2md.py is run as a script (`python reddit2md.py ...`)."""

import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "reddit2md.py"
JSON_URL = "https://www.reddit.com/r/python/comments/abc123/title/.json?limit=500"


def _run(*args):
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True, text=True, timeout=60,
    )


def test_backend_error_reaches_cli_handler(tmp_path):
    # Raised inside reddit2md_playwright (before navigation, so no browser or
    # network is involved): it must come out as `error: ...`, not as an
    # uncaught traceback.
    proc = _run(JSON_URL, "-o", str(tmp_path))
    assert proc.returncode == 1
    assert proc.stderr.startswith("error: ")
    assert "Traceback" not in proc.stderr
    assert "legacy JSON-endpoint" in proc.stderr
    assert list(tmp_path.iterdir()) == []


def test_validation_error_still_clean(tmp_path):
    proc = _run("https://example.com/not-reddit", "-o", str(tmp_path))
    assert proc.returncode == 1
    assert proc.stderr.startswith("error: ")
    assert "Traceback" not in proc.stderr


def test_help_exits_zero():
    proc = _run("--help")
    assert proc.returncode == 0
    assert "--backend" in proc.stdout
