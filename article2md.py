"""Fetch an archived article and turn it into Markdown.

The first supported vault is archive.is. The MCP tool and CLI accept a vault
choice so additional providers can be added without changing the article
result format. See article2md-integration-notes.md for the current scope.

Usage: python article2md.py URL [-o DIR] [--vault archive.is]
"""

import argparse
import contextlib
from html.parser import HTMLParser
import ipaddress
import io
import multiprocessing
import re
import socket
import sys
import threading
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, urljoin, urlsplit

import requests

# server.py offers `article_to_markdown` to clients only while this is True, so
# a tool that cannot work yet never appears in anyone's tool list.
IMPLEMENTED = True
DEFAULT_VAULT = "archive.is"
SUPPORTED_VAULTS = (DEFAULT_VAULT,)

_ARCHIVE_ROOT = "https://archive.is/"
_ARCHIVE_HOSTS = {"archive.is", "archive.ph", "archive.today"}
_REDIRECT_CODES = {301, 302, 303, 307, 308}
_MAX_REDIRECTS = 5
_MAX_FETCH_SECONDS = 90
_CONNECT_TIMEOUT_SECONDS = 5
_READ_TIMEOUT_SECONDS = 15
_LOCK_WAIT_SECONDS = 10
_MAX_EXTRACTION_SECONDS = 90
_MAX_RESPONSE_BYTES = 8 * 1024 * 1024
_MAX_BODY_CHARS = 140_000
_ARTICLE_LOCK = threading.Lock()


class Article2MdError(Exception):
    """Raised for any failure the caller should be told about in plain words
    (bad URL, page unreachable, no article text found).

    The command line prints it as `error: ...`; the MCP tool returns it as
    `FAILED: ...`.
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
            f"expected shape: https://<site>/<path>"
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
                f"the plain a.b.c.d form"
            )
        addresses = {host}
    else:
        try:
            addresses = _resolve(host)
        except (OSError, UnicodeError) as e:
            raise Article2MdError(f"cannot look up {host!r}: {e}") from e
    if not addresses or not all(_is_public(a) for a in addresses):
        raise Article2MdError(
            f"refusing {host!r}: it does not point to a public internet address"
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
            f"unsupported vault {vault!r}; currently supported: {choices}"
        )
    return name


def _archive_lookup_url(url):
    """Build archive.is's lookup path without losing the article query string."""
    return _ARCHIVE_ROOT + "newest/" + quote(url, safe=":/%")


def _validate_archive_address(url):
    """Validate a request or redirect to the selected archive service."""
    validate_url(url)
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname.lower() not in _ARCHIVE_HOSTS:
        raise Article2MdError(
            "archive.is redirected to an address outside its supported domains"
        )


def _read_response_body(response, deadline):
    """Read a bounded HTML response, stopping if the overall fetch budget expires."""
    content_length = response.headers.get("Content-Length", "")
    try:
        if content_length and int(content_length) > _MAX_RESPONSE_BYTES:
            raise Article2MdError("archive.is returned a page that is too large to read")
    except ValueError:
        pass

    chunks = []
    size = 0
    for chunk in response.iter_content(chunk_size=64 * 1024):
        if time.monotonic() >= deadline:
            raise Article2MdError("timed out while reading the archive.is page")
        size += len(chunk)
        if size > _MAX_RESPONSE_BYTES:
            raise Article2MdError("archive.is returned a page that is too large to read")
        chunks.append(chunk)
    body = b"".join(chunks)
    if not body:
        raise Article2MdError("archive.is returned an empty HTTP 200 response")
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


