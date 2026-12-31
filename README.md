# web2md

Web pages to Markdown, for archiving or LLM ingestion. Each converter works from the command line and as a tool on the project's MCP server, so an assistant such as Claude can run it on demand.

web2md has two converters. **reddit2md** turns Reddit threads into Markdown. **article2md** returns an article’s text and metadata as Markdown. It can read saved copies and direct publisher sources, with a selectable source per call. Neither converter needs a Reddit account, API key, or OAuth setup.

[DESIGN.md](DESIGN.md) records why it is built the way it is: the constraints, each design decision with the commits that carry it, a sample result, and the trials that led to them.

> **2026-05-31 migration note.** Reddit disabled unauthenticated access to its `.json` endpoints at the CDN level (every request now returns HTTP 403 "blocked by network security"), and new OAuth app registration is gated behind a manual approval process. reddit2md now defaults to a **Playwright backend** that renders the standard thread page in headless Chromium and scrapes the DOM. The legacy HTTP/JSON backend is preserved behind `--backend json` (CLI) / `backend="json"` (MCP) in case Reddit rolls the lockdown back — it is faster and lighter when it works. Both backends feed the same markdown converter, so output is identical regardless of source.

## Features

- Renders post body, metadata, and the full nested comment tree as Markdown
- Keeps the shape of what people wrote: numbered lists keep their numbers (starting where the page starts them), a list inside a list stays inside it, tables come out as Markdown tables, and code blocks keep their indentation. Struck-out text, superscripts and spoilers keep their marks, written as they are typed on Reddit: `~~struck~~`, `^(raised)`, `>!hidden!<`. A bulleted list someone wrote is bulleted with `*`: the reply tree's own bullet is `-`, so every `-` in the tree opens a comment, and a list that closes a comment cannot run into the replies under it. A comment that opens with a list, a table, a quote or a code block starts it on a line of its own, below its author, so that a Markdown reader takes it for what it is
- Loads Reddit's lazy-rendered comment feed by scrolling, then expands **depth-truncated** ("continue this thread" / "N more replies") and **breadth-truncated** ("more comments" / "load more") branches via `--expand-deep` / `--expand-wide` / `--full`
- Preserves deleted/removed comments (showing Reddit's own notice, e.g. "Comment removed by moderator") and counts them, so reply subthreads beneath a deleted parent are never lost. A comment in which nothing could be read is labelled `[no text captured]`, not passed off as removed
- Marks what it does not read. The tool reads text only: an image, GIF or video in a comment, and a post that is an image, a gallery, a video or a link, each leave a marker with its address where it stood (`[image](url)`, `[gif](url)`, `[video](url)`, `[gallery of 3 images](url)`, `[link: site](url)`), and a post that was deleted or removed says so under its title
- Auto-names the output file from the post title
- Reports coverage explicitly — a `## Coverage Notes` section (Playwright) that states whether the capture is complete, or inline `[INCOMPLETE: ...]` markers (legacy JSON) — so nothing is dropped silently
- Reads a post's poll: every option with its votes and share once the poll has closed; the options, the votes so far and the closing time while it is open
- Legacy JSON backend honors Reddit's rate-limit headers, waiting out a `429` and retrying rather than failing immediately

## Requirements

- Python 3.10+ for the command line and MCP server
- `playwright>=1.48,<1.57` (Reddit's default backend and the FT, WSJ and NYT article sources), `requests`, and `trafilatura` (article extraction)
- For the MCP server, version 1 of the `mcp` SDK (`mcp>=1.27,<2`, as `requirements-server.txt` has it). Version 2 renamed the modules `server.py` imports, so the server does not start on it yet.

```bash
pip install -r requirements.txt
playwright install chromium   # one-time download of the Chromium binary
```

Keep Playwright below 1.57 for now. Playwright 1.57 changed its default
Chromium download to Chrome for Testing, which crashes in this runtime.

No session cookies, API keys, or Reddit account credentials are required.

## Setup

For `ft_app` and the default browsers for `wsj_referrer` and `nyt_bpc`, run `playwright install chromium` after upgrading Playwright. These isolated browsers use [WebSocket routing](https://playwright.dev/python/docs/api/class-browsercontext#browser-context-route-web-socket), available from Playwright 1.48, to block WebSocket connections.

The Playwright backend needs the Chromium binary, downloaded once via `playwright install chromium` (see above). Nothing else to configure — page loads use a realistic 1280×800 viewport and a browser-like locale/timezone to reduce bot-detection signals.

The legacy `--backend json` path generates a random User-Agent string (e.g. `anon-a3f9b2c1d4e5f6a7/1.0`) on first use and caches it at `~/.reddit2md_ua`. This isolates your traffic into a stable rate-limit bucket without identifying you. To override it, set `REDDIT_USER_AGENT`:

```bash
export REDDIT_USER_AGENT="script:myclient:1.0 (by /u/yourusername)"
```

To regenerate the cached identifier, delete `~/.reddit2md_ua` and rerun. (This affects only the JSON backend; the Playwright backend ignores it.)

## Usage

```bash
python reddit2md.py URL [-o DIR] [--backend {playwright,json}] [--expand-deep] [--expand-wide] [--full] [--delay SECONDS] [--buffer SECONDS] [--nav-delay SECONDS]
```

Quote the URL to prevent shell interpretation of special characters. The script writes a `.md` file named after the post slug and prints its path to stdout.

For an article page, use:

```bash
python article2md.py URL [-o DIR] [--vault {archive.is,ft_app,wsj_referrer,wapo_crawler,nyt_bpc}] [--snapshot COPY]
python article2md.py "https://news.example.com/city/a-story" --snapshot latest_readable
python article2md.py "https://www.ft.com/content/12345678-90ab-4cde-8f01-234567890abc" --vault ft_app
```

Both the CLI and `article_to_markdown` read exactly one source per call.

| `vault` | What it reads |
| --- | --- |
| `archive.is` (default) | One saved copy selected by `snapshot`. |
| `ft_app` | The article in the Financial Times web app, in a fresh signed-out Chromium session. |
| `wsj_referrer` | A direct WSJ read in isolated Chromium or, by local opt-in, regular Google Chrome on macOS. |
| `wapo_crawler` | A direct Washington Post request with the crawler headers identified by BPC. |
| `nyt_bpc` | A dated New York Times article in fresh headless Chromium by default, or regular Google Chrome on macOS by local opt-in. |

Choose an archive copy with `--snapshot` on the CLI or `snapshot` on
`article_to_markdown`. Omit it for direct publisher sources.

| `snapshot` | What the tool does |
| --- | --- |
| `newest` (tool and CLI default) | Read only the newest save. |
| `latest_readable` | Try at most three saved copies, newest first. Stop at the first readable one. |
| A 14-digit UTC string such as `"20260403091530"` | Read only the copy saved at 09:15:30 UTC on April 3, 2026. Reject a different time. |

The [project instructions](web2md_project_instructions.txt) select
`latest_readable` for archive reads unless you request a specific copy.
The tool follows the archive's **prior** link only when a verified save
holds a known check, consent or error page, no article text, or a likely
preview. Such pages are known by their wording in English and fifteen other
languages, listed in [article2md_notices.py](article2md_notices.py).
All copies share one 90-second network budget. A live archive challenge,
HTTP error or unverifiable copy stops the search. No new save is requested.

The Retrieval Notes give the selected save time and list any skipped copies
with dates and reasons. On failure, the error includes the same skipped-copy
history. An older copy can predate corrections. A paid page showing just one
or two short paragraphs may be a preview. Single-copy requests keep that text
with a warning. None of these checks can establish that an article is complete.

When sentences of the page's article are missing from the returned text, the
Retrieval Notes count them and give the opening words of the first few. A page
that does not mark its article is checked only where the story can be told from
the rest of the page. On a page in English that marks its article they also name
a list of links that is missing when a sentence of the text leads into it or a
heading is left with nothing under it. Other lost lists and lost headings are
not reported. A Washington Post page read directly is held against its own source
text, and the call fails if any is missing.

`wsj_referrer` reads `wsj.com` or `www.wsj.com` directly. The default
(`WEB2MD_WSJ_BROWSER=chromium`) uses fresh, signed-out headless Chromium with
the referrer identified by BPC. It needs neither your Chrome profile nor an
installed extension. Both browser options use the shared Markdown extractor.
A publisher check, sign-in prompt or possible preview can still stop a read.
The tool never tries another browser or source after a refusal.

**Using regular Google Chrome for WSJ on macOS.** Only enable this for
trusted MCP callers. Anyone who can call the tool can then open WSJ articles
in your regular Chrome session and read the article text available to that
session. Chrome uses its usual history, cookies, extensions, redirects and
network settings. The isolated browser's network restrictions do not apply.

Set `WEB2MD_WSJ_BROWSER=chrome` in the launcher's `.env` and restart the
server. For the CLI, prefix the command with that setting. Keep using
`vault="wsj_referrer"`. The browser choice is local and cannot be set by
an MCP caller. Supply a direct article link with its article ID. Use the
clean link if a sharing query contains encoded characters.

Chrome must be installed in a logged-in macOS desktop session. The first
read may prompt you to allow the launching app to control Google Chrome
under **System Settings → Privacy & Security → Automation**. No remote
debugging or JavaScript from Apple Events setting is needed.

Each call opens a new Chrome window, saves the rendered page to a private
temporary file, and closes the tab it created if it still shows that story.
The worker checks the saved address, canonical link, and article body. It
passes the story and selected metadata to the extractor and removes the
temporary file. It does not read the profile directory or export cookies.
To switch back, remove the setting and restart the server.

The project instructions select `wsj_referrer` for WSJ links unless another
source is requested. The CLI and MCP defaults remain `archive.is` when the
vault argument is omitted.

`wapo_crawler` reads a Washington Post article directly using BPC's Googlebot
user agent, Google referrer and `X-Forwarded-For` header. It extracts the
publisher's verified, unrestricted article data and reports a restricted
preview or a publisher check as an error. The request does not need a browser,
an installed extension or a saved archive copy. The project instructions
select this source for Post links unless another source is requested. A
failure does not automatically switch to the archive.

`nyt_bpc` reads a dated New York Times article directly. The default
(`WEB2MD_NYT_BROWSER=chromium`) uses fresh, signed-out headless Chromium,
a desktop Chrome user agent and matching client hints, and selected NYT
metering blocks from BPC's rule. It uses no installed extension or profile.
A publisher verification page can stop this browser before any text loads.
The tool never switches browsers or sources after a refusal.

**Using regular Google Chrome for NYT on macOS.** Enable this only if you
trust every caller to open NYT articles and read the text available in your
Chrome session. Chrome uses its usual history, cookies, extensions, redirects
and network access. The isolated browser's network restrictions do not apply.

Set `WEB2MD_NYT_BROWSER=chrome` in the launcher's `.env` and restart the
server. Keep using `vault="nyt_bpc"`. The setting is independent of WSJ
and cannot be chosen by an MCP caller. To try a single CLI call, run

```bash
WEB2MD_NYT_BROWSER=chrome python article2md.py 'https://www.nytimes.com/2026/12/13/business/china-us-rare-earths.html' --vault nyt_bpc
```

Use a direct dated `.html` link with a simple path and query. Chrome must
be installed in a logged-in Mac desktop session. If prompted, allow the
launching app to control Google Chrome under **System Settings → Privacy
& Security → Automation**. No remote debugging or JavaScript from Apple
Events is needed.

Each call opens a new window, saves the rendered page in a private temporary
folder and closes its own tab if it still shows the requested story. The
worker checks both saved addresses and the canonical link, passes only the
identified story and selected public metadata to the extractor, and removes
the capture. It never reads the profile directory or exports cookies.
Both browsers reject recognized checks and likely previews, including NYT's
`optimistic-truncator` marker. These checks cannot guarantee completeness.
Remove the setting and restart the server to restore the default.

For `ft_app`, supply an HTTP or HTTPS address on `ft.com`, `www.ft.com`
or `app.ft.com` with the path `/content/<UUID>`. Only the article ID goes
into the HTTPS app address. The tool leaves your browser and its extensions
alone. It requires the Playwright Chromium installation above. A sign-in
screen, unavailable article or mismatched ID ends the call with an error.
The project instructions select `ft_app` for these links unless the user
chooses another source. Omitting the argument still selects `archive.is`.

For `ft.com` and `www.ft.com`, the project instructions ask the model to
remove tracking parameters before calling the tool. Both the CLI and MCP
tool remove any remaining `syn-*`, `utm_*`, `fbclid`, `gclid`, `campaign_id`
and `ad_id` parameters before the archive lookup. When they do, the Retrieval
Notes show the submitted URL, the names removed and the URL used for lookup.

### Flags

| Flag | Default | Meaning |
| --- | --- | --- |
| `-o`, `--output-dir DIR` | `.` | Directory to save the `.md` file. |
| `--backend {playwright,json}` | `playwright` | Fetching backend. `playwright` renders the page in headless Chromium and scrapes the DOM (required since the 2026-05-31 lockdown). `json` is the legacy HTTP fetcher, kept for if/when Reddit restores the `.json` endpoints. |
| `--expand-deep` | off | Expand depth-truncated branches. Playwright clicks inline "N more replies" stubs and, for chains past Reddit's depth cutoff, navigates the "continue this thread" permalink pages and merges their subtrees back into the tree. The JSON backend refetches each branch. |
| `--expand-wide` | off | Expand breadth-truncated "load more comments" stubs. Playwright clicks them; the JSON backend uses `morechildren` (batched in groups of 100). This is what fills in `+N sibling comments not fetched`. |
| `--full` | off | Shorthand for `--expand-deep --expand-wide` (fetch everything; slowest). |
| `--delay SECONDS` | `2.0` | **Playwright:** seconds to wait between expansion clicks, to avoid tripping client-side rate limiting / bot detection. **JSON:** minimum spacing between expansion requests (elapsed render/parse time counts toward it); raise it if you keep hitting `429`. |
| `--buffer SECONDS` | `1.0` | **Playwright:** extra seconds added on top of `--delay` after each expansion click to absorb slow renders. **JSON:** extra seconds added on top of Reddit's reported reset before retrying after a `429`. |
| `--nav-delay SECONDS` | same as `--delay` | **Playwright:** seconds to pause before loading each "continue this thread" page. Separate from `--delay` so those page loads can be paced on their own: lowering it speeds up deep-link-heavy threads without loosening the pacing of expansion clicks. |
| `--max-runtime SECONDS` | none | **Playwright:** soft time budget. When exceeded, the scrape stops expanding and writes whatever it has with an *expansion incomplete* note, instead of running unbounded. Default is no limit (CLI); the MCP server defaults to 210s so it returns partial data inside the 240-second limit Claude places on a tool call. |

Run `python reddit2md.py --help` for the generated flag list.

The Playwright backend also accepts Reddit app **share links** (`https://www.reddit.com/r/<sub>/s/<code>`); it follows the redirect in-browser to the canonical thread.

**Examples:**

```bash
# Save to current directory (top-level comments only, no expansion)
python reddit2md.py "https://www.reddit.com/r/python/comments/abc123/post_title/"

# Save to a specific directory
python reddit2md.py "https://www.reddit.com/r/python/comments/abc123/post_title/" -o ~/notes

# Fetch deep "continue this thread" branches only
python reddit2md.py "https://www.reddit.com/r/python/comments/abc123/post_title/" --expand-deep

# Fetch everything (clicks every "more replies" / "more comments" stub)
python reddit2md.py "https://www.reddit.com/r/python/comments/abc123/post_title/" --full --delay 3 --buffer 2

# Use the legacy JSON backend (only works if Reddit restores .json access)
python reddit2md.py "https://www.reddit.com/r/python/comments/abc123/post_title/" --full --backend json
```

## MCP Server

`server.py` is the web2md [MCP](https://modelcontextprotocol.io) server, built on FastMCP. It exposes `reddit_to_markdown` for Reddit threads and `article_to_markdown` for article pages. The Reddit tool takes the same parameters as the CLI — `url`, `expand_deep`, `expand_wide`, `full`, `delay`, `buffer`, and `backend` (default `"playwright"`) — and returns Markdown plus its coverage notes and processing log. The article tool takes `url`, optional `vault` (default `"archive.is"`) and optional `snapshot` (default `"newest"`). It returns article Markdown with available metadata, image links, retrieval notes, and a processing log ending in the total result size. For an FT article, set `vault="ft_app"` to read the app directly. For a direct WSJ request, use `vault="wsj_referrer"`. For a direct NYT request, use `vault="nyt_bpc"`. Both tools are annotated as read-only, and failures are returned as flagged MCP tool errors.

```bash
pip install -r requirements-server.txt   # installs mcp on top of requirements.txt
playwright install chromium
python server.py                          # serves streamable-http on 127.0.0.1:3000
```

By default the server answers only callers on the same machine. Giving it a public address takes a token: see [Who can call the server](#who-can-call-the-server).

The server launches Chromium once and **keeps it warm across calls**, so each scrape avoids cold-start overhead; the legacy `json` backend runs off the event loop. Each scrape is bounded by a soft time budget (default 210s, override with the `REDDIT2MD_MAX_RUNTIME` env var; `0` disables) so a deep-link-heavy thread returns partial data with an *expansion incomplete* note instead of being killed by the client's request timeout. A step still under way when it runs out is cut short 15 seconds later, and a browser tab that hangs or crashes costs its own page, not the scrape. Claude's connector allows a tool call 240 seconds and discards a late result whole; the default sits below that limit by those 15 seconds plus delivery time. Keep any override under your client's limit by the same margin. The pause before each "continue this thread" page follows the call's `delay` unless the `REDDIT2MD_NAV_DELAY` env var sets it separately (seconds; `0` removes the pause).

The server runs **one scrape at a time**. A call that arrives while another is running waits for it, and the wait comes out of the waiting call's own time budget, because its client has been counting since the call was made. Such a call comes back with whatever it had time to collect and an *expansion incomplete* note that names the wait, or, when less than 30 seconds of its budget remain, fails with a `server busy` message. For complete results, send one thread at a time.

### Who can call the server

Three settings decide it. Set them in the environment, or in `.env` when you use the launcher below.

| Setting | Default | Meaning |
| --- | --- | --- |
| `WEB2MD_TOKEN` | empty | A secret that every request has to carry. At least 16 characters; `python -c 'import secrets; print(secrets.token_urlsafe(32))'` makes one. |
| `WEB2MD_HOST` | `127.0.0.1` | The interface to listen on. The default is this machine only; a tunnel running on the same machine still reaches it. |
| `WEB2MD_PORT` | `3000` | The port. |

What follows from them:

- **No token (the default).** Only callers on the same machine are answered, and only when the request is addressed to it by name (`localhost` or `127.0.0.1`). A request that arrives through a tunnel carries the tunnel's public name and is refused with HTTP 421. This is the setting for a client that runs on the same machine.
- **With a token.** A request is answered only if it carries the token, whatever name it was addressed to, so the server can sit behind a tunnel. Without the token the answer is HTTP 401. The token is accepted as `Authorization: Bearer <token>`, as the bare token in `Authorization`, or in `X-API-Key` or `X-Auth-Token`. It is never accepted in the address.
- **`WEB2MD_HOST=0.0.0.0` and no token.** The server answers anyone who can reach it, as it did before version 2. The server says so in its window when it starts. Use it only on a network you trust.

When the server starts it writes one line saying which of these applies and which version of the code it is running.

To use a token with Claude, add the connector and give it the token in the form its dialog offers:

- **Sign-in method: API key.** Enter the token alone and send it as `Authorization: Bearer`. Claude adds the word `Bearer` itself.
- **Request headers.** Use the header name `authorization` and the value `Bearer <your token>`. Claude sends the value exactly as entered.

A connector's authentication cannot be edited afterwards, so a connector that was added without the token has to be removed and added again. Another client, such as one for a local model or another provider, can send the token in any of the headers listed above.

### Calling the tools from a program

Every result names its outcome in one word, so a program need not read the sentences around it. [`web2md_outcomes.py`](web2md_outcomes.py) says what each word means and what to do next. Those words and meanings stay as they are; the sentences may be reworded.

- **A failed call** is flagged as an error. Its text gives the reason after `FAILED: ` and, on the line below the reason, `Outcome: ` with one of `busy`, `refused`, `unreachable`, `timeout`, `not_found`, `unreadable`, `bad_request` or `internal`.
- **A finished call** has `[outcome] ` with its word on the last line but one of the processing log, above `[size]`. For a thread it is `complete`, `incomplete` or `partial_scope`. For an article it is `ok`, `gaps`, `cut`, `possible_preview` or `very_short`.

Both also carry a `[server]` line at the top of the log with the version, the commit the server was started from and the date of the project instructions, for example `[server] web2md 2.0, commit 455fa97, instructions 2026-12-17 16:20`. When the folder has changed since, the line ends by saying how: the commit it is at now, `newer article code is in use` when a file that each article call reads from disk was edited, and `a restart is owed` when a file the server holds was.

A call with a missing argument or an unknown `vault` is turned away before the tool runs. It is flagged as an error too and has none of these lines.

### Launcher (macOS)

`start-web2md.sh` starts the server and a `cloudflared` tunnel together, each in its own Terminal window, and keeps the Mac awake (`caffeinate`) while the server runs. The values that differ from one machine to the next, the virtualenv folder and the tunnel's name, come from a `.env` file next to the script, which git ignores:

```bash
cp .env.example .env    # then edit .env
./start-web2md.sh
```

Leave `WEB2MD_TUNNEL` empty to start the server alone. Opening Terminal windows is the macOS-only part: `./start-web2md.sh server` and `./start-web2md.sh tunnel` run one piece each in the current terminal, on Linux as well. Settings in `.env`, including `REDDIT2MD_MAX_RUNTIME` and `REDDIT2MD_NAV_DELAY`, reach the server only when it is started through the launcher.

### Project instructions for Claude

[`web2md_project_instructions.txt`](web2md_project_instructions.txt) is the text of the instructions for a Claude project that summarises Reddit threads and articles through this server: how to call each tool, how to read the notes that come with a result, and how to triage failures. Add the server to Claude as a custom connector, create a project, and paste the file into the project's instructions.

These instructions were last edited on the date in their first line. Advice on writing project instructions changes over time, so they may no longer be the best-performing version: check the date, and adapt them if practice has moved on.

## Coverage notes

The tool never drops comments silently, and it always tells you whether the scrape is complete.

**Playwright backend.** Each cycle the tool scrolls to pull in Reddit's lazy-loaded comment feed and (with `--expand-deep`/`--expand-wide`/`--full`) clicks "more replies"/"more comments" stubs (controls only: a link that leads to another page is never clicked, whatever its words), repeating until two consecutive cycles add no new comments (the tree has settled) or a 50-cycle safety limit is hit. Each cycle waits for the page's network to go quiet; if some request never finishes, that wait times out once and is dropped for the rest of the page, so a stalled connection costs ten seconds, not ten per cycle (the processing log says when this happens). With `--expand-deep`, it then follows the "continue this thread" permalink pages (recursively, up to a 150-page cap) and merges those subtrees in. Only real cutoffs cost a page load: Reddit gives every comment that has replies a hidden "More replies" link to its own page, and those are skipped when the replies are already on the page. Real cutoffs are followed before threads Reddit shows only in part, and a continuation page expands only what hangs off comments not seen before, so branches an earlier page delivered are not loaded twice. A continuation page is small and arrives whole, so one cycle that adds nothing ends it; it gets the usual two only if a control was clicked on it. The walk stops at the first page Reddit refuses (HTTP 429 or 403, a block page, a login wall) instead of asking for the rest. The processing log has one line per page followed, with what it added or why it failed, and times the main page and the whole run. It then appends a `## Coverage Notes` section containing **exactly one** completeness marker (so completeness can be read mechanically, never inferred):

- **Complete** (`all expansion controls exhausted`) — a fully-expanded run (`--full`) that hit no limits and in which every page finished loading. When the captured count is notably below Reddit's reported count, the note attributes the gap to deleted/removed/ghost comments Reddit doesn't render, *not* missed content. (This matters because Reddit's reported count and the captured count rarely agree, so a raw count comparison is misleading — completeness, not the count, is the thing to check.)
- **Incomplete** (`expansion incomplete (…)`) — a cap was hit, a stub stalled, the time budget ran out, a deep-link page failed to load, or a page never showed comments it should have; real comments may be missing. That covers a "load more" control that never answered, a thread that shows none of the comments Reddit reports, a continuation page without the comment it is for, and controls left alone because `--expand-wide` was not given. When pages failed, the note says why (`HTTP 429 ×2`, `page load timed out ×1`, …), and when the time budget ran out or Reddit refused a page it says how many continuation pages were left unvisited. The page of a deleted or removed comment that Reddit shows empty does not count, since no re-run can fill it; a line of its own says so. The marker ends with what to do next: re-running may recover the rest, except after a time-budget stop (a re-run starts from the beginning) or when Reddit refused pages (re-running at once can lengthen a block).
- **Not fully expanded** (`depth expansion not requested`) — you scraped without `--expand-deep`/`--full`, so "continue this thread" branches weren't followed; re-run with it for complete coverage.

The count can also come out *above* Reddit's. Reddit leaves deleted and removed comments out of the count it reports, while the tool keeps them as placeholders wherever replies hang off them, so an old thread can yield more comments than reported. The marker then says how many of the captured comments are placeholders (`267 comments captured of 231 reported (41 of the captured are placeholders for deleted or removed comments, which Reddit's count leaves out)`).

Informational lines may appear *in addition to* the marker, never instead of it:

- `Followed N 'continue this thread' deep-link(s)` — the continuation pages loaded.
- `Marked but not read: …` — what the thread held that was left as a marker: the post's image, gallery, video or GIF, the page a link post points to, and the images, GIFs and videos in comments.
- `N comment(s) had no text or media the scraper could read …` — how many comments are labelled `[no text captured]`.

**Pages left out, and scraping one branch.** When a scrape could not load every "continue this thread" page (the time budget ran out, Reddit refused a page, or a page failed), the notes end with `Pages not loaded (N)`: one line per page, with its address and whose comment it hangs under. Each is one comment's own page, holding the replies under it that the capture lacks. Open one to read them, or give the address to the tool (CLI or MCP): a comment's address scrapes that one branch, the comment and everything under it. A branch is reported as a branch (`[one branch of the thread: …]` under the title, and `N comments captured from one branch of the thread …` in the notes) and is not counted against the whole thread. For a removed comment Reddit may show the whole thread at that address; the result is then counted as the thread, and the notes say so.

**JSON backend (legacy).** Anything it does not fetch is written inline as one of:

- `[INCOMPLETE: +N sibling comments not fetched (re-run with --expand-wide)]` — a "load more comments" stub left unexpanded because `--expand-wide`/`--full` was not set.
- `[INCOMPLETE: +N comments in continued chain not fetched (re-run with --expand-deep)]` — a "continue this thread" stub left unexpanded because `--expand-deep`/`--full` was not set.
- `[INCOMPLETE: +N sibling comments — fetch failed: <reason>]` / `[INCOMPLETE: +N comments — fetch failed: <reason>]` — expansion was attempted but the request ultimately failed (e.g. `HTTP 429` after retries were exhausted). Re-running later typically fills these in.

## Limitations

- **The token is one shared secret.** Whoever holds it can call the server and make it load Reddit threads or read saved articles and FT app pages from your connection; there are no separate users and nothing records who called. Keep the token out of anything you publish, and change it (then add the connector again) if it may have leaked. See [Who can call the server](#who-can-call-the-server).
- **Article retrieval uses one source.** The tool handles one article at a time, limits rendering, extraction and result size, and never creates a snapshot or switches sources. A live archive error ends the call. With `latest_readable`, the tool can skip a failed save and check an earlier copy. FT app results depend on the article being readable while signed out. The result includes plain image links and captions where available. Interactive graphics may be represented by thumbnails. The tool never saves image files.
- **Playwright is slower per page.** A headless render is ~3–10 s per thread versus ~200 ms for the old JSON fetch, and `--expand-deep` loads a full extra page for each "continue this thread" continuation. Focused continuation pages use a lighter, faster settle than the main feed, so even 30+ deep-link threads stay manageable; `--max-runtime` (and the MCP server's 210s default) caps the worst case by returning partial data with an *expansion incomplete* note rather than running unbounded. The MCP server keeps one warm Chromium across calls to avoid cold-starts.
- **DOM scraping is markup-dependent.** Extraction targets Reddit's current `<shreddit-*>` web components. If Reddit ships a markup change, the selectors in `reddit2md_page_js.py` and `reddit2md_settings.py` may need updating; a failed render surfaces as a structured error or an empty/partial result with notes, not silent garbage.
- **Bot detection.** If Reddit serves a login wall, CAPTCHA, or "blocked by network security" interstitial, the Playwright backend detects it and returns a structured failure rather than garbage HTML. The browser is launched with light headless-fingerprint hardening, but a block here is **IP/session-level, upstream of the browser** — it is not fixable by `--delay`/`--buffer` or an immediate retry (which can escalate it). It tends to be intermittent; retry later, from a different network, or via an authenticated/proxied egress. A refusal on the thread page itself fails the scrape; a refusal on a "continue this thread" page ends the walk there, and the scrape returns what it has with an *expansion incomplete* note.
- **Comment-count delta.** With `--expand-deep`/`--full`, the Playwright backend follows "continue this thread" deep-link pages (recursively, up to a 150-page cap), so a fully-expanded scrape should land close to Reddit's reported count. A residual shortfall is comments Reddit counts but renders on no page; a surplus is deleted/removed comments, which are preserved as placeholders but left out of Reddit's count. On extremely large threads the deep-link cap can still leave the deepest branches truncated; whenever the captured count falls notably short — or the cap is hit — the tool appends a coverage note saying so.
- **Images are marked, not read.** The tool never looks at a picture, a GIF or a video, and never opens the page a link post points to; it leaves a marker with the address. Whether anything looks at them is up to whoever reads the Markdown.
- **Open polls.** A poll is read from the page as a visitor who has not voted sees it. While it is open Reddit shows such a visitor the options, the votes cast so far and the closing time, but no votes per option, so the output has none and says why. They appear once the poll has closed. If a poll cannot be read at all, the post is labelled `[poll not captured]` and the Coverage Notes say so. (The legacy JSON backend read polls from Reddit's undocumented `poll_data` field.)
- **Threads too big for one call.** A scrape gets one call and one time budget. A thread of about 1,000 comments needs roughly 300 seconds at the default pace against the server's 210, so it comes back incomplete, with the pages it did not reach listed (see Coverage notes). Those branches can be scraped one at a time by their addresses; carrying a scrape on across calls is not implemented.
- **Result size is measured, not trimmed.** A client caps how large a tool result may be; Claude's connector takes about 150,000 characters. The server does not cut a result to fit. It writes each result's length on the last line of the processing log and on its closing line in its own window. That line is the last thing in a result, so a result that reaches a client without it was cut short on the way; the project instructions tell the reading model to say so. Measured so far: about 100 characters a comment on a thread of short answers, 180 on a discussion thread and 450 on a page of long advice, so a few hundred long comments can reach that cap inside the time budget.
- **No resume/caching.** Each run rebuilds the entire file from scratch; there is no incremental resume from a previous partial run.
- **The page has to stay the thread that was opened.** If the browser ends up on another thread while a page is being read, that page is not used: the scrape fails if it was the thread page, and a continuation page is counted as failed. Another thread's comments are never returned under the requested one's name.
- **Legacy JSON backend rate limits.** When usable, `--backend json` is subject to Reddit's unauthenticated rate limit: it honors `Retry-After`/`x-ratelimit-reset` and retries (up to 6 times per request) with a buffer, leaving only branches that still fail as `fetch failed: HTTP 429` markers. As of 2026-05-31 this backend returns HTTP 403 for all requests.

## Tests

A pytest suite that needs no network (`tests/`) covers the conversion and coverage logic (tree assembly, the coverage-note completeness markers, multi-paragraph rendering, the backend dispatcher), the "continue this thread" pacing and merge, progress reporting, the command line's error handling, and what the MCP server shows a client (tool labelling, unchanged parameters, error results, the time-budget setting), checked over an in-memory MCP connection. The server tests are skipped when `mcp` is not installed. One file, `tests/test_fake_reddit.py`, runs the real scraper in headless Chromium against a fake Reddit answered from inside the test (which links cost a page load, hidden inline loaders, failed pages); it is skipped when Chromium is not installed. Article tests cover URL validation, synthetic FT pages rendered in Chromium, archive responses and redirects, bounded extraction, metadata and dates, cancellation, truncation, vault schema, and MCP results. Article network and extraction tests use local fixtures and fake responses, and test guards fail on attempted network access.

```bash
pip install pytest
pytest
```

The same suite runs on GitHub on every push (`.github/workflows/tests.yml`).

## Notes

For personal archiving and research use. Respect Reddit's terms of service and rate limits.

## License

MIT
