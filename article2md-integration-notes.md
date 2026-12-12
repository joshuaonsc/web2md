# article2md integration notes

This file tracks implementation details and follow-up work for the article
converter. The durable design decisions are recorded in `DESIGN.md`; user-facing
behavior is described in `README.md`.

## Current interface

- MCP tool: `article_to_markdown(url, vault="archive.is")`.
- The vault defaults to `archive.is`; it is the only supported schema value and
  only implemented provider. Unknown or failing providers return a flagged
  error and never trigger a provider fallback.
- CLI: `python article2md.py URL [-o DIR] [--vault archive.is]`.
- The archive lookup uses the newest saved copy and does not submit a request
  to create a snapshot.

## Retrieval and result handling

- Validate the submitted URL and each manually followed redirect. Redirects
  must use HTTPS and an archive.is supported hostname.
- Accept only a final HTTP 200 response. The archive fetch and isolated
  extraction have hard limits defined in `article2md_limits.py`.
- Serialize article fetches. A caller that cannot acquire the lock receives a
  busy error.
- Import Trafilatura only during extraction. A missing dependency or unusable
  article response becomes an `Article2MdError` and a flagged MCP tool error.
- Published dates come only from explicit metadata in the article HTML
  (including Open Graph, microdata, and JSON-LD), never from the archive banner
  or other page text. Metadata is returned when its source URL is on the
  submitted host, or when a timestamped final archive address embeds a URL on
  that host and the metadata URL points at the archive. Archive host names are
  omitted from the article's site field.
- Return the archive copy URL in the document header. Retrieval notes preserve
  the original requested URL, vault name, archive-copy date (or `unknown`), a
  note when the embedded source address identifies a different page than the
  requested URL, link/image destinations (which may point to the original site
  or archive), and any truncation. Prefer a valid fourteen-digit snapshot
  timestamp in the final archive address; otherwise, use a visible saved or
  archived banner date. Do not infer a time zone from an address timestamp.
- Include the processing log and `[size]` line in the MCP result. Trim the
  article body at a Markdown boundary so the complete response stays below
  the configured result cap, closing an open code fence when needed.
- Image files are not downloaded. Embedded image syntax becomes plain
  `[image](url)` links to match the Reddit converter when the destination
  matches any address for a picture in the page. Collect `src`, each lazy or
  original source attribute, every `srcset` candidate, and sources within
  `<picture>`. Keep the address Trafilatura emitted in place and count a match
  against any alias as that picture being present, so it is not restored twice.
  Ordinary links stay links. If Trafilatura joins a prose exclamation mark to
  an ordinary link, the output escapes the mark so it remains visible and the
  link stays clickable. Parentheses in image destinations are escaped.
  Relative destinations are resolved against the archive copy before
  deduplication. Captions are retained per figure as their own paragraphs
  after that figure's last image, even when captions repeat. This applies
  wherever Trafilatura kept a picture; only restoring pictures it dropped is
  restricted to the selected article region. If the page has no `article`,
  `main`, or `articleBody` region, the supplement adds no page-chrome images.
- Select HTML encoding in browser order: byte-order mark, response
  `Content-Type` charset, document declaration, then UTF-8-first detection.
  Decode with Python's codec, remove any XML declaration that could override
  the selected codec, then re-encode as UTF-8 for lxml. Encoding failures
  become clean parser errors rather than worker tracebacks.
- Read the archive response in 1 KiB chunks so the network deadline and
  cancellation are checked between chunks. Raw extractor stderr is written to
  the server window; the client log reports its line count without exposing
  local paths.
- Trafilatura 2.4.0 is the version validated for this implementation, and the
  dependency range is `>=2.4,<3`. The project requires Python
  3.10+ for the command line and server. The dependency is declared in
  `requirements.txt` and `pyproject.toml`.

## Follow-up

- Implement each additional provider with its own URL handling, response
  checks, metadata behavior, and explicit completeness notes before listing it
  as a supported vault: `smry.ai`, `removepaywall.com`, `1ft.io`,
  `removepaywalls.com`, and `archive.org`.
- Keep future article changes out of `reddit_to_markdown` behavior and the
  Reddit design history.
