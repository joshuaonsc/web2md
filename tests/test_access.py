"""Who the server answers.

It used to listen on every network interface and answer any caller, so anyone
who learned the address of a tunnel to it could make the machine run scrapes.
Now it listens on this machine only unless told otherwise, and:

  - with WEB2MD_TOKEN set, every request has to carry the token;
  - without one, only requests addressed to this machine by name are answered,
    so a request that arrives through a tunnel under a public name is refused.

That second rule is the MCP SDK's own protection for a server on localhost. It
would also have refused every tunnel request once a token was in use, so with a
token it is switched off and the token decides.

Nothing here opens a network port: the app is called in-process, through
httpx's own bridge to an ASGI app.
"""

import asyncio
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("mcp")

import httpx  # noqa: E402  (the MCP package depends on it)
from mcp.server.fastmcp import FastMCP  # noqa: E402

import server  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
TOKEN = "k3" * 16  # 32 characters, made up for these tests
LOCAL = "http://127.0.0.1:3000"
INITIALIZE = {
    "jsonrpc": "2.0", "id": 1, "method": "initialize",
    "params": {"protocolVersion": "2025-03-26", "capabilities": {},
               "clientInfo": {"name": "test", "version": "0"}},
}
MCP_HEADERS = {"Accept": "application/json, text/event-stream",
               "Content-Type": "application/json"}


# --- the token check by itself ------------------------------------------------ #

class Inner:
    """Stands behind the check and notes whether a request got through."""

    def __init__(self):
        self.reached = []

    async def __call__(self, scope, receive, send):
        self.reached.append(scope["type"])
        if scope["type"] != "http":
            return
        await send({"type": "http.response.start", "status": 200,
                    "headers": [(b"content-type", b"text/plain")]})
        await send({"type": "http.response.body", "body": b"reached"})


def call(app, method, path, **kwargs):
    """One request to an ASGI app, with nothing in between."""
    async def run():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url=LOCAL) as client:
            return await client.request(method, path, **kwargs)

    return asyncio.run(run())


def ask(headers=None, path="/mcp"):
    inner = Inner()
    reply = call(server._RequireToken(inner, TOKEN), "GET", path, headers=headers or {})
    return reply, inner


def test_a_request_without_the_token_is_refused_and_goes_no_further():
    reply, inner = ask()
    assert reply.status_code == 401
    assert reply.headers["www-authenticate"] == "Bearer"
    assert inner.reached == []


def test_the_refusal_does_not_give_the_token_away():
    reply, _ = ask({"Authorization": "Bearer guess"})
    assert TOKEN not in reply.text and TOKEN not in str(reply.headers)


@pytest.mark.parametrize("headers", [
    {"Authorization": f"Bearer {TOKEN}"},
    {"Authorization": f"bearer {TOKEN}"},
    {"Authorization": f"Bearer   {TOKEN}  "},
    {"Authorization": TOKEN},
    {"X-API-Key": TOKEN},
    {"X-Auth-Token": TOKEN},
])
def test_the_token_is_accepted_in_the_headers_clients_offer_for_one(headers):
    reply, inner = ask(headers)
    assert reply.status_code == 200 and reply.text == "reached"
    assert inner.reached == ["http"]


@pytest.mark.parametrize("headers", [
    {"Authorization": f"Bearer {TOKEN}x"},
    {"Authorization": f"Bearer {TOKEN[:-1]}"},
    {"Authorization": f"Basic {TOKEN}"},
    {"Authorization": "Bearer"},
    {"Authorization": ""},
    {"X-API-Key": TOKEN.upper()},
    {"Cookie": f"token={TOKEN}"},
    {"X-Token": TOKEN},
])
def test_anything_else_is_refused(headers):
    reply, inner = ask(headers)
    assert reply.status_code == 401 and inner.reached == []


def test_a_token_in_the_address_is_not_accepted():
    # An address ends up in logs and histories; a header does not.
    reply, inner = ask(path=f"/mcp?token={TOKEN}")
    assert reply.status_code == 401 and inner.reached == []


@pytest.mark.parametrize("path", ["/", "/mcp", "/mcp/", "/anything/else",
                                  "/.well-known/oauth-protected-resource"])
def test_every_path_is_behind_the_check(path):
    assert ask(path=path)[0].status_code == 401
    assert ask({"Authorization": f"Bearer {TOKEN}"}, path=path)[0].status_code == 200


def test_the_apps_own_start_and_stop_messages_pass_through():
    inner = Inner()

    async def run():
        await server._RequireToken(inner, TOKEN)({"type": "lifespan"}, None, None)

    asyncio.run(run())
    assert inner.reached == ["lifespan"]


# --- the settings --------------------------------------------------------------- #

def test_by_default_the_server_listens_on_this_machine_only_with_no_token():
    assert server._read_settings({}) == ("127.0.0.1", 3000, "")


