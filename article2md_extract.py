"""Isolated Trafilatura worker for article2md.

This entry point intentionally imports no MCP server or application modules.
It receives a length-prefixed HTML document on stdin and returns one JSON
object on stdout.
"""

import contextlib
import io
import json
import re
import sys
import warnings
from datetime import datetime
from urllib.parse import quote, urljoin, urlsplit
from article2md_limits import MAX_ARCHIVE_HTML_BYTES

_MAX_HEADER_BYTES = 16 * 1024
_SAMPLE_CHARS = 4096


def _page_signals(tree):
    """Collect wrapper signals from the same parsed tree passed to Trafilatura."""
    title = " ".join(" ".join(tree.xpath("//title//text()")).split())
    visible_text = tree.xpath(
        "//text()[not(ancestor::script) and not(ancestor::style) "
        "and not(ancestor::noscript)]"
    )
    sample = " ".join(" ".join(visible_text).split())[:_SAMPLE_CHARS]
    challenge_markup = any(
        marker in " ".join(
            [str(element.tag)]
            + [f"{name} {value or ''}" for name, value in element.attrib.items()]
        ).lower()
        for element in tree.iter()
        for marker in ("captcha", "challenge", "cf-verify")
    )
    return title, sample, challenge_markup


def _plain(value):
    if value is None:
        return None
    if isinstance(value, (list, tuple)):
        value = ", ".join(str(part).strip() for part in value if str(part).strip())
    value = str(value).strip()
    return value or None


def _host(url):
    try:
        host = urlsplit(url or "").hostname
        if not host:
            return None
        return host.encode("idna").decode("ascii").lower().removeprefix("www.")
    except (UnicodeError, ValueError):
        return None


def _archive_error(title, sample, challenge_markup):
    opening = f"{title} {sample[:1200]}".lower()
    human_check = (
        "verify you are human",
        "are you a robot",
        "checking your browser",
        "complete the captcha",
        "human verification",
    )
    title_lower = title.lower()
    if challenge_markup and any(marker in opening for marker in human_check):
        return "human_check", "archive.is returned a human-check page instead of an article copy"
    if title_lower in {"404 not found", "not found", "archive error", "error"}:
        return "error_page", f"archive.is returned an error page (title: {title})"
    return None, None


def _copy_date(sample):
    # Require the archive banner's saved-source wording so article publication
    # dates in the page body are not mistaken for the snapshot date.
    match = re.search(
        r"(?:saved|archived)\s+from\s+\S+\s+on\s+"
        r"(20\d{2}[-/.]\d{1,2}[-/.]\d{1,2}"
        r"(?:[ T]\d{1,2}:\d{2}(?::\d{2})?(?:\s*(?:UTC|GMT|Z))?)?)",
        sample,
        re.IGNORECASE,
    )
    return match.group(1) if match else None


def _metadata(metadata, requested_url):
    source_url = _plain(getattr(metadata, "url", None))
    if not source_url or _host(source_url) != _host(requested_url):
        return {
            "title": None,
            "author": None,
            "site": None,
            "published": None,
        }, False
    return {
        "title": _plain(getattr(metadata, "title", None)),
        "author": _plain(getattr(metadata, "author", None)),
        "site": _plain(getattr(metadata, "sitename", None)),
        "published": None,
    }, True


def _normalise_publication_date(value):
    value = _plain(value)
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.date().isoformat()
    except ValueError:
        match = re.search(r"(?<!\d)(20\d{2}[-/.]\d{1,2}[-/.]\d{1,2})(?!\d)", value)
        if not match:
            return None
        try:
            parsed = datetime.strptime(
                match.group(1).replace("/", "-").replace(".", "-"),
                "%Y-%m-%d",
            )
        except ValueError:
            return None
        return parsed.date().isoformat()


def _json_ld_publication_dates(value):
    if isinstance(value, dict):
        if value.get("datePublished"):
            yield value["datePublished"]
        for nested in value.values():
            yield from _json_ld_publication_dates(nested)
    elif isinstance(value, list):
        for nested in value:
            yield from _json_ld_publication_dates(nested)


def _article_published_date(tree):
    """Use explicit publication metadata, never dates found in page prose."""
    candidates = []
    published_keys = {
        "article:published_time", "og:published_time", "datepublished",
        "date_published", "pubdate", "publishdate", "dc.date.issued",
    }
    for element in tree.xpath("//meta"):
        key = (element.get("property") or element.get("name") or "").strip().lower()
        if key in published_keys:
            candidates.append(element.get("content"))
    for element in tree.xpath("//*[@itemprop]"):
        itemprops = element.get("itemprop", "").lower().split()
        if "datepublished" in itemprops:
            candidates.append(
                element.get("content") or element.get("datetime")
                or " ".join(element.itertext())
            )
    for script in tree.xpath(
        "//script[translate(@type, 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', "
        "'abcdefghijklmnopqrstuvwxyz')='application/ld+json']"
    ):
        try:
            data = json.loads(script.text or "")
        except (TypeError, ValueError):
            continue
        candidates.extend(_json_ld_publication_dates(data))
    return next(
        (normalised for candidate in candidates
         if (normalised := _normalise_publication_date(candidate))),
        None,
    )