def _fetch_archive_html(url):
    """Fetch the newest public archive.is copy, validating every redirect."""
    current = _archive_lookup_url(url)
    deadline = time.monotonic() + _MAX_FETCH_SECONDS
    headers = {
        "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5",
        "User-Agent": "web2md article reader",
    }

    for redirect_count in range(_MAX_REDIRECTS + 1):
        _validate_archive_address(current)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise Article2MdError("timed out while contacting archive.is")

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
            _request_log(current, "timeout")
            raise Article2MdError("timed out while contacting archive.is") from e
        except requests.RequestException as e:
            _request_log(current, "connection error")
            raise Article2MdError("could not contact archive.is") from e

        try:
            _request_log(current, response.status_code)
            if response.status_code in _REDIRECT_CODES:
                location = response.headers.get("Location")
                if not location:
                    raise Article2MdError(
                        f"archive.is returned HTTP {response.status_code} without a redirect destination"
                    )
                if redirect_count == _MAX_REDIRECTS:
                    raise Article2MdError("archive.is redirected too many times")
                current = urljoin(current, location)
                _validate_archive_address(current)
                continue

            if response.status_code != 200:
                raise Article2MdError(
                    f"archive.is returned HTTP {response.status_code}"
                )
            content_type = response.headers.get("Content-Type", "").lower()
            if content_type and "html" not in content_type:
                raise Article2MdError("archive.is did not return an HTML article page")
            try:
                html = _read_response_body(response, deadline)
            except requests.Timeout as e:
                raise Article2MdError("timed out while reading the archive.is page") from e
            except requests.RequestException as e:
                raise Article2MdError("could not read the archive.is page") from e
            return html, current, deadline
        finally:
            response.close()

    raise Article2MdError("archive.is could not resolve the article")


def _metadata_text(value):
    if value is None:
        return None
    if isinstance(value, (list, tuple)):
        value = ", ".join(str(part).strip() for part in value if str(part).strip())
    value = str(value).strip()
    return value or None


def _extract_archive_worker(connection, html, archived_url, requested_url):
    """Extract in a child process so a slow parser can be stopped on budget."""
    stdout_capture, stderr_capture = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(stdout_capture), contextlib.redirect_stderr(
        stderr_capture
    ):
        try:
            import trafilatura
        except ImportError:
            outcome = ("missing",)
        else:
            try:
                body = trafilatura.extract(
                    html,
                    url=archived_url,
                    output_format="markdown",
                    include_comments=False,
                    include_tables=True,
                    include_images=True,
                    include_formatting=True,
                    include_links=True,
                )
                metadata = trafilatura.extract_metadata(html, default_url=requested_url)
            except (ValueError, TypeError, UnicodeError) as e:
                outcome = ("parser_error", type(e).__name__)
            else:
                outcome = (
                    "ok",
                    body,
                    {
                        "title": _metadata_text(getattr(metadata, "title", None)),
                        "author": _metadata_text(getattr(metadata, "author", None)),
                        "site": _metadata_text(getattr(metadata, "sitename", None)),
                        "published": _metadata_text(getattr(metadata, "date", None)),
                    },
                )
    outcome = (*outcome, stderr_capture.getvalue(), stdout_capture.getvalue())
    try:
        connection.send(outcome)
    finally:
        connection.close()


def _log_extractor_output(stderr_text, stdout_text):
    for line in stderr_text.splitlines()[:50]:
        print(f"[article2md] extractor: {line[:500]}", file=sys.stderr, flush=True)
    if stdout_text:
        print(
            f"[article2md] suppressed {len(stdout_text)} extractor stdout characters",
            file=sys.stderr,
            flush=True,
        )


