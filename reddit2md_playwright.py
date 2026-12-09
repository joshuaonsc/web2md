"""Playwright-based fetching backend for reddit2md.

As of 2026-05-31 Reddit returns HTTP 403 ("blocked by network security") for
all unauthenticated requests to the ``.json`` endpoints, and new OAuth app
registration is gated behind a manual approval process. The legacy HTTP/JSON
fetcher in ``reddit2md.py`` is therefore broken at the network layer and cannot
be fixed by tweaking headers.

This module renders the standard Reddit thread page in a headless Chromium
instance, clicks the interactive "more replies" / "more comments" stubs to
expand the tree, and scrapes the DOM. Crucially, it emits the *same*
intermediate data structure that the legacy ``fetch()`` produces -- a two-element
Reddit "listing" list -- so the downstream ``to_md()`` / ``render()`` markdown
conversion requires zero changes. Only the data *source* differs.

The legacy JSON fetcher is intentionally left untouched in ``reddit2md.py``:
it is faster and simpler if Reddit ever rolls back the lockdown, and it remains
the reference implementation for the data model this module reconstructs.
"""

import asyncio
import re
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from urllib.parse import urlparse

from reddit2md import Reddit2MdError, validate_url

# --------------------------------------------------------------------------- #
# Tuning constants
# --------------------------------------------------------------------------- #

INITIAL_LOAD_TIMEOUT_MS = 60_000      # global page-load deadline (req. §5)
COMMENT_WAIT_TIMEOUT_MS = 60_000      # wait for the comment section to render
EXPANSION_CLICK_TIMEOUT_MS = 10_000   # per-expansion-click deadline (req. §5)
MAX_EXPANSION_CYCLES = 50             # infinite-loop guard on mega-threads
MAX_DEEPLINK_FETCHES = 150            # cap on "continue this thread" pages visited

# A "continue this thread" permalink page is small and loads fast, so it does
# not need the heavy main-feed settle waits. These keep deep-link-heavy threads
# (30+ pages) from blowing past a request timeout.
LIGHT_IDLE_TIMEOUT_MS = 2_500         # network-idle wait on focused pages
LIGHT_SETTLE_MS = 300                 # render settle on focused pages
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


# --------------------------------------------------------------------------- #
# In-browser extraction (runs inside the page via page.evaluate)
# --------------------------------------------------------------------------- #
#
# Returns a plain JSON object: {"post": {...}, "comments": [flat list]}.
# Each comment carries its `parentid`; the Python side rebuilds the parent/child
# tree from `parentid` alone (authoritative and order-independent). A `depth`
# attribute is also captured for reference but is NOT used for tree-building.

