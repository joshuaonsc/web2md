# web2md: design notes

These notes describe version 2.0 and the changes since its release.

web2md turns web pages into Markdown for a language model to read. Its Reddit
converter, `reddit2md`, turns a thread into one Markdown document. Its article
converter, `article2md`, reads saved copies and direct publisher pages. Both
are MCP tools. Decisions 5.17–5.21 and 5.23–5.27 cover articles.
The README says how to use the tools.

## 1. What it is for

Two goals, in this order:

1. **A tool I use.** I paste the address of a thread or an article into a
   Claude project, Claude calls the tool, checks the result against a written
   protocol, and summarises it.
2. **A worked example of building a product with an AI coding agent.** Section
   7 describes the loop most of its changes came out of.

Not goals: packaging it for other people to install, writing to Reddit, signing
in to Reddit, supporting other browsers, or describing images.

## 2. The constraints that shaped it

| Constraint | Where it comes from | What it forced |
| --- | --- | --- |
| Reddit's unauthenticated `.json` endpoints return HTTP 403 since 2026-05-31 | Observed | Render the page in headless Chromium and read the result. The old JSON fetcher is kept, unused. |
| No account, cookies or API key | Original brief | The tool sees what a logged-out visitor sees. |
| Claude's connector allows a tool call 240 seconds | Its documentation | A soft budget of 210 seconds. At the budget the scrape stops and returns what it has, marked incomplete. |
| A call that runs over returns nothing | Observed in June 2026. Those calls failed at about 300 seconds, and the gap between that and the documented 240 was never explained | The budget is set against the documented figure, which is the lower of the two. |
| A tool result is limited to about 150,000 characters | The same documentation, which does not say whether a larger result is cut or refused | The result is sent once, as text. The server's toolkit would otherwise send it a second time as structured data. Nothing trims a result to fit, and each result's length is recorded (5.14). |
| Reddit blocks automated browsers by address, intermittently | Observed | Pace page loads, recognise a block, and stop at the first refusal. |
| The first reader is a model, the second a person | Goal 1 | Completeness is stated in fixed phrases a model can match. Whatever is left out is noted. |

Reddit's API was not an alternative. The brief ruled out accounts and keys, and
when the `.json` endpoints closed, registering a new application for the API
was behind manual approval.

## 3. Shape of the system

```
Claude project, with the instructions file pasted in
        |   MCP tool call: reddit_to_markdown(url, full=True)
        v
Cloudflare tunnel --> server.py   FastMCP over streamable HTTP, port 3000
                          |       one warm Chromium, one scrape at a time,
                          |       210-second budget, a log per call
                          v
                  reddit2md_playwright.py --> reddit.com
                          |       the thread page, then one page per
                          |       "continue this thread" cut-off
                          v
                  reddit2md.py: to_md()
                          |
                          v
        Markdown + "## Coverage Notes" + "## Processing Log"
```

For an article, `article2md.py` selects a saved copy or asks `article2md_ft.py`
to render the FT article. Both pass the page to `article2md_extract.py` in a
process of its own. The result ends with "## Retrieval Notes" and the same log.

| File | Role |
| --- | --- |
| `reddit2md_playwright.py` | The browser backend: owns the browser session and runs a scrape from start to finish (5.22). |
| `reddit2md_time.py` | How long each step of a scrape may take (5.6). |
| `reddit2md_settings.py` | The backend's settings: its waits, its caps, and how the browser presents itself. |
| `reddit2md_page_js.py` | The scripts run inside the page: read, click, scroll, count, collect links. |
| `reddit2md_expand.py` | The passes that load one page's comments. |
| `reddit2md_continuation.py` | The walk over "continue this thread" pages. |
| `reddit2md_listing.py` | The listing built from what was read: the post, the labels, the tree of comments. |
| `reddit2md_coverage.py` | What a scrape records as it runs, and the Coverage Notes written from it. |
| `reddit2md.py` | Command line, the shared Markdown converter, and the legacy JSON backend. |
| `server.py` | The MCP server and its Reddit and article tools. |
| `web2md_outcomes.py` | The kinds of outcome a call can have, and what each one means (5.1). |
| `web2md_version.py` | Which version of the code is running, and whether the folder has moved on since (5.12). |
| `web2md_project_instructions.txt` | What the reading model is told: how to call the tool and how to read its output. |
| `article2md.py` | The article side: command line, address check, archive fetch, and Markdown layout. |
| `article2md_ft.py` | Renders one article in the FT web app and checks its identity (5.23). |
| `article2md_extract.py` | Extracts article Markdown, pictures and captions from either source (5.19, 5.20). |
| `article2md_notices.py` | How error, check, block and consent pages speak in languages other than English (5.24). |
| `article2md_limits.py` | The article side's time and size limits. |
| `start-web2md.sh` | Starts the server and the tunnel on macOS. |
| `tests/` | The test suite (section 6). |

### Terms

Each of these has one meaning in the rest of the document.

- **Thread page.** The page at a thread's address: the post and the comments
  Reddit shows with it.
- **Loader.** A control on a page, such as "3 more replies" or "View more
  comments", that brings more comments into the same page when clicked.
- **Cut-off.** A point where Reddit stops showing a chain of replies on a page
  and links to the rest. The tool's notes call these "continue this thread"
  links.
- **Continuation page.** The page such a link opens. It is one comment's own
  page and holds that comment with the replies under it.
- **Branch.** A comment with all the replies under it. A continuation page
  holds one branch.
- **Placeholder.** A deleted or removed comment that Reddit still shows because
  replies hang under it.
- **Coverage Notes.** The section after the comments in every result that says
  how complete the capture is.
- **Vault.** The source selected for an article, either a public archive or the FT web app.
- **Snapshot.** A copy of one article saved by the archive at a particular time.
- **Retrieval Notes.** The section after an article that says where the text
  came from.

### What a result looks like

This is a whole result, the tool's own output for a small made-up thread
served to the scraper from memory. It shows the two layers of 5.15, the
completeness phrase of 5.1 in the Coverage Notes, the version of the code at the
top of the log (5.12), and on the last two lines the outcome in one word (5.1)
and the result's length (5.14). A test regenerates it and fails if this copy no longer
matches what the tool writes.

````text
# The ridge or the lake first?

<https://www.reddit.com/r/test/comments/p1/title/>

*u/weekend_planner in r/test — 5 pts, 5 comments*

*Recorded: 2026-12-09T20:59:37-06:00*

Two days and one car. Which would you do first?

---
## Comments

- **u/ridge_first** (41): The ridge. Start before seven and you have it to yourself.
  - **u/lake_person** (12):

    > Start before seven

    Two things to know:

    * the gate opens at six
    * the car park is full by eight
    - **u/ridge_first** (5): Fair. ~~Seven~~ six, then.