def _extract_archive_content(html, archived_url, requested_url):
    """Run Trafilatura with a hard 90-second wall-clock budget."""
    context = multiprocessing.get_context("spawn")
    parent, child = context.Pipe(duplex=False)
    process = context.Process(
        target=_extract_archive_worker,
        args=(child, html, archived_url, requested_url),
    )
    began = time.monotonic()
    try:
        process.start()
    except (OSError, RuntimeError) as e:
        parent.close()
        child.close()
        raise Article2MdError("could not start the article extractor") from e
    child.close()

    try:
        remaining = max(0.0, _MAX_EXTRACTION_SECONDS - (time.monotonic() - began))
        if not parent.poll(remaining):
            raise Article2MdError("article extraction exceeded its 90-second time budget")
        try:
            outcome = parent.recv()
        except EOFError as e:
            raise Article2MdError(
                f"article extractor stopped without a result (exit {process.exitcode})"
            ) from e
    finally:
        parent.close()
        process.join(timeout=1)
        if process.is_alive():
            process.terminate()
            process.join(timeout=2)
        if process.is_alive() and hasattr(process, "kill"):
            process.kill()
            process.join(timeout=1)

    if outcome[0] == "missing":
        _log_extractor_output(outcome[1], outcome[2])
        raise Article2MdError(
            "article extraction is unavailable; install dependencies from requirements.txt"
        )
    if outcome[0] == "parser_error":
        error_type = outcome[1]
        _log_extractor_output(outcome[2], outcome[3])
        print(f"[article2md] extraction failed: {error_type}", file=sys.stderr, flush=True)
        raise Article2MdError(
            "could not extract article content from the archive.is page"
        )
    if outcome[0] != "ok":
        raise Article2MdError("article extractor returned an invalid result")
    _log_extractor_output(outcome[3], outcome[4])
    return outcome[1], outcome[2]


