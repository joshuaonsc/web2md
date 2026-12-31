"""Fetch one article from archive.is or a supported publisher.

Usage: python article2md.py URL [-o DIR] [--vault SOURCE] [--snapshot COPY]
"""

import argparse
import atexit
import contextvars
import ipaddress
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, unquote, urljoin, urlsplit, urlunsplit

import requests
from urllib3.exceptions import ReadTimeoutError
import article2md_limits as _limits
from web2md_outcomes import ReportedError, kind_of_http_status

# server.py offers `article_to_markdown` to clients only while this is True, so
# a tool that cannot work yet never appears in anyone's tool list.
IMPLEMENTED = True
DEFAULT_VAULT = "archive.is"
SUPPORTED_VAULTS = (
    DEFAULT_VAULT, "ft_app", "wsj_referrer", "wapo_crawler", "nyt_bpc",
)
DEFAULT_SNAPSHOT = "newest"
_MAX_SNAPSHOTS = 3

_ARCHIVE_ROOT = "https://archive.is/"
_ARCHIVE_HOSTS = {"archive.is", "archive.ph", "archive.today"}
_WAPO_HOSTS = {"washingtonpost.com", "www.washingtonpost.com"}
_WAPO_HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)",
    "Referer": "https://www.google.com/",
    "X-Forwarded-For": "66.249.66.1",
    "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5",
}
_FT_HOSTS = {"ft.com", "www.ft.com"}
_FT_TRACKING_PREFIXES = ("syn-", "utm_")
_FT_TRACKING_NAMES = {"fbclid", "gclid", "campaign_id", "ad_id"}
_WSJ_HOSTS = {"wsj.com", "www.wsj.com"}
_WSJ_REFERRER = "https://www.drudgereport.com/"
_NYT_HOSTS = {"nytimes.com", "www.nytimes.com"}
_REDIRECT_CODES = {301, 302, 303, 307, 308}
_MAX_REDIRECTS = _limits.MAX_REDIRECTS
_MAX_FETCH_SECONDS = _limits.MAX_FETCH_SECONDS
_CONNECT_TIMEOUT_SECONDS = _limits.CONNECT_TIMEOUT_SECONDS
_READ_TIMEOUT_SECONDS = _limits.READ_TIMEOUT_SECONDS
_READ_CHUNK_BYTES = _limits.READ_CHUNK_BYTES
_LOCK_WAIT_SECONDS = _limits.LOCK_WAIT_SECONDS
_MAX_EXTRACTION_SECONDS = _limits.MAX_EXTRACTION_SECONDS
_MAX_RESPONSE_BYTES = _limits.MAX_ARCHIVE_HTML_BYTES
_MAX_BODY_CHARS = _limits.MAX_BODY_CHARS
_MAX_TOOL_RESULT_CHARS = _limits.MAX_TOOL_RESULT_CHARS
_ARTICLE_LOCK = threading.Lock()
# The calls waiting for that lock, in the order they came.
_WAITING_CALLS = []
_WAITING_LOCK = threading.Lock()
_CANCEL_EVENT = contextvars.ContextVar("article2md_cancel_event", default=None)
_EXTRACTOR_LOCK = threading.Lock()
_ACTIVE_EXTRACTORS = set()
_CALLS_LOCK = threading.Lock()
_ACTIVE_CALLS = set()


class Article2MdError(ReportedError):
    """Raised for any failure the caller should be told about in plain words
    (bad URL, page unreachable, no article text found).

    The command line prints it as `error: ...`; the MCP tool returns it as
    `FAILED: ...`, with its `kind` (web2md_outcomes.py) on the line below.
    """


_GLOBAL_UNICAST_V6 = ipaddress.ip_network("2000::/3")
_PLAIN_IPV4_RE = re.compile(r"(?:(?:0|[1-9][0-9]{0,2})\.){3}(?:0|[1-9][0-9]{0,2})")


def _resolve(host):
    """The addresses `host` points to right now."""
    return {info[4][0].split("%")[0] for info in socket.getaddrinfo(host, None)}