_EXTRACT_JS = r"""
() => {
  // --- Images, GIFs and videos: marked, not read ---------------------------
  // The page's pictures are not looked at. Each one leaves a marker where it
  // stood, "[image](url)", "[gif](url)" or "[video](url)", so whoever reads the
  // Markdown knows it was there and can follow the link. Without the marker an
  // image-only comment came out as a link with no text, and looked empty.
  // `seen` counts the markers written while one comment or post body is read.
  let seen = null;
  function mark(kind, url, label) {
    if (seen) seen[kind] = (seen[kind] || 0) + 1;
    const text = label ? `${kind}: ${label}` : kind;
    return url ? `[${text}](${url})` : `[${text}]`;
  }
  // Absolutize relative Reddit links so they're valid outside the page.
  function absolute(href) {
    return href && href.startsWith("/") ? "https://www.reddit.com" + href : href;
  }
  // Alt text Reddit writes itself, which says nothing about the picture.
  const GENERIC_ALT = /^(comment image|media poster|image|img)?$|^r\/\S+ - /i;
  // An emoji or emote set in a line of text, as opposed to a picture someone
  // attached. Attached media always sits in a <figure>; emotes are small.
  function isEmote(img) {
    if (img.closest("figure")) return false;
    const small = ["width", "height"].some((name) => {
      const size = parseFloat(img.getAttribute(name) || "");
      return size > 0 && size <= 40;
    });
    const alt = (img.getAttribute("alt") || "").trim();
    return small || /emote|emoji/i.test(img.getAttribute("class") || "") ||
           /^:[^\s:]+:$/.test(alt);
  }
  // What a link holds besides text. Reddit renders a comment image as
  // <figure class="rte-media"><a href=FULL-SIZE><img></a></figure>, and a GIF
  // the same way with a <shreddit-player gif> where the <img> would be.
  function mediaIn(node) {
    const player = node.querySelector("shreddit-player, video");
    if (player) return player.hasAttribute("gif") ? "gif" : "video";
    const pictures = [...node.querySelectorAll("img")];
    return pictures.some((img) => !isEmote(img)) ? "image" : null;
  }

  // --- HTML -> lightweight markdown, preserving paragraphs and links ------
  // `textOnly` leaves media out: used to read the words beside a picture that
  // a link wraps, once the link itself has become the picture's marker.
  // What an inline element holds, between the marks its author would have
  // typed for it. Space at either end stays outside the marks, and an element
  // holding nothing but space is passed through as it stands.
  function marked(inner, open, close) {
    const core = inner.trim();
    if (!core) return inner;
    const lead = inner.slice(0, inner.length - inner.trimStart().length);
    const trail = inner.slice(inner.trimEnd().length);
    return lead + open + core + close + trail;
  }

  function serialize(node, textOnly) {
    if (!node) return "";
    let out = "";
    // Where in `out` the last superscript's closing ")" stands, while nothing
    // but space has followed it; -1 otherwise. See the "sup" case below.
    let raised = -1;
    node.childNodes.forEach((child) => {
      if (child.nodeType === Node.TEXT_NODE) {
        if (/\S/.test(child.textContent)) raised = -1;
        // Reddit's page source breaks its markup over lines and indents it:
        // "<p>\n      words\n    </p>". That layout is nobody's writing, and
        // copied as it stood it left every paragraph after the first indented
        // by six spaces, which a Markdown reader takes for a code block. The
        // line breaks are kept; the spaces and tabs around them are dropped.
        // Code is not touched: a <pre> is copied whole in its own case below.
        out += child.textContent.replace(/[ \t]*\n[ \t]*/g, "\n");
        return;
      }
      if (child.nodeType !== Node.ELEMENT_NODE) return;
      const tag = child.tagName.toLowerCase();
      if (tag !== "sup") raised = -1;
      if (tag === "img") {
        const alt = (child.getAttribute("alt") || "").trim();
        const said = GENERIC_ALT.test(alt) ? "" : alt;
        if (isEmote(child)) { out += said; return; }  // its alt text stands in
        if (!textOnly) {
          out += mark("image", absolute(child.getAttribute("src") || ""), said);
        }
        return;
      }
      if (tag === "shreddit-player" || tag === "video") {
        if (textOnly) return;
        const source = child.querySelector("source");
        const src = child.getAttribute("src") ||
                    (source ? source.getAttribute("src") : "") || "";
        out += mark(child.hasAttribute("gif") ? "gif" : "video", absolute(src));
        return;
      }
      if (tag === "a" && !textOnly) {
        const kind = mediaIn(child);
        if (kind) {
          // A link around a picture: its address is the picture's full size.
          const href = absolute(child.getAttribute("href") || "");
          out += mark(kind, href, clean(serialize(child, true)));
          return;
        }
      }
      if (tag === "ul" || tag === "ol") {
        out += "\n\n" + list(child, textOnly) + "\n\n";
        return;
      }
      if (tag === "table") {
        out += "\n\n" + table(child, textOnly) + "\n\n";
        return;
      }
      const inner = serialize(child, textOnly);
      switch (tag) {
        case "a": {
          const href = absolute(child.getAttribute("href") || "");
          // Reddit auto-links bare keywords to internal /search/?q=... — these
          // aren't links the commenter wrote, so unwrap to plain text.
          if (/\/search\/?\?q=/i.test(href)) { out += inner; break; }
          out += href ? `[${inner}](${href})` : inner;
          break;
        }
        case "strong":
        case "b":
          out += `**${inner}**`;
          break;
        case "em":
        case "i":
          out += `*${inner}*`;
          break;
        case "code":
          out += "`" + inner + "`";
          break;
        // Three marks Reddit shows and plain words do not. Each is written as
        // it is typed on Reddit. Without them the words came through bare:
        // what a commenter had crossed out read as what they stood by, x
        // squared read as "x2", and text hidden until clicked read like any
        // other.
        case "s":
        case "del":
        case "strike":
          out += marked(inner, "~~", "~~");
          break;
        case "shreddit-spoiler":
          out += marked(inner, ">!", "!<");
          break;
        case "sup": {
          const core = inner.trim();
          // Raised text inside raised text is only smaller: the outer marks
          // already say it is raised.
          if (!core || child.parentElement.closest("sup")) { out += inner; break; }
          const lead = inner.slice(0, inner.length - inner.trimStart().length);
          if (raised >= 0) {
            // Carried straight on from the last superscript. Reddit raises
            // "^^I ^^am ^^a ^^bot" a word at a time; one run gets one pair of
            // marks, not a pair to a word.
            out = out.slice(0, raised) + out.slice(raised + 1) + lead + core + ")";
          } else {
            out += lead + "^(" + core + ")";
          }
          raised = out.length - 1;
          out += inner.slice(inner.trimEnd().length);
          break;
        }
        case "pre":
          out += "\n\n```\n" + child.textContent.replace(/\n+$/, "") + "\n```\n\n";
          break;
        case "blockquote":
          out += "\n\n> " + inner.trim().replace(/\n/g, "\n> ") + "\n\n";
          break;
        case "li":
          // An item with no list around it; those in a list are read by list().
          out += "\n* " + inner.trim();
          break;
        case "br":
          out += "\n";
          break;
        case "button":
          // Page controls, never content: a long post's body ends in a
          // "Read more" button whose label would otherwise trail the text.
          break;
        case "shreddit-comment":
          // Never descend into a nested child comment -- its body belongs to
          // that child, not this one. (Shreddit nests replies in the DOM.)
          break;
        case "p":
        case "div":
          out += "\n\n" + inner + "\n\n";
          break;
        case "figure":
        case "figcaption":
          // A picture and its caption: each on a line of its own, flush left,
          // so the marker is a link wherever the Markdown is rendered.
          out += "\n\n" + inner.trim() + "\n\n";
          break;
        default:
          out += inner;
      }
    });
    return out;
  }

  function clean(text) {
    // Collapse the runaway blank lines that the block rules above can produce,
    // then trim. Paragraph breaks survive as single "\n\n".
    return text
      .replace(/[ \t]+\n/g, "\n")
      .replace(/\n{3,}/g, "\n\n")
      .trim();
  }

  // A list, one item to a line. A bulleted list is bulleted with "*", never
  // "-". The reply tree is a list too, bulleted with "-", and a comment's
  // replies start at the indent its own text stands at. With one bullet for
  // both, a list that closed a comment ran on into the replies under it as a
  // single list; a different bullet starts a new list to a Markdown reader,
  // and tells any reader which lines are comments and which are someone's
  // list. A numbered list is numbered as it is on the
  // page: it starts where the page says it starts (<ol start>, 1 otherwise)
  // and counts up, so a list that begins at 3, or picks up again after a
  // paragraph, keeps its numbers. Every further line of an item (a second
  // paragraph, a code block, a list inside the list) is set in under the
  // item's first word. That is what keeps those lines part of the item, and
  // what keeps the numbers of an inner list from being read as the outer one's.
  function list(el, textOnly) {
    const numbered = el.tagName.toLowerCase() === "ol";
    let number = numbered ? el.start : 0;
    const lines = [];
    for (const item of el.children) {
      if (item.tagName.toLowerCase() !== "li") continue;
      const marker = numbered ? `${number++}. ` : "* ";
      const under = "\n" + " ".repeat(marker.length);
      const text = clean(serialize(item, textOnly));
      lines.push(marker + text.replace(/\n(?!\n)/g, under));
    }
    return lines.join("\n");
  }

  // A table as a Markdown table: a row to a line, cells between bars, and the
  // rule under the first row that makes it a table to a Markdown reader. The
  // rule carries each column's alignment where Reddit sets one (a class on the
  // cell). Left to the general rules a table came out one cell to a paragraph,
  // with nothing to say which cells made a row.
  function table(el, textOnly) {
    const rows = [...el.querySelectorAll("tr")]
      .filter((tr) => tr.closest("table") === el)  // not the rows of a table inside
      .map((tr) => [...tr.children].filter((c) => /^t[dh]$/i.test(c.tagName)))
      .filter((cells) => cells.length);  // Reddit leaves an empty row in the head
    if (!rows.length) return "";
    const width = Math.max(...rows.map((cells) => cells.length));
    const words = (cell) => !cell ? "" :
      clean(serialize(cell, textOnly)).replace(/\s*\n\s*/g, " ").replace(/\|/g, "\\|");
    const rule = (cell) => {
      const how = !cell ? "" :
        (cell.getAttribute("class") || "") + " align-" + (cell.getAttribute("align") || "");
      if (/\balign-center\b/.test(how)) return ":-:";
      return /\balign-right\b/.test(how) ? "--:" : "---";
    };
    const across = (make, cells) =>
      "| " + Array.from({ length: width }, (_, i) => make(cells[i])).join(" | ") + " |";
    // Markdown wants a heading row. A table without one gets an empty one,
    // so that no row of its contents is passed off as a heading.
    const headed = rows[0].some((c) => c.tagName.toLowerCase() === "th");
    const head = headed ? rows[0] : [];
    const rest = headed ? rows.slice(1) : rows;
    return [
      across(words, head),
      across(rule, rows[0]),
      ...rest.map((cells) => across(words, cells)),
    ].join("\n");
  }

  // A poll, as Reddit shows it to a visitor who has not voted. Once it has
  // closed, every option stands beside its votes. While it is open the page
  // gives the options, the votes cast so far in all, and when voting closes,
  // but no votes per option.
  function readPoll(el) {
    const count = (n) => {
      const value = parseInt((n && n.getAttribute("number")) || "", 10);
      return Number.isFinite(value) ? value : null;
    };
    const head = el.firstElementChild;
    const total = head ? head.querySelector("faceplate-number") : null;
    const closes = el.querySelector("faceplate-timeago");
    // Open: each option is a radio button.
    const options = [...el.querySelectorAll("faceplate-radio-input")].map(
      (radio) => ({ text: clean(radio.textContent || ""), votes: null })
    );
    if (!options.length) {
      // Closed: each option is the block around one vote count, the block
      // being as much of the page as holds that count and no other.
      for (const number of el.querySelectorAll("faceplate-number")) {
        if (number === total) continue;
        let block = number;
        while (block.parentElement && block.parentElement !== el &&
               block.parentElement.querySelectorAll("faceplate-number").length === 1) {
          block = block.parentElement;
        }
        const label = block.querySelector("span");
        options.push({ text: clean(label ? label.textContent || "" : ""), votes: count(number) });
      }
    }
    return {
      closed: /\bpoll closed\b/i.test(head ? head.textContent || "" : ""),
      total: count(total),
      closes: closes ? closes.getAttribute("ts") || "" : "",
      options: options.filter((option) => option.text),
    };
  }

  // One comment's or post's body as Markdown, with a count of what was marked
  // in it: {text, media: {image: n, gif: n, video: n}}.
  function read(node) {
    seen = {};
    const text = clean(serialize(node));
    const media = seen;
    seen = null;
    return { text, media };
  }

  function commentBody(el) {
    // Shreddit puts the rendered comment in a [slot="comment"] container with
    // the markdown in a `.md` div. Crucially, child replies are nested as
    // <shreddit-comment> DOM descendants, so a naive querySelector('.md') on a
    // bodyless comment (e.g. [deleted]/[removed]) would grab a *child's* body
    // and duplicate it at the parent's depth. Scope to containers whose nearest
    // shreddit-comment ancestor is THIS element, so we only ever read its own.
    const candidates = el.querySelectorAll('[slot="comment"], .md');
    for (const node of candidates) {
      if (node.closest("shreddit-comment") !== el) continue;  // belongs to a child
      const md = node.querySelector(".md") || node;
      if (md.closest("shreddit-comment") !== el) continue;
      return read(md);
    }
    return { text: "", media: {} };  // bodyless; the caller labels it
  }

  // --- Post metadata -------------------------------------------------------
  const postEl = document.querySelector("shreddit-post");
  let post = {};
  if (postEl) {
    const subPrefixed =
      postEl.getAttribute("subreddit-prefixed-name") || ""; // "r/python"
    const titleEl =
      postEl.querySelector('[slot="title"]') ||
      document.querySelector("h1");
    const bodyEl =
      postEl.querySelector('[slot="text-body"]') ||
      postEl.querySelector(".md");
    const body = bodyEl ? read(bodyEl) : { text: "", media: {} };
    // A gallery lists its pictures as pages of a carousel. Each page holds
    // several copies of one picture; the i.redd.it one is the original.
    const pages = [
      ...postEl.querySelectorAll('gallery-carousel li[slot^="page-"]'),
    ].filter((li) => !li.closest("shreddit-comment"));
    const pollEl = postEl.querySelector("shreddit-post-poll");
    post = {
      id: (postEl.getAttribute("id") || "").replace(/^t3_/, ""),
      title: (titleEl ? titleEl.textContent : "").trim(),
      author: postEl.getAttribute("author") || "[unknown]",
      subreddit: subPrefixed.replace(/^r\//, ""),
      score: parseInt(postEl.getAttribute("score") || "0", 10) || 0,
      num_comments:
        parseInt(postEl.getAttribute("comment-count") || "0", 10) || 0,
      created: postEl.getAttribute("created-timestamp") || "",
      selftext: body.text,
      body_media: body.media,
      poll: pollEl ? readPoll(pollEl) : null,
      // What kind of post it is ("text", "image", "gallery", "video", "gif",
      // "link", ...) and what it points at: the picture, the video, the
      // article. Missing on a post its author deleted.
      post_type: postEl.getAttribute("post-type") || "",
      content_href: absolute(postEl.getAttribute("content-href") || ""),
      domain: postEl.getAttribute("domain") || "",
      gallery: pages.map((li) => {
        const img =
          li.querySelector('img[src*="i.redd.it"]') ||
          li.querySelector("img.media-lightbox-img[src]") ||
          li.querySelector("img[src]");
        return img ? absolute(img.getAttribute("src") || "") : "";
      }),
    };
  } else {
    const h1 = document.querySelector("h1");
    post = { title: h1 ? h1.textContent.trim() : "", selftext: "" };
  }

  // --- Comments (flat list) ------------------------------------------------
  // Every <shreddit-comment> is captured, INCLUDING deleted/removed ones: they
  // still anchor real reply subthreads, so dropping them would orphan or lose
  // their children. querySelectorAll returns each element once; the tree is
  // rebuilt Python-side from each comment's `parentid`.
  const comments = [];
  document.querySelectorAll("shreddit-comment").forEach((el) => {
    const thingid = el.getAttribute("thingid") || "";
    const timeEl = el.querySelector("time");
    const author = el.getAttribute("author") || "[unknown]";
    // Reddit's own flag for a comment that is gone. A deleted or removed
    // comment normally still carries Reddit's wording as its text ("Comment
    // deleted by user", "Comment removed by moderator"), which is kept as is.
    const deleted = el.hasAttribute("is-comment-deleted");
    const got = commentBody(el);
    let body = got.text;
    if (!body) {
      // Nothing was read: no text and no picture. It is called deleted only on
      // Reddit's word for it. Anything else is a comment this scraper could not
      // read, and saying "[removed]" there would blame a moderator for what may
      // be this scraper's miss, so it gets a label of its own.
      body = deleted ? "[deleted]" : "[no text captured]";
    }
    comments.push({
      name: thingid,
      parent_id: el.getAttribute("parentid") || "",
      author: author,
      score: parseInt(el.getAttribute("score") || "0", 10) || 0,
      depth: parseInt(el.getAttribute("depth") || "0", 10) || 0,
      created: timeEl ? timeEl.getAttribute("datetime") || "" : "",
      body: body,
      media: got.media,
      deleted: deleted,
    });
  });

  return { post, comments };
}
"""