def test_host_port_and_token_come_from_the_environment():
    env = {"WEB2MD_HOST": " 0.0.0.0 ", "WEB2MD_PORT": "3100", "WEB2MD_TOKEN": f" {TOKEN}\n"}
    assert server._read_settings(env) == ("0.0.0.0", 3100, TOKEN)


def test_empty_settings_mean_the_defaults():
    env = {"WEB2MD_HOST": "", "WEB2MD_PORT": " ", "WEB2MD_TOKEN": ""}
    assert server._read_settings(env) == ("127.0.0.1", 3000, "")


def test_a_short_token_is_refused_without_repeating_it():
    with pytest.raises(server.SettingsError) as refused:
        server._read_settings({"WEB2MD_TOKEN": "hunter2"})
    assert "7 characters" in str(refused.value) and "at least 16" in str(refused.value)
    assert "hunter2" not in str(refused.value)


@pytest.mark.parametrize("port", ["http", "0", "70000", "-1", "30 00"])
def test_a_port_that_is_not_a_port_is_refused(port):
    with pytest.raises(server.SettingsError):
        server._read_settings({"WEB2MD_PORT": port})


def test_the_server_does_not_start_on_a_setting_it_refuses():
    proc = subprocess.run(
        [sys.executable, "-c", "import server"], cwd=REPO, capture_output=True, text=True,
        env={"PATH": "/usr/bin:/bin", "WEB2MD_TOKEN": "hunter2"}, timeout=120)
    assert proc.returncode == 1
    assert proc.stderr.strip().startswith("error: WEB2MD_TOKEN is 7 characters long")
    assert "hunter2" not in proc.stderr


def test_what_the_server_starts_does_not_inherit_the_token():
    # The browser and the article worker are started this way, after the import.
    child = "import os; print('WEB2MD_TOKEN' in os.environ)"
    proc = subprocess.run(
        [sys.executable, "-c", (
            "import subprocess, sys, server\n"
            "print(server._TOKEN == sys.argv[1], flush=True)\n"
            "subprocess.run([sys.executable, '-c', sys.argv[2]])\n"
        ), TOKEN, child], cwd=REPO, capture_output=True, text=True,
        env={"PATH": "/usr/bin:/bin", "WEB2MD_TOKEN": TOKEN}, timeout=120)
    assert proc.stdout.split() == ["True", "False"], proc.stderr


@pytest.mark.parametrize("host, token, said", [
    ("127.0.0.1", TOKEN, "a token is set: only callers that present it are answered"),
    ("0.0.0.0", TOKEN, "a token is set: only callers that present it are answered"),
    ("127.0.0.1", "", "no token is set: only callers on this machine are answered "
                      "(set WEB2MD_TOKEN to use it through a tunnel)"),
    ("0.0.0.0", "", "NO TOKEN IS SET and the server is not limited to this machine: "
                    "anyone who can reach it is answered"),
])
def test_the_window_says_who_is_answered(host, token, said):
    assert server._who_is_answered(host, token) == said
    assert TOKEN not in said


def test_the_app_is_wrapped_only_when_there_is_a_token():
    assert isinstance(server.build_app(TOKEN), server._RequireToken)
    assert not isinstance(server.build_app(""), server._RequireToken)


def test_the_example_settings_name_the_three_and_ship_no_token():
    example = (REPO / ".env.example").read_text()
    for name in ("WEB2MD_TOKEN", "WEB2MD_HOST", "WEB2MD_PORT"):
        assert name in example
    assert "\nWEB2MD_TOKEN=\n" in example


# --- the token and the SDK's own check, together -------------------------------- #

def initialize(host, token, **headers):
    """Send an MCP "initialize" to a fresh server put together the way
    server.py puts its own together; returns the HTTP status."""
    fresh = FastMCP("test", host=host,
                    transport_security=server._transport_security(token))
    inner = fresh.streamable_http_app()
    app = server._RequireToken(inner, token) if token else inner

    async def run():
        # The MCP transport only works while its app is "started".
        async with inner.router.lifespan_context(inner):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url=LOCAL) as client:
                reply = await client.post(
                    "/mcp", json=INITIALIZE, headers={**MCP_HEADERS, **headers})
                return reply.status_code

    return asyncio.run(run())


def test_without_a_token_a_caller_on_this_machine_is_answered():
    assert initialize("127.0.0.1", "") == 200


def test_without_a_token_a_request_under_a_public_name_is_refused():
    # What a tunnel delivers: the request names the tunnel's public host.
    assert initialize("127.0.0.1", "", Host="public.example") == 421


def test_with_a_token_the_same_request_is_answered():
    assert initialize("127.0.0.1", TOKEN, Host="public.example",
                      Authorization=f"Bearer {TOKEN}") == 200


def test_with_a_token_even_a_caller_on_this_machine_has_to_present_it():
    assert initialize("127.0.0.1", TOKEN) == 401


def test_listening_everywhere_without_a_token_answers_anyone_as_it_used_to():
    # Still possible, by asking for it: WEB2MD_HOST=0.0.0.0 and no token.
    assert initialize("0.0.0.0", "", Host="public.example") == 200
