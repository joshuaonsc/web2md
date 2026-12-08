"""What the scraper does with the parts of a thread it does not read: pictures,
GIFs, videos, link posts, and posts or comments that are gone.

Run for real in headless Chromium against fake pages answered from inside the
test, like test_fake_reddit.py. The markup is copied from live threads
(2026-11-20) unless a helper says otherwise:

  - a comment image is <figure class="rte-media"><a href=FULL><img alt="Comment
    Image"></a></figure>, alone or beside paragraphs of text;
  - a GIF is the same figure with a <shreddit-player gif> where the <img> is;
  - <shreddit-post> says what the post is in `post-type` and what it points at
    in `content-href`; a gallery lists its pictures as carousel pages;
  - a post its author deleted has the title "[deleted by user]" and no
    `post-type`; a deleted comment has `is-comment-deleted` and no body slot.

Skipped when Playwright's Chromium is not installed.
"""

import asyncio
from urllib.parse import urlparse

import pytest

import reddit2md_playwright as backend
from reddit2md_playwright import NO_POST_TEXT_LABEL, NO_TEXT_LABEL, PlaywrightFetcher
from test_fake_reddit import BASE, scrape

HOST = "https://www.reddit.com"
THREAD = f"{HOST}{BASE}/title/"


# --- fake markup ------------------------------------------------------------- #

def image_url(name):
    return (f"https://preview.redd.it/a-fake-thread-v0-{name}.jpeg"
            "?width=4032&format=pjpg&auto=webp&s=c15eb926e8dd")


def gif_url(name):
    return f"https://external-preview.redd.it/{name}.gif?auto=webp&s=bb91a7e5"


def attr(url):
    return url.replace("&", "&amp;")


def image(name):
    url = attr(image_url(name))
    return (
        '<figure class="rte-media"> '
        f'<a href="{url}" rel="noopener ugc" target="_blank" class="w-fit"> '
        f'<img src="{url}" alt="Comment Image" class="mb-0 max-w-[240px] '
        'min-w-[20px] rounded-1 non-lightboxed-content" width="240" height="auto" '
        'loading="lazy"> </a> </figure>'
    )


def gif(name):
    url = attr(gif_url(name))
    return (
        '<p> </p><figure class="rte-media"> <div> '
        f'<a href="{url}" rel="noopener ugc" target="_blank" class="w-fit max-w-full">'
        '<div class="isolate overflow-hidden rounded-1 block"> '
        '<shreddit-async-loader bundlename="shreddit_player_loader"> '
        f'<shreddit-player src="{url}&amp;format=mp4" autoplay="" gif="" '
        'media-placement="comment"> '
        f'<source src="{url}&amp;format=mp4"> </shreddit-player> '
        "</shreddit-async-loader> </div></a> </div> </figure>"
    )


def video(name):
    """A clip attached to a comment. Not met on a live thread yet: this is the
    GIF markup without the `gif` flag and without a link around it."""
    return (
        '<figure class="rte-media"> <shreddit-player '
        f'src="https://v.redd.it/{name}/HLSPlaylist.m3u8" media-placement="comment">'
        "</shreddit-player> </figure>"
    )


def emote(name):
    """An emote set in a line of text. Not met on a live thread yet: small, and
    outside any figure, which is what tells it from an attached picture."""
    return (f'<img class="inline-block emote" alt=":{name}:" width="20" height="20" '
            f'src="https://www.redditstatic.com/emotes/{name}.png">')


def body(inner):
    """A comment's text as Reddit renders it."""
    return ('<div class="md text-14-scalable rounded-2" slot="comment">'
            f'<div class="py-0 [--emote-size:20px]" dir="auto">{inner}</div></div>')


def comment(cid, inside, attrs="", author=None, parent="t3_p1", depth=0):
    return (
        f'<shreddit-comment thingid="t1_{cid}" parentid="{parent}" depth="{depth}" '
        f'author="{author or "user_" + cid}" score="3" {attrs}>{inside}'
        "</shreddit-comment>"
    )


