# reddit2md

Convert Reddit threads to a Markdown file for archiving or LLM ingestion. Uses Reddit's public `.json` endpoint, so no API key or OAuth setup is required.

## Features

- Renders post body, metadata, and full nested comment tree as Markdown
- Handles polls (options, vote counts, percentages, close timestamp)
- Auto-names the output file from the post title
- Expands **depth-truncated** branches ("continue this thread") via `--expand-deep`
- Expands **breadth-truncated** branches ("load more comments") via `--expand-wide`, using the `/api/morechildren` endpoint and reconstructing the reply tree from the flat response
- Honors Reddit's rate-limit headers: on a `429`, waits until the reported reset (`Retry-After` or `x-ratelimit-reset`) plus a small buffer and retries, rather than failing immediately
- Marks any branch it still could not fetch with an explicit `[INCOMPLETE: ...]` line, so gaps are always visible instead of silent

## Requirements

- Python 3.8+
- `requests`

```bash
pip install requests
```

## Setup

No setup required. On first run, the script generates a random User-Agent string (e.g. `anon-a3f9b2c1d4e5f6a7/1.0`) and caches it at `~/.reddit2md_ua` for reuse on subsequent runs. This isolates your traffic into a stable rate-limit bucket without identifying you.

To override with a custom User-Agent, set the `REDDIT_USER_AGENT` environment variable:

```bash
export REDDIT_USER_AGENT="script:myclient:1.0 (by /u/yourusername)"
```

To regenerate the cached identifier, delete `~/.reddit2md_ua` and rerun.

## Usage

```bash
python reddit2md.py URL [-o DIR] [--expand-deep] [--expand-wide] [--full] [--delay SECONDS] [--buffer SECONDS]
```

Quote the URL to prevent shell interpretation of special characters. The script writes a `.md` file named after the post slug and prints its path to stdout.

### Flags

| Flag | Default | Meaning |
| --- | --- | --- |
| `-o`, `--output-dir DIR` | `.` | Directory to save the `.md` file. |
| `--expand-deep` | off | Recursively fetch depth-truncated "continue this thread" branches (one extra request per branch). |
| `--expand-wide` | off | Fetch breadth-truncated "load more comments" stubs via `morechildren` (batched in groups of 100). This is what fills in `+N sibling comments not fetched`. |
| `--full` | off | Shorthand for `--expand-deep --expand-wide` (fetch everything; slowest, heaviest on the rate limit). |
| `--delay SECONDS` | `2.0` | Minimum spacing between expansion requests. Time spent rendering/parsing between requests counts toward this, so the actual wait is only the remainder. Raise it if you keep hitting `429`; lower it toward `0` only if authenticated. |
| `--buffer SECONDS` | `1.0` | Extra seconds added on top of Reddit's reported reset before retrying after a `429`, so the script resumes just after the window clears instead of a hair too early. |

Run `python reddit2md.py --help` for the generated flag list.

**Examples:**

```bash
# Save to current directory (top-level comments only, no expansion)
python reddit2md.py "https://www.reddit.com/r/python/comments/abc123/post_title/"

# Save to a specific directory
python reddit2md.py "https://www.reddit.com/r/python/comments/abc123/post_title/" -o ~/notes

# Fetch deep "continue this thread" branches only
python reddit2md.py "https://www.reddit.com/r/python/comments/abc123/post_title/" --expand-deep

# Fetch everything, with conservative pacing for the unauthenticated rate limit
python reddit2md.py "https://www.reddit.com/r/python/comments/abc123/post_title/" --full --delay 3 --buffer 2
```

## Incompleteness markers

The script never drops comments silently. Anything it does not fetch is written into the Markdown as one of:

- `[INCOMPLETE: +N sibling comments not fetched (re-run with --expand-wide)]` — a "load more comments" stub left unexpanded because `--expand-wide`/`--full` was not set.
- `[INCOMPLETE: +N comments in continued chain not fetched (re-run with --expand-deep)]` — a "continue this thread" stub left unexpanded because `--expand-deep`/`--full` was not set.
- `[INCOMPLETE: +N sibling comments — fetch failed: <reason>]` / `[INCOMPLETE: +N comments — fetch failed: <reason>]` — expansion was attempted but the request ultimately failed (e.g. `HTTP 429` after retries were exhausted). Re-running later typically fills these in.

## Limitations

- **Unauthenticated rate limit.** Reddit aggressively rate-limits the unauthenticated `.json` endpoint; the exact ceiling isn't published and appears to allow some burst before throttling (an observed run got roughly 75 requests through before the first `429`). `--full` on a large thread issues many requests and will be slow. The script honors `Retry-After`/`x-ratelimit-reset` and retries (up to 6 times per request) with a buffer, so transient throttling self-recovers; only branches that still fail after retries are left as `fetch failed: HTTP 429` markers.
- **No OAuth.** Authenticating with a registered Reddit app would raise the ceiling to ~100 requests/min and make `--full` far faster, but it is not currently implemented. Unauthenticated `.json` responses also do not always include the `x-ratelimit-*` headers, so reset-aware timing is most accurate when those headers are present.
- **No resume/caching.** Each run rebuilds the entire file from scratch and re-fetches everything; there is no incremental resume from a previous partial run.
- **`morechildren` counts are approximate.** Reddit's `+N` count includes nested descendants, so a successful expansion may return fewer top-level siblings than `N`; the remainder come back as further nested stubs (which are expanded recursively) or were deleted. This is expected, not data loss.
- **Polls.** The `poll_data` field is undocumented and may change without notice. Vote counts on live polls are often hidden until close.

## Notes

For personal archiving and research use. Respect Reddit's terms of service and rate limits.

## License

MIT
