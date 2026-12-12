"""Isolated Trafilatura worker for article2md.

This entry point intentionally imports no MCP server or application modules.
It receives a length-prefixed HTML document on stdin and returns one JSON
object on stdout.
"""

import codecs
import contextlib
import io
import json
import re
import sys
import warnings
from datetime import datetime
from email.message import Message
from urllib.parse import quote, urljoin, urlsplit
from article2md_limits import MAX_ARCHIVE_HTML_BYTES

_MAX_HEADER_BYTES = 16 * 1024
_SAMPLE_CHARS = 4096
_HTML_META_TAG_RE = re.compile(rb"<meta\b[^>]*>", re.IGNORECASE)
_HTML_CHARSET_RE = re.compile(
    rb"\bcharset\s*=\s*['\"]?\s*([a-z0-9._:-]+)", re.IGNORECASE
)
_HTML_META_ATTR_RE = re.compile(
    rb'''\s*([^\s=/>]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?'''
)
_XML_ENCODING_RE = re.compile(
    rb"^\s*<\?xml\b[^>]*?\bencoding\s*=\s*['\"]([^'\"]+)",
    re.IGNORECASE,
)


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


def _bom_html_charset(html):
    if html.startswith(codecs.BOM_UTF32_BE) or html.startswith(codecs.BOM_UTF32_LE):
        return "utf-32"
    if html.startswith(codecs.BOM_UTF8):
        return "utf-8"
    if html.startswith(codecs.BOM_UTF16_BE) or html.startswith(codecs.BOM_UTF16_LE):
        return "utf-16"
    return None


def _normalise_charset(charset):
    if not charset:
        return None
    if isinstance(charset, bytes):
        charset = charset.decode("ascii", errors="ignore")
    try:
        return codecs.lookup(str(charset).strip()).name
    except LookupError:
        return None


def _document_html_charset(html):
    """Return the declared charset, if a valid XML or HTML declaration exists."""
    prefix = html[:4096]
    xml_declaration = _XML_ENCODING_RE.search(prefix)
    if xml_declaration:
        return _normalise_charset(xml_declaration.group(1))
    for tag in _HTML_META_TAG_RE.findall(prefix):
        attributes = {}
        for match in _HTML_META_ATTR_RE.finditer(tag[5:-1]):
            name = match.group(1).decode("ascii", errors="ignore").lower()
            value = next(
                (part for part in match.groups()[1:] if part is not None), b""
            )
            attributes[name] = value
        if "charset" in attributes:
            return _normalise_charset(attributes["charset"])
        if (
            attributes.get("http-equiv", b"").strip().lower() == b"content-type"
        ):
            content_charset = _HTML_CHARSET_RE.search(attributes.get("content", b""))
            if content_charset:
                return _normalise_charset(content_charset.group(1))
    return None


def _response_charset(content_type):
    if not content_type:
        return None
    header = Message()
    header["content-type"] = content_type
    charset = header.get_content_charset()
    if not charset:
        return None
    return _normalise_charset(charset)


def _detected_html_charset(html):
    """Prefer UTF-8, then use requests' installed charset detector."""
    try:
        html.decode("utf-8")
        return "utf-8"
    except UnicodeDecodeError:
        pass

    try:
        from charset_normalizer import from_bytes

        match = from_bytes(html[:100_000]).best()
    except ImportError:
        match = None
    if match and match.encoding:
        try:
            return codecs.lookup(match.encoding).name
        except LookupError:
            pass
    # Windows-1252 is the HTML-compatible fallback for undecorated legacy
    # pages when the optional detector cannot identify a more specific codec.
    return "windows-1252"


def _parse_html_tree(html, content_type, lxml_html):
    # Match browser precedence: BOM, HTTP charset, document declaration,
    # followed by UTF-8-first detection. Keep the input as bytes so XML
    # declarations are accepted by lxml's HTML parser.
    encoding = (
        _bom_html_charset(html)
        or _response_charset(content_type)
        or _document_html_charset(html)
        or _detected_html_charset(html)
    )
    parser = lxml_html.HTMLParser(encoding=encoding)
    return lxml_html.fromstring(html, parser=parser)


def _markdown_destination(url):
    # Parentheses are escaped so plain Markdown links remain unambiguous.
    return quote(url, safe=":/?#[]@!$&'*+,;=%-._~")


def _article_image_root(tree):
    roots = tree.xpath(
        "//*[@itemprop='articleBody'] | //article | //main"
    )
    if not roots:
        return None
    return max(roots, key=lambda element: len(" ".join(element.itertext())))


def _inside_element(element, root):
    return root is not None and (
        element == root or any(ancestor == root for ancestor in element.iterancestors())
    )


