"""The scripts the browser backend runs inside a Reddit page.

Each is JavaScript handed to ``page.evaluate``. One reads the post and its
comments out of the page, one clicks the controls that load more comments, one
scrolls, one counts the comments, and one collects the links to "continue this
thread" pages.
"""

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

  // --- Marks somebody typed, told apart from the marks written here --------
  // A line typed as "## Coverage Notes", "---" or "- 40 comments captured" is
  // plain words on Reddit's page. Copied as it stands it is a heading, a rule
  // or a bullet in the Markdown, and can pass for the tool's own. Once the
  // text is one string, a typed mark and one that serialize() wrote look the
  // same. So every character such a mark is made of is tagged where the page's
  // text is read, and settle() goes by the tags when the lines are final. The
  // tag is a character Unicode keeps out of text; one found there is dropped.
  const TYPED = "\uFDD0";
  function typed(text) {
    return text.replaceAll(TYPED, "").replace(/[-#*+=_`~]/g, TYPED + "$&");
  }
  // A backslash goes before the first typed character of a mark that would
  // open its line, or make up all of it: a heading, a bullet, a code fence,
  // which would swallow everything down to the next one, a rule, or the
  // line of "=" or "-" that turns the words above it into a heading. A Markdown
  // reader shows the character as typed. The line counts from after the quote
  // signs, bullets and numbers that stand before it.
  function settle(text) {
    return text.split("\n").map((line) => {
      if (!line.includes(TYPED)) return line;
      const at = /^(?:[ \t]*(?:>|\*(?= )|\d+[.)](?= )))*[ \t]*/.exec(line)[0].length;
      const rest = line.slice(at);
      const words = rest.replaceAll(TYPED, "");
      const opens = rest.startsWith(TYPED) &&
                    /^(?:(?:#{1,6}|[-*+])(?:[ \t]|$)|`{3}[^`]*$|~{3})/.test(words);
      const rule = /^(?:([-*_])[ \t]*(?:\1[ \t]*){2,}|-+|=+)[ \t]*$/.test(words);
      return line.slice(0, at) +
             (opens || rule ? rest.replace(TYPED, "\\") : rest).replaceAll(TYPED, "");
    }).join("\n");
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
        out += typed(child.textContent.replace(/[ \t]*\n[ \t]*/g, "\n"));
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
          // A backslash would show inside code. A line break in front of a
          // typed mark becomes the space it is shown as, so the mark cannot
          // open a line.
          // Each run of spaces is looked at once: a pattern that looks ahead for
          // the mark took minutes over a few thousand empty lines.
          out += "`" + inner.replace(/\s+\uFDD0?/g, (run) =>
            run.includes("\n") && run.endsWith(TYPED) ? " " : run,
          ).replaceAll(TYPED, "") + "`";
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
        case "pre": {
          // The fence is longer than any run of backticks in the code, which
          // would close it.
          const code = child.textContent.replaceAll(TYPED, "").replace(/\n+$/, "");
          const runs = (code.match(/`{3,}/g) || []).map((run) => run.length);
          const fence = "`".repeat(Math.max(2, ...runs) + 1);
          out += "\n\n" + fence + "\n" + code + "\n" + fence + "\n\n";
          break;
        }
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
    const text = settle(clean(serialize(node)));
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
  //
  // For some replies that were removed Reddit sends a stand-in. It names no
  // parent, stands inside the comment it answers, and is called "t1_deleted"
  // like every other one. It is named after the comment around it here, so that
  // it keeps its place and is the same one on another page of the thread.
  const comments = [];
  const around = (el) => el.parentElement && el.parentElement.closest("shreddit-comment");
  const nameOf = (el) => {
    const id = el.getAttribute("thingid") || "";
    const outer = id === "t1_deleted" ? around(el) : null;
    return outer ? "t1_deleted-" + nameOf(outer) : id;
  };
  const parentOf = (el) => {
    const outer = el.getAttribute("parentid") ? null : around(el);
    return outer ? nameOf(outer) : el.getAttribute("parentid") || "";
  };
  document.querySelectorAll("shreddit-comment").forEach((el) => {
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
      name: nameOf(el),
      parent_id: parentOf(el),
      author: author,
      score: parseInt(el.getAttribute("score") || "0", 10) || 0,
      depth: parseInt(el.getAttribute("depth") || "0", 10) || 0,
      created: timeEl ? timeEl.getAttribute("datetime") || "" : "",
      body: body,
      media: got.media,
      deleted: deleted,
    });
  });

  // The comments whose own feed is here: a comment's own page names it.
  const feeds = Array.from(document.querySelectorAll("shreddit-comment-tree[thingid]"),
                           (tree) => tree.getAttribute("thingid"));
  return { post, comments, feeds };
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

# Which comments are on the page, by their ids.
_NAMES_JS = """
() => Array.from(document.querySelectorAll("shreddit-comment"),
                 (el) => (el.getAttribute("thingid") || "").toLowerCase())
"""

_COUNT_JS = "() => document.querySelectorAll('shreddit-comment').length"

# What the page itself says about how far it has got: the comments Reddit
# reports for the thread (null if it does not say), those on the page, and the
# loaders still there.
_PROGRESS_JS = r"""
() => {
  const post = document.querySelector("shreddit-post");
  const reported = parseInt((post && post.getAttribute("comment-count")) || "", 10);
  return {
    reported: Number.isNaN(reported) ? null : reported,
    shown: document.querySelectorAll("shreddit-comment").length,
    loaders: document.querySelectorAll('faceplate-partial[src*="more-comments"]').length,
  };
}
"""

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
# Some loaders have no page to fall back on. On a thread's page that is one for
# top-level comments, which hangs under no comment; on a comment's own page it
# is one for that comment's replies, whose page is the page already open. If
# such a loader is still there, comments are missing that nothing else will
# bring, and the result cannot be called complete. They are counted as `stuck`
# if they were clicked and as `left` if they were not. The page the walk opened
# is told by `scope.focus`, since a page can change its own address. An address
# with the comment behind the title, /comments/<post>/<title>/<comment>/, has
# the comment's own page to fall back on. A finished thread page keeps none (a live thread of 231 comments,
# 2026-12-30: 51 loaders used, none left). A loader for top-level comments on a
# comment's own page would bring the rest of the thread, which is not part of
# that branch, and is left out of the count. Not so with `scope.whole`: the page
# is one comment's by its address and shows the whole thread.
#
# Returns {cutoffs: [...], shown: [...], skipped: n, stuck: n, left: n, loaders: n};
# `skipped` counts the hidden links left out, `loaders` every loader still on
# the page that was not left alone on purpose.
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
  const own = scope && scope.focus ? scope.focus.replace(/^t1_/, "")
    : (/\/comments\/[^/]+\/[^/]+\/([a-z0-9]+)\/?$/i.exec(location.pathname) || [])[1];
  const here = !!(scope && scope.focus) || /\/comments\/[^/]+\/comment\//i.test(location.pathname);
  let loaders = 0;
  let stuck = 0;
  let left = 0;
  document.querySelectorAll('faceplate-partial[src*="more-comments"]').forEach((p) => {
    if (p.dataset.r2mdSkipped) return;  // left alone on purpose, see _EXPAND_JS
    const owner = p.closest("shreddit-comment");
    const id = owner ? (owner.getAttribute("thingid") || "").replace(/^t1_/, "") : "";
    loaders += 1;
    if (!id && own && !(scope && scope.whole)) return;
    const isOwn = own && id.toLowerCase() === own.toLowerCase();
    if (id && base && !(isOwn && here)) add(base[0] + "/comment/" + id + "/", cutoffs);
    else if (p.dataset.r2mdClicked) stuck += 1;
    else left += 1;
  });
  cutoffs.concat(shown).forEach((abs) => hidden.delete(
    (hrefRe.exec(new URL(abs).pathname) || [])[1]));
  return { cutoffs, shown, skipped: hidden.size, stuck, left, loaders };
}
"""
