"""Settings of the browser backend.

How long it waits, how far it goes, how the browser presents itself, and what
it looks for on a page. The other modules of the backend read these as
``settings.NAME`` at the moment they need the value, so a test or a caller that
changes one here changes it for all of them.
"""

INITIAL_LOAD_TIMEOUT_MS = 60_000      # global page-load deadline (req. §5)
COMMENT_WAIT_TIMEOUT_MS = 60_000      # wait for the comment section to render
# The same wait on a thread that says it has no comments. Not zero: the count
# can lag behind a first comment made a moment ago.
NO_COMMENTS_WAIT_MS = 3_000
EXPANSION_CLICK_TIMEOUT_MS = 10_000   # per-expansion-click deadline (req. §5)
MAX_EXPANSION_CYCLES = 50             # infinite-loop guard on mega-threads
MAX_DEEPLINK_FETCHES = 150            # cap on "continue this thread" pages visited

# A "continue this thread" permalink page is small and loads fast, so it does
# not need the heavy main-feed settle waits. These keep deep-link-heavy threads
# (30+ pages) from blowing past a request timeout.
LIGHT_IDLE_TIMEOUT_MS = 2_500         # network-idle wait on focused pages
LIGHT_SETTLE_MS = 300                 # render settle on focused pages, and on a
                                      # thread page with nothing left to load
# A focused page is one of many, so one that stalls must not eat the budget the
# way the main page is allowed to: it gets this long to load, and this long for
# its comments to appear, before the walk moves on.
LIGHT_LOAD_TIMEOUT_MS = 20_000
LIGHT_COMMENT_WAIT_MS = 10_000

# The load loop makes passes over a page until this many in a row add no
# comments.
QUIET_CYCLES_TO_STOP = 2
# A focused page arrives whole: on the 25 loaded from live threads
# (2026-11-14 and 2026-11-16) the count never changed after the first pass, so
# one quiet pass ends it. That holds only while nothing there has needed a
# second look; see _load_comments for when the full count applies instead.
LIGHT_QUIET_CYCLES_TO_STOP = 1

# One scrape runs at a time, so a call that arrives while another is running
# waits for the browser, and the wait comes out of its own time budget.
QUEUE_WAIT_WORTH_REPORTING_S = 1.0    # shorter waits are not mentioned anywhere
# Least budget a call that had to wait may start with. Loading the thread page
# and making a first pass over it takes about this long, and the budget is only
# checked between steps, so with less left the answer would arrive late.
MIN_BUDGET_TO_START_S = 30.0

# The budget is soft: it is looked at between steps. These bound the steps.
# How long after the budget has run out everything has to have stopped. The
# server's budget is 210 s and Claude drops a call at 240, so this leaves 15 s
# to write the result out and send it.
HARD_STOP_AFTER_BUDGET_S = 15.0
# The longest a script inside a page may take. The slowest in normal use is a
# full scroll of a long page, about 6 s.
SCRIPT_LIMIT_S = 30.0
# Closing a tab takes a fraction of a second, and so does closing the browser
# with all that belongs to it, unless they hang.
CLOSE_LIMIT_S = 4.0
# A cold start of the browser and its first tab takes a second or two.
START_LIMIT_S = 60.0
# How long a tab may take to answer the simplest question before it is replaced.
PROBE_LIMIT_S = 2.0
# How long to wait for the caller to take a progress message.
REPORT_LIMIT_S = 2.0
# How many crashed or hanging tabs one scrape replaces before it stops.
MAX_TAB_REPLACEMENTS = 2

VIEWPORT = {"width": 1280, "height": 800}
LOCALE = "en-US"
TIMEZONE = "America/New_York"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
ACCEPT_LANGUAGE = "en-US,en;q=0.9"
# Low-risk, no-dependency headless hardening. `--disable-blink-features=
# AutomationControlled` removes the most-checked `navigator.webdriver` tell at
# the browser level; the init script papers over a few more obvious ones. NOTE:
# this reduces DOM-level fingerprinting only -- it does NOT defeat a network/IP
# or TLS-level block (the "blocked by network security" interstitial), which is
# upstream of the browser. See _assert_not_blocked.
LAUNCH_ARGS = ["--disable-blink-features=AutomationControlled"]
_STEALTH_JS = (
    "Object.defineProperty(navigator,'webdriver',{get:()=>undefined});"
    "Object.defineProperty(navigator,'languages',{get:()=>['en-US','en']});"
    "Object.defineProperty(navigator,'plugins',{get:()=>[1,2,3,4,5]});"
    "window.chrome=window.chrome||{runtime:{}};"
)

# Shreddit (Reddit's current React/web-component SPA) renders comments as
# <shreddit-comment> custom elements; older/fallback markup uses a testid.
COMMENT_SELECTOR = "shreddit-comment, [data-testid='comment']"
POST_SELECTOR = "shreddit-post, [data-testid='post-container']"

# Signals that we got an interstitial instead of the thread (req. §5).
BLOCK_SIGNALS = (
    "blocked by network security",
    "whoa there, pardner",
    "you've been blocked",
    "verify you are a human",
    "complete the captcha",
)
