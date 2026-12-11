"""start-web2md.sh: settings come from .env, and each mode runs the right thing.

The script is copied into a temp folder next to stand-in programs (`python`,
`cloudflared`, `caffeinate`, `uname`, `open`) that come first on PATH, so no
server, tunnel or Terminal window is ever started."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "start-web2md.sh"

pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or not Path("/bin/bash").exists(),
    reason="the launcher is a bash script",
)

# Prints its own name and arguments, one bracket each, then the things the
# launcher is supposed to have arranged for it.
REPORT = (
    'printf "%s" "${0##*/}"; for a in "$@"; do printf "[%s]" "$a"; done; echo\n'
    'echo "cwd=$(pwd)"\n'
    'echo "activated=${FAKE_VENV_ACTIVE:-no}"\n'
    'echo "budget=${REDDIT2MD_MAX_RUNTIME:-unset}"\n'
    'echo "token=${WEB2MD_TOKEN:-unset}"\n'
)


def _program(path, body):
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(0o755)


class Sandbox:
    def __init__(self, tmp_path):
        self.root = tmp_path / "project dir"  # a space, on purpose
        self.root.mkdir()
        self.script = self.root / SCRIPT.name
        shutil.copy(SCRIPT, self.script)
        self.script.chmod(0o755)
        (self.root / "server.py").write_text("")

        self.venv = self.root / "venv"
        (self.venv / "bin").mkdir(parents=True)
        (self.venv / "bin" / "activate").write_text(
            f'PATH="{self.venv / "bin"}:$PATH"; export PATH\n'
            'FAKE_VENV_ACTIVE=yes; export FAKE_VENV_ACTIVE\n')
        _program(self.venv / "bin" / "python", REPORT)

        self.bin = tmp_path / "bin"
        self.bin.mkdir()
        self.tmp = tmp_path / "temp dir"  # where the launcher keeps its window files

    def program(self, name, body=REPORT):
        _program(self.bin / name, body)

    def env_file(self, text):
        (self.root / ".env").write_text(text)

    def run(self, *args, command=None, system_tools=False):
        # system_tools lets the real mkdir and chmod through, behind the stand-ins.
        path = f"{self.bin}:/usr/bin:/bin" if system_tools else str(self.bin)
        return subprocess.run(
            [str(command or self.script), *args],
            env={"PATH": path, "HOME": str(self.root), "TMPDIR": f"{self.tmp}/"},
            capture_output=True, text=True, timeout=30,
        )


@pytest.fixture
def box(tmp_path):
    return Sandbox(tmp_path)


def test_missing_env_file_is_explained(box):
    proc = box.run("server")
    assert proc.returncode == 1
    assert proc.stderr.startswith("error: no .env file")
    assert ".env.example" in proc.stderr


def test_server_mode_activates_the_virtualenv_and_passes_settings_on(box):
    box.env_file(f'WEB2MD_VENV="{box.venv}"\nREDDIT2MD_MAX_RUNTIME=180\n')
    proc = box.run("server")
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.splitlines() == [
        "python[server.py]",
        f"cwd={box.root.resolve()}",
        "activated=yes",
        "budget=180",
        "token=unset",
    ]


def test_the_server_gets_the_token_and_the_tunnel_does_not(box):
    # Everything .env sets is passed on to the server. The token is the one
    # thing the tunnel's own process is not given.
    box.env_file(f'WEB2MD_VENV="{box.venv}"\nWEB2MD_TUNNEL=t\n'
                 'WEB2MD_TOKEN=made-up-token-for-this-test\n')
    box.program("cloudflared")
    server_run = box.run("server")
    assert server_run.returncode == 0, server_run.stderr
    assert "token=made-up-token-for-this-test" in server_run.stdout.splitlines()
    tunnel_run = box.run("tunnel")
    assert tunnel_run.returncode == 0, tunnel_run.stderr
    assert tunnel_run.stdout.splitlines()[0] == "cloudflared[tunnel][run][t]"
    assert "token=unset" in tunnel_run.stdout.splitlines()


def test_server_mode_keeps_the_machine_awake_where_it_can(box):
    box.env_file(f'WEB2MD_VENV="{box.venv}"\n')
    # A stand-in caffeinate that says how it was called, then runs the rest.
    box.program("caffeinate", 'echo "caffeinate $1"; shift; exec "$@"\n')
    proc = box.run("server")
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.splitlines()[:2] == ["caffeinate -s", "python[server.py]"]


def test_server_mode_without_a_virtualenv_uses_the_python_on_the_path(box):
    box.env_file("WEB2MD_VENV=\n")
    box.program("python")
    proc = box.run("server")
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.splitlines()[0] == "python[server.py]"
    assert "activated=no" in proc.stdout and "budget=unset" in proc.stdout


def test_server_mode_falls_back_to_python3(box):
    box.env_file("WEB2MD_VENV=\n")
    box.program("python3")
    proc = box.run("server")
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.splitlines()[0] == "python3[server.py]"


def test_a_wrong_virtualenv_folder_is_explained(box):
    box.env_file('WEB2MD_VENV="/no/such/folder"\n')
    proc = box.run("server")
    assert proc.returncode == 1
    assert "no virtualenv there" in proc.stderr


def test_home_can_be_used_in_the_virtualenv_setting(box):
    # $HOME in .env is expanded when the file is read (HOME is the sandbox here).
    box.env_file('WEB2MD_VENV="$HOME/venv"\n')
    proc = box.run("server")
    assert proc.returncode == 0, proc.stderr
    assert "activated=yes" in proc.stdout


def test_tunnel_mode_runs_the_named_tunnel(box):
    box.env_file('WEB2MD_TUNNEL="my tunnel"\n')
    box.program("cloudflared")
    proc = box.run("tunnel")
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.splitlines()[0] == "cloudflared[tunnel][run][my tunnel]"


def test_tunnel_mode_without_a_tunnel_name_is_explained(box):
    box.env_file("WEB2MD_TUNNEL=\n")
    box.program("cloudflared")
    proc = box.run("tunnel")
    assert proc.returncode == 1
    assert "WEB2MD_TUNNEL is empty" in proc.stderr
    assert proc.stdout == ""


def test_an_unknown_argument_is_refused(box):
    box.env_file("WEB2MD_TUNNEL=\n")
    proc = box.run("everything")
    assert proc.returncode == 1
    assert "unknown argument 'everything'" in proc.stderr


# Stands in for macOS's `open`: shows its arguments, then the file it was handed.
OPEN = (
    'for a in "$@"; do printf "[%s]" "$a"; last=$a; done; echo\n'
    'while IFS= read -r line; do printf "%s\\n" "$line"; done < "$last"\n'
)


def test_opening_windows_is_refused_off_macos_with_the_alternative(box):
    box.env_file("WEB2MD_TUNNEL=t\n")
    box.program("uname", "echo Linux\n")
    box.program("open", "echo must-not-run\n")
    proc = box.run(system_tools=True)
    assert proc.returncode == 1
    assert "macOS only" in proc.stderr
    assert f"{box.script.resolve()} server" in proc.stderr
    assert proc.stdout == ""


def test_on_macos_each_piece_gets_a_window_running_this_same_script(box):
    box.env_file(f'WEB2MD_VENV="{box.venv}"\nWEB2MD_TUNNEL="my tunnel"\n')
    box.program("uname", "echo Darwin\n")
    box.program("open", OPEN)
    proc = box.run(system_tools=True)
    assert proc.returncode == 0, proc.stderr

    server_file = box.tmp / "web2md-launcher" / "web2md-server.command"
    tunnel_file = box.tmp / "web2md-launcher" / "web2md-tunnel.command"
    lines = proc.stdout.splitlines()
    assert lines[0] == f"[-a][Terminal][{server_file}]"
    assert lines[1] == "#!/bin/bash"
    assert lines[2].startswith("exec ") and lines[2].endswith(" server")
    assert lines[3] == f"[-a][Terminal][{tunnel_file}]"
    assert lines[5].startswith("exec ") and lines[5].endswith(" tunnel")
    assert lines[6] == (
        "Opened two Terminal windows: one for the server, one for the tunnel.")

    # What Terminal would do next: run each file. They lead back to this script
    # in the right mode, despite the spaces in both folder names.
    box.program("cloudflared")
    ran = box.run(command=server_file)
    assert ran.returncode == 0, ran.stderr
    assert ran.stdout.splitlines()[:3] == [
        "python[server.py]", f"cwd={box.root.resolve()}", "activated=yes"]
    ran = box.run(command=tunnel_file)
    assert ran.returncode == 0, ran.stderr
    assert ran.stdout.splitlines()[0] == "cloudflared[tunnel][run][my tunnel]"


def test_without_a_tunnel_only_the_server_window_opens(box):
    box.env_file("WEB2MD_TUNNEL=\n")
    box.program("uname", "echo Darwin\n")
    box.program("open", OPEN)
    proc = box.run(system_tools=True)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.count("[-a][Terminal]") == 1
    assert "web2md-server.command" in proc.stdout
    assert proc.stdout.splitlines()[-1] == (
        "Opened a Terminal window for the server (no tunnel is set in .env).")


def test_terminal_is_not_driven_by_applescript():
    # "do script" lost the tunnel's command when Terminal had no window open
    # yet. Handing Terminal a file per window does not depend on its state.
    text = SCRIPT.read_text()
    assert "osascript" not in text and "do script" not in text


def test_env_example_lists_every_setting_the_launcher_reads():
    example = (REPO / ".env.example").read_text()
    for name in ("WEB2MD_VENV", "WEB2MD_TUNNEL",
                 "REDDIT2MD_MAX_RUNTIME", "REDDIT2MD_NAV_DELAY"):
        assert name in example
