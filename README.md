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

## Usage

```bash
python reddit2md.py "https://www.reddit.com/r/subreddit/comments/abc123/post_title/"
```

Quote the URL to prevent shell interpretation of special characters. The script writes a `.md` file named after the post slug to the current directory and prints the filename to stdout.

## Limitations

- Threads with more than ~500 visible comments will contain `[+N collapsed]` markers where Reddit defers loading. Expanding these requires authenticated `/api/morechildren` calls.
- Unauthenticated requests are rate-limited (~10/min). Use sparingly.
- The `poll_data` field is undocumented and may change without notice. Vote counts on live polls are often hidden until close.

## License

MIT
