#!/bin/bash
#
# Start the web2md MCP server and, optionally, a Cloudflare tunnel to it.
#
#   ./start-web2md.sh           macOS only: open a Terminal window with the
#                               server in one tab and the tunnel in a second
#   ./start-web2md.sh server    run the server in this terminal
#   ./start-web2md.sh tunnel    run the tunnel in this terminal
#
# Settings that differ from one machine to the next (the virtualenv folder, the
# tunnel's name) come from a file named .env next to this script. Copy
# .env.example to .env and edit the copy; git ignores .env.

set -euo pipefail

src="${BASH_SOURCE[0]}"
case "$src" in
    */*) here="$(cd "${src%/*}" && pwd)" ;;
    *)   here="$(pwd)" ;;
esac
self="$here/${src##*/}"
env_file="$here/.env"

die() {
    echo "error: $*" >&2
    exit 1
}

[[ -f "$env_file" ]] ||
    die "no .env file next to this script. Copy .env.example to .env and edit it."

# Export everything the file sets, so the server sees its settings as well.
set -a
set +u
# shellcheck source=/dev/null
source "$env_file"
set -u
set +a

venv="${WEB2MD_VENV:-}"
tunnel="${WEB2MD_TUNNEL:-}"

if [[ -n "$venv" && ! -f "$venv/bin/activate" ]]; then
    die "WEB2MD_VENV is '$venv', but there is no virtualenv there (no bin/activate)."
fi

case "${1:-}" in
server)
    cd "$here"
    if [[ -n "$venv" ]]; then
        set +u
        # shellcheck source=/dev/null
        source "$venv/bin/activate"
        set -u
    fi
    python=python
    command -v python >/dev/null 2>&1 || python=python3
    # caffeinate (macOS) keeps the machine awake for as long as the server runs.
    if command -v caffeinate >/dev/null 2>&1; then
        exec caffeinate -s "$python" server.py
    fi
    exec "$python" server.py
    ;;
tunnel)
    [[ -n "$tunnel" ]] ||
        die "WEB2MD_TUNNEL is empty in .env, so there is no tunnel to run."
    exec cloudflared tunnel run "$tunnel"
    ;;
"")
    [[ "$(uname)" == "Darwin" ]] ||
        die "opening Terminal tabs works on macOS only. Run '$self server' and '$self tunnel' in two terminals instead."
    # Each tab runs this same script in one of the modes above, so nothing
    # machine-specific has to be written into the AppleScript.
    osascript - "$self" "$tunnel" <<'APPLESCRIPT'
on run argv
    set launcher to quoted form of (item 1 of argv)
    set tunnelName to item 2 of argv
    tell application "Terminal"
        activate
        do script launcher & " server"
        if tunnelName is not "" then
            try
                tell application "System Events" to keystroke "t" using command down
                delay 0.5
                do script launcher & " tunnel" in front window
            on error
                -- Not allowed to send keystrokes: use a second window, not a tab.
                do script launcher & " tunnel"
            end try
        end if
    end tell
end run
APPLESCRIPT
    ;;
*)
    die "unknown argument '$1' (expected 'server', 'tunnel', or nothing)."
    ;;
esac