# Clicks every visible "expand" control matching the enabled categories and
# returns how many it clicked. Categorising by button text lets `expand_deep`
# and `expand_wide` stay independent, matching the legacy flags.
_EXPAND_JS = r"""
(opts) => {
  const deepRe = /more repl|continue this thread|continue thread/i;
  const wideRe = /more comment|load more|view more comment|view entire/i;
  // Set on continuation pages only: the comments earlier pages delivered, and
  // the comment this page is rooted at (opts.focus).
  const known = opts.known ? new Set(opts.known) : null;
  const candidates = document.querySelectorAll(
    "button, a, summary, faceplate-partial [role='button'], faceplate-partial button"
  );
  let clicked = 0;
  candidates.forEach((el) => {
    // Click each control at most once. A real "load more" stub is replaced by
    // the comments it loads, so it won't be seen again; but a false-positive
    // match (a toggle, a nav link, an already-collapsed thread control) would
    // otherwise be re-clicked every cycle forever, freezing the loop. Marking
    // it the first time we touch it lets the loop actually settle.
    if (el.dataset.r2mdClicked) return;
    const txt = (el.textContent || "").trim();
    if (!txt) return;
    const isDeep = deepRe.test(txt);
    const isWide = wideRe.test(txt);
    if (!isDeep && !isWide) return;
    if (isDeep && !opts.deep) return;
    if (isWide && !opts.wide) return;
    // A "continue this thread" continuation is an <a> linking to a comment
    // permalink: clicking it would NAVIGATE the page away, dropping every other
    // comment. These are followed separately (see _DEEPLINKS_JS); never click
    // them here. Inline "load more" stubs are <button>s, which are fine.
    if (el.tagName === "A" &&
        /\/comments\/[^/]+\/comment\//i.test(el.getAttribute("href") || "")) {
      return;
    }
    const loader = el.closest('faceplate-partial[src*="more-comments"]');
    if (known) {
      // A continuation page re-roots the tree at one comment and shows again
      // whole branches that an earlier page delivered in full. Expanding those
      // a second time once cost a single page 62 seconds and added nothing.
      // Only the focused comment's own controls, and those under comments not
      // seen before, can lead to anything new.
      const owner = el.closest("shreddit-comment");
      const ownerId = owner ? owner.getAttribute("thingid") : null;
      if (ownerId && ownerId !== opts.focus && known.has(ownerId)) {
        if (loader) loader.dataset.r2mdSkipped = "1";
        return;
      }
    }
    if (loader) {
      // A real inline loader: its src is the request that fetches the replies.
      // Reddit hides some of these with CSS (seen on depth-4 comments, where
      // nothing else on the page leads to their replies), and a hidden one
      // loads just the same when clicked. One click per loader: each holds
      // more than one copy of its button.
      el.dataset.r2mdClicked = "1";
      if (loader.dataset.r2mdClicked) return;
      loader.dataset.r2mdClicked = "1";
      el.click();
      clicked += 1;
      return;
    }
    // From here on only controls are clicked: buttons, and links that go
    // nowhere. A link that leads somewhere is not a control, whatever it says.
    // Reddit puts a rail of related posts on every thread page, and one of
    // them was titled "when reddit says theres more comments than there is on
    // a post": the words looked for above. Clicking it changed the page's
    // address in the middle of a scrape, and on every continuation page too
    // (2026-12-08).
    const link = el.closest("a[href]");
    if (link && !/^(#|javascript:)/i.test((link.getAttribute("href") || "").trim())) {
      return;
    }
    // Anything else that is collapsed/hidden is left alone.
    const rect = el.getBoundingClientRect();
    if (rect.width === 0 && rect.height === 0) return;
    el.dataset.r2mdClicked = "1";
    el.scrollIntoView({ block: "center" });
    el.click();
    clicked += 1;
  });
  return clicked;
}
"""

# Scroll to the bottom repeatedly within a single pass. Reddit's shreddit feed
# only server-renders a handful of comments and lazy-loads the rest via
# intersection-observer-driven <faceplate-partial> sentinels near the current
# bottom -- so without scrolling, querySelectorAll('shreddit-comment') sees only
# those first few. Each jump to the new scrollHeight reveals the next batch;
# we stop once the height stops growing (this pass loaded nothing new).
_SCROLL_JS = r"""
async () => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  let last = 0;
  for (let i = 0; i < 40; i++) {
    window.scrollTo(0, document.body.scrollHeight);
    await sleep(150);
    const h = document.body.scrollHeight;
    if (h === last) break;
    last = h;
  }
  // Nudge back up a little so the next pass can re-trigger a sentinel that
  // only fires on a fresh downward scroll.
  window.scrollTo(0, Math.max(0, document.body.scrollHeight - window.innerHeight * 2));
}
"""

_COUNT_JS = "() => document.querySelectorAll('shreddit-comment').length"

# Collect the "continue this thread" continuation links worth a page load. Once
# a reply chain passes Reddit's depth cutoff, shreddit stops rendering inline
# "load more" buttons and instead links to a focused permalink page
# (/r/<sub>/comments/<postid>/comment/<commentid>/) that re-roots at that comment
# and renders its subtree. We follow those links to recover the buried replies.
# Filtering by link text avoids grabbing ordinary comment permalinks (the
# timestamp/share links share the same URL shape but don't say "more replies").
#
# Most links that pass that filter are NOT cutoffs. Reddit gives every comment
# that has replies a hidden "More replies" link to its own permalink, shown
# only while the comment is collapsed. On one 72-comment thread 29 of the 32
# links were of that kind, and following them spent the whole time budget
# reloading, page by page, replies that were already on the main page. So a
# link is returned only if Reddit is actually showing it, or if the comment it
# points to has none of its replies on this page (a real cutoff). An inline
# loader that is still present after expansion did not load, so its comment's
# own page is returned as the way to reach those replies.
#
# Two kinds are returned, because they are worth different amounts:
#   cutoffs  the comment has replies and none of them are here (a real cutoff),
#            or an inline loader was clicked and did not load;
#   shown    Reddit shows the link although some replies are here. Often the
#            missing one is a deleted reply that no page will ever render.
# Cutoffs are followed first, so a scrape that runs out of time has spent it
# where new comments were most likely.
#
# On a continuation page `scope.known` lists the comments earlier pages
# delivered. Links to those are ignored: each was dealt with on the page that
# first showed it (its replies were there, or its link was queued from there),
# and a continuation page shows it again without its replies, which would make
# every one of them look like a cutoff.
#
# Returns {cutoffs: [...], shown: [...], skipped: n}; `skipped` counts the
# hidden links left out.
_DEEPLINKS_JS = r"""
(scope) => {
  const known = scope && scope.known ? new Set(scope.known) : null;
  const re = /more repl|continue (this )?thread/i;
  const hrefRe = /\/comments\/[^/]+\/comment\/([^/?#]+)/i;
  const hasReplies = (id) =>
    !!document.querySelector('shreddit-comment[parentid="' + CSS.escape(id) + '"]');
  const cutoffs = [];
  const shown = [];
  const seen = new Set();
  const hidden = new Set();
  const add = (href, list) => {
    let abs;
    try { abs = new URL(href, location.origin).href; } catch (e) { return; }
    const key = new URL(abs).pathname;
    if (seen.has(key)) return;
    seen.add(key);
    list.push(abs);
  };
  document.querySelectorAll("a[href]").forEach((a) => {
    const txt = (a.textContent || "").trim();
    const href = a.getAttribute("href") || "";
    const m = hrefRe.exec(href);
    if (!re.test(txt) || !m) return;
    const target = "t1_" + m[1];
    if (known && known.has(target)) return;
    const rect = a.getBoundingClientRect();
    const isShown = !(rect.width === 0 && rect.height === 0);
    const replies = hasReplies(target);
    if (!isShown && replies) { hidden.add(m[1]); return; }
    add(href, replies ? shown : cutoffs);
  });
  const base = /^\/r\/[^/]+\/comments\/[^/]+/.exec(location.pathname);
  document.querySelectorAll('faceplate-partial[src*="more-comments"]').forEach((p) => {
    if (p.dataset.r2mdSkipped) return;  // left alone on purpose, see _EXPAND_JS
    const owner = p.closest("shreddit-comment");
    const id = owner ? (owner.getAttribute("thingid") || "").replace(/^t1_/, "") : "";
    if (base && id) add(base[0] + "/comment/" + id + "/", cutoffs);
  });
  cutoffs.concat(shown).forEach((abs) => hidden.delete(
    (hrefRe.exec(new URL(abs).pathname) || [])[1]));
  return { cutoffs, shown, skipped: hidden.size };
}
"""


# --------------------------------------------------------------------------- #
# The post's body: what kind of post it is, then its text
# --------------------------------------------------------------------------- #

# Written in place of a comment's text when nothing was read from it and Reddit
# does not flag it as deleted (_EXTRACT_JS writes the same words). It means the
# scraper came away empty, which is not the same as a moderator's removal.
NO_TEXT_LABEL = "[no text captured]"
# The same for a post: the page showed no body text and nothing else to mark.
# Normal for a post that is only a title.
NO_POST_TEXT_LABEL = "[no post text captured]"
# A post Reddit calls a poll whose poll could not be read. Without this label
# such a post came out as its text alone, or as "[no post text captured]", and
# nothing said the thread was a poll at all.
NO_POLL_LABEL = "[poll not captured]"

# Written under the title when the address scraped was one comment's own page.
BRANCH_MARKER = (
    "[one branch of the thread: the comment at this address and the replies "
    "under it]"
)

# Reddit replaces the title of a post that is gone with one of these. They are
# its own words, so they count as evidence; an empty body alone does not.
_POST_GONE = (
    (re.compile(r"^\[\s*deleted by user\s*\]$", re.I), "[post deleted by user]"),
    (re.compile(r"^\[\s*removed by moderators?\s*\]$", re.I),
     "[post removed by moderators]"),
    (re.compile(r"^\[\s*removed by reddit\b[^\]]*\]$", re.I),
     "[post removed by Reddit]"),
    (re.compile(r"^\[\s*removed\s*\]$", re.I), "[post removed]"),
)