- **u/mapnerd** (8): The view from the top:

  [image](https://preview.redd.it/a-fake-thread-v0-ridge.jpeg?width=4032&format=pjpg&auto=webp&s=c15eb926e8dd)

- **u/[deleted]** (2): Comment deleted by user


---
## Coverage Notes

- Marked but not read: 1 image in comments. Each is marked where it appears, as [image](url), [gif](url), [video](url) or [link: site](url).
- 5 comments captured of 5 reported; all expansion controls exhausted (no 'more replies', 'load more', or 'continue this thread' deep-links remaining). Capture complete.

---
## Processing Log
```
[server] web2md 2.0, commit 455fa97, instructions 2026-12-17 16:20
[load] cycle 1: 5 comments in DOM, clicked 0 stub(s)
[load] cycle 2: 5 comments in DOM, clicked 0 stub(s)
[load] cycle 3: 5 comments in DOM, clicked 0 stub(s)
[main] thread page: 5 comments (1.4s)
[deeplink] main page: 0 cutoff page(s) and 0 partly shown thread(s) to load
[done] 5 comments, 0 continuation page(s), 1.4s
[outcome] complete
[size] this result: 1553 characters, log included
```
````

A live page also gives the date of its post. It then stands above the time of
the scrape and on the same clock, as `*Posted: 2018-07-25T12:13:36-05:00*`. A
page that gives no date, or one that cannot be read, gets no such line.

## 4. How a scrape runs

1. Check the address is a Reddit thread, a share link, or one comment's own
   page.
2. Open the page and note its address before touching anything on it.
3. Make passes over the page: scroll to pull in lazy-loaded comments, click
   the loaders, wait, count comments. Stop after two passes in a row that add
   nothing.
4. Read the post, its poll if it has one, and every comment out of the page as
   a flat list. Each comment carries its own id and its parent's.
5. Collect the links worth following (5.2), cut-offs first, and visit their
   continuation pages one at a time, with a pause before each, merging what
   each adds by id.
6. Build the tree from parent ids, write the Markdown, and append the Coverage
   Notes and the log.

A scrape of a 180-comment thread takes about 75 seconds, and one of a
400-comment thread about three minutes. A 1,000-comment thread does not fit in
one call (5.6).

### How it behaves toward Reddit

- It reads public thread pages as a logged-out visitor. It has no account,
  cookie or API key, and it does not post, vote or sign in.
- It loads one page at a time and pauses before each continuation page, two
  seconds by default. The 400-comment scrape above was 33 page loads over three
  minutes.
- The browser reports itself as desktop Chrome. Since a block in June 2026 the
  properties that mark a browser as automated are also hidden
  ([`68cbb29`][68cbb29]). That does nothing against a block by address.
- When Reddit refuses a page (HTTP 429 or 403, a block page, a CAPTCHA or a
  login wall) the scrape stops there and reports the refusal, and its note
  tells the reader not to run it again right away. The scraper does not solve
  CAPTCHAs, sign in, change its address or retry a refused page. A block page
  is known by its words, and they are looked for only where no post is shown:
  in a thread they are something a commenter wrote.
- During development, live pages are loaded one at a time and sparingly. The
  tests use no network.

## 5. Decisions, and what each rests on

Each decision ends with the commits that carry it.

### 5.1 Completeness is stated in fixed phrases

Every result carries exactly one of three phrases: `all expansion controls
exhausted`, `expansion incomplete (...)`, or `depth expansion not requested`.
The reading model is told to trust the phrase over the count, because the
count Reddit reports and the count captured disagree in both directions. One
thread came back 69 of 72, complete: Reddit counts comments no page renders.
Another came back 267 of 231, complete: Reddit leaves deleted comments out of
its count, and 41 of them were still in the tree as placeholders. The note now
says so in those words, because a model given "267 of 231" and no reason
invented one.

Since the phrase outranks the count, it has to be earned. It used to mean that
no page and no click had failed, and a page can fall short without either. On
made-up pages a "View more comments" control that never answered gave 20 of 400
comments under the complete phrase, and a thread that rendered none of its 500
gave the same. Four things are now checked on every page: that no loader is
left whose comments nothing else can bring, that none of the loaders' own
requests failed and left no loader behind to show for it, that the links to
further pages could be read, and that a comment's own page shows that comment or
the replies to it. A loader that failed is made good by its comment's own page,
where there is one. A thread that shows no comment although Reddit reports some
is incomplete too.

The thread of 267 comments was read again with these checks (2026-12-30). None
of its 51 loaders was left over, and the capture was the same 267. One page
stood out: a removed comment with "1 more reply" under it, whose own page came
with nothing on it. No re-run can fill such a page, so it does not make the
result incomplete, and a line in the notes says what was found there. It is
told by the feed for that comment being there and empty, and by the comment
being marked as deleted or removed in the thread. Pages of other comments also
promise a reply and show none. One of them was watched for 25 seconds and
nothing came, so those replies are ones Reddit counts and does not show.

A program that calls the tools needs something it can match without reading a
sentence that may be reworded. So each result of either tool also gives its
outcome in one word from a fixed list. A failed call has it on the line below
its reason, and a finished one above the size in its log. What a caller can do
next is what sets the kinds apart: `busy` and `refused` both mean that nothing
came back, and a call can be repeated soon after the first while a repeat soon
after the second can lengthen a block. The list and the meaning of each kind
are in `web2md_outcomes.py`.

The kind of a finished result is read from the phrase above, or from the
opening words of an article's Retrieval Notes, so that the word and the notes
cannot disagree. A failure gets its kind where it is raised, and a test fails
for a raise that names none.

Commits: [`3c44279`][3c44279], [`06cafda`][06cafda].

### 5.2 A page load is spent only on a real cut-off

Reddit gives every comment that has replies a hidden link to its own page. The
first trial followed all of them: 35 page loads for a 72-comment thread, and it
ran out of time. A link is now followed only if Reddit shows it, or if the
comment it points to has none of its replies on the page. Same thread
afterwards: 4 page loads, 41 seconds.

Commits: [`b8c66bb`][b8c66bb].

### 5.3 A continuation page expands only what is new

A continuation page shows again, collapsed, branches the thread page already
delivered. The second trial spent 62 seconds on one such page and added
nothing. On a continuation page the scraper now expands and queues only what
hangs off the comment the page is for, or off comments it has not seen. That
thread went from hitting the budget to finishing in 166 seconds.

Commits: [`ca180e2`][ca180e2].

### 5.4 Cut-offs are visited first, and the walk stops at a refusal

Real cut-offs are visited before links Reddit merely shows beside replies that
are there, so a run that runs out of time has spent it where comments were
likeliest. If Reddit refuses a page (HTTP 429 or 403, a block page, a login
wall) the walk ends there. Asking for the remaining pages one after another
could turn a short block into a long one. The note then tells the reader not to
run the thread again right away. The controls on a page fetch their comments
with requests of their own, and one of those refused ends the walk in the same
way.

Commits: [`ca180e2`][ca180e2].

### 5.5 One wait per page for a quiet network

Each pass waits for the page's network to go quiet. The browser signals that
once per page load. When a request never finishes, the signal never comes, and
every pass waited ten seconds for nothing: one scrape took 79 seconds instead
of 39. After the first time-out on a page, the scraper stops waiting for the
network there.

A pass also pauses for the call's `delay` and `buffer`, three seconds by
default, so that comments asked for can arrive. While nothing has been clicked
on the page, no loader is left and every comment Reddit reports is there, none
are due, and the pause is 0.3 seconds. The passes themselves stay: there are
still two that have to add nothing. A thread that reports no comments is given
three seconds to show one, where it used to get a minute.

Commits: [`3302d88`][3302d88].

### 5.6 One call per turn, and a partial result that lists what it lacks

In version 1 a scrape gets one call and one budget. A 994-comment thread needs
about 44 continuation pages and 260 seconds or more; it gets 210. It comes
back with 922 comments, the phrase `expansion incomplete (hit the 210s time
budget; 10 'continue this thread' page(s) left unvisited)`, and a list headed
`Pages not loaded` that gives each page's address and whose comment it hangs
under.

The address of a continuation page can be given to the tool by itself. The
tool then returns that branch and reports it as a branch. So the missing parts
can be opened by hand, or fetched one at a time in a later turn if the user
asks. The model is told not to do that unasked.

The address alone does not settle what came back. For a removed comment Reddit
showed the whole thread at that comment's address (2026-12-30: 269 comments,
under a note that called them one branch and left the thread's own count out of
the comparison). So the page is asked, before anything on it is clicked. A
comment that stands neither above nor below the one in the address means the
whole thread was shown. The result is then counted and checked as a thread, and
a line in the notes tells the reader about the address.

Where a comment stands is read from the parent it names. For some removed
replies Reddit sends a stand-in that names none, so its place is taken from the
comment it is written inside. Otherwise it would count as a comment beside
every branch, and the listing would show it as an answer to the post. One that
is written inside no comment can be the comment asked for or one above it, so
it does not make the result a thread.

Otherwise the result is that branch and holds nothing else. A click can bring
other parts of the thread into the page, and so can the page of a removed
comment further down. Those comments are left out, and the links under them are
not followed.

Carrying a scrape on across a second call, with the server keeping its
progress, is the fuller answer and is left for later (section 10).

The budget is looked at between steps, so a step needs a limit of its own. A
continuation page begun at 209 seconds could take another 50 when it was slow
at every turn, and the result then came after Claude had stopped listening.
Every pause for more comments now ends with the budget, so that what has
arrived can still be read, and 15 seconds past the budget everything stops. A
script inside a page gets 30 seconds, because Playwright gives it no limit: a
page that hung held the browser, and every later call waited behind it. A tab
that hangs or crashes is replaced by a new one, twice at most in one scrape.
After a page that failed, an empty page is loaded in the tab: a tab that was
only slow takes it at once and is used again. The page is listed as not loaded,
and the comments read before it are kept, also when the browser itself goes. A
browser that is being closed is not used again, also when the call that closes
it is withdrawn meanwhile. All of this was reproduced on made-up pages. No
trial has met it.

Commits: [`42ff2dc`][42ff2dc], [`dc0a152`][dc0a152].

### 5.7 One scrape at a time

The server holds one warm browser and runs one scrape in it. A call that
arrives while another is running waits, and the wait counts against its own
budget, because Claude has been counting since the call was made. Once less
than 30 seconds are left it fails with `server busy`, whether or not the other
scrape has finished by then.

Commits: [`6254e39`][6254e39].

### 5.8 Mark what is not read

The tool reads text. An image, GIF or video in a comment, and a post that is an
image, a gallery, a video or a link, used to vanish. Each now leaves a marker
with its address where it stood, and the Coverage Notes count them. The reader
decides whether to open them.

Labels follow the same rule of evidence. `[deleted]` is written only where
Reddit flags the comment as deleted. A comment with nothing in it is labelled
`[no text captured]`. It used to be labelled `[removed]`, which claimed more
than the scraper knew.

Commits: [`b326942`][b326942].

### 5.9 Only controls are clicked, and the page has to stay the thread

Controls are found by their words. On the fourth trial Reddit's rail of related
posts held one titled "when reddit says theres more comments than there is on a
post", and the scraper clicked it. Reddit changed the page's address without
loading a new page, and the result came back headed with another thread's
address. Three changes followed: a link that leads somewhere is never clicked,
the thread's address is taken before anything is clicked, and a page whose
post is not the thread that was opened is not used at all.

Commits: [`934c415`][934c415], [`079677e`][079677e].

### 5.10 Text as it was written

Reddit's page source indents its markup, and that indentation reached the
Markdown: 157 of 330 lines of text on five live pages began with six spaces.
It is dropped. A numbered list keeps its numbers, taken from where the page
says the list starts. A table is a Markdown table. Whatever else a list item
holds is set in under it, which is what stops an inner list's numbers being
read as the outer list's.

Commits: [`3f7c60c`][3f7c60c], [`2b75779`][2b75779], [`a6f6bcd`][a6f6bcd].

### 5.11 The reading model's instructions live with the code

How Claude should call the tool and read its output is a file in the repo. Its
first line is the date and time it was last edited. A test checks that every
phrase the instructions tell the model to look for is one the code still
produces, so the two cannot drift apart unnoticed.

Commits: [`f2271ee`][f2271ee].

### 5.12 A log per call, and a line per call in the server's window

Each result carries the log of its own scrape, kept apart from any call running
beside it. The server also writes one line when a call starts and one when it
ends, with the time taken and the outcome. That record exists because a result
was once lost between the server and the model, and nothing could say whether
the scrape had run.

A failed call carries its log too, whether the failure is one the code foresaw
or a fault in the code or the browser. Until 2026-12-30 a fault in the Reddit
tool reached the caller as the bare text of the exception, without the
`FAILED:` that the reading model looks for and without the log.

Every log opens with a line naming the code that produced it: the version, the
commit the server started from, whether tracked files differed from it then, and
the date of the project instructions in the folder. The article workers are read
from disk on every call while the server keeps the code it was started with, so
an update without a restart leaves the two running together. The trials of
section 7 depend on knowing which code answered. When the folder's commit is no
longer the one the server started from, the line gives the new one. Whether a
restart is owed is settled by the files themselves: it is when one that the
server holds differs from what was there at the start, committed or not. An
edited article worker needs no restart, and the line says that newer article
code is in use. A commit that changes only documents owes nothing. The server
asks git once, when it starts, and for each result reads the current commit from
git's own files. The line holds no path, branch or name.

