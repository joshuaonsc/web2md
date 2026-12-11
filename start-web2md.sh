#!/bin/bash
#
# Start the web2md MCP server and, optionally, a Cloudflare tunnel to it.
#
#   ./start-web2md.sh           macOS only: open two Terminal windows, one
#                               running the server and one the tunnel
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
    # The server's token is the server's business; the tunnel does not get it.
    unset WEB2MD_TOKEN
    exec cloudflared tunnel run "$tunnel"
    ;;
"")
    [[ "$(uname)" == "Darwin" ]] ||
        die "opening Terminal windows works on macOS only. Run '$self server' and '$self tunnel' in two terminals instead."
    # Each window runs this same script in one of the modes above. Terminal is
    # handed one small file per window to open, the way Finder hands it a
    # double-clicked script: it runs each in a new window of its own whether or
    # not it was already running, and nothing needs permission to control it.
    # (Telling Terminal by AppleScript to run the two commands lost the second
    # one when Terminal had no window open yet, and a tab can only be opened by
    # simulating a key press.)
    tmp="${TMPDIR:-/tmp}"
    stubs="${tmp%/}/web2md-launcher"
    mkdir -p "$stubs"
    for mode in server tunnel; do
        if [[ "$mode" == tunnel && -z "$tunnel" ]]; then
            continue
        fi
        stub="$stubs/web2md-$mode.command"
        printf '#!/bin/bash\nexec %q %q\n' "$self" "$mode" >"$stub"
        chmod +x "$stub"
        open -a Terminal "$stub"
    done
    if [[ -n "$tunnel" ]]; then
        echo "Opened two Terminal windows: one for the server, one for the tunnel."
    else
        echo "Opened a Terminal window for the server (no tunnel is set in .env)."
    fi
    ;;
*)
    die "unknown argument '$1' (expected 'server', 'tunnel', or nothing)."
    ;;
esac