# Reddit's `post-type` values for a post that is a picture, a clip or a link
# rather than text. `content-href` is then the thing itself.
_POST_MEDIA = ("image", "video", "gif")


def _post_site(post):
    """The site a link post points at, e.g. "cnbc.com"."""
    site = (post.get("domain") or "").strip()
    if not site:
        site = urlparse(post.get("content_href") or "").netloc
    return site[4:] if site.startswith("www.") else site


def _post_markers(post):
    """Lines saying what the post holds besides text, and whether it is gone.

    The tool reads text only. A post that is an image, a gallery, a video or a
    link used to come out with an empty body and nothing to show for the thing
    the whole thread is about; each now leaves a marker with its address.
    """
    lines = []
    if post.get("branch"):
        lines.append(BRANCH_MARKER)
    title = (post.get("title") or "").strip()
    for pattern, marker in _POST_GONE:
        if pattern.match(title):
            lines.append(marker)
            break

    kind = (post.get("post_type") or "").strip()
    href = (post.get("content_href") or "").strip()
    post_id = (post.get("id") or "").strip()
    if kind == "gallery":
        pages = list(post.get("gallery") or [])
        label = f"gallery of {_plural(len(pages), 'image')}" if pages else "gallery"
        lines.append(f"[{label}]({href})" if href else f"[{label}]")
        listed = [
            f"- [image {i}]({address})"
            for i, address in enumerate(pages, 1) if address
        ]
        if listed:
            lines.append("\n".join(listed))
    elif kind in _POST_MEDIA:
        lines.append(f"[{kind}]({href})" if href else f"[{kind}]")
    elif kind == "link" and href:
        site = _post_site(post)
        lines.append(f"[link: {site}]({href})" if site else f"[link]({href})")
    elif kind and href and not (post_id and f"/comments/{post_id}" in href):
        # A kind not met yet that points somewhere other than this thread
        # (a crosspost, say): show where, under Reddit's own name for it.
        lines.append(f"[{kind}]({href})")
    return lines


def _poll_block(poll):
    """A post's poll as Markdown, or "" if the post has none.

    Laid out as the JSON backend laid polls out ("**Poll** — N votes total",
    then an option to a line with its votes and share). A poll that is still
    open gives a visitor no votes per option, so there the options stand alone
    and a closing line says why.
    """
    options = [o for o in (poll or {}).get("options") or [] if o.get("text")]
    if not options:
        return ""
    counted = all(isinstance(o.get("votes"), int) for o in options)
    total = poll.get("total")
    if not isinstance(total, int):
        total = sum(o["votes"] for o in options) if counted else None
    closed = bool(poll.get("closed")) or counted
    head = "**Poll**"
    if total is not None:
        head += f" — {total} votes {'total' if closed else 'so far'}"
    lines = [head, ""]
    for option in options:
        if counted:
            share = (option["votes"] / total * 100) if total else 0
            lines.append(f"- {option['text']} — {option['votes']} ({share:.1f}%)")
        else:
            lines.append(f"- {option['text']}")
    lines.append("")
    if closed:
        lines.append("*Voting closed*")
    else:
        when = ""
        try:
            closes = datetime.strptime(poll.get("closes") or "", "%Y-%m-%dT%H:%M:%S.%f%z")
            when = closes.astimezone(timezone.utc).strftime(": %Y-%m-%d %H:%M UTC")
        except ValueError:
            pass
        lines.append(
            f"*Voting closes{when}. Reddit does not show a visitor the votes per "
            "option while a poll is open.*"
        )
    return "\n".join(lines)


def _poll_missed(post):
    """True if the post is a poll and nothing of the poll could be read.

    Reddit names the post's kind ("poll"), and the page holds an element for
    the poll. Either one says a poll is there; no option read from it says it
    was missed, which is what a change in Reddit's markup would look like.
    """
    is_poll = (post.get("post_type") or "").strip() == "poll" or post.get("poll") is not None
    return is_poll and not _poll_block(post.get("poll"))


def _post_body(post):
    """The post's body for the Markdown: its markers, its text, then its poll."""
    parts = _post_markers(post)
    text = (post.get("selftext") or "").strip()
    if text:
        parts.append(text)
    poll = _poll_block(post.get("poll"))
    if poll:
        parts.append(poll)
    elif _poll_missed(post):
        parts.append(NO_POLL_LABEL)
    return "\n\n".join(parts) if parts else NO_POST_TEXT_LABEL


def _thread_id(url):
    """The thread a Reddit address belongs to: the id after /comments/, or ""."""
    found = re.search(r"/comments/([a-z0-9]+)", urlparse(url or "").path, re.I)
    return found.group(1).lower() if found else ""


def _comment_in(url):
    """The comment an address is the page of, or "" for a thread's own address.

    A comment's page is /r/<sub>/comments/<thread>/comment/<comment>/ (older
    links carry the thread's title where "comment" stands). It shows that
    comment and the replies under it, not the thread.
    """
    found = re.search(
        r"/comments/[^/]+/[^/]+/([a-z0-9]+)/?$", urlparse(url or "").path, re.I
    )
    return found.group(1).lower() if found else ""


# to_md() writes a comment as "- **u/name** (score): " and carries on with its
# body on the same line. A body that opens with a list, a table, a quote or a
# code block has to open on a line of its own instead. Sharing the author's
# line, its first item, heading row, ">" or code fence is plain text to a
# Markdown reader, and what follows is then no list, table, quote or code
# either. The empty line in between is what lets a table, or a list that
# starts past 1, begin at all.
_OPENS_WITH_A_BLOCK = re.compile(r"(?:[*-] |\d+\. |\| |> |```)")


def _set_off(body):
    """`body`, moved below the author's line if it opens with a block."""
    return "\n\n" + body if _OPENS_WITH_A_BLOCK.match(body) else body


# --------------------------------------------------------------------------- #
# Tree assembly: flat depth-tagged list -> Reddit "listing" data structure
# --------------------------------------------------------------------------- #


def _build_listing(post, comments, url):
    """Turn the scraped dict into the exact shape ``to_md()`` expects.

    ``to_md()`` reads:
        data[0]["data"]["children"][0]["data"]      -> post fields
        data[1]["data"]["children"]                  -> comment node tree
    and each comment node is {"kind": "t1", "data": {... "replies": ...}}.
    Because the Playwright path expands stubs *before* extraction, the tree
    contains no "more" nodes, so ``render()`` never takes its HTTP path.
    """
    parsed = urlparse(url)
    # Fall back to URL-derived values so the markdown header is always sane even
    # if a particular attribute was missing from the DOM.
    path_parts = [p for p in parsed.path.split("/") if p]
    url_sub = ""
    url_id = ""
    if "r" in path_parts:
        i = path_parts.index("r")
        if i + 1 < len(path_parts):
            url_sub = path_parts[i + 1]
    if "comments" in path_parts:
        i = path_parts.index("comments")
        if i + 1 < len(path_parts):
            url_id = path_parts[i + 1]

    post_data = {
        "id": post.get("id") or url_id,
        "title": post.get("title") or "[untitled]",
        "author": post.get("author") or "[unknown]",
        "subreddit": post.get("subreddit") or url_sub,
        "score": post.get("score", 0),
        "num_comments": post.get("num_comments", 0),
        "selftext": _post_body(post),
        "permalink": parsed.path or f"/r/{url_sub}/comments/{url_id}/",
    }

    # Rebuild the parent/child tree purely from `parentid` (each shreddit comment
    # carries its parent's thingid, or the t3_ post for top-level). parentid is
    # authoritative and order-independent, so two passes -- build a name->node
    # index first, then attach -- resolve the tree regardless of the order
    # comments arrived in, including focused "continue this thread" pages merged
    # in later. We deliberately do NOT fall back to the DOM `depth` attribute:
    # after a deep-link merge each page's depths are page-relative (a focused
    # page re-roots its target comment at depth 0), so a depth heuristic would
    # misplace nodes. A comment whose parentid resolves to no captured comment
    # (a genuine orphan, or a t3_ top-level) becomes a root.
    nodes = []
    by_name = {}
    for c in comments:
        node = {
            "kind": "t1",
            "data": {
                "name": c.get("name", ""),
                "author": c.get("author", "[unknown]"),
                "score": c.get("score", 0),
                "body": _set_off(c.get("body", "")),
                "created": c.get("created", ""),
                "replies": "",
            },
        }
        nodes.append((node, c.get("parent_id", "")))
        if node["data"]["name"]:
            by_name[node["data"]["name"]] = node

    def add_child(parent_node, child_node):
        if not isinstance(parent_node["data"]["replies"], dict):
            parent_node["data"]["replies"] = {"data": {"children": []}}
        parent_node["data"]["replies"]["data"]["children"].append(child_node)

    roots = []
    for node, parent_id in nodes:
        parent_node = by_name.get(parent_id)  # None for t3_ post or an orphan
        if parent_node is not None:
            add_child(parent_node, node)
        else:
            roots.append(node)

    return [
        {"data": {"children": [{"data": post_data}]}},
        {"data": {"children": roots}},
    ]


# --------------------------------------------------------------------------- #
# Coverage reporting
# --------------------------------------------------------------------------- #

# A comment whose whole text is a notice that it is gone: Reddit's wording
# ("Comment deleted by user", "Comment removed by moderator", "Comment has been
# removed", "[ Removed by Reddit ]") or the bracketed [deleted] / [removed].
# The whole text, because a live comment may well contain those words.
_PLACEHOLDER_RE = re.compile(
    r"^(?:\[\s*(?:deleted|removed)(?:\s+by\s+[\w' ]{1,60})?\s*\]"
    r"|comment\s+(?:has\s+been\s+)?(?:deleted|removed)(?:\s+by\s+[\w' ]{1,60})?)"
    r"\.?$",
    re.I,
)


def _add_reason(state, reason):
    """Record a distinct incompleteness reason (deduped) on the run state."""
    reasons = state.setdefault("reasons", [])
    if reason not in reasons:
        reasons.append(reason)