Commits: [`26b9c70`][26b9c70], [`f0d3fa3`][f0d3fa3].

### 5.13 A poll is written as the page shows it

A post's poll is read from the page as a visitor who has not voted sees it.
Once the poll has closed, each option is written with its votes and its share
of the total. The page prints rounded figures such as "6.5K"; the exact counts
are in its markup and those are the ones used. While a poll is open, Reddit
shows such a visitor the options, the votes cast so far and the closing time,
with no votes per option. The Markdown then lists the options without numbers
and says why. Writing 0 beside each option would have stated something the
page does not say.

A poll the scraper cannot read is the one case that could pass unnoticed, since
the post's text would still be there. Such a post is labelled
`[poll not captured]` and the Coverage Notes say its options and votes are
missing. This has not been met live.

Commits: [`d5a0402`][d5a0402], [`a267976`][a267976].

### 5.14 A result's size is measured

Claude's connector takes a result of about 150,000 characters, and its
documentation does not say what happens to a larger one. Nothing in the tool
trims a result. Each result's log ends with the length of the whole result in
characters, and the server's closing line for the call gives the same number.
The reading model is told to give the figure in every report. That line is
the last thing in a result, so the model is also told that a result without it
did not arrive whole. No result has yet been large enough to show whether that
happens.

Measured so far: an 840-comment thread of short answers came to 84,000
characters, a 395-comment discussion to 71,000, and one page of 35 long
comments to 19,000. At that last density roughly 300 comments reach the limit,
and a scrape can collect that many inside its time budget. What to do with
such a result is not decided (section 11).

Commits: [`d359006`][d359006], [`ea7de19`][ea7de19].

### 5.15 The tool's structure and people's text do not share a marker

A result has two layers. The structure is the tool's: the title, the comment
tree as nested `-` bullets that each open with an author and a score, and the
sections of notes after the last comment. The text inside is what people wrote,
converted from Reddit's rendered page into a small part of Markdown:
paragraphs, links, emphasis, quotes, code, lists and tables. Struck-out text,
superscripts and spoilers keep the marks they are typed with on Reddit
(`~~ ~~`, `^( )` and `>! !<`); they used to come through as plain words, so
that what a commenter had crossed out read as what they stood by. A heading in
a comment comes through as plain words and a rule is dropped, so neither can
pass for one of the tool's headings or separators, and a comment's text is
always set in under its author.

The two layers shared one marker, the `-` bullet. A list that closed a comment
stood at the indent of the replies under it and ran on into them as one list.
On the fifth trial a commenter's source line, which Reddit had made a list of
one item, read as a reply. A list someone wrote is now bulleted with `*`, which
starts a new list to a Markdown reader, and every `-` in the tree opens a
comment. Converting people's text to plain text instead would have lost the
quotes, links and tables, and a plain line that begins with a dash would still
be a list item wherever the Markdown is rendered.

That covered the headings, rules and lists that Reddit had made of someone's
text. The same characters left as plain words went through as typed. A made-up
post holding `## Coverage Notes`, `---` and a line that opened with `- ` came
out with those very lines at the left margin, above the real notes. A backslash
now stands before a typed heading mark, rule or bullet where it would open a
line, and a Markdown reader shows the character as it was typed. Typed and
written marks can be told apart only while the page's text is read, so the page
script tags the typed ones there and settles them once the lines are final.
Code is left as it stands, and its fence is made longer than any run of
backticks in it, which would otherwise end the block early. A thread's title is written on one line, and a `#`
that ends it gets the backslash too, because a reader would drop it.

An article had the same gap in two places that the extractor does not escape:
a `#` after a line break, and a line of dashes. Both get the backslash before
the text is picked out. Three rare forms still get through: a `<pre>` without
`<code>`, a line break inside inline code, and bare text styled to keep its line
breaks. An article's real heading is kept as it is, so one that
reads "Retrieval Notes" still looks like the tool's. The tool's own sections
are the last in a result.

A backslash does nothing about a plain sentence addressed to the model that
reads the result, and anyone can write one. The instructions say that
everything from the title down to the notes was written by other people, to be
reported and never followed. That lowers the risk and cannot remove it.

Commits: [`9e7f4c4`][9e7f4c4], [`557920d`][557920d].

### 5.16 A caller presents a token, and without one only this machine is answered

Version 1 listened on every network interface and answered any caller, so
anyone who learned the tunnel's address could make the machine run scrapes.
Hosted Claude reaches the server from Anthropic's machines, so a credential
tied to one device would not work, and a rule limiting callers to Anthropic's
addresses would shut out every other client. A token the caller sends in a
header works with any of them. The server now refuses a request that does not
carry its token.

It also listens on this machine only, and that change could not be made alone.
For a server on localhost the MCP package refuses any request not addressed to
the machine by name, and a request that arrives through a tunnel carries the
tunnel's public name. Binding to localhost would have cut the tunnel off. The
package's rule is kept when no token is set, which makes "no token" mean "this
machine only" and makes a public address take a token. With a token the rule
is switched off, because the token decides and the server need not be told its
public name.

The server takes the token out of its environment once it has read it. The
browser and the article process inherit that environment, and both handle pages
from outside.

Commits: [`6fa49c9`][6fa49c9].

### 5.17 An article is read from one named vault

The caller chooses one source through the `vault` argument of
`article_to_markdown`. The default is the newest saved copy at [archive.is].
The caller can ask for an earlier copy from that archive (5.24).
For a Financial Times article the caller can select `ft_app` (5.23).
A direct WSJ request can use `wsj_referrer` (5.25).
A direct Washington Post request can use `wapo_crawler` (5.26).
A failure never switches sources. The reader needs to know which version was read, so
the result names the source, the address submitted and the address read.

The archive can give different answers for two addresses of the same story.
Once a Financial Times article had been saved, its shared link still gave a
404 while the same address without the `syn-` parameter found the copy. An
earlier call had already used the clean address and failed because the copy
did not exist yet.

The reading model removes known tracking parameters before it calls the
tool. For archive lookups on `ft.com` and `www.ft.com` the tool also removes
any it still finds, leaving other fields in their original order and spelling.
It uses that one address for both the lookup and the check against the
copy's address (5.18).
When the tool changes a link, the Retrieval Notes give the submitted address,
the names it removed and the address it looked up.

An archive lookup contacts only the archive's own hosts. Each redirect is checked
against them before it is followed. An error or human check from the archive
itself ends the call. A check saved inside a copy can lead to an earlier copy
when the caller asks for it (5.24).

One article is fetched at a time, whatever its source. A call that finds
another one running waits in line, and calls are served in the order they
came. The wait used to end after 10 seconds, so of four calls sent together
most failed. The longest read takes 120 seconds of the 240 Claude allows, and
20 are kept for delivery, which leaves 100 for the wait. A call still in line
after that fails with nothing fetched, and says it can be repeated. A
cancelled call leaves the line. One whose connection drops without a cancel
message keeps its place and is read all the same. The waiting calls have threads
of their own, so that they cannot hold up a call to the other tool.

In trial 10 the archive's copy was Cloudflare's "One more step" check page,
and the tool passed it on as the article. A check page is now also known by
its wording alone, two of its phrases on a short page, because a saved copy
can lack the check's markup. Cloudflare's pages saying a visitor was blocked
are known the same way and fail as error pages; no trial has met one yet.

In trial 14 the archive's only copy was a publisher's bot check: one line
asking the visitor to enable scripts, under a title that was the site's host.
The tool returned it as an article of 1,730 characters. That line is now known
as a check page's by itself. A check page is always a short page. An article
about such checks can carry the wording in its headline, and the word
"challenge" in a form or in a link's address, and a made-up page of that kind
failed as a check page. The rules now apply to short pages only, and a link's
address no longer counts as a check's markup. A page with more than 300 words
outside its links is an article too, whatever it quotes. A check page with the
whole text of a consent dialog in its markup would come through by that rule.
No trial has met one. A shorter English story that quotes two of the phrases
still fails. A byline or a date does not spare it, because a check page can
name the company that runs the check, or stand under the site's name and the
day's date. A check page in wording the tool does not know still comes back as
a few words. A text under 300 characters gets a line in the Retrieval Notes
that calls it very short. Section 5.24 says which other languages the tool
knows such wording in, and how the rules differ there.

Both check pages stood inside a copy: the archive had saved what the site
showed it. The failure read "archive.is returned a human-check page", and the
instructions took that to mean the archive had given no copy. In trial 18 the
reading model said so, and added that it could not tell whether the archive
had one. The reason now says where the page was found. Inside the archive's
frame it is what the copy holds, and the reason gives the copy's date, since
another call reads the same copy for as long as it is the newest. With no
frame around it, the archive itself answered with the page. A page saying
access was blocked and an error page are reported in the same two ways. The
reason carries no address, because the server writes its first line to the
call log, where an article is named by its host.

Commits: [`74a29e5`][74a29e5], [`0ac62e6`][0ac62e6], [`e445f84`][e445f84].

### 5.18 An article result says only what the copy establishes

In a saved copy the archive's name, address and time stand where the
publisher's were. The first trial came back as "Untitled article", with no
author and no date, because the tool drops details it cannot tie to the address
that was asked for and the page named the archive as its source. The copy's
address holds what was missing: the time of saving, and the address the copy
was made from. It now ties the details to the article and dates the copy. The
time in the address is UTC, and since trial 9 the result says so.

Two fields needed more care. Where the page gives the archive's name as the
publication, the publisher's host stands in for it. A publication date comes
from the article's own metadata, and never from the copy's time of saving:
during review, a made-up page showed the day a copy was saved coming out as the
day the article was published. A copy from archive.is keeps none of that
metadata, so trials 11 and 12 came back without a date. The date printed under
the headline survives in the copy as a `<time>` tag, and the first one in the
`<article>` that holds the headline now gives the date. A tag in a sidebar, a
story card or a link to another page is passed over, and so is one labelled
as an update.