def _markdown_destination(url):
    # Parentheses are escaped so plain Markdown links remain unambiguous.
    return quote(url, safe=":/?#[]@!$&'*+,;=%-._~")


def _article_images(tree, archived_url):
    """Collect image links and captions from the most article-like region."""
    roots = tree.xpath(
        "//*[@itemprop='articleBody'] | //article | //main"
    )
    if not roots:
        return []
    root = max(roots, key=lambda element: len(" ".join(element.itertext())))

    images = []
    seen = set()
    source_attributes = (
        "data-src", "data-lazy-src", "data-original", "data-original-src",
        "data-actualsrc", "src",
    )
    for image in root.iter("img"):
        source = next(
            (image.get(name) for name in source_attributes if image.get(name)),
            None,
        )
        if not source and image.get("srcset"):
            source = image.get("srcset").split(",", 1)[0].strip().split()[0]
        if not source:
            picture_sources = image.xpath("../source[@srcset]/@srcset")
            if picture_sources:
                source = picture_sources[0].split(",", 1)[0].strip().split()[0]
        if not source:
            continue

        destination = urljoin(archived_url, source.strip())
        if urlsplit(destination).scheme not in {"http", "https"} or destination in seen:
            continue
        seen.add(destination)

        destination = _markdown_destination(destination)
        markdown = f"[image]({destination})"
        captions = image.xpath("ancestor::figure[1]//figcaption")
        caption = (
            " ".join(" ".join(captions[0].itertext()).split())
            if captions else None
        )
        images.append((destination, markdown, caption))
    return images


def _find_markdown_close_paren(text, start):
    depth = 0
    quote_char = None
    index = start
    while index < len(text):
        char = text[index]
        if char == "\\":
            index += 2
            continue
        if quote_char:
            if char == quote_char:
                quote_char = None
        elif char in {"'", '"'}:
            quote_char = char
        elif char == "(":
            depth += 1
        elif char == ")":
            if depth == 0:
                return index
            depth -= 1
        index += 1
    return None


def _parse_markdown_image(text, start):
    """Return the destination and end offset for one balanced Markdown image."""
    index = start + 2
    label_depth = 1
    while index < len(text):
        char = text[index]
        if char == "\\":
            index += 2
            continue
        if char == "[":
            label_depth += 1
        elif char == "]":
            label_depth -= 1
            if label_depth == 0:
                break
        index += 1
    if index >= len(text) or index + 1 >= len(text) or text[index + 1] != "(":
        return None

    index += 2
    while index < len(text) and text[index].isspace():
        index += 1
    if index >= len(text):
        return None

    if text[index] == "<":
        destination_start = index + 1
        index = destination_start
        while index < len(text):
            if text[index] == "\\":
                index += 2
                continue
            if text[index] == ">":
                destination = text[destination_start:index]
                index += 1
                while index < len(text) and text[index].isspace():
                    index += 1
                if index < len(text) and text[index] == ")":
                    return destination, index + 1
                closing = _find_markdown_close_paren(text, index)
                return (destination, closing + 1) if closing is not None else None
            index += 1
        return None

    destination_start = index
    depth = 0
    while index < len(text):
        char = text[index]
        if char == "\\":
            index += 2
            continue
        if char == "(":
            depth += 1
        elif char == ")":
            if depth == 0:
                return text[destination_start:index], index + 1
            depth -= 1
        elif char.isspace() and depth == 0:
            destination = text[destination_start:index]
            while index < len(text) and text[index].isspace():
                index += 1
            if index < len(text) and text[index] == ")":
                return destination, index + 1
            closing = _find_markdown_close_paren(text, index)
            return (destination, closing + 1) if closing is not None else None
        index += 1
    return None


def _is_escaped(text, index):
    backslashes = 0
    index -= 1
    while index >= 0 and text[index] == "\\":
        backslashes += 1
        index -= 1
    return backslashes % 2 == 1


def _resolve_markdown_image_links(body, archived_url):
    """Resolve and rewrite embedded image tokens, leaving ordinary links alone."""
    output = []
    cursor = 0
    search_from = 0
    while True:
        start = body.find("![", search_from)
        if start < 0:
            break
        search_from = start + 2
        if _is_escaped(body, start):
            continue
        parsed = _parse_markdown_image(body, start)
        if not parsed:
            continue
        raw_url, end = parsed
        try:
            parts = urlsplit(raw_url)
            if parts.scheme in {"http", "https"}:
                destination = raw_url
            elif parts.scheme:
                continue
            else:
                destination = urljoin(archived_url, raw_url)
                if urlsplit(destination).scheme not in {"http", "https"}:
                    continue
        except ValueError:
            continue
        output.append(body[cursor:start])
        output.append(f"[image]({_markdown_destination(destination)})")
        cursor = end
        search_from = end
    output.append(body[cursor:])
    return "".join(output)