def _budget_reason(state):
    """Canonical incompleteness reason for hitting the soft time budget.

    Identical from every call site so _add_reason dedups it to a single marker
    even when both the main-page loader and the deep-link loop trip it.
    """
    mr = state.get("max_runtime")
    reason = f"hit the {mr:.0f}s time budget" if mr else "hit the time budget"
    waited = state.get("waited") or 0
    if waited >= QUEUE_WAIT_WORTH_REPORTING_S:
        reason += f", {waited:.0f}s of it spent waiting for another scrape to finish"
    return reason


def _log(line):
    """One line for the processing log (stderr; the server files it per call)."""
    print(line, file=sys.stderr, flush=True)


def _first_line(error):
    return str(error).strip().splitlines()[0][:200]


def _failure_kind(message):
    """Short label for why a page failed, for tallying in the coverage note."""
    m = re.match(r"HTTP (\d{3}) ", message)
    if m:
        return f"HTTP {m.group(1)}"
    for needle, label in (
        ("bot-detection", "bot-detection block"),
        ("login wall", "login wall"),
        ("page load timed out", "page load timed out"),
        ("page navigation failed", "page navigation failed"),
        ("post content never rendered", "post content never rendered"),
        ("DOM extraction failed", "DOM extraction failed"),
        ("changed to another thread", "page left the thread"),
    ):
        if needle in message:
            return label
    return "other error"


# Causes that mean Reddit is declining to serve this address, as opposed to a
# page that was slow or broken. Pressing on after one of these is how a short
# block becomes a long one.
_REFUSALS = ("HTTP 429", "HTTP 403", "bot-detection block", "login wall")


async def _continuation_links(page, scope=None):
    """(cutoffs, shown, hidden links skipped) for the current page.

    See _DEEPLINKS_JS for the two kinds and for `scope`.
    """
    try:
        found = await page.evaluate(_DEEPLINKS_JS, scope)
    except Exception:  # noqa: BLE001 - a page that cannot be asked has no links
        return [], [], 0
    if not isinstance(found, dict):
        return [], [], 0
    return (
        list(found.get("cutoffs") or []),
        list(found.get("shown") or []),
        int(found.get("skipped") or 0),
    )


async def _report(state, message):
    """Tell the caller where the scrape has got to, if it asked to be told.

    Best-effort: a reporter that fails must never fail the scrape.
    """
    on_progress = state.get("on_progress")
    if on_progress is None:
        return
    try:
        await on_progress(message)
    except Exception:  # noqa: BLE001
        pass


def _anon_key(c):
    """Stand-in identity for a comment that was scraped without a thingid.

    The thingid is the merge key. Without one, the same comment met again on a
    "continue this thread" page can only be recognised by where it sits and what
    it says. Score is left out: it drifts between page loads.
    """
    return (
        c.get("parent_id") or "",
        c.get("author") or "",
        c.get("created") or "",
        c.get("body") or "",
    )


def _is_placeholder(c):
    """True for a comment that only stands in for one that is gone.

    Reddit keeps a deleted or removed comment in the tree while replies hang
    off it, and leaves it out of the comment count it reports. Told by Reddit's
    flag or by the text. NOT by the author: an account that was deleted leaves
    "[deleted]" as the author of comments whose text is still there and still
    counted (47 of the 88 such comments on one old thread).
    """
    if c.get("deleted"):
        return True
    body = (c.get("body") or "").strip()
    return not body or bool(_PLACEHOLDER_RE.match(body))


def _plural(n, word):
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _listed(parts):
    """'a', 'a and b', 'a, b and c'."""
    parts = list(parts)
    if len(parts) < 2:
        return "".join(parts)
    return ", ".join(parts[:-1]) + " and " + parts[-1]


def _media_tally(counts):
    """'14 images and 3 GIFs' from {"image": 14, "gif": 3}; '' for nothing."""
    counts = counts or {}
    return _listed(
        _plural(counts[kind], word)
        for kind, word in (("image", "image"), ("gif", "GIF"), ("video", "video"))
        if counts.get(kind)
    )


def _media_note(post, comments):
    """One line naming what was marked instead of read, or None.

    The tool reads text. Pictures, clips and the page a link post points at are
    left as markers in the Markdown; this says how many, so a reader knows the
    thread held them without counting markers.
    """
    items = []
    kind = (post.get("post_type") or "").strip()
    if kind == "gallery":
        pages = len(post.get("gallery") or [])
        items.append(
            f"the post's gallery of {_plural(pages, 'image')}" if pages
            else "the post's gallery"
        )
    elif kind in _POST_MEDIA:
        items.append(f"the post's {'GIF' if kind == 'gif' else kind}")
    elif kind == "link" and post.get("content_href"):
        site = _post_site(post)
        items.append(
            f"the page the post links to ({site})" if site
            else "the page the post links to"
        )
    in_text = _media_tally(post.get("body_media"))
    if in_text:
        items.append(f"{in_text} in the post's text")
    total = Counter()
    for c in comments:
        for media_kind, n in (c.get("media") or {}).items():
            total[media_kind] += n
    in_comments = _media_tally(total)
    if in_comments:
        items.append(f"{in_comments} in comments")
    if not items:
        return None
    return (
        f"Marked but not read: {'; '.join(items)}. Each is marked where it "
        "appears, as [image](url), [gif](url), [video](url) or "
        "[link: site](url)."
    )


# How many pages the list of those not loaded names before it says "and N more".
MAX_LEFT_OUT_LISTED = 50


def _excerpt(text, limit=60):
    """The opening words of a comment, on one line."""
    line = " ".join((text or "").split())
    return line if len(line) <= limit else line[: limit - 1].rstrip() + "…"


def _left_out_note(comments, state):
    """The continuation pages that were queued and never read, with addresses.

    A scrape that runs out of time, is refused a page or loses one to an error
    says how many pages it left. A count is no use to someone who wants what is
    on them: this lists each page's address and whose comment it hangs under,
    so it can be opened, or handed back to the tool to scrape as a branch.
    """
    failed = list(state.get("deeplink_failed_urls") or [])
    unvisited = list(state.get("deeplink_unvisited_urls") or [])
    if not failed and not unvisited:
        return None
    by_name = {c.get("name"): c for c in comments if c.get("name")}

    def entry(url, why=""):
        parent = by_name.get("t1_" + _comment_in(url))
        under = (
            f" — under u/{parent.get('author')}: \"{_excerpt(parent.get('body'))}\""
            if parent else ""
        )
        return f"  - {url}{why}{under}"

    entries = [entry(url, f" (failed to load: {kind})") for url, kind in failed]
    entries += [entry(url) for url in unvisited]
    listed = entries[:MAX_LEFT_OUT_LISTED]
    if len(entries) > len(listed):
        listed.append(f"  - … and {len(entries) - len(listed)} more")
    return (
        f"Pages not loaded ({len(entries)}). Each is one comment's own page, "
        "holding the replies under it that are missing from this capture. Open "
        "one to read them, or give its address to this tool to scrape that "
        "branch:\n" + "\n".join(listed)
    )


def _append_coverage_note(notes, post, comments, state, expand_deep):
    """Report coverage: the completeness marker, then the pages left out."""
    _append_completeness(notes, post, comments, state, expand_deep)
    left_out = _left_out_note(comments, state)
    if left_out:
        notes.append(left_out)