def post(attrs="", inner="", title="A fake thread", author="op", count=9):
    return (
        f'<shreddit-post id="t3_p1" author="{author}" score="5" '
        f'comment-count="{count}" subreddit-prefixed-name="r/test" {attrs}>'
        f'<h1 slot="title">{title}</h1>{inner}</shreddit-post>'
    )


def text_body(inner):
    return ('<shreddit-post-text-body slot="text-body"><div slot="text-body">'
            f'<div class="md">{inner}</div></div></shreddit-post-text-body>')


def page(post_html, *comments):
    return f"<!doctype html><html><body>{post_html}{''.join(comments)}</body></html>"


IMAGE_POST = post(
    'post-type="image" content-href="https://i.redd.it/85q3m5bhql2i1.jpeg" '
    'domain="i.redd.it"',
    '<div slot="post-media-container">'
    '<img id="post-image" class="preview-img media-lightbox-img" '
    'src="https://preview.redd.it/a-fake-thread-v0-85q3m5bhql2i1.jpeg?width=640" '
    'alt="r/test - A fake thread">'
    '<img class="z-1" src="https://i.redd.it/85q3m5bhql2i1.jpeg" '
    'alt="r/test - A fake thread"></div>',
)


def gallery_page(n, name, lazy=False):
    full = "" if lazy else f'<img class="z-1" src="https://i.redd.it/{name}.jpeg" alt="r/test - A fake thread">'
    return (
        f'<li slot="page-{n}">'
        f'<img class="absolute" src="https://preview.redd.it/x-v0-{name}.jpeg?width=640" alt="">'
        '<figure><img class="non-lightboxed-content media-lightbox-img" '
        f'src="https://preview.redd.it/x-v0-{name}.jpeg?width=640" '
        f'alt="r/test - A fake thread"></figure>{full}</li>'
    )


GALLERY_POST = post(
    'post-type="gallery" content-href="https://www.reddit.com/gallery/p1" '
    'domain="reddit.com" gallery=""',
    '<div slot="post-media-container"><shreddit-async-loader>'
    '<gallery-carousel post-id="t3_p1"><ul>'
    + gallery_page(1, "22t4aotxwd2i1") + gallery_page(2, "tykprntxwd2i1")
    + "</ul></gallery-carousel></shreddit-async-loader></div>",
)

VIDEO_POST = post(
    'post-type="video" content-href="https://v.redd.it/m2m0wrccke2i1" domain="v.redd.it"',
    '<div slot="post-media-container"><shreddit-player '
    'src="https://v.redd.it/m2m0wrccke2i1/HLSPlaylist.m3u8" '
    'poster="https://external-preview.redd.it/poster.png"></shreddit-player></div>'
    + text_body("<p>This video is from spring.</p>"),
)

LINK_POST = post(
    'post-type="link" is-link-post="" domain="cnbc.com" '
    'content-href="https://www.cnbc.com/amp/2026/11/14/a-story.html"',
    '<div slot="post-media-container"><img id="post-image" '
    'src="https://external-preview.redd.it/thumb.jpeg?width=640" '
    'alt="r/test - A fake thread"></div>',
)

DELETED_POST = post(
    'is-author-deleted="" domain="self.test"', title="[deleted by user]",
    author="[deleted]",
)

TEXT_POST = post(
    f'post-type="text" content-href="{THREAD}" domain="self.test"',
    text_body("<p>Words first.</p>" + image("inpost") + "<p>Words after.</p>"),
)

TITLE_ONLY_POST = post(f'post-type="text" content-href="{THREAD}" domain="self.test"')

APP_POST = post(f'post-type="customPost" content-href="{THREAD}" domain="self.test"')

CROSSPOST = post(
    'post-type="crosspost" domain="reddit.com" '
    'content-href="https://www.reddit.com/r/other/comments/zzz/the_original/"'
)

REMOVED_POST = post('domain="self.test"', title="[ Removed by moderator ]",
                    inner=text_body("<p>Sorry, this post was removed by the moderators of r/test.</p>"))