def _insert_image_before_caption_paragraph(body, image_link, caption):
    blocks = re.split(r"(\n[ \t]*\n)", body)
    for index in range(0, len(blocks), 2):
        if " ".join(blocks[index].split()) == caption:
            blocks[index] = image_link + "\n\n" + blocks[index]
            return "".join(blocks), True
    return body, False


def _caption_paragraph_index(body, caption):
    blocks = re.split(r"(\n[ \t]*\n)", body)
    for index in range(0, len(blocks), 2):
        if " ".join(blocks[index].split()) == caption:
            return index
    return None


def _insert_caption_after_image_paragraph(body, image_link, caption):
    blocks = re.split(r"(\n[ \t]*\n)", body)
    for index in range(0, len(blocks), 2):
        if image_link in blocks[index]:
            blocks[index] = blocks[index].rstrip() + "\n\n" + caption
            return "".join(blocks)
    return body.rstrip() + "\n\n" + caption


def _preserve_article_images(body, tree, archived_url):
    """Normalize extracted images and retain each article figure's caption."""
    body = _resolve_markdown_image_links(body, archived_url)
    additions = []
    for destination, markdown, caption in _article_images(tree, archived_url):
        if markdown in body:
            if caption and _caption_paragraph_index(body, caption) is None:
                body = _insert_caption_after_image_paragraph(body, markdown, caption)
            continue
        caption_index = _caption_paragraph_index(body, caption) if caption else None
        if caption_index is not None:
            body, inserted = _insert_image_before_caption_paragraph(
                body, markdown, caption
            )
            if inserted:
                continue
        addition = markdown
        if caption:
            addition += f"\n\n{caption}"
        additions.append(addition)
    if additions:
        body = body.rstrip() + "\n\n" + "\n\n".join(additions)
    return body


def _extract(html, archived_url, requested_url):
    try:
        from lxml import etree
        from lxml import html as lxml_html
    except ImportError:
        return {
            "status": "missing",
            "stderr": "",
            "stdout_chars": 0,
        }
    try:
        tree = lxml_html.fromstring(html)
    except (etree.LxmlError, ValueError, AssertionError, TypeError) as e:
        return {
            "status": "parser_error",
            "error_type": type(e).__name__,
            "error": "could not inspect the archive.is response",
        }
    title, sample, challenge_markup = _page_signals(tree)
    status, message = _archive_error(title, sample, challenge_markup)
    if status:
        return {"status": status, "error": message}

    stdout_capture, stderr_capture = io.StringIO(), io.StringIO()
    with warnings.catch_warnings(), contextlib.redirect_stdout(
        stdout_capture
    ), contextlib.redirect_stderr(stderr_capture):
        warnings.simplefilter("ignore")
        try:
            import trafilatura
        except ImportError:
            return {
                "stderr": stderr_capture.getvalue(),
                "stdout_chars": len(stdout_capture.getvalue()),
                "status": "missing",
            }
        try:
            body = trafilatura.extract(
                tree,
                url=archived_url,
                output_format="markdown",
                include_comments=False,
                include_tables=True,
                include_images=True,
                include_formatting=True,
                include_links=True,
            )
            metadata = trafilatura.extract_metadata(tree, default_url=archived_url)
        except (ValueError, TypeError, UnicodeError, etree.LxmlError) as e:
            return {
                "status": "parser_error",
                "error_type": type(e).__name__,
                "error": "could not extract article content from the archive.is page",
                "stderr": stderr_capture.getvalue(),
                "stdout_chars": len(stdout_capture.getvalue()),
            }

    if body:
        body = _preserve_article_images(body, tree, archived_url)
    article_metadata, metadata_verified = _metadata(metadata, requested_url)
    if metadata_verified:
        article_metadata["published"] = _article_published_date(tree)
    return {
        "status": "ok",
        "body": body,
        "metadata": article_metadata,
        "metadata_verified": metadata_verified,
        "copy_date": _copy_date(sample),
        "stderr": stderr_capture.getvalue(),
        "stdout_chars": len(stdout_capture.getvalue()),
    }


def main():
    try:
        header = sys.stdin.buffer.readline(_MAX_HEADER_BYTES + 1)
        if len(header) > _MAX_HEADER_BYTES or not header.endswith(b"\n"):
            raise ValueError("invalid request header")
        request = json.loads(header)
        length = request["html_length"]
        if type(length) is not int or length < 1 or length > MAX_ARCHIVE_HTML_BYTES:
            raise ValueError("invalid HTML length")
        html = sys.stdin.buffer.read(length)
        if len(html) != length:
            raise ValueError("incomplete HTML body")
        result = _extract(html, request["archived_url"], request["requested_url"])
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as e:
        print(f"invalid extractor request: {type(e).__name__}", file=sys.stderr)
        return 2
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False).encode("utf-8"))
    sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
