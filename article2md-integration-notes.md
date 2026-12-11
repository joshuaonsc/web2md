# article2md integration notes

This file tracks the article converter's scope and implementation decisions.
The article path is separate from the Reddit scraper and its design history.

## Goal

Expose article-to-Markdown conversion through the existing `article_to_markdown`
MCP tool. A caller can omit the vault choice or select one explicitly in natural
language; omitted choices use the default.

## Current implementation

- Default and only implemented vault: `archive.is`.
- MCP interface: `article_to_markdown(url, vault="archive.is")`.
- CLI interface: `python article2md.py URL [-o DIR] [--vault archive.is]`.
- The fetcher looks up the newest saved archive copy. It does not submit a
  request to create a snapshot and does not silently switch vaults.
- Trafilatura extracts article Markdown, links, formatting, tables, images, and
  available author, publication, and date metadata.
- Embedded images are included as links; image files are not downloaded.
- Retrieval notes identify archive-sourced content and any text truncation.
- Trafilatura is constrained to `>=1.12.2,<2` because the repository supports
  Python 3.9 and the current 2.x release requires Python 3.10 or newer.

## Request handling

- Validate the submitted article URL before fetching.
- Build the archive lookup URL as `https://archive.is/newest/<article URL>`.
- Disable automatic redirects; validate every redirect and restrict it to the
  archive.is service's supported hostnames.
- Use a 180-second fetch budget, 5/20-second connect/read timeouts, an 8 MiB
  HTML response cap, and a 140,000-character extracted-body cap.
- Return failures through `Article2MdError`, which the CLI and MCP tool already
  convert to user-visible errors.

## Vaults to add later

- `smry.ai`
- `removepaywall.com`
- `1ft.io`
- `removepaywalls.com`
- `archive.org`

Each vault needs its own route and response handling before it is added to the
supported-value list. A summary must not be represented as the complete
article. Keep any provider-specific partial-content note explicit.

## Change boundaries

- Preserve the existing tool name and read-only annotations.
- Update article tool schema, article documentation, and article design notes
  as the implementation changes.
- Do not change `reddit_to_markdown`, Reddit scraping behavior, or the Reddit
  design records.
- Keep the MCP SDK pin and project version unchanged.

## Branch and pull request

Work on the `article_to_markdown` branch and open a pull request targeting
`main`. Do not merge the pull request as part of this work.