def extract(pages):
    """Read each fake page with the scraper's own extraction; path -> scraped dict."""
    async def answer(route):
        path = urlparse(route.request.url).path
        if route.request.resource_type == "document" and path in pages:
            await route.fulfill(status=200, content_type="text/html", body=pages[path])
        else:
            await route.fulfill(status=404, content_type="text/plain", body="")

    async def run():
        fetcher = PlaywrightFetcher()
        try:
            try:
                await fetcher._ensure_context()
            except Exception as e:  # noqa: BLE001
                if "Executable doesn't exist" in str(e) or "playwright install" in str(e):
                    pytest.skip("Playwright's Chromium is not installed")
                raise
            await fetcher._context.route("**/*", answer)
            browser_page = await fetcher._context.new_page()
            out = {}
            for path in pages:
                await browser_page.goto(HOST + path, wait_until="domcontentloaded")
                out[path] = await browser_page.evaluate(backend._EXTRACT_JS)
            return out
        finally:
            await fetcher.close()

    return asyncio.run(run())


# --- comments ---------------------------------------------------------------- #

COMMENTS = {
    "only": comment("only", body(image("one"))),
    "after": comment("after", body(
        "\n      <p>\n      Here's my 18 year old Dali.\n    </p>\n      " + image("two"))),
    "before": comment("before", body(
        image("three") + "\n      <p>\n      Jasper would be honored!\n    </p>\n    ")),
    "two": comment("two", body(image("four") + image("five"))),
    "gif": comment("gif", body(gif("phw_SJDR") + "<br>Made me think of this. <p></p>")),
    "clip": comment("clip", body(video("abc123"))),
    "emote": comment("emote", body(f"<p>to the moon {emote('rocket')} soon</p>")),
    "link": comment("link", body('<p>see <a href="https://example.com/x">this page</a></p>')),
    "gone": comment("gone", "", 'is-comment-deleted="" is-author-deleted="" collapsed=""',
                    author="[deleted]"),
    "said": comment("said", '<div class="md">Comment removed by moderator</div>',
                    'is-author-deleted="" collapsed=""', author="[deleted]"),
    "blank": comment("blank", body("")),
    "bare": comment("bare", ""),
    "orphan": comment("orphan", body("<p>still here</p>"), 'is-author-deleted=""',
                      author="[deleted]"),
}


@pytest.fixture(scope="module")
def read():
    """Every fake page read once, in one browser: path -> scraped dict."""
    posts = {
        "image": IMAGE_POST, "gallery": GALLERY_POST, "video": VIDEO_POST,
        "link": LINK_POST, "deleted": DELETED_POST, "text": TEXT_POST,
        "title-only": TITLE_ONLY_POST, "app": APP_POST, "crosspost": CROSSPOST,
        "removed": REMOVED_POST,
        "lazy-gallery": post(
            'post-type="gallery" content-href="https://www.reddit.com/gallery/p1"',
            '<gallery-carousel><ul>' + gallery_page(1, "first")
            + '<li slot="page-2"></li></ul></gallery-carousel>'),
    }
    pages = {f"/posts/{name}/": page(html) for name, html in posts.items()}
    pages["/comments/"] = page(TITLE_ONLY_POST, *COMMENTS.values())
    scraped = extract(pages)
    out = {name: scraped[f"/posts/{name}/"]["post"] for name in posts}
    out["comments"] = {c["name"][3:]: c for c in scraped["/comments/"]["comments"]}
    return out


def test_an_image_only_comment_becomes_a_marker_with_the_full_size_link(read):
    c = read["comments"]["only"]
    assert c["body"] == f"[image]({image_url('one')})"
    assert c["media"] == {"image": 1}


def test_an_image_keeps_its_place_beside_the_text(read):
    after, before = read["comments"]["after"], read["comments"]["before"]
    assert after["body"] == f"Here's my 18 year old Dali.\n\n[image]({image_url('two')})"
    assert before["body"] == f"[image]({image_url('three')})\n\nJasper would be honored!"


