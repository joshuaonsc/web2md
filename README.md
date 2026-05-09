# reddit2md

Convert Reddit threads to a Markdown file for archiving or LLM ingestion. Uses Reddit's public `.json` endpoint, so no API key or OAuth setup is required.

## Features

- Renders post body, metadata, and full nested comment tree as Markdown
- Handles polls (options, vote counts, percentages, close timestamp)
- Auto-names the output file from the post title
- Marks collapsed comment branches that exceed Reddit's default depth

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
python reddit2md.py URL [-o DIR] [--expand-deep]
```

Quote the URL to prevent shell interpretation of special characters. The script writes a `.md` file named after the post slug and prints its path to stdout.

**Examples:**

```bash
# Save to current directory
python reddit2md.py "https://www.reddit.com/r/python/comments/abc123/post_title/"

# Save to a specific directory
python reddit2md.py "https://www.reddit.com/r/python/comments/abc123/post_title/" -o ~/notes

# Recursively fetch deep "continue this thread" branches
python reddit2md.py "https://www.reddit.com/r/python/comments/abc123/post_title/" --expand-deep
```

Run `python reddit2md.py --help` for the full flag list.

## Limitations

- Threads with sibling overflow (very long comment lists) contain `[INCOMPLETE: +N sibling comments not fetched]` markers. Expanding these requires authenticated `/api/morechildren` calls and is not currently supported.
- Without `--expand-deep`, depth-truncated branches show as `[INCOMPLETE: +N comments in continued chain not fetched (re-run with --expand-deep)]`. With the flag, each deep branch costs one additional HTTP request.
- Unauthenticated requests are rate-limited (~10/min). `--expand-deep` on a thread with many deep chains may hit this limit; failed branches show as `[INCOMPLETE: ... fetch failed: HTTP 429]` rather than crashing.
- The `poll_data` field is undocumented and may change without notice. Vote counts on live polls are often hidden until close.

## Notes

For personal archiving and research use. Respect Reddit's terms of service and rate limits.

## License

MIT