def _append_completeness(notes, post, comments, state, expand_deep):
    """Report coverage in concise, technical terms for an LLM consumer.

    Completeness, not raw count, is the signal, because the count Reddit
    reports and the count captured rarely agree, in either direction. Reddit
    counts some comments that no page renders ("ghosts"), which leaves the
    capture short. It also leaves out deleted and removed comments, which are
    captured as placeholders while replies hang off them, and on an old thread
    that puts the capture ABOVE the reported count (267 of 231 on one). If every
    expansion control was exhausted the difference is Reddit-side; if a cap, a
    stalled stub, or a failed 'continue this thread' deep-link stopped expansion
    short, renderable comments may be missing.

    Always appends EXACTLY ONE completeness marker so it can be detected
    mechanically: "expansion incomplete (...)", "depth expansion not requested",
    or "all expansion controls exhausted" (the clean fully-expanded case). The
    informational lines ("Followed N ...", "Marked but not read: ...", the
    count of comments labelled [no text captured], a poll that could not be
    read), when present, are in addition to the marker, never instead of it.
    """
    reported = post.get("num_comments", 0) or 0
    scraped_n = len(comments)
    placeholder_n = sum(1 for c in comments if _is_placeholder(c))

    followed = state.get("deeplinks_followed", 0)
    if followed:
        notes.append(
            f"Followed {followed} 'continue this thread' deep-link(s) to recover "
            "nested replies."
        )

    media = _media_note(post, comments)
    if media:
        notes.append(media)
    unread = sum(1 for c in comments if (c.get("body") or "") == NO_TEXT_LABEL)
    if unread:
        notes.append(
            f"{_plural(unread, 'comment')} had no text or media the scraper "
            f"could read and {'is' if unread == 1 else 'are'} labelled "
            f"{NO_TEXT_LABEL}: unread, which is not the same as removed."
        )
    if _poll_missed(post):
        notes.append(
            f"The post is a poll that the scraper could not read; it is labelled "
            f"{NO_POLL_LABEL}. Its options and votes are not in this capture."
        )

    # More captured than reported is normal on an old thread, and left
    # unexplained it invites a wrong explanation. Say what the surplus is.
    surplus = ""
    if reported and scraped_n > reported and placeholder_n:
        surplus = (
            f" ({placeholder_n} of the captured are placeholders for deleted "
            "or removed comments, which Reddit's count leaves out)"
        )

    # One comment's own page was scraped, not the thread: there is nothing to
    # set the count against, and the thread's total would only mislead (7
    # captured "of 994" reads as a thread that came back almost empty).
    branch = bool(state.get("branch"))
    counted = f"{scraped_n} comments captured of {reported} reported{surplus}"
    if branch:
        counted = (
            f"{scraped_n} comments captured from one branch of the thread (the "
            "comment at this address and the replies under it"
            + (f"; the whole thread reports {reported})" if reported else ")")
        )

    reasons = list(state.get("reasons", []))
    if state.get("deeplink_capped"):
        reasons.append(
            f"hit the {MAX_DEEPLINK_FETCHES} 'continue this thread' deep-link cap"
        )
    failed = state.get("deeplink_failed", 0)
    if failed:
        kinds = state.get("deeplink_failures") or {}
        why = ", ".join(f"{kind} ×{n}" for kind, n in sorted(kinds.items()))
        reasons.append(
            f"{failed} 'continue this thread' deep-link page(s) failed to load"
            + (f": {why}" if why else "")
        )
    left = state.get("deeplink_unvisited", 0)
    if state.get("deeplink_refused"):
        reasons.append(
            "stopped following 'continue this thread' pages after that refusal"
            + (f", leaving {left} unvisited" if left else "")
        )
    elif left:
        reasons.append(f"{left} 'continue this thread' page(s) left unvisited")

    # Incomplete: something stopped expansion short -> real comments may be missing.
    if reasons:
        # What to do next depends on what stopped it. A run that ran out of time
        # starts from the beginning when repeated, and repeating a run that
        # Reddit refused pages to is how a temporary block becomes a longer one.
        kinds = state.get("deeplink_failures") or {}
        refused = any(k in _REFUSALS for k in kinds)
        out_of_time = any("time budget" in r for r in reasons)
        if refused:
            advice = ("Reddit refused some pages, so do not re-run right away; "
                      "that can lengthen a block.")
        elif out_of_time:
            advice = ("A re-run starts from the beginning, so it is unlikely "
                      "to get further.")
        else:
            advice = "Re-running may recover them."
        notes.append(
            f"{counted}; expansion incomplete ({'; '.join(reasons)}). Renderable "
            f"comments may be missing. {advice}"
        )
        return

    # Past the incompleteness check the scrape settled cleanly. Emit exactly one
    # completeness marker UNCONDITIONALLY (no early return), so protocol-driven
    # validation can read completeness mechanically and never has to infer it
    # from the per-cycle log. Count phrasing adapts to whether Reddit's reported
    # count was available.
    tally = counted if branch or reported else f"{scraped_n} comments captured"
    gap = reported - scraped_n
    notable_gap = not branch and reported >= 10 and scraped_n < reported * 0.85

    # Depth not requested: 'continue this thread' deep-links were left unfollowed,
    # so full-depth coverage can't be claimed even if the top-level feed settled.
    if not expand_deep:
        if notable_gap:
            notes.append(
                f"{tally}; depth expansion not requested, so the {gap}-comment "
                "gap may include unfollowed 'continue this thread' deep-links and "
                "inline 'more replies' stubs. Re-run with depth expansion "
                "(full / expand_deep) for complete coverage."
            )
        else:
            notes.append(
                f"{tally}; depth expansion not requested (run with full / "
                "expand_deep to also follow 'continue this thread' deep-links)."
            )
        return

    # Fully-expanded run with no incompleteness reasons: every expansion control
    # was exhausted, so the capture is complete. When the gap is notable,
    # attribute it to Reddit-side ghosts.
    head = (
        f"{tally}; all expansion controls exhausted (no 'more replies', "
        "'load more', or 'continue this thread' deep-links remaining)."
    )
    if notable_gap:
        extra = (
            f"; includes {placeholder_n} deleted/removed placeholder comment(s)"
            if placeholder_n
            else ""
        )
        notes.append(
            f"{head} {gap}-comment gap possibly attributable to deleted/removed/"
            f"ghost comments not rendered by Reddit{extra}."
        )
    elif branch:
        notes.append(f"{head} Capture complete (this branch only).")
    else:
        notes.append(f"{head} Capture complete.")


# --------------------------------------------------------------------------- #
# Browser management
# --------------------------------------------------------------------------- #


