"""Fetch an archived article and turn it into Markdown.

The first supported vault is archive.is. The MCP tool and CLI accept a vault
choice so additional providers can be added without changing the article
result format. See article2md-integration-notes.md for the current scope.

Usage: python article2md.py URL [-o DIR] [--vault archive.is]
"""

import argparse
import ipaddress
import re
import socket
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, urljoin, urlsplit

import requests
import trafilatura

# server.py offers `article_to_markdown` to clients only while this is True, so
# a tool that cannot work yet never appears in anyone's tool list.
IMPLEMENTED = True
DEFAULT_VAULT = "archive.is"
SUPPORTED_VAULTS = (DEFAULT_VAULT,)

_ARCHIVE_ROOT = "https://archive.is/"
_ARCHIVE_HOSTS = {"archive.is", "archive.ph", "archive.today"}
_REDIRECT_CODES = {301, 302, 303, 307, 308}
_MAX_REDIRECTS = 5
_MAX_FETCH_SECONDS = 180
_MAX_RESPONSE_BYTES = 8 * 1024 * 1024
_MAX_BODY_CHARS = 140_000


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
    return b"".join(chunks)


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
                timeout=(min(5, remaining), min(20, remaining)),
                allow_redirects=False,
                stream=True,
            )
        except requests.Timeout as e:
            raise Article2MdError("timed out while contacting archive.is") from e
        except requests.RequestException as e:
            raise Article2MdError("could not contact archive.is") from e

        try:
            if response.status_code in _REDIRECT_CODES:
                location = response.headers.get("Location")
                if not location:
                    raise Article2MdError("archive.is returned a redirect without a destination")
                if redirect_count == _MAX_REDIRECTS:
                    raise Article2MdError("archive.is redirected too many times")
                current = urljoin(current, location)
                _validate_archive_address(current)
                continue

            if response.status_code >= 400:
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
            return html, current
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


def fetch_article(url, vault=DEFAULT_VAULT):
    """Fetch one article through a selected vault and return normalized fields.

    `body` is Markdown; images are retained as links and captions when present.
    Metadata fields may be missing when the archived page does not expose them.
    """
    url = (url or "").strip()
    validate_url(url)
    vault = _normalise_vault(vault)
    if vault != DEFAULT_VAULT:
        # This branch becomes useful as additional providers are implemented.
        raise Article2MdError(f"vault {vault!r} is not implemented yet")

    html, archived_url = _fetch_archive_html(url)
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
        metadata = trafilatura.extract_metadata(html, default_url=url)
    except Exception as e:
        raise Article2MdError("could not extract article content from the archive.is page") from e

    body = (body or "").strip()
    if not body:
        raise Article2MdError(
            "no article text was found in archive.is; the article may not have a saved snapshot"
        )

    notes = ["Retrieved from an archive.is snapshot; it may differ from the live article."]
    if len(body) > _MAX_BODY_CHARS:
        truncated = body[:_MAX_BODY_CHARS]
        body = (truncated.rsplit("\n", 1)[0] or truncated).rstrip()
        notes.append("The article text was truncated to fit the tool result size limit.")

    return {
        "title": _metadata_text(getattr(metadata, "title", None)),
        "body": body,
        "url": archived_url,
        "author": _metadata_text(getattr(metadata, "author", None)),
        "site": _metadata_text(getattr(metadata, "sitename", None)),
        "published": _metadata_text(getattr(metadata, "date", None)),
        "notes": notes,
    }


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
    # Preserve compatibility with callers and test doubles that accept only a
    # URL while the default provider is the sole implemented backend.
    article = fetch_article(url) if vault == DEFAULT_VAULT else fetch_article(url, vault)
    return to_md(article, requested_url=url)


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