def _is_public(address):
    """True for an address on the open internet: not this machine, not its
    local network, not a reserved range."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    if ip.version == 6 and (
        ip not in _GLOBAL_UNICAST_V6 or ip.sixtofour or ip.ipv4_mapped
    ):
        # Ordinary global addresses only. The other IPv6 ranges are reserved or
        # wrap an IPv4 address, which would have to be judged in its own right.
        return False
    return ip.is_global


def _plain_host(host):
    """`host` in plain ASCII (an international name in its xn-- form), or None
    if it is not a well-formed host name.

    Normalising first means look-alike spellings (full-width digits, other
    kinds of dot) are judged as what a browser would turn them into.
    """
    if ":" in host:  # an IPv6 literal; urlsplit has already removed the brackets
        return host
    try:
        plain = host.encode("idna").decode("ascii").lower()
    except UnicodeError:
        return None
    return plain if re.fullmatch(r"[a-z0-9._-]+", plain) else None


def _reads_as_a_number(host):
    """True when a URL parser would take `host` for a numeric IPv4 address."""
    last = host.rstrip(".").rsplit(".", 1)[-1]
    return last.isdigit() or re.fullmatch(r"0x[0-9a-f]*", last) is not None


def validate_url(url, allow_local=False):
    """Accept only an http(s) address on the public internet.

    The MCP server answers anyone who has its URL, and this tool hands back the
    text of whatever page it is pointed at. Without this check it could be
    aimed at this machine or at devices on its network (a router's admin page,
    another service on localhost) and used to read them from outside.

    This looks at where the name points before the fetch. It cannot see where a
    redirect leads afterwards, so a fetch that follows redirects has to put
    every hop through this function as well (with a browser: every request it
    makes). `allow_local=True` skips the address check, for trying the module
    against a page served from this machine; server.py never passes it.
    """
    try:
        parts = urlsplit((url or "").strip())
        scheme, host = parts.scheme, parts.hostname
        has_login = bool(parts.username or parts.password)
    except ValueError:  # e.g. a malformed [IPv6] host
        scheme, host, has_login = "", None, False
    host = _plain_host(host) if host else None
    if scheme not in ("http", "https") or not host or has_login:
        raise Article2MdError(
            f"{url!r} is not a valid article URL.\n"
            f"expected shape: https://<site>/<path>",
            kind="bad_request",
        )
    if allow_local:
        return

    if ":" in host:
        addresses = {host}
    elif _reads_as_a_number(host):
        # Browsers and HTTP libraries also accept octal, hex and shortened
        # spellings -- "0177.0.0.1", "0x7f.1" and "2130706433" are all
        # 127.0.0.1 to them -- and the system lookup does not always read those
        # the same way (macOS takes "0177.0.0.1" for the public 177.0.0.1).
        # Only the plain a.b.c.d form is judged; every other spelling is refused.
        if not _PLAIN_IPV4_RE.fullmatch(host):
            raise Article2MdError(
                f"refusing {host!r}: a numeric address has to be written in "
                f"the plain a.b.c.d form",
                kind="bad_request",
            )
        addresses = {host}
    else:
        try:
            addresses = _resolve(host)
        except (OSError, UnicodeError) as e:
            raise Article2MdError(f"cannot look up {host!r}: {e}", kind="unreachable") from e
    if not addresses or not all(_is_public(a) for a in addresses):
        raise Article2MdError(
            f"refusing {host!r}: it does not point to a public internet address",
            kind="bad_request",
        )


def _normalise_vault(vault):
    """Return the provider name or raise a user-facing unsupported-vault error."""
    if vault is None:
        name = DEFAULT_VAULT
    elif isinstance(vault, str):
        name = vault.strip().lower() or DEFAULT_VAULT
    else:
        name = ""
    if name not in SUPPORTED_VAULTS:
        choices = ", ".join(SUPPORTED_VAULTS)
        raise Article2MdError(
            f"unsupported vault {vault!r}; currently supported: {choices}",
            kind="bad_request",
        )
    return name


def _without_ft_tracking(url):
    """Remove tracking fields left in a validated FT address by the caller."""
    parts = urlsplit(url)
    if parts.hostname not in _FT_HOSTS or not parts.query:
        return url, []

    # Decode only for comparison. Re-encoding the other fields can change the
    # address the archive has on file, even when their values mean the same.
    kept, removed = [], []
    for field in parts.query.split("&"):
        raw_name = field.partition("=")[0]
        name = unquote(raw_name).lower()
        if name.startswith(_FT_TRACKING_PREFIXES) or name in _FT_TRACKING_NAMES:
            removed.append(raw_name)
        elif field:
            kept.append(field)
    if not removed:
        return url, []

    address, marker, fragment = url.partition("#")
    query = "?" + "&".join(kept) if kept else ""
    return address.partition("?")[0] + query + marker + fragment, removed


def _validate_snapshot(snapshot, vault):
    if snapshot == DEFAULT_SNAPSHOT:
        return
    if vault != DEFAULT_VAULT:
        raise Article2MdError(
            "snapshot selection is only available for archive.is", kind="bad_request"
        )
    if snapshot == "latest_readable":
        return
    if isinstance(snapshot, str) and re.fullmatch(r"[0-9]{14}", snapshot):
        try:
            datetime.strptime(snapshot, "%Y%m%d%H%M%S")
            return
        except ValueError:
            pass
    raise Article2MdError(
        "snapshot must be newest, latest_readable or an exact UTC date and time "
        "in YYYYMMDDhhmmss format",
        kind="bad_request",
    )


def _archive_lookup_url(url, snapshot=DEFAULT_SNAPSHOT):
    """Build archive.is's lookup path without losing the article query string."""
    selector = DEFAULT_SNAPSHOT if snapshot == "latest_readable" else snapshot
    return _ARCHIVE_ROOT + selector + "/" + quote(url, safe=":/%")


def _validate_archive_address(url):
    """Validate a request or redirect to the selected archive service."""
    try:
        parts = urlsplit(url)
    except ValueError as exc:
        raise Article2MdError(
            "archive.is returned an invalid redirect address", kind="unreadable"
        ) from exc
    if parts.scheme != "https" or parts.netloc.lower() not in _ARCHIVE_HOSTS:
        raise Article2MdError(
            "archive.is redirected to an address outside its supported domains",
            kind="unreadable",
        )
    validate_url(url)


def _broken_read_kind(error):
    """The kind of failure when a page stopped coming while it was being read.

    requests reports a page that goes quiet half way as a broken connection.
    """
    cause = error.args[0] if error.args else None
    return "timeout" if isinstance(cause, ReadTimeoutError) else "unreachable"


def _read_response_body(response, deadline, cancel_event=None, *, source="archive.is"):
    """Read a bounded HTML response, stopping if the overall fetch budget expires."""
    content_length = response.headers.get("Content-Length", "")
    try:
        if content_length and int(content_length) > _MAX_RESPONSE_BYTES:
            raise Article2MdError(
                f"{source} returned a page that is too large to read", kind="unreadable"
            )
    except ValueError:
        pass

    chunks = []
    size = 0
    for chunk in response.iter_content(chunk_size=_READ_CHUNK_BYTES):
        _check_cancelled(cancel_event)
        if time.monotonic() >= deadline:
            raise Article2MdError(f"timed out while reading the {source} page", kind="timeout")
        size += len(chunk)
        if size > _MAX_RESPONSE_BYTES:
            raise Article2MdError(
                f"{source} returned a page that is too large to read", kind="unreadable"
            )
        chunks.append(chunk)
    body = b"".join(chunks)
    if not body:
        raise Article2MdError(f"{source} returned an empty HTTP 200 response", kind="unreadable")
    return body


def _request_host(url):
    try:
        return (urlsplit(url).hostname or "unknown host").lower()
    except ValueError:
        return "unknown host"


def _request_log(url, status):
    print(
        f"[article2md] archive request host={_request_host(url)} status={status}",
        file=sys.stderr,
        flush=True,
    )


def _fetch_archive_html(url, cancel_event=None, *, address=None, deadline=None):
    """Fetch one archive.is copy, validating every redirect within the call budget."""
    current = address or _archive_lookup_url(url)
    if deadline is None:
        deadline = time.monotonic() + _MAX_FETCH_SECONDS
    headers = {
        "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5",
        "User-Agent": "web2md article reader",
    }

    for redirect_count in range(_MAX_REDIRECTS + 1):
        _check_cancelled(cancel_event)
        _validate_archive_address(current)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise Article2MdError("timed out while contacting archive.is", kind="timeout")

        try:
            response = requests.get(
                current,
                headers=headers,
                timeout=(
                    min(_CONNECT_TIMEOUT_SECONDS, remaining),
                    min(_READ_TIMEOUT_SECONDS, remaining),
                ),
                allow_redirects=False,
                stream=True,
            )
        except requests.Timeout as e:
            _check_cancelled(cancel_event)
            _request_log(current, "timeout")
            raise Article2MdError("timed out while contacting archive.is", kind="timeout") from e
        except requests.RequestException as e:
            _check_cancelled(cancel_event)
            _request_log(current, "connection error")
            raise Article2MdError("could not contact archive.is", kind="unreachable") from e

        try:
            _check_cancelled(cancel_event)
            _request_log(current, response.status_code)
            if response.status_code in _REDIRECT_CODES:
                location = response.headers.get("Location")
                if not location:
                    raise Article2MdError(
                        f"archive.is returned HTTP {response.status_code} without a redirect destination",
                        kind="unreadable",
                    )
                if redirect_count == _MAX_REDIRECTS:
                    raise Article2MdError("archive.is redirected too many times", kind="unreadable")
                try:
                    current = urljoin(current, location)
                except ValueError as exc:
                    raise Article2MdError(
                        "archive.is returned an invalid redirect address", kind="unreadable"
                    ) from exc
                _validate_archive_address(current)
                continue

            if response.status_code != 200:
                raise Article2MdError(
                    f"archive.is returned HTTP {response.status_code}",
                    kind=kind_of_http_status(response.status_code),
                )
            response_content_type = response.headers.get("Content-Type", "")
            content_type = response_content_type.lower()
            if content_type and "html" not in content_type:
                raise Article2MdError(
                    "archive.is did not return an HTML article page", kind="unreadable"
                )
            try:
                html = _read_response_body(response, deadline, cancel_event)
            except requests.Timeout as e:
                raise Article2MdError(
                    "timed out while reading the archive.is page", kind="timeout"
                ) from e
            except requests.RequestException as e:
                raise Article2MdError(
                    "could not read the archive.is page", kind=_broken_read_kind(e)
                ) from e
            _check_cancelled(cancel_event)
            return html, current, deadline, response_content_type
        finally:
            response.close()

    raise Article2MdError("archive.is could not resolve the article", kind="unreadable")


