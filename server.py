import io
import contextlib

from mcp.server.fastmcp import FastMCP
from reddit2md import fetch, to_md, validate_url, Reddit2MdError

mcp = FastMCP("reddit2md", host="0.0.0.0", port=3000)


@mcp.tool()
def reddit_to_markdown(
    url: str,
    expand_deep: bool = False,
    expand_wide: bool = False,
    full: bool = False,
    delay: float = 2.0,
    buffer: float = 1.0,
) -> str:
    """Convert a Reddit thread URL to markdown.

    Args:
        url: Reddit thread URL (e.g. https://www.reddit.com/r/python/comments/abc/...)
        expand_deep: Fetch depth-truncated "continue this thread" branches.
        expand_wide: Fetch breadth-truncated "load more comments" stubs.
        full: Shorthand for expand_deep + expand_wide (fetch everything).
        delay: Seconds between expansion requests (raise if hitting 429).
        buffer: Extra seconds on top of Reddit's reported reset time.
    """
    if full:
        expand_deep = True
        expand_wide = True

    stderr_capture = io.StringIO()
    try:
        with contextlib.redirect_stderr(stderr_capture):
            validate_url(url)
            data = fetch(url)
            _, md = to_md(
                data,
                expand_deep=expand_deep,
                expand_wide=expand_wide,
                delay=delay,
                buffer=buffer,
            )
    except Reddit2MdError as e:
        log_output = stderr_capture.getvalue()
        return f"FAILED: {e}\n\nDiagnostic log:\n{log_output}"

    log_output = stderr_capture.getvalue()
    if log_output.strip():
        return f"{md}\n\n---\n## Processing Log\n```\n{log_output}```"
    return md


if __name__ == "__main__":
    mcp.run(transport="streamable-http", mount_path="/")