def test_every_image_in_a_comment_is_marked_and_counted(read):
    c = read["comments"]["two"]
    assert c["body"] == f"[image]({image_url('four')})\n\n[image]({image_url('five')})"
    assert c["media"] == {"image": 2}


def test_a_gif_is_marked_as_a_gif_once(read):
    c = read["comments"]["gif"]
    assert c["body"] == f"[gif]({gif_url('phw_SJDR')})\n\nMade me think of this."
    assert c["media"] == {"gif": 1}


def test_a_video_in_a_comment_is_marked_as_a_video(read):
    c = read["comments"]["clip"]
    assert c["body"] == "[video](https://v.redd.it/abc123/HLSPlaylist.m3u8)"
    assert c["media"] == {"video": 1}


def test_an_emote_reads_as_its_name_and_is_not_counted_as_an_image(read):
    c = read["comments"]["emote"]
    assert c["body"] == "to the moon :rocket: soon"
    assert c["media"] == {}


def test_an_ordinary_link_is_left_as_it_was(read):
    c = read["comments"]["link"]
    assert c["body"] == "see [this page](https://example.com/x)"
    assert c["media"] == {}


def test_a_comment_reddit_flags_as_deleted_is_labelled_deleted(read):
    c = read["comments"]["gone"]
    assert c["body"] == "[deleted]" and c["deleted"] is True


def test_reddits_own_wording_for_a_removed_comment_is_kept(read):
    c = read["comments"]["said"]
    assert c["body"] == "Comment removed by moderator"
    assert backend._is_placeholder(c)


@pytest.mark.parametrize("cid", ["blank", "bare"])
def test_a_comment_with_nothing_to_read_is_not_called_removed(read, cid):
    c = read["comments"][cid]
    assert c["body"] == NO_TEXT_LABEL == "[no text captured]"
    assert c["deleted"] is False
    assert not backend._is_placeholder(c)


def test_a_deleted_account_alone_does_not_make_a_comment_deleted(read):
    c = read["comments"]["orphan"]
    assert c["author"] == "[deleted]" and c["body"] == "still here"
    assert c["deleted"] is False


def test_the_label_in_the_page_script_matches_the_one_in_python():
    assert f'"{NO_TEXT_LABEL}"' in backend._EXTRACT_JS


# --- the post ---------------------------------------------------------------- #

def test_an_image_post_shows_its_image(read):
    p = read["image"]
    assert (p["post_type"], p["content_href"]) == ("image", "https://i.redd.it/85q3m5bhql2i1.jpeg")
    assert backend._post_body(p) == "[image](https://i.redd.it/85q3m5bhql2i1.jpeg)"


def test_a_gallery_lists_each_picture_at_full_size(read):
    p = read["gallery"]
    assert p["gallery"] == ["https://i.redd.it/22t4aotxwd2i1.jpeg",
                            "https://i.redd.it/tykprntxwd2i1.jpeg"]
    assert backend._post_body(p) == (
        "[gallery of 2 images](https://www.reddit.com/gallery/p1)\n\n"
        "- [image 1](https://i.redd.it/22t4aotxwd2i1.jpeg)\n"
        "- [image 2](https://i.redd.it/tykprntxwd2i1.jpeg)")


def test_a_gallery_page_that_has_not_loaded_is_counted_but_not_linked(read):
    p = read["lazy-gallery"]
    assert p["gallery"] == ["https://i.redd.it/first.jpeg", ""]
    assert backend._post_body(p) == (
        "[gallery of 2 images](https://www.reddit.com/gallery/p1)\n\n"
        "- [image 1](https://i.redd.it/first.jpeg)")


def test_a_video_post_shows_its_video_above_its_text(read):
    p = read["video"]
    assert backend._post_body(p) == (
        "[video](https://v.redd.it/m2m0wrccke2i1)\n\nThis video is from spring.")
    assert p["body_media"] == {}


def test_a_link_post_shows_where_it_points_and_not_its_thumbnail(read):
    p = read["link"]
    assert backend._post_body(p) == (
        "[link: cnbc.com](https://www.cnbc.com/amp/2026/11/14/a-story.html)")