def _image_groups(root, archived_url, article_root=None):
    """Collect document images grouped with their figure captions."""
    groups = []
    group_by_figure = {}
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
        if urlsplit(destination).scheme not in {"http", "https"}:
            continue
        figure = image.xpath("ancestor::figure[1]")
        key = figure[0] if figure else image
        group = group_by_figure.get(key)
        if group is None:
            captions = figure[0].xpath(".//figcaption") if figure else []
            caption = (
                " ".join(" ".join(captions[0].itertext()).split())
                if captions else None
            )
            group = {
                "destinations": [],
                "links": [],
                "caption": caption,
                "in_article_region": False,
            }
            group_by_figure[key] = group
            groups.append(group)
        if _inside_element(image, article_root):
            group["in_article_region"] = True

        destination = _markdown_destination(destination)
        markdown = f"[image]({destination})"
        if destination not in group["destinations"]:
            group["destinations"].append(destination)
            group["links"].append(markdown)
    return [group for group in groups if group["links"]]


def _document_images(tree, archived_url):
    """Collect all page images, marking which may be restored if omitted."""
    return _image_groups(tree, archived_url, _article_image_root(tree))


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


def _resolve_markdown_image_links(body, archived_url, image_destinations):
    """Normalize known page images and preserve text before ordinary links."""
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
        normalized_destination = _markdown_destination(destination)
        output.append(body[cursor:start])
        if normalized_destination in image_destinations:
            output.append(f"[image]({normalized_destination})")
        else:
            # Trafilatura can join a prose exclamation mark directly to a
            # normal link, making it look like Markdown image syntax. Keep the
            # bang visible and turn the remainder back into an ordinary link.
            output.append("\\" + body[start:end])
        cursor = end
        search_from = end
    output.append(body[cursor:])
    return "".join(output)


def _preserve_article_images(body, tree, archived_url):
    """Normalize page images, retain kept captions, and restore article images."""
    groups = _document_images(tree, archived_url)
    image_destinations = {
        destination for group in groups for destination in group["destinations"]
    }
    body = _resolve_markdown_image_links(body, archived_url, image_destinations)
    blocks = [
        {"text": block}
        for block in re.split(r"\n[ \t]*\n", body.strip())
        if block.strip()
    ]

    # Keep captions for pictures the extractor retained anywhere on the page.
    # Only article-region figures may add picture links that the extractor lost.
    groups_to_preserve = [
        group for group in groups
        if group["in_article_region"] or any(
            link in block["text"]
            for link in group["links"] for block in blocks
        )
    ]

    # Associate existing duplicate captions with figures in document order.
    # New captions are not candidates for a later figure with the same text.
    original_caption_blocks = {}
    for group in groups_to_preserve:
        caption = group["caption"]
        if caption and caption not in original_caption_blocks:
            original_caption_blocks[caption] = [
                block for block in blocks
                if " ".join(block["text"].split()) == caption
            ]
    caption_offsets = {}

    def block_position(block):
        return next(
            (index for index, candidate in enumerate(blocks) if candidate is block),
            None,
        )

    for group in groups_to_preserve:
        caption = group["caption"]
        if group["in_article_region"]:
            links = tuple(group["links"])
        else:
            links = tuple(
                link for link in group["links"]
                if any(link in block["text"] for block in blocks)
            )

        caption_block = None
        if caption:
            offset = caption_offsets.get(caption, 0)
            candidates = original_caption_blocks.get(caption, [])
            if offset < len(candidates):
                caption_block = candidates[offset]
            else:
                caption_block = {"text": caption}
            caption_offsets[caption] = offset + 1

        missing = [
            link for link in links
            if not any(link in block["text"] for block in blocks)
        ]

        caption_index = block_position(caption_block) if caption_block else None
        if caption_index is not None:
            blocks.pop(caption_index)

        existing_image_indices = [
            index for index, block in enumerate(blocks)
            if any(link in block["text"] for link in links)
        ]
        if missing:
            insert_at = (
                max(existing_image_indices) + 1
                if existing_image_indices else
                min(caption_index, len(blocks)) if caption_index is not None else
                len(blocks)
            )
            for link in missing:
                blocks.insert(insert_at, {"text": link})
                insert_at += 1

        if caption_block is not None:
            image_indices = [
                index for index, block in enumerate(blocks)
                if any(link in block["text"] for link in links)
            ]
            if image_indices:
                blocks.insert(max(image_indices) + 1, caption_block)
            elif block_position(caption_block) is None:
                blocks.append(caption_block)

    return "\n\n".join(block["text"] for block in blocks)


def _extract(html, archived_url, requested_url, content_type=None):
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
        tree = _parse_html_tree(html, content_type, lxml_html)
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
        content_type = request.get("content_type")
        if content_type is not None and not isinstance(content_type, str):
            raise ValueError("invalid content type")
        result = _extract(
            html, request["archived_url"], request["requested_url"], content_type
        )
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as e:
        print(f"invalid extractor request: {type(e).__name__}", file=sys.stderr)
        return 2
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False).encode("utf-8"))
    sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
