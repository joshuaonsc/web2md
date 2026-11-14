"""article2md: turn an article page into Markdown.

SCAFFOLD -- not a working tool yet. Everything around the fetch is in place: the
URL check, the Markdown layout, this command line, and the `article_to_markdown`
tool in server.py. The fetch itself, `fetch_article`, is a placeholder that
always fails. To finish the module:

  1. write `fetch_article` (the only placeholder in this file);
  2. set `IMPLEMENTED = True`;
  3. restart server.py, which then offers the tool to its clients.

Usage: python article2md.py URL [-o DIR]
"""

import argparse
import ipaddress
import re
import socket
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

# server.py offers `article_to_markdown` to clients only while this is True, so
# a tool that cannot work yet never appears in anyone's tool list.
IMPLEMENTED = False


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


def fetch_article(url):
    """PLACEHOLDER: fetch one article and return it as a dict.

    Expected result:
        title      headline (str)
        body       the article text as Markdown (str); must not be empty
        url        the address the text was actually read from (str, optional;
                   defaults to the one that was asked for)
        author     byline (str, optional)
        site       publication name (str, optional)
        published  publication date, as text (str, optional)
        notes      remarks for the reader (list of str, optional), printed
                   under "## Retrieval Notes" -- say here when the text is
                   partial or was read from somewhere other than the page itself

    Raise Article2MdError for anything the caller should see as a failure.

    What the surrounding code leaves to this function:
      - Time. Claude waits 240 seconds for a tool call and discards a late
        result whole (see the time-budget note in server.py). Give up, with an
        Article2MdError, well inside that.
      - Size. Claude accepts roughly 150,000 characters per tool result.
      - Redirects. Put every address the fetch is sent on to through
        validate_url() before following it.
      - Threads. server.py calls this from a worker thread, so plain blocking
        code is fine here.
    """
    raise Article2MdError(
        "article2md is not implemented yet: fetch_article() in article2md.py "
        "is a placeholder"
    )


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


def build_markdown(url, allow_local=False):
    """Validate, fetch, and return (title, markdown)."""
    validate_url(url, allow_local=allow_local)
    return to_md(fetch_article(url), requested_url=url)


def slugify(title):
    s = re.sub(r"[^\w\s-]", "", title.lower())  # drop punctuation
    s = re.sub(r"[\s_-]+", "-", s).strip("-")
    return s[:80] or "article"


def parse_args():
    parser = argparse.ArgumentParser(
        description="Convert an article page to Markdown "
                    "(scaffold: the fetch is not implemented yet).",
        epilog='example: python article2md.py "https://example.com/news/a-story" -o ~/notes',
    )
    parser.add_argument("url", help="article URL (http or https)")
    parser.add_argument(
        "-o",
        "--output-dir",
        default=".",
        help="directory to save the .md file (default: current directory)",
    )
    return parser.parse_args()


def main():
    args = parse_args()

    output_dir = Path(args.output_dir).expanduser()
    if not output_dir.is_dir():
        sys.exit(f"error: output directory does not exist: {output_dir}")

    try:
        title, md = build_markdown(args.url)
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
