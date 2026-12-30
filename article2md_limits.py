"""Shared resource limits for article2md and its isolated extractor."""

MAX_REDIRECTS = 5
MAX_FETCH_SECONDS = 90
CONNECT_TIMEOUT_SECONDS = 5
READ_TIMEOUT_SECONDS = 15
READ_CHUNK_BYTES = 1024
MAX_EXTRACTION_SECONDS = 15
# Claude's connector gives a tool call 240 seconds. An article call can wait
# 100 for its turn, spend 90 on the network, overrun that by one blocking read
# of 15, and extract for 15: 220 in all. The 20 left over cover what no limit
# here counts, such as looking up the host and delivering the result. Raising
# one of these means lowering another; tests/test_article2md_queue.py adds
# them up.
CLIENT_CALL_SECONDS = 240
DELIVERY_MARGIN_SECONDS = 20
LOCK_WAIT_SECONDS = 100
MAX_ARCHIVE_HTML_BYTES = 8 * 1024 * 1024
MAX_BODY_CHARS = 140_000
MAX_TOOL_RESULT_CHARS = 145_000