def _check_cancelled(cancel_event):
    if cancel_event is not None and cancel_event.is_set():
        raise Article2MdError("article retrieval was cancelled", kind="busy")


def _acquire_article_lock(cancel_event):
    """Wait in line for the article lock. False when the wait runs out.

    A lock wakes the threads waiting for it in no set order, so each call takes
    a place in line and only the first in line tries the lock. A call that is
    cancelled or has waited long enough gives its place up on the way out.
    """
    place = object()
    deadline = time.monotonic() + _LOCK_WAIT_SECONDS
    with _WAITING_LOCK:
        _WAITING_CALLS.append(place)
    try:
        while True:
            _check_cancelled(cancel_event)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            pause = min(0.1, remaining)
            with _WAITING_LOCK:
                first = _WAITING_CALLS[0] is place
            if first:
                if _ARTICLE_LOCK.acquire(timeout=pause):
                    return True
            elif cancel_event is None:
                time.sleep(pause)
            else:
                cancel_event.wait(pause)
    finally:
        with _WAITING_LOCK:
            _WAITING_CALLS.remove(place)


def _terminate_extractor(process):
    if process.poll() is not None:
        return
    try:
        process.terminate()
    except OSError:
        return
    try:
        process.wait(timeout=1)
    except subprocess.TimeoutExpired:
        try:
            process.kill()
            process.wait(timeout=1)
        except OSError:
            pass


def _stop_active_extractors():
    with _CALLS_LOCK:
        events = list(_ACTIVE_CALLS)
    for event in events:
        event.set()
    with _EXTRACTOR_LOCK:
        processes = list(_ACTIVE_EXTRACTORS)
    for process in processes:
        _terminate_extractor(process)


def stop_active_extractors():
    """Cancel active article calls and stop their extractor children."""
    _stop_active_extractors()


atexit.register(stop_active_extractors)