def test_a_post_its_author_deleted_says_so_where_the_body_would_be(read):
    p = read["deleted"]
    assert (p["title"], p["post_type"], p["selftext"]) == ("[deleted by user]", "", "")
    assert backend._post_body(p) == "[post deleted by user]"


def test_a_post_the_moderators_removed_says_so_and_keeps_reddits_notice(read):
    assert backend._post_body(read["removed"]) == (
        "[post removed by moderators]\n\n"
        "Sorry, this post was removed by the moderators of r/test.")


def test_an_image_inside_a_text_post_is_marked_in_place(read):
    p = read["text"]
    assert backend._post_body(p) == (
        f"Words first.\n\n[image]({image_url('inpost')})\n\nWords after.")
    assert p["body_media"] == {"image": 1}


@pytest.mark.parametrize("name", ["title-only", "app"])
def test_a_post_with_nothing_under_its_title_says_so(read, name):
    assert backend._post_body(read[name]) == NO_POST_TEXT_LABEL == "[no post text captured]"


def test_a_kind_of_post_not_met_before_still_shows_where_it_points(read):
    assert backend._post_body(read["crosspost"]) == (
        "[crosspost](https://www.reddit.com/r/other/comments/zzz/the_original/)")


@pytest.mark.parametrize("title, marker", [
    ("[deleted by user]", "[post deleted by user]"),
    ("[ Removed by moderator ]", "[post removed by moderators]"),
    ("[ Removed by Reddit ]", "[post removed by Reddit]"),
    ("[ Removed by Reddit on account of violating the content policy. ]",
     "[post removed by Reddit]"),
    ("[removed]", "[post removed]"),
])
def test_reddits_titles_for_a_post_that_is_gone(title, marker):
    assert backend._post_markers({"title": title}) == [marker]


@pytest.mark.parametrize("title", [
    "Why was my post removed by moderators?", "deleted by user", "[Serious] A question",
])
def test_an_ordinary_title_is_not_mistaken_for_one(title):
    assert backend._post_markers({"title": title}) == []


# --- the whole way through --------------------------------------------------- #

@pytest.fixture(scope="module")
def run():
    comments = [COMMENTS[k] for k in ("only", "after", "gif", "emote", "blank", "gone", "said")]
    md, log, requested = scrape({f"{BASE}/title/": page(IMAGE_POST, *comments)})
    return md


def test_the_markdown_shows_the_post_image_under_the_header(run):
    head = run.split("## Comments")[0]
    assert "\n[image](https://i.redd.it/85q3m5bhql2i1.jpeg)\n" in head


def test_the_markdown_shows_each_marker_in_its_comment(run):
    assert f"- **u/user_only** (3): [image]({image_url('one')})" in run
    assert "- **u/user_after** (3): Here's my 18 year old Dali." in run
    assert f"\n  [image]({image_url('two')})" in run
    assert f"- **u/user_gif** (3): [gif]({gif_url('phw_SJDR')})" in run
    assert "- **u/user_emote** (3): to the moon :rocket: soon" in run
    assert "- **u/user_blank** (3): [no text captured]" in run
    assert "- **u/[deleted]** (3): [deleted]" in run
    assert "- **u/[deleted]** (3): Comment removed by moderator" in run
    assert "[removed]" not in run and "[](" not in run


def test_the_coverage_notes_count_what_was_marked_and_what_was_unread(run):
    notes = run.split("## Coverage Notes")[1]
    assert ("- Marked but not read: the post's image; 2 images and 1 GIF in "
            "comments. Each is marked where it appears") in notes
    assert ("- 1 comment had no text or media the scraper could read and is "
            "labelled [no text captured]") in notes
    assert "7 comments captured of 9 reported; all expansion controls exhausted" in notes


def test_no_line_of_a_whole_result_ends_in_a_space(run):
    # Header, post, comments and coverage notes together, as a caller gets them.
    assert [line for line in run.split("\n") if line != line.rstrip()] == []