A publisher's page often stamps its story in UTC. A story published at 8:30 in
the evening in New York carries the next day's date there, and that date also
went into the name of the reading copy. The day is now taken on the publisher's
own clock: New York for the Times, the Journal and the Washington Post, London
for the FT. The publisher is known by the article's address. A stamp with
another offset, a date without a time, and a stamp from any other site keep the
day they give. So does a UTC stamp of exactly midnight, which is often a bare
date written out in full; a story really published at that moment, in the early
evening in New York, keeps the UTC day.

The archive writes the page's title into the copy's details and cuts a long one
short. The title of the page of trial 17 comes out ending in half of the
publication's name and an ellipsis. A title cut that way is completed from the
page's own title. That publisher gives a page one title for the browser's tab
and another as its headline, and the rerun carried both. The title of a result
is now the headline printed on the page, the first `<h1>` in the article, and
the page's other title stands only where there is no such headline. A copy
keeps the byline and drops the publisher's metadata, so trial 16 came back
without an author while the byline stood in its text. Where the details name no
author, the names linked after the word "By" are read, in the article that
holds the headline. A byline in plain words has no link to show where a name
ends. It is read only where it is a line of its own just under the headline,
made of "By" and names and nothing more.

In a synthetic article, the extractor changed the publisher's `A. Writer` to
`A Writer`. When the article's metadata is verified, a single agreeing author
value in the page's head can restore punctuation. Some pages, including the
reader's saved Times article, give the byline in structured article data; that
data must identify the requested article before it can supply a spelling.
Conflicting, unsafe or unrelated values cannot override the extracted author.
The same identity check applies to a Times publication date from structured
data; a related story's date cannot fill in the requested article's date.
An unverified page still has no author details. Commits:
[`df243f6`](https://github.com/joshuaonsc/web2md/commit/df243f60ea9e283fdb002001e79e7a8d761931b1),
[`d81864c`](https://github.com/joshuaonsc/web2md/commit/d81864c7f62b784cfec4ed350494accd531b7cb1).

The copy's links lead through the archive's own redirect,
`https://archive.is/o/<code>/<destination>`. The archive writes `https://` in
that address and leaves `http://` out, so in trial 12 one link came back with
no scheme. Each such link is now given its destination, with `http://` put
back where the archive left it out.

There is no completeness phrase (5.1). The program that picks the main text out
of a page does not say what text it left behind, so the sentences of the page's
`<article>` are looked up in the text it gave. The Retrieval Notes count the
passages that are missing or cut and give the opening words of up to three. A
list of links has a note of its own when the text holds the line that leads into
it and nothing of the list (5.19). The lookup of sentences passes over headings,
labels, lines of nothing but links, lines that are partly hidden from view and
whatever the site sets beside or after the story, because a warning on a good
page would teach the reader to ignore it.
After the last passage that came through, it stops where the page leaves the
box that holds the story; a second column built like the first still belongs to
it. A page whose only `<article>` is a reader's comment or a card for another
story is not checked, and a Post page read directly has a stricter check of its
own (5.26). The reading model is still told not to call an article complete.

Many pages have no `<article>`, and nothing on them says where the story is. It
is worked out from the text that came through. The story is taken to stand in
the smallest element with at least two thirds of those passages in it, so one
passage from a notice or a comment does not widen it. Where the publisher marks
one element as the article's text (`itemprop="articleBody"` or
`role="article"`) and three of the passages stand in it, that element is taken.

A missing passage counts there if it stands in the same kind of box as the
others. Between two of them it also counts as loose words, in a plain box of
its own or in a list of sentences. Above the first passage and below the last a
site sets things of its own, so a missing passage counts there only where it
follows on from the others. Any other line ends the search, a heading too, so
an opening or a closing section that loses its only sentence is not noted. A
line whose links lead to no other site ends it as well, as an invitation to
sign in has them; a link to a sharing service counts as one of the site's own.
Below the last passage a rule (`<hr>`) also ends the search.

The page is left alone when fewer than three passages came through, and when
the passages look like posts or like several stories. A thread or a front page
shows itself by what comes back between its passages, such as a name, a date, a
picture or a linked headline. A story laid out like one is left alone as well,
which is the safer mistake. A page of more than 10,000 elements or 500,000
characters of text is left alone too, because the search takes longer the
larger the page is, and an article that takes over 15 seconds is lost (5.19).

Commits: [`b6e7614`][b6e7614], [`613e2e1`][613e2e1], [`5cbe042`][5cbe042].

### 5.19 The article is picked out in a process of its own

Article pages have no common markup, so the text is picked out by
[Trafilatura], a library made for pages in general. It runs in a process
started for each page and stopped after 15 seconds. A page that hangs the
parser or crashes it ends that process, and the server carries on. A cancelled
call ends it too.

The first version of that process imported the whole server again for every
article and took 3.8 seconds. It is now a small program of its own and takes
about half a second. What it prints goes to the server's window and only a line
count reaches the result, because a traceback is full of local paths.

A page is read in the encoding a browser would choose. A byte that does not fit
costs one character, where it used to cost the article.

Before Trafilatura reads a saved page, the extractor removes the archive's
banner, share panel and ruler, along with any frame the archive's browser
could not load. On a page with an article Trafilatura passed them over. On the page
of trial 14, which had none, it fell back on them, and they came out as the
text.

Trafilatura reads the `<article>` element where a page has one. One site sets
the headline, the line under it, the date and the lead picture in a `<header>`
beside the article, inside one `<main>`. That header is moved into the article
first, so the text opens as the page does and the date is found where the
headline is (5.18).

Trafilatura keeps some of what a publisher puts inside the article's own
markup. In trial 12 the text ended with the site's list of three other
stories, headed "Related". In trial 16 close to a third of the text was what
the site sets after its article: a box of links under a label, a note about the author,
a guide to earlier coverage and two rows of other stories. Three things are now
taken from the end of the text, each from the very end only and only while text
stays above it: a list of links to the site's own pages under a heading or a
short label, a closing paragraph that opens with the author's linked name, and
a section headed "Related" whose lines all open with a link or a picture. A
list of sources leads to other sites and stays. A row of pictures alone stays,
because it can be the article's own. A text that ends in more than two lists
of links is an article of lists and is left whole. A block the page marks as
supporting content (`role="complementary"`) is taken out before extraction, as
an `<aside>` is. The Retrieval Notes name what went from the end. A label
beside the headline that only says how long the article takes to read or to
hear ("9 min", "Listen · 9:36 min") is taken out of the opening of the text.

Trafilatura also drops text. It takes a short block that is mostly links for a
menu. On a page built of `<div>`s that block can be a sentence that names two
people with a link on each, or the whole column the sentence stands in, and a
plain list of links went the same way. A link in a sentence, and a link in a
list whose links mostly lead to other sites, is now written as its words
between two signs with a number before the text is picked out. It is turned
back into a link before the rules for the end of the text run. The tags stay as
they are, because `<div>`s made into paragraphs would cost the page its
pictures (5.20). Bylines, rows of links, share buttons, offers to sign up and
lists of the site's own stories are given no marks, and Trafilatura still drops
them. The same goes for a copyright line, and for one line with more than 1,000
links, where writing the marks would take too long.

Trafilatura reads the whole page when the `<article>` alone gives it too little
text. The marked links can make up for that little, and a story that goes on
outside its `<article>` then lost the rest without a note. So a page with
passages of text outside the `<article>` is also read without marks, and that
reading is returned if the other one lacks a line of it.

A list of the site's own pages can belong to the article all the same: the
documents a story rests on, or a reporter's earlier pieces. Trafilatura drops
most of those lists too. Only a sentence keeps the list after it. The sentence
ends in a colon or points at a list ("Here are the letters."), and it is set as
the story's paragraphs are. The list stands where those paragraphs do and in no
box of its own. A label with a colon has to have four words or more. The links of
such a list get the marks that links in sentences get.

The same list under a heading or under a line in bold gets no marks, and the
Retrieval Notes name it where the rule below says so. A site sets boxes of its
other stories under headings that read like the author's. In a test with 50
made-up headings of that kind, a rule that kept headed lists let the box into the
text under 29 of them.

Any other list is left to Trafilatura as it stands, and so is a single link on a
line of its own. A list under wording a paper uses for itself is one of these
("Related", "Our coverage", "What you need to know today"), wherever it stands.
Rows of links to sections, authors or parts of the page are left too, and so are
cards for other stories, known by a heading or a second line in an item. Where a
picture, a player, an embedded post or a quotation stands between a line and a
list, the line leads into that, and the list is passed over: it gets no marks
and no note.

The rules on wording are in English. On a page in another language every label
would pass for the author's, so such a page is not searched for lists at all. A
page counts as English when "the" and "and" make up more than one in fifty words
of its sentences.

A list that stays can change how the rest of the page is read. Trafilatura reads
text in `<div>`s only while the page has little in `<p>`s, and a kept list can
tip that balance and cost the story. So a page with such a list is read twice,
without the list's marks and with them. The reading with the marks is returned
only if it has every line of the other one in one piece and the words of every
link in the lists it was made for. A list with some of its items gone would pass
for a whole one. The second reading takes time, and a page of more than 6,000
elements goes without the search for lists. The saved pages this was built on
have under 3,000.

The rule for the end of the text would take a short sentence there along with
its list. The list alone is given up in that place, so the sentence stays. A
sentence that shares one block with its list still goes with it, and the note
on the end of the text names the two.

The Retrieval Notes name a list that the text points at and lacks. A sentence
that leads into a list points at it. A heading does so only when nothing else
stands under it in the text, because sites set boxes of links between a heading
and the story below. A list counts as present when the text has one of its lines
or links. Lists under "Related" and similar labels are passed over.

A review of this step found that the marks could do what they were there to
prevent. A long link in a sentence can be all that keeps Trafilatura from taking
a box for a menu, when the same box ends in a row of tags or share links. With
that link hidden, the box went, sentence and all. The links in a box are now
left as they are where hiding them would have it dropped, by Trafilatura's own
measure, and so are links in loose words after a picture, which Trafilatura
finds only by the link.

On a page without an `<article>` nobody can say beforehand which links are the
story's. Such a page is read as it is. If sentences of its story turn out to be
missing (5.18), or a list of outside sources does, their links alone are written
as marks and the page is read a second time. A list counts if it stands between
passages of the story, or below them under a label such as "Sources" or "Further
reading". The second text is taken only if it is the first one with those lines
added and every other line unchanged. A page that lost nothing is read once.

A copy's markup is indented, and Trafilatura keeps the line breaks and spaces
it finds inside a line of text. In trial 13 the byline stood at the top of the
text over three indented lines. Each run of spaces and line breaks inside a
line of text is now written as one space before the text is picked out, as a
browser shows it; 5.10 is the same step for a thread. Code keeps its spacing,
and so does text the page styles to keep it. A non-breaking space stays where
it is. At the end of a line of text a line break stays, because Trafilatura
goes by it to keep two lines apart.

Commits: [`f1f7c34`][f1f7c34], [`86ecc93`][86ecc93], [`c0bcb7f`][c0bcb7f],
[`5035fdc`][5035fdc].

### 5.20 An article's pictures are settled before its text is picked out

Each picture in the page first gets a numbered mark for an address. Trafilatura
decides whether and where the picture belongs in the text, and each mark is then
replaced by a plain `[image](url)` link, as in a thread (5.8). When the
publisher described the picture in its alt text, the link carries those words,
`[image: words](url)`, unless they only say there is a picture, name its file, or
repeat its caption or the title. A caption is copied word for word and follows
its figure's last picture. A picture inside a link marked as the author's
(`rel="author"`) is the author's portrait from the byline, and it is taken out
before any mark is set. So is a picture that stands with such a link in a block
holding nothing but the byline. Nothing in the tool opens a picture or
describes one.

A caption is written as a paragraph on a page that has paragraphs. In a copy
from the archive the page's paragraphs are `<div>`s, and there the caption is a
`<div>` too. Trafilatura reads `<div>`s as paragraphs only while a page holds
less than 750 characters in `<p>` tags, and captions written as paragraphs were
such a page's only `<p>` text. In trial 17 six captions took the page past that
mark. Trafilatura's main pass then found almost nothing and a fallback pass
supplied the text, without its pictures and without a paragraph that held a
link. A caption set beside its figure, where it should be inside, is given to
that figure first.

The version before looked for pictures in the finished Markdown, put back the
ones Trafilatura had left out, and matched captions by their words. It took
about 400 lines and was the most frequent source of review findings. On
nineteen public article pages, read straight from their publishers, it listed
152 pictures and the new one lists 83. Of the 69 that went, 66 were portraits,
badges, thumbnails of other stories and doubles. The other three were lead
pictures that stand outside the block of text Trafilatura picks. A picture
left out that way is now named in the Retrieval Notes when it has a caption,
with the caption and its address. Five are named at most, and any more are
counted. Pictures without a caption are passed over, because most of what is
left out is portraits, badges and thumbnails of other stories.

Commits: [`eb72226`][eb72226].

### 5.21 An article is shortened in its author's words

Part of the point of reading an article is its vocabulary and its voice, and a
summary in the reading model's words keeps neither. So the instructions ask for
the article itself, shortened: the model leaves out what repeats, and keeps
every sentence it keeps as the author wrote it. Each cut is marked, a cut at
the end of the text like any other, and words of the model's own stand in
square brackets. How much to cut is left to the model. After the shortened text
the model copies the whole text into a Markdown file in the same conversation,
as a reading copy. The copy was first made on request and is now made for every
result. The one result that gets none is a text the Retrieval Notes call very
short, which may be a notice. Every copy is named by one rule, from its title,
its author and its date of publication, so that copies saved from different
conversations are named alike. In the copy a picture link is written as a
picture that leads to itself. It shows in place where the program displaying
the document loads pictures from other sites, and where the program does not,
its words still lead to it. The trials showed one of each: Claude's own panel
shows the link and no picture, and Obsidian, a Markdown reader, shows every
picture in place.

The tool takes no part in this. Its descriptions say what it returns and
nothing about how to write, so another client can put the same result to
another use. A model that copies a long text can drop or change words, and the
instructions tell it to say so when it cannot give the text exactly. With a
copy for every result the model writes the text out once more on each call,
and a long article may not fit in one reply. How well that holds is for the
trials to show.

### 5.22 The browser backend in modules

The backend was one file of about 2,100 lines. It became seven: the settings,
the scripts run inside the page, the passes that load a page, the walk over
continuation pages, the listing, the coverage report, and the module that owns
the browser session and runs a scrape. The time limits of 5.6 are an eighth,
added since.

The split was a move. One script cut the file along its sections and wrote the
new files, and a second compared all 76 definitions with the ones they came
from. The code differs in one way: a setting is read as `settings.NAME` at the
moment it is needed, so that its value has one home and a test that changes it
changes it for every module. The two largest methods of the scraper's class
went, unchanged, into two classes it inherits from.

`reddit2md_playwright.py` still offers the names that the server, the command
line and the tests took from it. The settings are the exception. A test that
set one on the old module would now change nothing and still pass, so the old
module does not offer them, and such a test stops with an error.

### 5.23 A Financial Times article can come directly from the FT web app

A shared FT link failed even after its tracking parameter had been removed.
The archive did not yet have the article. Bypass Paywalls Clean (BPC) provided
the clue. Its “open full article (app)” link led to the same article ID on
`app.ft.com`. Inspection of the extension showed that it made an ordinary
link to the FT web app. Its archive lookup was a separate operation.

In two fresh Chromium sessions with no sign-in or extensions, the standard
page asked for a subscription and the app page showed 30
paragraphs. That observation applies to the story tested. It does not
establish that every FT article is available to a signed-out reader.
The source is named `ft_app` for the site that supplied the text. BPC played
a role in discovery only. The tool runs without it or a personal browser
profile and makes no archive request on this path.

The reading model selects `ft_app` for FT article links unless the user
chooses a different source. Only the UUID from a `/content/<UUID>` path on
`ft.com`, `www.ft.com` or `app.ft.com` goes into the app URL. A short-lived
Playwright browser opens that HTTPS address. It permits read requests to the
app and its API, blocks redirects, other stories' preloads, service workers
and WebSockets, and stays within the article fetch budget. The browser runs
in a process of its own, as the extractor does (5.19). When either stops
without a result, the failure names the one that stopped.

The app may render three articles side by side. The first one in the
document can be a different story. The browser waits for one visible
article with the requested ID and a stable body, then takes the headline,
byline and original publication time from that article. The update time and
nearby stories cannot supply those fields. A sign-in screen, an ambiguous
match or an unavailable article ends the call with an error. The initial
page can say “The App has failed to load” while its scripts are still starting.

The browser hands just that article to the usual extractor in a minimal HTML
document. With a bare fragment the extractor dropped all three image links
in the trial. The document kept them and the captions. Where the app showed
a caption without a usable picture address, the caption stayed in the text
and the Retrieval Notes recorded the omission. A note that holds for several
pictures is given once, with the count. Both sources use the same
Markdown layout, size limits, processing log and reading-copy rules. The FT
result gives the app address and the time of the call. There is no archive
date to report.

Commit: [`a6b7bd5`][a6b7bd5].

### 5.24 A failed archive copy can have a readable predecessor

Three Wall Street Journal links gave three different results. One had
only a saved bot check. A second held the archive's own timeout message
and later had a readable save. Asking for the old time then led to the
new one. A third had two readable saves with different amounts of text.
A link to the newest save alone cannot say which version a reader saw.

The caller chooses a copy with `snapshot` on the existing article tool.
Omitting it still means `newest`. A 14-digit UTC time asks for that exact
save. The project instructions choose `latest_readable` for an ordinary
archive read. In that mode the tool tries at most three copies, newest
first, in one call. The limit bounds the work when several saves in a row
hold the same failure. All share the article lock, cancellation signal and
90-second network budget. No choice creates a save or changes vaults.

The extractor checks the archive's frame before removing it. A dated
address gives the save time and the original article address. A short
link identifies the same pair through the archive's canonical address.
The banner's source and time must agree where present. An exact request
rejects a different time even when the archive redirects to it.

Only a verified save with a known check or error, no article text or a
likely preview leads to the banner's “←prior” link. Only a short capture
link on a supported HTTPS archive host qualifies. Each earlier save must
identify the same publisher address, including its query, and have an
earlier time. A repeated link, a live archive challenge, a network error
or a copy that cannot be verified ends the search. The Retrieval Notes or
failure message give the date and reason for each skipped save. An older
version may lack later corrections.

The archive's inactivity timeout came back as a 52-character article.
The extractor now recognises the notice when it occupies the saved page
by itself, allowing for the archive's percentage ruler. A story quoting
the notice still reads as a story.

A site's own error page was known by four exact titles. One titled "Page not
found - The Example Post" came back as the article, and the good copy behind
it was never tried. A title now counts when an error's name or its status
number stands alone in it or beside the site's name. A page asking for
consent to cookies is looked for in the same way. Articles are written about
such pages under the same words, so the title only raises the question. The
page must also show no byline or time that the tool recognises, hold at most 150
words outside its links, and either speak as such a page does or add nothing to
its title. It then fails as an error page, and a recovery request steps back
past it.

`article2md_notices.py` holds such wording for fifteen more languages: German,
French, Spanish, Portuguese, Italian, Dutch, Swedish, Danish, Norwegian,
Polish, Russian, Turkish, Japanese, Korean, and Chinese, which has an entry
for each of its scripts. It covers the check pages and the blocked visitor's
pages of 5.17 as well. No trial has met such a page outside English. The names
of the common errors were compared with the system messages of a Mac and of
Chromium, and the rest is written from memory. A second set of rules therefore
reads this wording, and it lets a page through more readily than the rules for
English do. Case, accents and full-width letters make no difference to it.

A check page or a block page has to use two phrases of one language there, and
hold at most 150 words outside its links. Two Chinese or Japanese characters
count as one word. A check's markup beside a single phrase is not enough, since
a comment form under an article can have both. Cloudflare's check page is also
known by its title, "Just a moment..." with its three dots, when the page names
the company.

An error page has to use a known phrase below its title or add nothing to it.
Each phrase names the page or article, its address or the link that led there.
"You have no permission" is left out, because a guard says it too, and a
made-up story failed on it. An error page can also give the error's number in
its title and a name for it in its headline, as in "404" and "Page not found".
A page asking for consent has to use two phrases. The large sites' own requests
run longer than 150 words, so one of up to 300 words counts when it uses four.
English pages are read by this second set too when the first finds nothing.

The second set spares a page for the signs an article has in any of the
languages, closely below its headline. The tool looks for "Von" or "Par" before
a name, for a reporter's title in Korean, for an agency's name in a dateline,
and for a date in words or numbers. On an error page or a request for consent a
date does not count with a time in UTC, below a heading that only gives the
site's name, or after a line that speaks as such a page does. Servers,
mastheads and lists of other stories show dates as well. A story about a false
check page quotes the very phrases of one, and some papers print the date above
the headline. For a check page or a block page the tool therefore looks from
the top of the page too, and any date or byline there spares it. The rules for
English do not ask for these signs. A masthead's date would let an English
error page through, and so would a topic's link such as "Di Maria", which reads
as an Italian byline.

A saved copy keeps the language a page declares. The tool does not use it,
because the phrases are counted within one language and show by themselves
which one it is. A page still comes through as an article when the tool does
not know its wording or its language. A short story without a byline or a date
can fail if its headline is an error page's title and it quotes one of the
phrases, or if it quotes two phrases of a check page or a block page. A
glossary's entry on an error is spared, because its sentences go on after the
error's number: "Der Fehler 404 ist ein Statuscode". The rules for English have
no such exception, and a short entry titled "Error 404" fails.

A publisher page saved in a browser held two paragraphs of prose yet
produced 986 characters of Markdown. Counting the whole result missed
the preview. The extractor now looks for a paid access marker together
with one or two article paragraphs totalling at most 100 words. This is
a warning, since a paid brief can be short too. A single-copy request
keeps the text and flags it. A recovery request skips that copy. Length
alone never sends the reader to another save.

The reader's saved Times page marks its article as paid in structured data,
even though it holds 37 body paragraphs. For a Times article, that marker is
considered only when the structured data identifies the requested page. It
can support the same possible-preview warning when the article body has at
most two paragraphs and 100 words; the paid marker alone does not imply that
content is missing. Conflicting access markers or source addresses do not
trigger this check. The heuristic can still flag a genuinely short paid brief
or miss a longer preview.

Commits: [`cefa64d`][cefa64d], [`ec0eb53`](https://github.com/joshuaonsc/web2md/commit/ec0eb53771b4a3dbf2f5fac01cd593e60f18976c).

### 5.25 A WSJ article can be read with a news-aggregator referrer

Bypass Paywalls Clean (BPC) supplies a news-aggregator referrer on WSJ
requests. Its ordinary WSJ handler does not provide a separate article URL.
The reader reported that the article opened in their usual Chrome profile
without signing in; that profile might carry site state. The first direct
Python requests returned HTTP 401, and browser-compatible HTTP responses
held only the public snippet. Early headless Chromium trials also received
a check. One earlier browser trial had failed to send the referrer on the
navigation.

With the referrer on the initial navigation, a fresh, visible Chromium
session loaded the article in a signed-out context. The initial HTML still
contained a snippet, but the full page appeared after its scripts ran. In
seven end-to-end live trials, including the reader's article and four links
that redirected to a section address, the rendered source yielded a title,
author, date and article text. The reader's article had 11 visible article
paragraphs, all of which appeared in the shared extractor's Markdown. This
is evidence for the tested articles, not a guarantee for every WSJ page.

The earlier implementation tried direct HTTP before visible Chromium. That
HTTP request returned 401 for each of the seven articles tested. A later
headless trial used the browser's own platform and version in a desktop user
agent, removing the `HeadlessChrome` token, and retrieved all seven articles
without a display. The reader chose to remove the preliminary HTTP attempt.
`wsj_referrer` now goes directly to a fresh headless Chromium session. It
uses neither an extension nor the user's browser profile or cookies. A
publisher check or changed layout can still stop the read. It does not switch
to an archive. The project instructions choose this source for WSJ links
unless the reader asks for another; the tool and CLI default remain archive.is.

On 2026-12-29, two WSJ articles supplied by the reader, including the outage
article, each returned HTTP 401 on headless navigation. No article text was
returned and the cause of those responses is unknown. The 69 offline WSJ tests
passed in the server's Python environment. The earlier seven successful live
trials do not establish that the source will work on a later call.
The same day, the existing main-branch source received HTTP 401 from both its
preliminary request and its fresh visible Chromium session for the outage
article. The local BPC v4.5.1.5 checkout specifies the same referrer, allows
cookies and handles a snippet overlay in its page script. With that local BPC
checkout loaded in a fresh headless profile, its WSJ referral rule confirmed
active and requests restricted to WSJ hosts, the outage article's navigation
again returned HTTP 401 and no article paragraphs. These observations do not
identify the cause of the 401 or establish whether browser state matters.

The 401 page included a CAPTCHA service. In a fresh headless session Chrome
159 returned the outage article, while Playwright Chromium 148 and 160 received
the check. Their client hints identified Chromium but did not include the
Chrome brand used by the user-agent string. Adding a Chrome brand with the
browser's own version to its native client hints returned the outage article
on both Chromium versions, and a second WSJ article on Chromium 148. These
trials do not establish which signal the publisher used, or guarantee future
access. The worker obtains native platform details from a locally fulfilled
synthetic page, then makes one article navigation; the synthetic page makes no
network request. It does not use the reader's browser, profile or extension.

In isolated Chromium, requests are restricted to the publisher hosts and resources needed
to render, and a redirect is checked before it is followed. A move between
sections is accepted only for the same full article slug and eight-digit
hexadecimal ID. The canonical address and rendered article must identify
the requested story. The worker waits for a stable body and, when the
publisher supplies a word count for that story, treats a much shorter body
as a possible preview. That heuristic cannot establish completeness. The
worker removes identified publisher footer, author-bio and related-story elements before
passing the page to the existing Markdown and picture extractor. Existing
time, size, cancellation and one-article-at-a-time limits still apply.
Offline tests use made-up pages, including previews and unsafe redirects.

On 2026-12-30 the same outage article returned a 770-byte HTTP 401 page
with DataDome and CAPTCHA markers in both Playwright 1.56 / Chromium 141
and the previously successful Playwright 1.60 / Chromium 148. Fresh,
signed-out Chrome 159 also received a 401 on the two trial articles.
Changing the executable alone did not restore access. The isolated worker
now identifies recognizable verification and sign-in pages without copying
the response text into diagnostics.

On the same Mac, regular Google Chrome 159 loaded both articles. Three rounds
through the MCP handler returned all 11 marked paragraphs of the Azure
outage article and all 21 of the email outage article. The final round also
verified both headlines, subheadings, image links and captions. The trials do not
isolate the effect of profile state, extensions, or other browser differences.
They cannot establish continued access or the completeness of future pages.

The server owner can opt in with `WEB2MD_WSJ_BROWSER=chrome`. The same
`wsj_referrer` call then opens one regular Chrome window on macOS. Chrome
handles the visit with its own settings and extensions. The worker neither
sets a referrer in this mode nor reads cookies from the user's profile.
Only enable this mode if all server callers are trusted to open articles
in that browser. A caller's argument, a missing dependency or a failed request
will never switch a server into this mode.

The regular browser can follow redirects and load outside resources. The
worker accepts only WSJ article paths ending in an ID and simple query
parameters. It addresses its new tab by window and tab ID and checks the
host and story slug before asking Chrome to save a single file. It checks
both MHTML addresses and the canonical link before passing any text back.
Only the first HTML part is parsed, without executing scripts or loading
resources. The page's article word-count meta tag replaces the script data
that Chrome omits from a saved page. The worker keeps one article, its
headline and subheading, and selected article metadata. A private temporary
directory holds the capture during the call. The worker removes it on exit,
including ordinary cancellation.

Commits: [`004aedb`][004aedb], [`82e3590`][82e3590], [`8743c8a`][8743c8a].

### 5.26 A Washington Post article can be read from its structured data

Bypass Paywalls Clean (BPC) supplies three headers for the Washington Post:
a Googlebot user agent, a Google referrer and the `X-Forwarded-For` value
`66.249.66.1`. In fresh sessions on this machine the first two alone were
blocked, while all three returned unrestricted article data. The same
combination worked in direct HTTP requests, so this source needs neither a
browser nor an installed extension. The headers are sent only to validated
Washington Post hosts, and a redirect must remain on the same article before
another request is made.

The Post's page carries ordered article elements in `__NEXT_DATA__`. The
extractor verifies the page and data's canonical addresses, the story ID and
the publisher's `restricted` flag before using those elements. A restricted
or unverifiable response fails instead of being presented as an article. Text,
headings, image links and captions are built in source order and passed through
the shared Markdown extractor. The result is checked against the source text
in order; an extraction that drops text fails. An embedded post with usable
page data can be kept, while other unsupported elements are reported.
When a picture has no usable link, its caption stays in place and the
missing picture is reported. Malformed or non-string links are handled the
same way. A caption alone does not make a page an article.
The MCP tool derives its source choices from the installed vault list, so a
new source and the tool schema cannot silently disagree about the choices.

Nine recent articles across several sections were read end to end, with
metadata and image links. One had an inline picture that was present in the
structured data but absent from the rendered HTML. These trials do not promise
that every article will be available or complete. A publisher check, a
restricted page or a changed data format can stop the call. The project
instructions select this source for Post articles unless the reader requests
another; an error never causes an automatic archive lookup. The existing
fetch, size, extraction, cancellation and article-lock limits still apply.

Commits: [`524f4fe`][524f4fe],
[`79990f3`](https://github.com/joshuaonsc/web2md/commit/79990f38945709c7b7aef8ba361bf77365eb814d),
[`4588137`](https://github.com/joshuaonsc/web2md/commit/458813715708041c8a928cbe1d3428fbbd6e5770),
[`6552b83`](https://github.com/joshuaonsc/web2md/commit/6552b83b908d651bdf221745035a8c94be92cc46).

### 5.27 A New York Times BPC path can render the publisher page

The local BPC 4.5.1.5 rule allows cookies, sends the custom
`Google-InspectionTool/1.0` request user agent on non-static requests and
blocks the publisher's metering requests. BPC changes the HTTP request header
while the browser retains its ordinary JavaScript identity. The default reader uses
Chromium's desktop Chrome user agent and matching client hints for requests
and page JavaScript, and blocks selected metering requests from the BPC rule.
It does not apply BPC's current request-only user agent, load the extension or
use the reader's browser profile. The source is selected as `nyt_bpc` and does
not switch to the archive on failure.

Two saved pages supplied by the reader identify the same article, headline,
author and publication date. The BPC-rendered page has 37 article-body
paragraphs, 1,334 words, two images and two captions. The raw preview has
12 paragraphs, 348 words, no article-body images or captions, and the truncation
marker. Both pages carry the same paid marker, and neither structured article
node supplies a word count or body. Conflicting dates across matching NYT
JSON-LD nodes are ignored.
The preview has NYT `optimistic-truncator-*` elements inside the article body;
the BPC-rendered page does not. That marker is now treated as a possible
preview even when the opening is longer than two paragraphs. The existing
short-paid-page check remains for cases without the marker.

This establishes a useful distinction for one article. Shared extraction
verified the headline, author and date and retained the article-body image
links and both captions. It does not establish that a fresh automated
Chromium session can reproduce the BPC-rendered page or that every full page
lacks this marker. A later live MCP request reached NYT but got a 403 response
with a DataDome server header and a JavaScript challenge message. The reader
confirmed the same article opens in a browser with BPC enabled. The 403 does
not identify which request or browser attributes DataDome evaluated, and it
does not establish whether changing any one attribute would affect the
response.

On 2026-12-31 the unmodified headless reader again received a DataDome
HTTP 403 for the December 13 rare-earths story. The refusal came on the
article navigation, before the extractor ran. The reader now labels the
recognizable verification response and omits the challenge payload from
its diagnostic. A refusal ends the call.

Two live calls through the local MCP handler with regular Chrome on the
same Mac returned all 37 article-body paragraphs in order and both in-body
images and captions. The first lacked a byline. Chrome saved no JSON-LD,
and the `article:author` field held a profile link. Reading the printed name
from the Times' `byl` metadata restored the author on the second call.
The final comparison also verified the headline, date, summary, lead image
and lead caption. The CLI also returned the story with the author, date
and three image links. These results establish what worked for that page
and session. The cause of the 403 and the completeness of other articles
remain uncertain.

As with WSJ, regular Chrome requires a separate, local opt-in. Only enable
`WEB2MD_NYT_BROWSER=chrome` if every caller can be trusted with the article
access of the Mac owner's browser. Chrome controls redirects, extensions
and network requests. The worker accepts only simple dated NYT article
links, addresses its own window and tab by ID and checks the full story
path before saving or closing. It checks the snapshot and first HTML part
against the requested URL, then verifies a single canonical link, headline
and article body. The private capture is removed after reading.

The worker keeps the headline, summary, lead figures, article body and
selected public metadata. It rejects verification and sign-in pages and
looks for the truncator before discarding hidden elements. Without the
paid marker from JSON-LD, it conservatively rejects a body of at most two
paragraphs totaling 100 words or fewer. This may reject a complete short
story. Offline tests use invented text and simulated Chrome captures,
including a 37-paragraph story and a 12-paragraph preview.

## 6. Testing

There are over 1,200 tests and none of them reaches the network.

- **Plain unit tests** for the Coverage Notes, the tree, the command line, the
  server's contract and the launcher.
- **The real scraper in a real browser against a fake Reddit.** The test
  answers every request the browser makes. The fake pages copy the markup of
  live pages, down to the line breaks, and say so where a case was not met
  live.
- **Saved copies of live pages**, used while developing: the old and new
  extraction are run against the same saved page and compared. The indentation
  change was checked this way on 160 comment and post bodies, and the change to
  article pictures on nineteen article pages (5.20).
- **Archive history on made-up pages**, including a chain of failed saves,
  a readable earlier copy, wrong dates and addresses, and a preview that
  passes the length check. The tests also exercise cancellation and the
  shared deadline.
- **The real article extractor on made-up pages**, including an FT app page
  rendered in Chromium with a delayed article, a neighboring story and
  separate publication and update times. Browser requests are answered or
  blocked inside the tests.

Most faults were reproduced before the fix was made, on the live thread or on a
saved copy of its page. For some fixes the new tests were first run against the
old code to see them fail. That was not done for every test, and several tests
cover cases never met live, such as a page replaced by another thread
mid-scrape. GitHub runs the whole suite, browser tests included, on every push.
Live pages are loaded sparingly and one at a time.

## 7. How it was built: the trial loop

1. I give a Claude project a thread or an article. It calls the tool, audits
   the result against the instructions, and writes a summary with a note on the
   quality of the scrape.
2. I paste that report to a coding agent working in the repository.
3. The agent reproduces what the report describes, finds the cause, fixes it,
   adds tests, and updates the README and the instructions if the output
   changed.
4. I decide what is in scope, restart the server, and run the thread again.

| Trial | Thread | What came back | What it exposed | After the fix |
| --- | --- | --- | --- | --- |
| 1, 2026-11-14 | 72 comments | Out of time after 35 page loads | Hidden per-comment links followed as cut-offs | 4 page loads, 41 seconds, complete |
| 2, 2026-11-16 | 231 comments | Out of time; one page took 62 seconds | Branches expanded a second time | 166 seconds, then 145, complete |
| 3, 2026-11-16 | 179 comments | 178 captured, complete, 75 seconds | Nothing | |
| 4, 2026-12-08 | 994 comments | 913 captured, wrong address in the header | A related-post link clicked as a control | 922 captured from 34 continuation pages, right address, the 10 pages left out listed |
| 5, 2026-12-08 | 396 comments and a closed poll | 395 captured, complete, 187 seconds; the poll read with each option's votes | A list a commenter wrote is set with the same bullet as the replies under the comment | Such lists are bulleted with `*`; every `-` in the tree opens a comment (5.15) |
| 6, 2026-12-09 | 177 comments and an open poll | 173 captured, complete, 88 seconds; the poll read as open, with its options, the votes so far and its closing time | Nothing | |
| 7, 2026-12-12 | An article | 6,607 characters in 6 seconds | No title, author or date; the copy's date unknown; the one picture listed twice (5.18, 5.20) | See trial 8 |
| 8, 2026-12-12 | The same article | 6,458 characters in 3 seconds; title, author and the copy's date given, the picture listed once | No publication named | The publisher's host stands in for it (5.18) |
| 9, 2026-12-12 | The same article, through the connector with its token | 6,471 characters; the publisher's host given as the publication | The copy's time given without its time zone | The time from the copy's address is marked UTC (5.18) |
| 10, 2026-12-13 | Another article | Cloudflare's "One more step" check page, returned as the article (1,022 characters) | The check page was not recognised | The call fails as a human-check page (5.17) |
| 11, 2026-12-13 | A third article | 15,266 characters in 5 seconds; title, author, publication and the copy's time given | No publication date: the copy keeps none of the publisher's metadata; the author's portrait in the text | The date printed under the headline is read (5.18) and the portrait is left out (5.20) |
| 12, 2026-12-13 | A fourth article, from the same site | 23,783 characters in 4 seconds; the same details given | Links through the archive's redirect, one with its `http://` gone; the site's "Related" list at the end of the text; no publication date | Links go to their destinations and the list is left out (5.18, 5.19) |
| 13, 2026-12-13 | The fourth article again | 22,966 characters; the date given, the links at their destinations, the "Related" list gone | The byline at the top of the text over three indented lines | Each run of spaces and line breaks in a line of text is written as one space (5.19) |
| 14, 2026-12-14 | An article from another site | A bot-check page the archive had saved, returned as the article (1,730 characters) | The check's one line was not known; with no article in the page the archive's own panels came out as the text | The call fails as a human-check page (5.17), and the archive's panels are taken out of every copy (5.19) |
| 15, 2026-12-14 | An article from the site of trial 10 | Failed: the archive answered 404 | The address still carried a sharing parameter that the reading model was not sure it could remove | The instructions name the parameter (5.11) |
| 16, 2026-12-14 | An article from another site | 15,223 characters; title, date and pictures given | No author, though the byline stood in the text; close to a third of the text was what the site sets after its article | The author is read from the byline (5.18); what follows the article is left out and named (5.19) |
| 17, 2026-12-14 | An article from another site | 13,471 characters; five pictures named as left out, a paragraph missing, no date | Captions written as paragraphs sent Trafilatura to its fallback pass; the headline, the date and the lead picture stood in a header beside the article; the archive had cut the title short | Captions follow the page's own markup (5.20); the header is read with the article (5.19); the title is completed (5.18) |
| 18, 2026-12-14 | The articles of trials 14, 16 and 17 again | The check page failed as one; one result named its author and ended with its article; the other kept its six pictures, its lost paragraph and its date | Two headlines in one result, the page's title above and the printed headline in the text; a reading-time label at the top of two texts; the failure read as if the archive had given no copy, and the reading model reported it so | The printed headline is the title (5.18); the label is left out (5.19); a check page inside a copy is reported as the copy's (5.17) |
| 19, 2026-12-15 | The article of trial 14 again | Failed: the archive's copy holds a human-check page, with the copy's date; the reading model reported it so and made no reading copy | Nothing | |
| 20, 2026-12-15 | The article of trial 16 again | 11,023 characters; the shortened text and, made without being asked, a reading copy that matched the tool's text word for word | The reading model chose the copy's name itself; the last line of the article was left out of the shortened text without a mark | Every copy is named by one rule, and a cut at the end of the text is marked like any other (5.21) |
| 21, 2026-12-15 | The article of trial 17 again, from a newer copy | 12,420 characters; the reading copy named by the rule and matching the tool's text word for word; its six pictures show in a Markdown reader and are links in Claude's own panel | The reading model took an older date for the day and called the time of the call an anomaly, as it had in trial 20 | The instructions say that the time of the call is the server's clock and that a difference from the model's own date is no anomaly |
| 22, 2026-12-15 | A long article (8,632 words) from another site | 52,317 characters; the reading model would not copy a text of that length, summarised it in its own words and made no reading copy | A page design that prints its headline one letter to an element, shows a section's first word to the eye with a hidden twin for screen readers, hides the byline's separator the same way and clips each picture's frame: the title came back without its spaces, six opening words and all five pictures were lost, and the byline, which has no link, named no author | A byline in plain words on a line of its own is read (5.18); the rest is one site's design and stays a limit (section 8) |
| 23, 2026-12-15 | 7 comments, the first thread after the backend was split (5.22) | 7 captured, complete, 17 seconds | Nothing | |

## 8. Limits

- **Blocks.** Reddit can refuse the server's address at any time. The tool
  recognises a block and stops. It has no way to prevent one.
- **Very large threads** come back incomplete (5.6).
- **Result size** is measured and not limited (5.14).
- **Images, GIFs and videos** are marked and not read (5.8). Describing them
  inside a scrape would take a model call for each, in a call with a fixed
  time budget and for a number of images nobody knows in advance. The marker's
  address is what the tool offers.
- **Open polls** show no votes per option (5.13).
- **Markup.** Extraction follows Reddit's current page components and will need
  attention when they change. The fake-Reddit tests document what it relies on.
- **One shared token.** Whoever holds it can call the server. There are no
  separate users, and nothing records who called (5.16).
- **Hidden parts of an article page.** The extraction library drops what a
  page hides from screen readers, and in a saved copy whatever carries a
  style that says hidden. One site's design shows words and pictures inside
  such elements and prints its headline one letter at a time, and a result
  from it loses them (trial 22). The saved copies of two newspapers hold
  nothing of the kind.
- **FT app articles** depend on the signed-out app and its layout. A change
  in what the app shows or how it marks a story may stop a read (5.23).
- **Archived articles** come from one archive. At most three linked copies
  are checked, and only when requested (5.24). A failure to find readable text
  tells us about those copies alone. A check page or an error page is known by
  its wording in sixteen languages (5.24). One in another language or in
  other words comes back as a few words that the Retrieval Notes call very
  short. Text left out of an article is noted when it reads as a sentence, and a
  list of links when a sentence of the text leads into it or a heading has
  nothing else under it. Other lost lists, headings and labels go without a note.
  On a page without an `<article>` a loss is noted only where the story can be
  told from the rest of the page, and lists are not looked for. A very short
  story can lose a sentence there with no note, and so can one laid out like a
  thread. An opening or closing sentence whose links lead to no other site can
  stay lost without a note, because an invitation to sign in looks the same
  (5.18). A box of links set between a sentence with a colon and the reported
  speech it leads into is named as if the article had lost it. A list the author
  set under a heading can be lost, and on a page that is not in English no list is
  looked for or named. A list of the site's other stories can still stay after a
  sentence with a colon in the run of the story, if the rules do not know its
  wording (5.19). A picture that stands apart from the text is named only when it
  has a caption (5.20). What a site sets after its article is recognised by its
  shape, and a shape no trial has shown stays in the text (5.19).

## 9. What I would change

- **How controls are found.** The scraper picks what to click by a control's
  words, and 5.9 shows what that cost. Every control that has mattered so far
  is a button inside one kind of element in Reddit's markup. Selecting by that
  element would be narrower than matching text.
- **The time budget belongs to one client.** The 210 seconds comes from
  Claude's 240. Another client needs another number, and a scrape cannot
  outlast the call that started it. Keeping a scrape's progress on the server
  (section 10) would remove that tie.

## 10. Later

- Continue a scrape on a second call (5.6).
- Further vaults for articles (5.17).
- Moving to version 2 of the MCP Python package (pinned below 2 for now).

## 11. Not yet decided

- What to do with a result larger than the client's limit (5.14).
- Whether fresh headless Chromium can reliably read the NYT example (5.27).
  The successful live checks used the opt-in regular Chrome session.

[archive.is]: https://archive.is/
[8743c8a]: https://github.com/joshuaonsc/web2md/commit/8743c8a80e9ecc75feaee8a8ec1e992bfa49ccd3
[82e3590]: https://github.com/joshuaonsc/web2md/commit/82e35901f7e54e33c0acc9ba454669906697343f
[004aedb]: https://github.com/joshuaonsc/web2md/commit/004aedbe3683112d46c3e1aa5cf5a8bd6b60c1b3
[cefa64d]: https://github.com/joshuaonsc/web2md/commit/cefa64d6224c7db7138e05c26282c3e72ca1a31d
[a6b7bd5]: https://github.com/joshuaonsc/web2md/commit/a6b7bd53eb310537b5f49458bbb8a3b96591f2c3
[Trafilatura]: https://trafilatura.readthedocs.io/
[74a29e5]: https://github.com/joshuaonsc/web2md/commit/74a29e5
[0ac62e6]: https://github.com/joshuaonsc/web2md/commit/0ac62e6
[e445f84]: https://github.com/joshuaonsc/web2md/commit/e445f8427c657da2740835baf557e6e55531fb45
[f1f7c34]: https://github.com/joshuaonsc/web2md/commit/f1f7c34
[86ecc93]: https://github.com/joshuaonsc/web2md/commit/86ecc93
[c0bcb7f]: https://github.com/joshuaonsc/web2md/commit/c0bcb7f
[b6e7614]: https://github.com/joshuaonsc/web2md/commit/b6e7614
[5035fdc]: https://github.com/joshuaonsc/web2md/commit/5035fdc
[613e2e1]: https://github.com/joshuaonsc/web2md/commit/613e2e1
[eb72226]: https://github.com/joshuaonsc/web2md/commit/eb72226
[5cbe042]: https://github.com/joshuaonsc/web2md/commit/5cbe042

[3c44279]: https://github.com/joshuaonsc/web2md/commit/3c44279e1ac44b27d53e7d15f5b3ae9fd9f12b71
[06cafda]: https://github.com/joshuaonsc/web2md/commit/06cafdad01765d1de37cb99e101ee4315cf6d5c8
[b8c66bb]: https://github.com/joshuaonsc/web2md/commit/b8c66bb37e820233d142973f753875ae4729bf1e
[ca180e2]: https://github.com/joshuaonsc/web2md/commit/ca180e2ebce17ed5fd865599af2bc8f32f082da4
[3302d88]: https://github.com/joshuaonsc/web2md/commit/3302d88865c98f7a95439b25bb58be21c359d9b0
[42ff2dc]: https://github.com/joshuaonsc/web2md/commit/42ff2dc451583538632085e659576301313e5059
[dc0a152]: https://github.com/joshuaonsc/web2md/commit/dc0a1522986b2e91d2327a4d15d3673843f9cb99
[6254e39]: https://github.com/joshuaonsc/web2md/commit/6254e39982b4fac96435c56fdb309aead18de869
[b326942]: https://github.com/joshuaonsc/web2md/commit/b326942baeb83bb8d8fb939abc50fe5cd8b05c85
[934c415]: https://github.com/joshuaonsc/web2md/commit/934c415fe56541c7f7f61ae838da41ea26d72e0b
[079677e]: https://github.com/joshuaonsc/web2md/commit/079677e65faa491a4cdf31941131de4d8cbf3774
[3f7c60c]: https://github.com/joshuaonsc/web2md/commit/3f7c60c5b140960532d7c61d36b54adf075b903f
[2b75779]: https://github.com/joshuaonsc/web2md/commit/2b757794329bd5fc50bda33d20b79f050905aca8
[a6f6bcd]: https://github.com/joshuaonsc/web2md/commit/a6f6bcd997345c66b4dac11db114d092b18955e4
[f2271ee]: https://github.com/joshuaonsc/web2md/commit/f2271ee1df3cadc1a3c08fdbbc44fe8f0b606ea6
[26b9c70]: https://github.com/joshuaonsc/web2md/commit/26b9c702a4f0f5374d9a175ab1294e9aa862417e
[f0d3fa3]: https://github.com/joshuaonsc/web2md/commit/f0d3fa32282cd4a84fe865ebf86c25bdb73d7b3b
[a267976]: https://github.com/joshuaonsc/web2md/commit/a267976f7ab4ad66d41910e31c9e4112d4dfc40b
[d5a0402]: https://github.com/joshuaonsc/web2md/commit/d5a0402a0a8c98a907c34e2ce6d376ac25db7123
[ea7de19]: https://github.com/joshuaonsc/web2md/commit/ea7de190764fae1c12b8f03f81e1502a841c74ff
[d359006]: https://github.com/joshuaonsc/web2md/commit/d359006e45fad2d8dde4dea9b66ac1c107d26a53
[68cbb29]: https://github.com/joshuaonsc/web2md/commit/68cbb29bf59e12987e4828075dadf20f4c6d0121
[557920d]: https://github.com/joshuaonsc/web2md/commit/557920dafe4dd1c433f8532d03fbd9a2036022c8
[6fa49c9]: https://github.com/joshuaonsc/web2md/commit/6fa49c963ca0e09ec40679fea6f02e6302a4affe
[9e7f4c4]: https://github.com/joshuaonsc/web2md/commit/9e7f4c4648644a570efa76655c7dbc941e2fe3d1
[524f4fe]: https://github.com/joshuaonsc/web2md/commit/524f4fe9f96a4fbbddd1641f9bb243dca7688b43