class _VisibleText(HTMLParser):
    """Read visible page text and title for conservative archive-page checks."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.in_title = False
        self.hidden_depth = 0
        self.title_parts = []
        self.text_parts = []

    def handle_starttag(self, tag, attrs):
        if tag == "title":
            self.in_title = True
        if tag in {"script", "style", "noscript"}:
            self.hidden_depth += 1

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        if tag in {"script", "style", "noscript"} and self.hidden_depth:
            self.hidden_depth -= 1

    def handle_data(self, data):
        if self.in_title:
            self.title_parts.append(data)
        if not self.hidden_depth:
            self.text_parts.append(data)


def _page_text(html):
    parser = _VisibleText()
    try:
        parser.feed(html.decode("utf-8", errors="replace"))
    except (ValueError, AssertionError):
        return "", ""
    title = " ".join(" ".join(parser.title_parts).split())
    text = " ".join(" ".join(parser.text_parts).split())
    return title, text


def _archive_interstitial_error(html):
    title, text = _page_text(html)
    opening = f"{title} {text[:1200]}".lower()
    human_check = (
        "verify you are human",
        "are you a robot",
        "checking your browser",
        "complete the captcha",
        "human verification",
    )
    if any(marker in opening for marker in human_check):
        return "archive.is returned a human-check page instead of an article copy"
    if title.lower() in {"404 not found", "not found", "archive error", "error"}:
        return f"archive.is returned an error page (title: {title})"
    return None


def _archive_copy_date(html):
    _, text = _page_text(html)
    # Limit the search to the opening wrapper text, where archive metadata is
    # rendered, rather than dates deeper in an article's own body.
    opening = text[:1800]
    match = re.search(
        r"(?:archived|saved)\s*(?:on|at|date)?\s*[:\-]?\s*"
        r"(20\d{2}[-/.]\d{1,2}[-/.]\d{1,2}"
        r"(?:[ T]\d{1,2}:\d{2}(?::\d{2})?(?:\s*(?:UTC|GMT|Z))?)?)",
        opening,
        re.IGNORECASE,
    )
    return match.group(1) if match else None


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


def fetch_article(url, vault=DEFAULT_VAULT, *, allow_local=False):
    """Fetch and normalize one article through the selected archive vault.

    Returns a dictionary with `title`, `body`, `url`, `author`, `site`,
    `published`, and `notes`. `body` is Markdown with available links, tables,
    formatting, image links, and captions. The image files themselves are not
    downloaded. Missing metadata is left empty when the archive does not expose
    it reliably. `url` is the archive copy URL; the originally submitted URL is
    recorded in `notes`.

    Only `archive.is` is implemented. The lookup uses its newest saved copy,
    follows at most five manually validated HTTPS redirects, accepts only its
    supported hostnames, caps the response at 8 MiB and the extracted body at
    140,000 characters, and allows one article fetch at a time. The network
    budget is 90 seconds with 5-second connect and 15-second read timeouts;
    extraction runs in a child process with a 90-second hard budget, and the
    archive lock can wait up to 10 seconds. A blocked read can extend the
    network budget by at most one read timeout. `allow_local` is intended for
    local CLI development; the MCP server always uses the public-address guard.

    Raises `Article2MdError` for invalid URLs, unsupported vaults, archive
    status/redirect/network failures, human-check or error pages, missing
    article text, missing extraction support, and resource limits.
    """
    url = (url or "").strip()
    validate_url(url, allow_local=allow_local)
    vault = _normalise_vault(vault)
    if vault != DEFAULT_VAULT:
        # This branch becomes useful as additional providers are implemented.
        raise Article2MdError(f"vault {vault!r} is not implemented yet")

    if not _ARTICLE_LOCK.acquire(timeout=_LOCK_WAIT_SECONDS):
        raise Article2MdError(
            "article service is busy with another request; try again shortly"
        )
    try:
        html, archived_url, deadline = _fetch_archive_html(url)
        interstitial = _archive_interstitial_error(html)
        if interstitial:
            raise Article2MdError(interstitial)
        if time.monotonic() >= deadline:
            raise Article2MdError(
                "archive.is fetch budget expired before article extraction could start"
            )

        body, metadata = _extract_archive_content(html, archived_url, url)

        body = (body or "").strip()
        if not body:
            raise Article2MdError(
                "archive.is returned an HTTP 200 page, but no article text was found"
            )

        notes = [
            "Vault used: archive.is.",
            f"Original article URL: {url}",
            f"Archive copy date: {_archive_copy_date(html) or 'unknown'}.",
            "Link and image destinations follow the archived HTML and may point to the original site or the archive; web2md does not rewrite them.",
        ]
        if len(body) > _MAX_BODY_CHARS:
            body = _truncate_body_at_boundary(body, _MAX_BODY_CHARS)
            notes.append(
                "The article text was truncated at a Markdown boundary to fit the tool result size limit."
            )

        return {
            "title": metadata["title"],
            "body": body,
            "url": archived_url,
            "author": metadata["author"],
            "site": metadata["site"],
            "published": metadata["published"],
            "notes": notes,
        }
    finally:
        _ARTICLE_LOCK.release()


def to_md(article, requested_url=None):
    """Lay one fetched article out as Markdown; returns (title, markdown)."""
    title = (article.get("title") or "").strip() or "Untitled article"
    body = (article.get("body") or "").strip()
    if not body:
        raise Article2MdError("no article text was found on the page")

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


def build_markdown(url, allow_local=False, vault=DEFAULT_VAULT):
    """Validate, fetch through `vault`, and return (title, markdown)."""
    validate_url(url, allow_local=allow_local)
    vault = _normalise_vault(vault)
    article = fetch_article(url, vault, allow_local=allow_local)
    return to_md(article, requested_url=url)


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
    notes_start = markdown.find("\n\n---\n## Retrieval Notes", body_start)
    if recorded < 0 or body_start < 0 or notes_start < 0:
        raise Article2MdError("article metadata exceeds the tool result size limit")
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
        raise Article2MdError("article metadata exceeds the tool result size limit")
    shortened = _truncate_body_at_boundary(body, min(available, len(body)))
    result = prefix + shortened + "\n\n" + notes
    if len(result) > max_chars:
        raise Article2MdError("article metadata exceeds the tool result size limit")
    return result


def slugify(title):
    s = re.sub(r"[^\w\s-]", "", title.lower())  # drop punctuation
    s = re.sub(r"[\s_-]+", "-", s).strip("-")
    return s[:80] or "article"


def parse_args():
    parser = argparse.ArgumentParser(
        description="Fetch an article through a public archive and convert it to Markdown.",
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
        help="archive provider (default: archive.is; other vaults are planned)",
    )
    return parser.parse_args()


def main():
    args = parse_args()

    output_dir = Path(args.output_dir).expanduser()
    if not output_dir.is_dir():
        sys.exit(f"error: output directory does not exist: {output_dir}")

    try:
        title, md = build_markdown(args.url, vault=args.vault)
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
