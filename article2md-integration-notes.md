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
- Return the archive copy URL in the document header. Retrieval notes preserve
  the original requested URL, vault name, archive-copy date (or `unknown`),
  link/image destinations (which may point to the original site or archive),
  and any truncation.
- Include the processing log and `[size]` line in the MCP result. Trim the
  article body at a Markdown boundary so the complete response stays below
  the configured result cap, closing an open code fence when needed.
- Image files are not downloaded. Image links and available captions stay in
  the Markdown body.
- Trafilatura remains constrained to `>=1.12.2,<2` to retain Python 3.9
  support; the dependency is declared in `requirements.txt` and
  `pyproject.toml`.

## Follow-up

- Implement each additional provider with its own URL handling, response
  checks, metadata behavior, and explicit completeness notes before listing it
  as a supported vault: `smry.ai`, `removepaywall.com`, `1ft.io`,
  `removepaywalls.com`, and `archive.org`.
- Keep future article changes out of `reddit_to_markdown` behavior and the
  Reddit design history.