def _run_worker(filename, request, html, seconds, stage, cancel_event):
    """Bound both rendering and extraction, including startup and shutdown.

    `stage` names the work that stopped in each failure reason and log
    line. The same function runs the extractor and the FT browser.
    """
    _check_cancelled(cancel_event)
    header = json.dumps(request).encode("utf-8") + b"\n"
    extractor = Path(__file__).with_name(filename)
    began = time.monotonic()
    process = None
    with tempfile.TemporaryFile() as input_file, tempfile.TemporaryFile() as output_file, tempfile.TemporaryFile() as error_file:
        input_file.write(header)
        input_file.write(html)
        input_file.seek(0)
        try:
            process = subprocess.Popen(
                [sys.executable, str(extractor)],
                stdin=input_file,
                stdout=output_file,
                stderr=error_file,
                close_fds=True,
            )
        except OSError as e:
            raise Article2MdError(f"could not start {stage}", kind="internal") from e

        with _EXTRACTOR_LOCK:
            _ACTIVE_EXTRACTORS.add(process)
        try:
            while process.poll() is None:
                _check_cancelled(cancel_event)
                remaining = seconds - (time.monotonic() - began)
                if remaining <= 0:
                    raise Article2MdError(
                        f"{stage} exceeded its {seconds}-second time budget",
                        kind="timeout",
                    )
                wait_for = min(0.1, remaining)
                if cancel_event is None:
                    time.sleep(wait_for)
                else:
                    cancel_event.wait(wait_for)
            _check_cancelled(cancel_event)
            output_file.seek(0)
            output = output_file.read(_MAX_RESPONSE_BYTES * 2 + 1_000_000)
            error_file.seek(0)
            stderr_text = error_file.read(100_000).decode("utf-8", errors="replace")
            if process.returncode != 0:
                _log_worker_output(stderr_text, stage)
                raise Article2MdError(
                    f"{stage} stopped without a result (exit {process.returncode})",
                    kind="internal",
                )
            try:
                result = json.loads(output.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as e:
                _log_worker_output(stderr_text, stage)
                raise Article2MdError(f"{stage} returned an invalid result", kind="internal") from e
            if not isinstance(result, dict):
                raise Article2MdError(f"{stage} returned an invalid result", kind="internal")
            _log_worker_output(result.get("stderr", ""), stage)
            if result.get("stdout_chars"):
                print(
                    f"[article2md] suppressed {result['stdout_chars']} extractor stdout characters",
                    file=sys.stderr,
                    flush=True,
                )
        finally:
            if process.poll() is None:
                _terminate_extractor(process)
            with _EXTRACTOR_LOCK:
                _ACTIVE_EXTRACTORS.discard(process)

    return result


def _extract_content(
    html, source_url, requested_url, cancel_event=None, *, content_type=None,
    ft_metadata=None, inspect_snapshot=False, wsj_direct=False, wapo_direct=False,
    nyt_direct=False,
):
    """Convert one archive page or a verified FT article fragment to Markdown."""
    request = {
        "archived_url": source_url, "requested_url": requested_url,
        "html_length": len(html), "content_type": content_type,
    }
    if ft_metadata is not None:
        request["ft_metadata"] = ft_metadata
    if inspect_snapshot:
        request["inspect_snapshot"] = True
    if wsj_direct:
        request["wsj_direct"] = True
    if wapo_direct:
        request["wapo_direct"] = True
    if nyt_direct:
        request["nyt_direct"] = True
    result = _run_worker(
        "article2md_extract.py", request, html, _MAX_EXTRACTION_SECONDS,
        "article extraction", cancel_event,
    )
    status = result.get("status")
    if status == "unverified_copy":
        raise Article2MdError(
            "could not verify the archive copy's date and original article address",
            kind="unreadable",
        )
    if inspect_snapshot and result.get("snapshot") and status in {"human_check", "error_page"}:
        # Only a verified saved failure can have a usable predecessor.
        return result
    if status == "missing":
        raise Article2MdError(
            "article extraction is unavailable; install dependencies from requirements.txt",
            kind="internal",
        )
    if status in {"human_check", "error_page", "parser_error"}:
        if status == "parser_error":
            print(
                f"[article2md] extraction failed: {result.get('error_type', 'unknown')}",
                file=sys.stderr,
                flush=True,
            )
        reason = result.get("error", "archive response was not an article copy")
        raise Article2MdError(reason, kind=_page_failure_kind(status, reason))
    if status != "ok":
        raise Article2MdError("article extraction returned an invalid result", kind="internal")
    return result


def _page_failure_kind(status, reason):
    """The kind of failure when the page that came back holds no article.

    A check or a block page that the source itself answered with means it is
    declining this machine. The same page inside a saved copy is what the
    archive was shown when it made the copy, and says nothing about this call.
    """
    if "the copy saved in archive.is holds" in reason:
        return "unreadable"
    if status == "human_check" or "access was blocked" in reason:
        return "refused"
    return "unreadable"


def _extraction_notes(result):
    """The extractor's lines for the Retrieval Notes, or none if malformed.

    They name the captioned pictures the text left out.
    """
    notes = result.get("notes")
    if isinstance(notes, list) and all(isinstance(note, str) for note in notes):
        return notes
    return []


def _once_each(notes):
    """Each different note once, in the order given, with a count where one repeats.

    The FT page script writes one identical line for each picture it has no
    address for.
    """
    counts = {}
    for note in notes:
        counts[note] = counts.get(note, 0) + 1
    return [
        note if count == 1 else f"{note} This happened {count} times."
        for note, count in counts.items()
    ]


def _log_worker_output(stderr_text, stage):
    lines = stderr_text.splitlines()
    if not lines:
        return
    print(
        f"[article2md] {stage} emitted {len(lines)} stderr lines",
        file=sys.stderr,
        flush=True,
    )
    # FastMCP captures stderr into the result log. Send raw diagnostics to the
    # server window instead so tracebacks and local paths never reach clients.
    detail_stream = getattr(sys.stderr, "_real", sys.stderr)
    for line in lines[:50]:
        print(
            f"[article2md] {stage}: {line[:500]}",
            file=detail_stream,
            flush=True,
        )


def _truncate_body_at_boundary(body, limit):
    """Cut Markdown on a paragraph or line boundary and close an open fence."""
    if len(body) <= limit:
        return body
    boundary = body.rfind("\n\n", 0, limit + 1)
    if boundary < 0:
        boundary = body.rfind("\n", 0, limit + 1)
    if boundary < 0:
        boundary = limit
    truncated = body[:boundary].rstrip()

    open_fence = None
    for line in truncated.splitlines():
        match = re.match(r"^\s{0,3}(`{3,}|~{3,})", line)
        if not match:
            continue
        fence = match.group(1)
        if open_fence is None:
            open_fence = (fence[0], len(fence))
        elif fence[0] == open_fence[0] and len(fence) >= open_fence[1]:
            open_fence = None
    if open_fence:
        truncated += "\n\n" + open_fence[0] * open_fence[1]
    return truncated


_FT_ARTICLE = re.compile(
    r"/content/([0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12})/?"
)


def _ft_app_url(url):
    """Only the UUID from the submitted URL reaches the app browser."""
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        parts = None
    if (parts and parts.scheme in {"http", "https"}
            and parts.netloc.lower() in _FT_HOSTS | {"app.ft.com"}
            and not any(ord(c) < 32 for c in url)):
        match = _FT_ARTICLE.fullmatch(parts.path)
        if match:
            return "https://app.ft.com/content/" + match[1].lower()
    raise Article2MdError(
        "ft_app requires a Financial Times article at /content/<UUID> "
        "on ft.com, www.ft.com or app.ft.com",
        kind="bad_request",
    )


def _wsj_url(url):
    """Accept a direct WSJ article address, excluding credentials and ports."""
    try:
        parts = urlsplit(url.strip())
    except (AttributeError, ValueError):
        parts = None
    if (parts and parts.scheme in {"http", "https"}
            and parts.netloc.lower() in _WSJ_HOSTS
            and re.fullmatch(r"/[A-Za-z0-9._~%-]+(?:/[A-Za-z0-9._~%-]+)+/?", parts.path)
            and not any(ord(c) < 32 for c in url)):
        return urlunsplit(("https", parts.netloc.lower(), parts.path, parts.query, ""))
    raise Article2MdError(
        "wsj_referrer requires an article URL on wsj.com or www.wsj.com",
        kind="bad_request",
    )


# Chrome uses the ordinary network and profile here. Restrict what an MCP
# caller can open more narrowly than in the isolated browser. In particular,
# reject paths with encoded separators, traversal, or arbitrary WSJ endpoints.
_WSJ_CHROME_PATH = re.compile(
    r"(?:/[a-zA-Z0-9_-]+)+/[a-zA-Z0-9_-]+-(?:[a-fA-F0-9]{8}|[0-9]{10,16})/?"
)
_WSJ_CHROME_QUERY = re.compile(
    r"[a-zA-Z0-9._~-]+=[a-zA-Z0-9._~-]*(?:&[a-zA-Z0-9._~-]+=[a-zA-Z0-9._~-]*)*"
)


def _wsj_chrome_url(url):
    parts = urlsplit(_wsj_url(url))
    address = urlunsplit(("https", "www.wsj.com", parts.path, parts.query, ""))
    if (len(address) > 2048 or not _WSJ_CHROME_PATH.fullmatch(parts.path)
            or (parts.query and not _WSJ_CHROME_QUERY.fullmatch(parts.query))):
        raise Article2MdError(
            "Regular Chrome requires a direct WSJ article link ending in its article ID",
            kind="bad_request",
        )
    return address


_NYT_ARTICLE = re.compile(
    r"/20[0-9]{2}/(?:0[1-9]|1[0-2])/(?:0[1-9]|[12][0-9]|3[01])/"
    r"(?:[A-Za-z0-9._~%-]+/)*[A-Za-z0-9._~%-]+\.html"
)


def _nyt_url(url):
    """Accept a dated NYT article URL and normalize it to HTTPS/www."""
    try:
        parts = urlsplit(url.strip())
    except (AttributeError, ValueError):
        parts = None
    valid_path = bool(parts and _NYT_ARTICLE.fullmatch(parts.path))
    if valid_path:
        segments = parts.path.strip("/").split("/")
        valid_path = all(
            decoded not in {".", ".."}
            and not any(char in decoded for char in "/\\%")
            and not any(ord(char) < 32 or ord(char) == 127 for char in decoded)
            for decoded in (unquote(segment) for segment in segments)
        )
    if (parts and parts.scheme in {"http", "https"}
            and parts.netloc.lower() in _NYT_HOSTS and valid_path
            and not re.search(r"%(?![0-9a-fA-F]{2})", parts.path)
            and not any(ord(char) < 32 or ord(char) == 127 for char in url)):
        return urlunsplit(("https", "www.nytimes.com", parts.path, parts.query, ""))
    raise Article2MdError(
        "nyt_bpc requires a dated article URL on nytimes.com or www.nytimes.com",
        kind="bad_request",
    )


def _same_nyt_page(first, second):
    """Identify one NYT article across www and tracking-query variants."""
    try:
        first, second = urlsplit(_nyt_url(first)), urlsplit(_nyt_url(second))
    except (Article2MdError, TypeError, ValueError):
        return False
    return (
        first.path.rstrip("/") == second.path.rstrip("/")
        and (first.query == second.query or not first.query or not second.query)
    )


def _nyt_browser():
    """Only the server owner can opt in to opening NYT links in regular Chrome."""
    browser = os.environ.get("WEB2MD_NYT_BROWSER", "").strip().lower() or "chromium"
    if browser not in {"chromium", "chrome"}:
        raise Article2MdError("WEB2MD_NYT_BROWSER must be chromium or chrome", kind="internal")
    return browser


def _nyt_chrome_url(url):
    """Restrict what a caller can open in the owner's ordinary browser session."""
    address = _nyt_url(url)
    parts = urlsplit(address)
    if (len(address) > 2048 or not re.fullmatch(r"(?:/[a-zA-Z0-9_-]+)+\.html", parts.path)
            or (parts.query and not all(
                re.fullmatch(r"[a-zA-Z0-9._~-]+=[a-zA-Z0-9._~-]*", field)
                for field in parts.query.split("&")
            ))):
        raise Article2MdError(
            "Regular Chrome requires a direct dated NYT article link with a simple path and query",
            kind="bad_request",
        )
    return address


def _same_wsj_page(first, second):
    """Identify the same WSJ article across its section and /articles/ URLs."""
    first, second = urlsplit(first), urlsplit(second)
    first_path, second_path = first.path.rstrip("/"), second.path.rstrip("/")
    first_name, second_name = first_path.rsplit("/", 1)[-1], second_path.rsplit("/", 1)[-1]
    same_path = first_path == second_path
    same_named_article = (
        first_name == second_name
        and bool(re.fullmatch(r"[A-Za-z0-9._~%-]+-[a-fA-F0-9]{8}", first_name))
    )
    return (
        first.netloc.lower() in _WSJ_HOSTS and second.netloc.lower() in _WSJ_HOSTS
        and (same_path or same_named_article)
        and (first.query == second.query or not first.query)
    )


def _wsj_browser():
    # Only the machine's owner can opt in to using a regular Chrome session.
    # No caller-controlled tool argument can select it, even after a refusal.
    browser = os.environ.get("WEB2MD_WSJ_BROWSER", "").strip().lower() or "chromium"
    if browser not in {"chrome", "chromium"}:
        raise Article2MdError("WEB2MD_WSJ_BROWSER must be chromium or chrome", kind="internal")
    return browser


def _read_wsj(url, cancel_event, browser):
    if browser == "chrome":
        worker = "article2md_wsj_chrome.py"
        label = "regular Google Chrome on macOS"
        note = ("The page was read from a new window in the server owner's regular "
                "Google Chrome session on macOS.")
    else:
        worker = "article2md_wsj.py"
        label = "headless Chromium"
        note = ("The page was rendered in a fresh headless Chromium session with a "
                "Chrome-compatible browser identity and the news-aggregator referrer identified by BPC.")
    print(f"[article2md] wsj_referrer using {label}", file=sys.stderr, flush=True)
    rendered = _run_worker(
        worker, {"url": _wsj_url(url)}, b"",
        _MAX_FETCH_SECONDS, "WSJ browser rendering", cancel_event,
    )
    if rendered.get("status") != "ok":
        raise Article2MdError(
            rendered.get("error") or "WSJ browser could not render the article",
            kind=rendered.get("kind"),
        )
    source_url = rendered.get("url")
    content = rendered.get("html")
    try:
        valid_source = _same_wsj_page(_wsj_url(source_url), _wsj_url(url))
    except (Article2MdError, TypeError, ValueError):
        valid_source = False
    if not valid_source or not isinstance(content, str) or not content:
        raise Article2MdError("WSJ browser returned an invalid article result", kind="internal")
    html = content.encode("utf-8")
    if len(html) > _MAX_RESPONSE_BYTES:
        raise Article2MdError(
            "WSJ browser returned an article that is too large to read", kind="unreadable"
        )
    result = _extract_content(
        html, source_url, source_url, cancel_event,
        content_type="text/html; charset=utf-8", wsj_direct=True,
    )
    body = (result.get("body") or "").strip()
    if not body:
        raise Article2MdError(
            "the Wall Street Journal returned no readable article text", kind="unreadable"
        )
    notes = [
        "Vault used: wsj_referrer.",
        f"Original article URL: {url}",
        f"Read directly from the Wall Street Journal at {source_url}",
        note,
        "Link and image URLs are extracted from the publisher's HTML.",
        *_extraction_notes(result),
    ]
    return body, result["metadata"], source_url, notes


def _read_nyt(url, address, cancel_event, browser):
    if browser == "chrome":
        worker = "article2md_nyt_chrome.py"
        label = "regular Google Chrome on macOS"
        note = ("The page was read from a new window in the server owner's regular "
                "Google Chrome session on macOS.")
    else:
        worker = "article2md_nyt.py"
        label = "headless Chromium"
        note = ("The page was rendered in a fresh headless Chromium session using "
                "Chromium's desktop Chrome user agent and matching client hints, with "
                "selected NYT metering blocks from BPC's rule. BPC's request-only "
                "Google-InspectionTool user agent is not applied.")
    print(f"[article2md] nyt_bpc using {label}", file=sys.stderr, flush=True)
    rendered = _run_worker(
        worker, {"url": address}, b"",
        _MAX_FETCH_SECONDS, "NYT browser rendering", cancel_event,
    )
    if rendered.get("status") != "ok":
        diagnostic = rendered.get("diagnostic")
        if isinstance(diagnostic, str) and diagnostic:
            print(
                f"[article2md] nyt_bpc response details: {diagnostic}",
                file=sys.stderr,
                flush=True,
            )
        raise Article2MdError(
            rendered.get("error") or "NYT browser could not render the article",
            kind=rendered.get("kind"),
        )
    source_url = rendered.get("url")
    content = rendered.get("html")
    if (not _same_nyt_page(source_url, address)
            or (browser == "chrome" and source_url not in (address, address.partition("?")[0]))
            or not isinstance(content, str) or not content):
        raise Article2MdError("NYT browser returned an invalid article result", kind="internal")
    html = content.encode("utf-8")
    if len(html) > _MAX_RESPONSE_BYTES:
        raise Article2MdError(
            "NYT browser returned an article that is too large to read", kind="unreadable"
        )
    result = _extract_content(
        html, source_url, address, cancel_event,
        content_type="text/html; charset=utf-8", nyt_direct=True,
    )
    if not result.get("metadata_verified"):
        raise Article2MdError(
            "the New York Times page did not verify the requested article", kind="unreadable"
        )
    if result.get("possible_preview"):
        raise Article2MdError(
            "the New York Times returned only a possible article preview", kind="unreadable"
        )
    body = (result.get("body") or "").strip()
    if not body:
        raise Article2MdError(
            "the New York Times returned no readable article text", kind="unreadable"
        )
    return body, result["metadata"], source_url, [
        "Vault used: nyt_bpc.",
        f"Original article URL: {url}",
        f"Read directly from The New York Times at {source_url}",
        note,
        "Link and image URLs are extracted from the publisher's HTML.",
        *_extraction_notes(rendered), *_extraction_notes(result),
    ]


def _read_ft_app(url, app_url, cancel_event):
    print("[article2md] ft_app request host=app.ft.com", file=sys.stderr, flush=True)
    rendered = _run_worker(
        "article2md_ft.py", {"url": app_url}, b"", _MAX_FETCH_SECONDS,
        "FT app rendering", cancel_event,
    )
    if rendered.get("status") != "ok":
        raise Article2MdError(
            rendered.get("error") or "ft_app could not render the article",
            kind=rendered.get("kind"),
        )
    html = rendered["html"].encode("utf-8")
    if len(html) > _MAX_RESPONSE_BYTES:
        raise Article2MdError(
            "ft_app returned an article that is too large to read", kind="unreadable"
        )
    result = _extract_content(
        html, app_url, app_url, cancel_event, content_type="text/html; charset=utf-8",
        ft_metadata=rendered["metadata"],
    )
    body = result.get("body")
    if not body or not body.strip():
        raise Article2MdError("ft_app returned no readable article text", kind="unreadable")
    notes = [
        "Vault used: ft_app.",
        f"Original article URL: {url}",
        f"Read directly from the Financial Times web app at {app_url}",
        "Links and image addresses come from the rendered article.",
        *_once_each(_extraction_notes(rendered)), *_extraction_notes(result),
    ]
    return body.strip(), result["metadata"], app_url, notes


def _wapo_url(url):
    """Accept one Washington Post article address, without credentials or ports."""
    try:
        parts = urlsplit(url.strip())
    except (AttributeError, ValueError):
        parts = None
    if (parts and parts.scheme in {"http", "https"}
            and parts.netloc.lower() in _WAPO_HOSTS
            and re.fullmatch(r"/[A-Za-z0-9._~%-]+(?:/[A-Za-z0-9._~%-]+)+/?", parts.path)
            and not re.search(r"%(?![0-9a-fA-F]{2})", parts.path)
            and all(
                decoded not in {".", ".."}
                and not any(char in decoded for char in "/\\%")
                and not any(ord(char) < 32 or ord(char) == 127 for char in decoded)
                for decoded in (unquote(segment) for segment in parts.path.strip("/").split("/"))
            )
            and not any(ord(c) < 32 for c in url)):
        return urlunsplit(("https", parts.netloc.lower(), parts.path, parts.query, ""))
    raise Article2MdError(
        "wapo_crawler requires an article URL on washingtonpost.com or www.washingtonpost.com",
        kind="bad_request",
    )


def _same_wapo_page(first, second):
    """Keep a redirect on the same Post path, allowing www and a removed query."""
    first, second = urlsplit(first), urlsplit(second)
    return (
        first.netloc.lower() in _WAPO_HOSTS and second.netloc.lower() in _WAPO_HOSTS
        and first.path.rstrip("/") == second.path.rstrip("/")
        and (not first.query or first.query == second.query)
    )


def _fetch_wapo_html(url, cancel_event):
    """Fetch one Post article without sending crawler headers to another host."""
    current = _wapo_url(url)
    deadline = time.monotonic() + _MAX_FETCH_SECONDS
    with requests.Session() as session:
        for redirects in range(_MAX_REDIRECTS + 1):
            _check_cancelled(cancel_event)
            validate_url(current)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise Article2MdError(
                    "timed out while contacting the Washington Post", kind="timeout"
                )
            try:
                response = session.get(
                    current, headers=_WAPO_HEADERS, allow_redirects=False, stream=True,
                    timeout=(min(_CONNECT_TIMEOUT_SECONDS, remaining),
                             min(_READ_TIMEOUT_SECONDS, remaining)),
                )
            except requests.Timeout as exc:
                _check_cancelled(cancel_event)
                raise Article2MdError(
                    "timed out while contacting the Washington Post", kind="timeout"
                ) from exc
            except requests.RequestException as exc:
                _check_cancelled(cancel_event)
                raise Article2MdError(
                    "could not contact the Washington Post", kind="unreachable"
                ) from exc
            try:
                _check_cancelled(cancel_event)
                print(
                    f"[article2md] wapo_crawler request host={_request_host(current)} "
                    f"status={response.status_code}", file=sys.stderr, flush=True,
                )
                if response.status_code in _REDIRECT_CODES:
                    if redirects == _MAX_REDIRECTS:
                        raise Article2MdError(
                            "the Washington Post redirected too many times", kind="unreadable"
                        )
                    location = response.headers.get("Location")
                    if not location:
                        raise Article2MdError(
                            "the Washington Post returned a redirect without a destination",
                            kind="unreadable",
                        )
                    try:
                        target = urljoin(current, location)
                        if urlsplit(target).scheme != "https":
                            raise ValueError("insecure redirect")
                        target = _wapo_url(target)
                    except (Article2MdError, ValueError) as exc:
                        raise Article2MdError(
                            "the Washington Post returned an invalid redirect",
                            kind="unreadable",
                        ) from exc
                    if not _same_wapo_page(target, current):
                        raise Article2MdError(
                            "the Washington Post redirected to a different article",
                            kind="unreadable",
                        )
                    current = target
                    continue
                if response.status_code != 200:
                    raise Article2MdError(
                        f"the Washington Post returned HTTP {response.status_code}",
                        kind=kind_of_http_status(response.status_code),
                    )
                content_type = response.headers.get("Content-Type", "")
                if content_type and "html" not in content_type.lower():
                    raise Article2MdError(
                        "the Washington Post did not return an HTML article page",
                        kind="unreadable",
                    )
                try:
                    body = _read_response_body(response, deadline, cancel_event, source="Washington Post")
                except requests.Timeout as exc:
                    raise Article2MdError(
                        "timed out while reading the Washington Post page", kind="timeout"
                    ) from exc
                except requests.RequestException as exc:
                    raise Article2MdError(
                        "could not read the Washington Post page",
                        kind=_broken_read_kind(exc),
                    ) from exc
                _check_cancelled(cancel_event)
                return body, current, content_type
            finally:
                response.close()
    raise Article2MdError("the Washington Post could not resolve the article", kind="unreadable")


def _read_wapo(url, cancel_event):
    html, source_url, content_type = _fetch_wapo_html(url, cancel_event)
    result = _extract_content(
        html, source_url, source_url, cancel_event, content_type=content_type,
        wapo_direct=True,
    )
    body = (result.get("body") or "").strip()
    if not body:
        raise Article2MdError(
            "the Washington Post returned no readable article text", kind="unreadable"
        )
    return body, result["metadata"], source_url, [
        "Vault used: wapo_crawler.",
        f"Original article URL: {url}",
        f"Read directly from the Washington Post at {source_url}",
        "The request used the crawler headers identified by BPC.",
        "Link and image URLs are extracted from the publisher's article data.",
        *_extraction_notes(result),
    ]


def _extract_archive_content(html, archived_url, requested_url, cancel_event=None, *,
                             content_type=None, snapshot=DEFAULT_SNAPSHOT, before=None):
    result = _extract_content(
        html, archived_url, requested_url, cancel_event, content_type=content_type,
        inspect_snapshot=snapshot != DEFAULT_SNAPSHOT,
    )
    if snapshot == DEFAULT_SNAPSHOT:
        return result
    info = result.get("snapshot")
    if not info:
        raise Article2MdError(
            "archive.is did not return a verifiable saved copy", kind="unreadable"
        )
    stamp = info["stamp"]
    if before and stamp >= before:
        raise Article2MdError(
            "the archive history did not lead to an older copy", kind="unreadable"
        )
    if snapshot != "latest_readable":
        if stamp != snapshot:
            raise Article2MdError(
                f"archive.is returned copy {stamp} UTC instead of the requested "
                f"copy {snapshot} UTC",
                kind="not_found",
            )
        if result["status"] != "ok":
            raise Article2MdError(
                result["error"], kind=_page_failure_kind(result["status"], result["error"])
            )
    return result


def _prior_address(archived_url, href):
    """Only the archive's short capture links are valid history destinations."""
    if not href:
        raise Article2MdError(
            "no readable archive copy found (no earlier copy linked)", kind="unreadable"
        )
    if not re.fullmatch(r"(?:https://[a-zA-Z.]+)?/[A-Za-z0-9]{5}", href):
        raise Article2MdError("the archive's earlier-copy link is invalid", kind="unreadable")
    address = urljoin(archived_url, href)
    _validate_archive_address(address)
    return address


def _select_archive_copy(url, snapshot, cancel_event, skipped):
    """Walk a bounded chain of verified copies under one network deadline."""
    address = _archive_lookup_url(url, snapshot)
    deadline = time.monotonic() + _MAX_FETCH_SECONDS
    seen = set()
    before = None
    while True:
        _check_cancelled(cancel_event)
        if address in seen:
            raise Article2MdError("the archive history repeats a copy", kind="unreadable")
        seen.add(address)
        html, archived_url, _, content_type = _fetch_archive_html(
            url, cancel_event, address=address, deadline=deadline
        )
        seen.add(archived_url)
        if time.monotonic() >= deadline:
            raise Article2MdError(
                "archive.is fetch budget expired before article extraction could start",
                kind="timeout",
            )
        result = _extract_archive_content(
            html, archived_url, url, cancel_event, content_type=content_type,
            snapshot=snapshot, before=before,
        )
        if snapshot != "latest_readable":
            return result, archived_url

        if result["status"] != "ok":
            reason = result["error"]
        elif not (result.get("body") or "").strip():
            reason = f"no article text (archive copy date: {result['copy_date']})"
        elif result.get("possible_preview"):
            reason = f"possible article preview (archive copy date: {result['copy_date']})"
        else:
            return result, archived_url
        skipped.append(f"Skipped archive copy: {reason}.")
        if len(skipped) >= _MAX_SNAPSHOTS:
            raise Article2MdError(
                f"no readable archive copy found in {_MAX_SNAPSHOTS} copies", kind="unreadable"
            )
        _check_cancelled(cancel_event)
        before = result["snapshot"]["stamp"]
        address = _prior_address(archived_url, result["snapshot"].get("prior"))


def _read_archive(url, cancel_event, snapshot):
    lookup_url, removed = _without_ft_tracking(url)
    skipped = []
    try:
        result, archived_url = _select_archive_copy(lookup_url, snapshot, cancel_event, skipped)
    except Article2MdError as exc:
        if skipped:
            raise Article2MdError("\n".join([str(exc), *skipped]), kind=exc.kind) from exc
        raise
    body = (result.get("body") or "").strip()
    if not body:
        raise Article2MdError(
            "archive.is returned an HTTP 200 page, but no article text was found",
            kind="unreadable",
        )

    notes = [
        "Vault used: archive.is.",
        f"Original article URL: {url}",
    ]
    if removed:
        notes.append(
            f"Removed FT tracking parameters ({', '.join(removed)}) "
            f"before looking up {lookup_url}"
        )
    notes.extend([
        f"Archive copy date: {result.get('copy_date') or 'unknown'}.",
        *skipped,
        "Link and image URLs are extracted from the archived HTML; links the archive sends through its own redirect are given their destination, and the archive copy URL is used to resolve relative destinations.",
        *_extraction_notes(result),
    ])
    if not result.get("metadata_verified"):
        notes.append(
            "Article metadata was omitted because the archived page did not identify a source URL on the submitted host."
        )
    if result.get("archive_source_mismatch"):
        notes.append(
            "The archive copy address identifies a source page different from the submitted URL."
        )
    return body, result["metadata"], archived_url, notes


def fetch_article(url, vault=DEFAULT_VAULT, *, allow_local=False, snapshot=DEFAULT_SNAPSHOT):
    """Read one source under the article lock and return the common article fields."""
    url = (url or "").strip()
    cancel_event = _CANCEL_EVENT.get()
    _check_cancelled(cancel_event)
    vault = _normalise_vault(vault)
    _validate_snapshot(snapshot, vault)
    app_url = _ft_app_url(url) if vault == "ft_app" else None
    wsj_browser = _wsj_browser() if vault == "wsj_referrer" else None
    wsj_url = None
    if wsj_browser:
        wsj_url = _wsj_chrome_url(url) if wsj_browser == "chrome" else _wsj_url(url)
    wapo_url = _wapo_url(url) if vault == "wapo_crawler" else None
    nyt_browser = _nyt_browser() if vault == "nyt_bpc" else None
    nyt_url = None
    if nyt_browser:
        nyt_url = _nyt_chrome_url(url) if nyt_browser == "chrome" else _nyt_url(url)
    direct_url = app_url or wsj_url or wapo_url or nyt_url
    validate_url(direct_url or url,
                 allow_local=allow_local and not direct_url)
    if not _acquire_article_lock(cancel_event):
        raise Article2MdError(
            "another article request is running and this one waited "
            f"{_LOCK_WAIT_SECONDS:g} seconds for its turn. Nothing was fetched. "
            "Repeat the call once the other one has finished",
            kind="busy",
        )
    try:
        _check_cancelled(cancel_event)
        if app_url:
            body, metadata, source_url, notes = _read_ft_app(url, app_url, cancel_event)
        elif wsj_url:
            body, metadata, source_url, notes = _read_wsj(url, cancel_event, wsj_browser)
        elif wapo_url:
            body, metadata, source_url, notes = _read_wapo(url, cancel_event)
        elif nyt_url:
            body, metadata, source_url, notes = _read_nyt(url, nyt_url, cancel_event, nyt_browser)
        else:
            body, metadata, source_url, notes = _read_archive(url, cancel_event, snapshot)
        if len(body) > _MAX_BODY_CHARS:
            body = _truncate_body_at_boundary(body, _MAX_BODY_CHARS)
            notes.append(
                "The article text was truncated at a Markdown boundary to fit the tool result size limit."
            )

        return {
            "title": metadata["title"],
            "body": body,
            "url": source_url,
            "author": metadata["author"],
            "site": metadata["site"],
            "published": metadata["published"],
            "notes": notes,
        }
    except Article2MdError as exc:
        if exc.kind == "bad_request":
            # The caller's address and options were accepted above. An address
            # refused from here on is one the source's name or a redirect led
            # to, and the caller has nothing to correct.
            exc.kind = "unreachable"
        raise
    finally:
        _ARTICLE_LOCK.release()


def to_md(article, requested_url=None):
    """Lay one fetched article out as Markdown; returns (title, markdown)."""
    title = (article.get("title") or "").strip() or "Untitled article"
    body = (article.get("body") or "").strip()
    if not body:
        raise Article2MdError("no article text was found on the page", kind="unreadable")

    url = article.get("url") or requested_url
    byline = " — ".join(
        part
        for part in (
            f"By {article['author']}" if article.get("author") else "",
            article.get("site") or "",
            article.get("published") or "",
        )
        if part
    )
    recorded = datetime.now().astimezone().isoformat(timespec="seconds")

    out = [f"# {title}", ""]
    if url:
        out += [f"<{url}>", ""]
    if byline:
        out += [f"*{byline}*", ""]
    out += [f"*Recorded: {recorded}*", "", body]

    notes = article.get("notes") or []
    if notes:
        out += ["", "---", "## Retrieval Notes", ""]
        out += [f"- {n}" for n in notes]
    return title, "\n".join(out)


def build_markdown(url, allow_local=False, vault=DEFAULT_VAULT, *,
                   snapshot=DEFAULT_SNAPSHOT, cancel_event=None):
    """Validate, fetch through `vault`, and return (title, markdown)."""
    token = _CANCEL_EVENT.set(cancel_event)
    if cancel_event is not None:
        with _CALLS_LOCK:
            _ACTIVE_CALLS.add(cancel_event)
    try:
        _check_cancelled(cancel_event)
        vault = _normalise_vault(vault)
        _validate_snapshot(snapshot, vault)
        if vault not in {"ft_app", "wsj_referrer", "wapo_crawler", "nyt_bpc"}:
            validate_url(url, allow_local=allow_local)
        article = fetch_article(url, vault, allow_local=allow_local, snapshot=snapshot)
        return to_md(article, requested_url=url)
    finally:
        _CANCEL_EVENT.reset(token)
        if cancel_event is not None:
            with _CALLS_LOCK:
                _ACTIVE_CALLS.discard(cancel_event)


def trim_markdown_to_limit(markdown, max_chars):
    """Trim only the article body so the complete Markdown fits `max_chars`.

    The title, article address, byline, recorded timestamp, and retrieval notes
    are retained. If even those fields exceed the limit, raise a user-facing
    error instead of returning a malformed document.
    """
    if len(markdown) <= max_chars:
        return markdown
    recorded = markdown.find("*Recorded: ")
    body_start = markdown.find("\n\n", recorded)
    notes_start = markdown.rfind("\n\n---\n## Retrieval Notes", body_start)
    if recorded < 0 or body_start < 0 or notes_start < 0:
        raise Article2MdError(
            "article metadata exceeds the tool result size limit", kind="unreadable"
        )
    body_start += 2
    body = markdown[body_start:notes_start].rstrip()
    prefix = markdown[:body_start]
    notes = markdown[notes_start:].rstrip()
    truncation_note = (
        "- Article text was further truncated at a Markdown boundary so the full "
        "tool response fits the result-size limit."
    )
    notes += "\n" + truncation_note

    available = max_chars - len(prefix) - len(notes) - 2
    if available < 0:
        raise Article2MdError(
            "article metadata exceeds the tool result size limit", kind="unreadable"
        )
    shortened = _truncate_body_at_boundary(body, min(available, len(body)))
    result = prefix + shortened + "\n\n" + notes
    if len(result) > max_chars:
        raise Article2MdError(
            "article metadata exceeds the tool result size limit", kind="unreadable"
        )
    return result


def slugify(title):
    s = re.sub(r"[^\w\s-]", "", title.lower())  # drop punctuation
    s = re.sub(r"[\s_-]+", "-", s).strip("-")
    return s[:80] or "article"


def parse_args():
    parser = argparse.ArgumentParser(
        description=("Read an article from archive.is, the FT web app, WSJ, "
                     "the Washington Post or The New York Times as Markdown."),
        epilog='example: python article2md.py "https://example.com/news/a-story" -o ~/notes',
    )
    parser.add_argument("url", help="article URL (http or https)")
    parser.add_argument(
        "-o",
        "--output-dir",
        default=".",
        help="directory to save the .md file (default: current directory)",
    )
    parser.add_argument(
        "--vault",
        default=DEFAULT_VAULT,
        choices=SUPPORTED_VAULTS,
        help="article source (see supported choices)",
    )
    parser.add_argument(
        "--snapshot", default=DEFAULT_SNAPSHOT, metavar="COPY",
        help="archive.is only: newest (default), latest_readable (up to three copies), "
             "or an exact UTC timestamp (YYYYMMDDhhmmss)",
    )
    return parser.parse_args()


def main():
    args = parse_args()

    output_dir = Path(args.output_dir).expanduser()
    if not output_dir.is_dir():
        sys.exit(f"error: output directory does not exist: {output_dir}")

    try:
        title, md = build_markdown(args.url, vault=args.vault, snapshot=args.snapshot)
    except Article2MdError as e:
        sys.exit(f"error: {e}")

    filepath = output_dir / (slugify(title) + ".md")
    with open(filepath, "w", encoding="utf-8") as f:
        f.write(md)
    print(filepath)


if __name__ == "__main__":
    # Same reason as in reddit2md.py: run main() from the importable module, so
    # a helper module that imports `article2md` raises the very Article2MdError
    # class that main() catches.
    import article2md

    article2md.main()