class PlaywrightFetcher:
    """Owns a warm Chromium browser + context, reused across fetch calls.

    The MCP server keeps one instance alive for its whole session so each
    scrape avoids Chromium cold-start (req. §6). The CLI creates a throwaway
    instance per invocation. All async, so a single instance must be driven
    from one event loop (which is how both callers use it).
    """

    def __init__(self):
        self._pw = None
        self._browser = None
        self._context = None
        self._lock = asyncio.Lock()

    async def _ensure_context(self):
        if self._context is not None:
            # Self-heal: a long-lived server's warm Chromium can die out from
            # under us (crash, OOM kill, manual quit). Without this check the
            # stale handles would poison every subsequent scrape until the
            # whole server was restarted; instead, detect the dead browser and
            # relaunch a fresh one.
            try:
                alive = self._browser is not None and self._browser.is_connected()
            except Exception:  # noqa: BLE001 - any probe failure means dead
                alive = False
            if alive:
                return
            print(
                "warning: warm browser connection lost; relaunching Chromium",
                file=sys.stderr,
                flush=True,
            )
            await self.close()  # best-effort teardown; resets all handles
        # Imported lazily so the module imports fine even before
        # `playwright install chromium` has been run; the error only surfaces
        # when someone actually selects the playwright backend.
        try:
            from playwright.async_api import async_playwright
        except ImportError as e:
            raise Reddit2MdError(
                "the 'playwright' package is not installed. Install it with "
                "`pip install playwright` and `playwright install chromium`."
            ) from e

        self._pw = await async_playwright().start()
        self._browser = await self._pw.chromium.launch(
            headless=True, args=LAUNCH_ARGS
        )
        self._context = await self._browser.new_context(
            viewport=VIEWPORT,
            locale=LOCALE,
            timezone_id=TIMEZONE,
            user_agent=USER_AGENT,
            extra_http_headers={"Accept-Language": ACCEPT_LANGUAGE},
        )
        await self._context.add_init_script(_STEALTH_JS)

    async def close(self):
        # Best-effort teardown; ignore errors so shutdown never raises.
        for closer in (
            getattr(self._context, "close", None),
            getattr(self._browser, "close", None),
            getattr(self._pw, "stop", None),
        ):
            if closer is None:
                continue
            try:
                await closer()
            except Exception:  # noqa: BLE001 - teardown must not raise
                pass
        self._context = self._browser = self._pw = None

    async def fetch(self, url, expand_deep, expand_wide, delay, buffer,
                    max_runtime=None, nav_delay=None, on_progress=None):
        """Render `url`, expand stubs, scrape -> (listing_data, notes).

        `notes` is a list of human-readable warnings about partial expansion;
        the caller appends them to the markdown so gaps are never silent.
        `max_runtime` (seconds) is a soft deadline: when exceeded the scrape
        stops expanding and returns whatever it has with an "expansion
        incomplete" marker, instead of running until an upstream request timeout
        kills it and discards everything. None/0 means no limit. It is counted
        from the moment this call is made, including any time spent waiting
        for another scrape to finish; a call left with too little of it to
        load the thread fails at once with a "server busy" error.
        `nav_delay` (seconds) is the pause before each "continue this thread"
        page navigation; None means "use `delay`".
        `on_progress` is an optional async callable that is handed a short
        status line as the scrape advances.
        Raises Reddit2MdError on hard failures (load error, bot wall).
        """
        notes = []
        arrived = time.monotonic()
        if self._lock.locked():
            await _report({"on_progress": on_progress},
                          "waiting for another scrape to finish")
        # Serialise concurrent calls onto the shared context: one page at a
        # time keeps memory bounded and avoids cross-talk between scrapes. The
        # lock also guards _ensure_context, so a first-use race between two
        # concurrent calls can't launch (and leak) two browsers.
        async with self._lock:
            # The time budget runs from the moment the call arrived, not from
            # the moment it got the browser. Whoever made the call has been
            # counting since then (Claude drops a tool call at 240s), so a call
            # that queued for most of its budget must not take a full budget
            # more once its turn comes.
            waited = time.monotonic() - arrived
            if waited >= QUEUE_WAIT_WORTH_REPORTING_S:
                print(
                    f"waited {waited:.0f}s for another scrape to finish",
                    file=sys.stderr,
                    flush=True,
                )
                if max_runtime and max_runtime - waited < MIN_BUDGET_TO_START_S:
                    # Too little left to load the thread at all: say so now
                    # rather than answer after the caller has stopped listening.
                    raise Reddit2MdError(
                        f"server busy: another scrape was running and this "
                        f"call spent {waited:.0f}s of its {max_runtime:.0f}s "
                        f"time budget waiting for it. Nothing was fetched; run "
                        f"this thread again once the other scrape has finished."
                    )
            await self._ensure_context()
            page = await self._context.new_page()
            page.set_default_timeout(EXPANSION_CLICK_TIMEOUT_MS)
            try:
                return await self._fetch_on_page(
                    page, url, expand_deep, expand_wide, delay, buffer, notes,
                    max_runtime, nav_delay, on_progress,
                    arrived=arrived, waited=waited,
                )
            finally:
                try:
                    await page.close()
                except Exception:  # noqa: BLE001
                    pass

    async def _fetch_on_page(
        self, page, url, expand_deep, expand_wide, delay, buffer, notes,
        max_runtime=None, nav_delay=None, on_progress=None,
        arrived=None, waited=0.0,
    ):
        # `state` accumulates completeness signals across the main page and every
        # deep-link page, so the coverage note can distinguish "we exhausted
        # every expansion control" (residual gap is Reddit-side ghosts) from "we
        # hit a limit and may have missed real content". The soft deadline lives
        # here too so the load/deeplink loops can bail gracefully. It is counted
        # from `arrived` (when the call came in, before any wait for the
        # browser); `waited` is how long that wait was, for the coverage note.
        deadline = None
        if max_runtime and max_runtime > 0:
            started = time.monotonic() if arrived is None else arrived
            deadline = started + max_runtime
        state = {
            "reasons": [],          # distinct incompleteness reasons, if any
            "deeplinks_followed": 0,
            "deeplink_failed": 0,
            "deeplink_capped": False,
            "deadline": deadline,
            "max_runtime": max_runtime,
            "waited": waited,
            "on_progress": on_progress,
        }

        # 1. Load + scrape the main thread page (heavy settle; not "light").
        await _report(state, "loading the thread page")
        began = time.monotonic()
        scraped = await self._open_and_scrape(
            page, url, expand_deep, expand_wide, delay, buffer, notes, state
        )
        post = scraped.get("post", {})
        comments = list(scraped.get("comments", []))
        _log(
            f"[main] thread page: {len(comments)} comments "
            f"({time.monotonic() - began:.1f}s)"
        )

        # A share link (/r/<sub>/s/<code>) redirects to the canonical thread;
        # use the RESOLVED url for tree-building and deep-link dedup. This also
        # keeps the permalink/subreddit accurate for any redirected URL. It is
        # the address the page had when it had loaded, noted before anything on
        # it was clicked: what the address is by now is not to be relied on.
        resolved_url = state.get("landed_on") or page.url or url
        if "/comments/" not in urlparse(resolved_url).path:
            raise Reddit2MdError(
                f"URL did not resolve to a thread (landed on {resolved_url})"
            )
        # An address that is one comment's own page gives that comment and the
        # replies under it: one branch, to be reported as one, not as a thread
        # that came back nearly empty.
        branch = _comment_in(resolved_url)
        if branch:
            state["branch"] = branch
            post["branch"] = branch

        # 2. Follow "continue this thread" deep-links (depth expansion). Once a
        # reply chain passes Reddit's depth cutoff, the rest of the subtree lives
        # on a focused permalink page rather than behind an in-page click, so we
        # visit each, scrape its subtree, and merge. The merge is purely by
        # thingid/parentid (see _build_listing), so a focused page's re-rooted
        # comments slot back into the main tree at their true position.
        if expand_deep:
            await self._follow_deeplinks(
                page, resolved_url, comments, expand_deep, expand_wide,
                delay, buffer, state, nav_delay,
            )

        # 3. Report coverage in terms the caller can trust without recounting.
        _append_coverage_note(notes, post, comments, state, expand_deep)
        _log(
            f"[done] {len(comments)} comments, "
            f"{state['deeplinks_followed']} continuation page(s), "
            f"{time.monotonic() - began:.1f}s"
            + (f" after waiting {waited:.0f}s for another scrape"
               if waited >= QUEUE_WAIT_WORTH_REPORTING_S else "")
        )

        data = _build_listing(post, comments, resolved_url)
        return data, notes

    async def _open_and_scrape(
        self, page, url, deep, wide, delay, buffer, notes, state, light=False
    ):
        """Navigate to `url`, load/expand the comment feed, and extract it.

        Shared by the main thread page and every "continue this thread" focused
        permalink page. `light=True` (used for focused pages, which are small
        and load fast) uses shorter render-settle waits so deep-link-heavy
        threads don't blow past a request timeout. Raises Reddit2MdError on hard
        failures (load error, bot wall, post never rendered); returns the raw
        scraped dict on success.
        """
        from playwright.async_api import Error as PWError
        from playwright.async_api import TimeoutError as PWTimeout

        load_ms = LIGHT_LOAD_TIMEOUT_MS if light else INITIAL_LOAD_TIMEOUT_MS
        post_ms = LIGHT_LOAD_TIMEOUT_MS if light else COMMENT_WAIT_TIMEOUT_MS
        comment_ms = LIGHT_COMMENT_WAIT_MS if light else COMMENT_WAIT_TIMEOUT_MS

        # --- Navigate -------------------------------------------------------
        try:
            resp = await page.goto(
                url, wait_until="domcontentloaded", timeout=load_ms
            )
        except PWTimeout as e:
            raise Reddit2MdError(f"page load timed out after "
                                 f"{load_ms // 1000}s: {url}") from e
        except PWError as e:
            raise Reddit2MdError(f"page navigation failed: {e} ({url})") from e

        status = resp.status if resp is not None else None
        if status is not None and status >= 400:
            raise Reddit2MdError(f"HTTP {status} loading {url}")

        # --- Bot-wall / login / captcha detection (req. §5) -----------------
        await self._assert_not_blocked(page, status, url)

        # --- Wait for the comment section (req. §1) -------------------------
        try:
            await page.wait_for_selector(POST_SELECTOR, timeout=post_ms)
        except PWTimeout:
            # Re-check for a bot wall that rendered late, else report cleanly.
            await self._assert_not_blocked(page, status, url)
            raise Reddit2MdError(
                f"post content never rendered within "
                f"{post_ms // 1000}s (possible bot wall or removed thread): {url}"
            )
        try:
            await page.wait_for_selector(COMMENT_SELECTOR, timeout=comment_ms)
        except PWTimeout:
            # A thread legitimately can have zero comments; proceed empty.
            notes.append("no comments rendered (thread may have none)")

        # Where the page landed, before anything on it is touched. Reddit moves
        # between its pages without loading a new one, so a click on the wrong
        # thing can change the address while the thread stays on screen.
        if not light:
            state["landed_on"] = page.url
            state["thread_id"] = _thread_id(page.url)

        # --- Load + expand the comment tree (req. §1, §2) -------------------
        # Always run: scrolling is what pulls Reddit's lazy-loaded comment feed
        # into the DOM (the initial render only contains a few comments), so it
        # is needed even without expansion. The expand_* flags only gate the
        # clicking of "more replies" / "more comments" stubs inside the loop.
        await self._load_comments(page, deep, wide, delay, buffer, state, light)

        # --- Scrape ---------------------------------------------------------
        try:
            scraped = await page.evaluate(_EXTRACT_JS)
        except PWError as e:
            raise Reddit2MdError(f"DOM extraction failed: {e} ({url})") from e

        # What was read has to be the thread that was opened. If the page was
        # replaced by another thread's while it was being read, its post and
        # comments are that thread's, and returning them under this one's name
        # would be wrong in a way nothing downstream could notice.
        opened = state.get("thread_id")
        read = ((scraped.get("post") or {}).get("id") or "").lower()
        if opened and read and read != opened:
            raise Reddit2MdError(
                f"the page changed to another thread while it was being read "
                f"(opened {opened}, ended on {read}); nothing from it is kept: {url}"
            )
        return scraped

    async def _follow_deeplinks(
        self, page, main_url, comments, deep, wide, delay, buffer, state,
        nav_delay=None,
    ):
        """Breadth-first walk the "continue this thread" permalink pages.

        `comments` is mutated in place: every newly-seen comment (deduped by
        thingid, or by content when it has none) is appended, so the caller can
        build one tree from the whole set. A focused page is discovered, visited
        once, and may itself reveal further deep-links (deeper cutoffs), which
        are enqueued. Bounded by MAX_DEEPLINK_FETCHES and a visited set so
        mega-threads can't run away. Progress and any incompleteness are
        recorded in `state`; per-page failures degrade to a skip rather than
        aborting the whole scrape.

        `nav_delay` is the pause before each navigation. It defaults to `delay`
        but is a separate setting: these pages take the light settle, so the
        pause is the only pacing between one page load and the next, whereas
        `delay` otherwise paces expansion clicks within a page.
        """
        nav_pause_ms = int(
            max(0.0, delay if nav_delay is None else nav_delay) * 1000
        )
        seen = {c.get("name") for c in comments if c.get("name")}
        # Counted, not set-tested: one page can hold several identical id-less
        # comments, so a later page adds only the copies beyond what an earlier
        # page already supplied.
        anon_seen = Counter(_anon_key(c) for c in comments if not c.get("name"))
        visited = {urlparse(main_url).path}
        # Two queues, cutoffs first: see _DEEPLINKS_JS for why they differ.
        cutoffs, shown, skipped = await _continuation_links(page)
        first, later = list(cutoffs), list(shown)
        _log(
            f"[deeplink] main page: {len(first)} cutoff page(s) and "
            f"{len(later)} partly shown thread(s) to load"
            + (f"; skipped {skipped} hidden link(s) to replies already loaded"
               if skipped else "")
        )

        home = urlparse(main_url)

        def address(path):
            """A continuation page's address without the tracking Reddit adds."""
            return f"{home.scheme}://{home.netloc}{path}"

        def unvisited():
            """How many queued pages were never asked for; their addresses are
            kept, in the order they would have been loaded."""
            left = []
            for queued_link in first + later:
                queued_path = urlparse(queued_link).path
                if queued_path not in visited and address(queued_path) not in left:
                    left.append(address(queued_path))
            state["deeplink_unvisited_urls"] = left
            return len(left)

        deadline = state.get("deadline")
        sink = []  # absorbs per-page soft notes so they don't spam the output
        while (first or later) and state["deeplinks_followed"] < MAX_DEEPLINK_FETCHES:
            if deadline and time.monotonic() > deadline:
                _add_reason(state, _budget_reason(state))
                state["deeplink_unvisited"] = unvisited()
                return
            link = first.pop(0) if first else later.pop(0)
            path = urlparse(link).path
            if path in visited:
                continue
            visited.add(path)
            state["deeplinks_followed"] += 1
            number = state["deeplinks_followed"]
            await _report(
                state,
                f"loading 'continue this thread' page {number} "
                f"({len(comments)} comments so far)",
            )
            if nav_pause_ms:
                # Pace navigations to stay under client-side bot detection.
                await page.wait_for_timeout(nav_pause_ms)
            # What earlier pages delivered, and the comment this page is rooted
            # at: on this page only what hangs off new comments is expanded or
            # queued (see _EXPAND_JS and _DEEPLINKS_JS).
            scope = {
                "known": sorted(seen),
                "focus": "t1_" + path.rstrip("/").rsplit("/", 1)[-1],
            }
            state["expand_scope"] = scope
            began = time.monotonic()
            try:
                scraped = await self._open_and_scrape(
                    page, link, deep, wide, delay, buffer, sink, state, light=True
                )
            except Reddit2MdError as e:
                # One page failing must not sink the scrape, but it must not
                # pass unrecorded either: why it failed is what tells a slow
                # page from Reddit refusing to serve this address.
                kind = _failure_kind(str(e))
                state["deeplink_failed"] += 1
                state.setdefault("deeplink_failures", Counter())[kind] += 1
                state.setdefault("deeplink_failed_urls", []).append(
                    (address(path), kind)
                )
                _log(
                    f"[deeplink] page {number}: {path} FAILED after "
                    f"{time.monotonic() - began:.1f}s: {_first_line(e)}"
                )
                if kind in _REFUSALS:
                    # Reddit is declining to serve this address. Asking for
                    # the remaining pages one after another would only add to
                    # whatever tripped it, so the walk ends here.
                    state["deeplink_refused"] = kind
                    state["deeplink_unvisited"] = unvisited()
                    _log(
                        f"[deeplink] stopping: Reddit refused page {number} "
                        f"({kind}); {state['deeplink_unvisited']} queued "
                        f"page(s) left unvisited"
                    )
                    return
                continue
            finally:
                state.pop("expand_scope", None)
            had = len(comments)
            page_anon = Counter()
            for c in scraped.get("comments", []):
                tid = c.get("name")
                if tid:
                    if tid in seen:
                        continue
                    seen.add(tid)
                else:
                    anon = _anon_key(c)
                    page_anon[anon] += 1
                    if page_anon[anon] <= anon_seen[anon]:
                        continue
                    anon_seen[anon] = page_anon[anon]
                comments.append(c)
            # A focused page can have its own deeper cutoffs -> enqueue them.
            more_cutoffs, more_shown, _ = await _continuation_links(page, scope)
            queued = {urlparse(q).path for q in first + later}
            added = 0
            for found, queue in ((more_cutoffs, first), (more_shown, later)):
                for nxt in found:
                    nxt_path = urlparse(nxt).path
                    if nxt_path not in visited and nxt_path not in queued:
                        queue.append(nxt)
                        queued.add(nxt_path)
                        added += 1
            _log(
                f"[deeplink] page {number}: {path} added {len(comments) - had} "
                f"comment(s), queued {added} further page(s) "
                f"({time.monotonic() - began:.1f}s)"
            )

        if (first or later) and state["deeplinks_followed"] >= MAX_DEEPLINK_FETCHES:
            state["deeplink_capped"] = True
            unvisited()

    async def _assert_not_blocked(self, page, status, url):
        from playwright.async_api import Error as PWError

        try:
            current = page.url or ""
        except PWError:
            current = ""
        if "/login" in current:
            raise Reddit2MdError(f"redirected to a login wall: {current}")
        try:
            text = (await page.inner_text("body")).lower()
        except PWError:
            text = ""
        for signal in BLOCK_SIGNALS:
            if signal in text:
                raise Reddit2MdError(
                    f"bot-detection / block interstitial detected "
                    f"(matched {signal!r}, HTTP {status}): {url}. This is an "
                    "IP/session-level block upstream of the browser (not fixable "
                    "by delay/buffer or an immediate retry, which can escalate "
                    "it); it is typically intermittent -- retry later from a "
                    "different network, or use an authenticated/proxied egress."
                )

    async def _load_comments(self, page, deep, wide, delay, buffer, state,
                             light=False):
        """Scroll the lazy feed in and click expansion stubs until settled.

        Each cycle: (1) scroll to the bottom to pull in the next lazy-loaded
        batch of comments, (2) click any enabled "more replies"/"more comments"
        stubs, (3) wait for renders (a best-effort network-idle wait plus a
        settle pause), (4) count the comments now in the DOM. The loop stops
        once two consecutive cycles add no new comments (the tree has settled),
        the safety cap is hit, or the soft time budget is exhausted. The
        network-idle wait is given up for the rest of a page the first time it
        times out there (see `wait_for_quiet` below).

        `light=True` is for focused "continue this thread" permalink pages: they
        are small and load fast, so it uses a short network-idle timeout and a
        small fixed settle (instead of the full `delay + buffer`), which is what
        keeps deep-link-heavy threads from running for many minutes. One cycle
        that adds nothing ends such a page, where the main page needs two. The
        exception is a focused page that needed a second look: once a control
        has been clicked there (a loader may not have answered by the end of
        the cycle that clicked it), or a count could not be read, it too needs
        two.

        Scrolling runs regardless of the expand flags (it is what loads the
        top-level feed at all); only stub-clicking is gated. A click error, the
        cap, or the time budget records an incompleteness reason in `state` and
        returns a partial result rather than aborting.
        """
        from playwright.async_api import Error as PWError
        from playwright.async_api import TimeoutError as PWTimeout

        deadline = state.get("deadline")
        idle_timeout = LIGHT_IDLE_TIMEOUT_MS if light else EXPANSION_CLICK_TIMEOUT_MS
        wait_ms = (
            LIGHT_SETTLE_MS if light
            else int((max(0.0, delay) + max(0.0, buffer)) * 1000)
        )
        max_count = -1          # high-water mark of comments seen in the DOM
        no_growth = 0           # consecutive cycles that added nothing new
        dead_clicks = 0         # clicks during the current no-growth streak
        # Quiet cycles in a row that end the loop. A focused page starts at
        # the lighter figure and goes back to the full one for good the moment
        # a control is clicked or a count is missed.
        quiet_needed = LIGHT_QUIET_CYCLES_TO_STOP if light else QUIET_CYCLES_TO_STOP
        # Whether to wait for the page's network to go quiet. That is signalled
        # once per page load, so normally the first cycle waits a moment and
        # every later wait returns at once. If some request never finishes it
        # is never signalled, and each cycle would sit out the whole timeout
        # for nothing: on 2026-12-08 that made an 18-second thread page take
        # 58. So the first time-out is the last: the wait is dropped for the
        # rest of the page, which leaves the settle pause, the same as any
        # later cycle of an ordinary run.
        wait_for_quiet = True
        for cycle in range(MAX_EXPANSION_CYCLES):
            if deadline and time.monotonic() > deadline:
                _add_reason(state, _budget_reason(state))
                return
            try:
                await page.evaluate(_SCROLL_JS)
            except PWError:
                pass  # scrolling is best-effort; keep going

            clicked = 0
            if deep or wide:
                opts = {"deep": bool(deep), "wide": bool(wide)}
                if light:
                    opts.update(state.get("expand_scope") or {})
                try:
                    clicked = await page.evaluate(_EXPAND_JS, opts)
                except PWError:
                    _add_reason(state, "an expansion click errored out")
                    return
                if clicked:
                    quiet_needed = QUIET_CYCLES_TO_STOP

            # Let newly-requested comments arrive.
            if wait_for_quiet:
                try:
                    await page.wait_for_load_state(
                        "networkidle", timeout=idle_timeout
                    )
                except PWTimeout:
                    wait_for_quiet = False
                    _log(
                        f"[load] network still busy after {idle_timeout / 1000:g}s; "
                        "not waiting on it again for this page"
                    )
            if wait_ms:
                await page.wait_for_timeout(wait_ms)

            try:
                count = await page.evaluate(_COUNT_JS)
            except PWError:
                count = max_count
                quiet_needed = QUIET_CYCLES_TO_STOP
            print(
                f"[load] cycle {cycle + 1}: {count} comments in DOM, "
                f"clicked {clicked} stub(s)",
                file=sys.stderr,
                flush=True,
            )
            if not light:
                await _report(
                    state, f"main page, pass {cycle + 1}: {count} comments loaded"
                )

            # Progress is measured by comment growth, NOT by whether stubs were
            # clicked: a stub that loads nothing (unresponsive deep-link, stale
            # toggle) must not keep the loop alive. Stop once enough consecutive
            # cycles add no new comments (`quiet_needed`); if stubs were clicked
            # in that stretch without effect, record it so the coverage gap
            # isn't silent.
            if count > max_count:
                max_count = count
                no_growth = 0
                dead_clicks = 0
            else:
                no_growth += 1
                dead_clicks += clicked
            if no_growth >= quiet_needed:
                if dead_clicks:
                    _add_reason(
                        state,
                        "some expansion stubs were clicked but loaded no new "
                        "comments",
                    )
                return
        else:
            _add_reason(
                state,
                f"comment loading hit the {MAX_EXPANSION_CYCLES}-cycle safety limit",
            )


# --------------------------------------------------------------------------- #
# Public entry points
# --------------------------------------------------------------------------- #


def _reject_json_endpoint_url(url):
    """Reject a legacy ``.json`` endpoint URL before any navigation.

    This backend renders the normal thread page, so a ``.json`` path can only
    fail -- and Reddit's HTTP 403 for it reads like a bot block rather than a
    wrong-URL mistake. The URL is never rewritten here; the caller must pass
    the plain thread URL.
    """
    if urlparse(url).path.rstrip("/").lower().endswith(".json"):
        raise Reddit2MdError(
            f"{url!r} looks like the legacy JSON-endpoint URL (its path ends in "
            "'.json'). Reddit blocks that endpoint and the playwright backend "
            "renders the normal thread page instead -- pass the plain thread "
            "URL: drop the '.json' suffix and its query string, e.g. "
            "https://www.reddit.com/r/<sub>/comments/<id>/<slug>/"
        )


async def fetch_playwright_async(
    url,
    expand_deep=False,
    expand_wide=False,
    delay=2.0,
    buffer=1.0,
    fetcher=None,
    max_runtime=None,
    nav_delay=None,
    on_progress=None,
):
    """Async backend: returns (listing_data, notes). See PlaywrightFetcher.fetch.

    Pass a long-lived `fetcher` (e.g. from an MCP server) to reuse a warm
    browser; omit it for a one-shot fetch that tears the browser down after.
    `max_runtime` is the soft time budget in seconds (None = no limit).
    `nav_delay` is the pause in seconds before each "continue this thread" page
    navigation (None = use `delay`).
    `on_progress` is an optional async callable handed a short status line as
    the scrape advances.
    """
    validate_url(url, allow_share=True)  # /s/ links resolve via the browser
    _reject_json_endpoint_url(url)
    own = fetcher is None
    f = fetcher or PlaywrightFetcher()
    try:
        return await f.fetch(
            url, expand_deep, expand_wide, delay, buffer, max_runtime, nav_delay,
            on_progress,
        )
    finally:
        if own:
            await f.close()


def fetch_playwright(
    url, expand_deep=False, expand_wide=False, delay=2.0, buffer=1.0,
    max_runtime=None, nav_delay=None,
):
    """Synchronous wrapper for the CLI. Returns (listing_data, notes).

    Spins up its own event loop and a throwaway browser for one fetch.
    """
    return asyncio.run(
        fetch_playwright_async(
            url,
            expand_deep=expand_deep,
            expand_wide=expand_wide,
            delay=delay,
            buffer=buffer,
            max_runtime=max_runtime,
            nav_delay=nav_delay,
        )
    )
