"""One article is read at a time, and calls that overlap wait in line for it.

No page is fetched here: a stand-in takes the place of the reading, and the
waits are cut to fractions of a second.
"""

import asyncio
import concurrent.futures
import re
import socket
import threading
import time

import pytest

import article2md
import article2md_limits as limits

# Longer than any wait in these tests, so that only a fault runs into it.
PATIENCE = 5


@pytest.fixture(autouse=True)
def forbid_test_network(monkeypatch):
    def blocked(*args, **kwargs):
        raise AssertionError("article tests must not make network calls")

    monkeypatch.setattr(article2md, "validate_url", lambda *args, **kwargs: None)
    monkeypatch.setattr(article2md.requests, "get", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)


@pytest.fixture
def served(monkeypatch):
    """The addresses read, in order. Reading takes a moment, and never overlaps."""
    order, reading = [], threading.Lock()

    def read(url, cancel_event, snapshot):
        assert reading.acquire(blocking=False), "two articles were read at once"
        try:
            order.append(url)
            time.sleep(0.02)
        finally:
            reading.release()
        details = {"title": "A Story", "author": None, "site": None, "published": None}
        return "The council met.", details, url, []

    monkeypatch.setattr(article2md, "_read_archive", read)
    return order


def _url(number):
    return f"https://news.example.com/2026/story-{number}"


def _until(condition):
    deadline = time.monotonic() + PATIENCE
    while not condition():
        assert time.monotonic() < deadline, "the expected state never came"
        time.sleep(0.002)


class _Call(threading.Thread):
    """One article call in a thread of its own, as the server makes it."""

    def __init__(self, number):
        super().__init__(daemon=True)
        self.url, self.cancel, self.result = _url(number), threading.Event(), None

    def run(self):
        try:
            self.result = article2md.build_markdown(self.url, cancel_event=self.cancel)[0]
        except article2md.Article2MdError as e:
            self.result = str(e)


def _line_up(numbers, apart=0):
    """Start calls one after another, each once the one before is in line."""
    calls = []
    for number in numbers:
        time.sleep(apart)
        calls.append(_Call(number))
        calls[-1].start()
        _until(lambda: len(article2md._WAITING_CALLS) == len(calls))
    return calls


def _finish(calls):
    for call in calls:
        call.join(PATIENCE)
        assert not call.is_alive()
    assert not article2md._WAITING_CALLS and not article2md._ARTICLE_LOCK.locked()


# The time a call can take

LONGEST_READ = (
    limits.MAX_FETCH_SECONDS + limits.READ_TIMEOUT_SECONDS + limits.MAX_EXTRACTION_SECONDS
)


def test_the_longest_wait_and_the_longest_read_fit_in_one_call():
    """240 seconds is what Claude's connector allows. A late result is lost."""
    assert limits.CLIENT_CALL_SECONDS == 240
    assert limits.DELIVERY_MARGIN_SECONDS >= 20
    assert (
        limits.LOCK_WAIT_SECONDS + LONGEST_READ + limits.DELIVERY_MARGIN_SECONDS
        <= limits.CLIENT_CALL_SECONDS
    )
    assert article2md._LOCK_WAIT_SECONDS == limits.LOCK_WAIT_SECONDS


def test_most_reads_are_over_before_a_waiting_call_gives_up():
    assert limits.LOCK_WAIT_SECONDS >= limits.MAX_FETCH_SECONDS


def test_the_tool_s_description_gives_the_same_figures():
    import server

    description = " ".join(server.article_to_markdown.__doc__.split())

    assert (
        f"The lock wait is capped at {limits.LOCK_WAIT_SECONDS} seconds, for about "
        f"{limits.LOCK_WAIT_SECONDS + LONGEST_READ} seconds plus result delivery."
    ) in description


# The line

def test_calls_are_served_in_the_order_they_came(served):
    """Each call looks up every tenth of a second to see if it was cancelled.
    Here the lock comes free when some have done so and others have not, which
    used to send the first ones to the back."""
    with article2md._ARTICLE_LOCK:
        calls = _line_up(range(6), apart=0.02)
        time.sleep(0.03)
    _finish(calls)

    assert served == [_url(number) for number in range(6)]
    assert [call.result for call in calls] == ["A Story"] * 6


def test_a_call_that_comes_later_does_not_pass_the_line(served):
    """The lock can be free for a moment while the first in line wakes up."""
    first = object()
    article2md._WAITING_CALLS.append(first)
    late = _Call(1)
    late.start()
    late.join(0.25)
    assert late.is_alive() and served == []

    article2md._WAITING_CALLS.remove(first)
    _finish([late])

    assert late.result == "A Story"


@pytest.mark.parametrize("gone", [0, 1, 2], ids=["first", "middle", "last"])
def test_a_cancelled_call_leaves_the_line_at_once(served, gone):
    with article2md._ARTICLE_LOCK:
        calls = _line_up(range(3))
        calls[gone].cancel.set()
        calls[gone].join(PATIENCE)
        assert not calls[gone].is_alive()
        assert len(article2md._WAITING_CALLS) == 2
    _finish(calls)

    assert "cancelled" in calls[gone].result
    assert served == [_url(number) for number in range(3) if number != gone]


def test_a_call_cancelled_as_its_turn_comes_reads_nothing_and_frees_the_lock(
        monkeypatch, served):
    call = _Call(0)

    class CancelledOnTheWay:
        """The lock, with the call withdrawn in the moment it is granted."""
        lock = article2md._ARTICLE_LOCK

        def acquire(self, timeout):
            call.cancel.set()
            return self.lock.acquire(timeout=timeout)

        def __getattr__(self, name):
            return getattr(self.lock, name)

    monkeypatch.setattr(article2md, "_ARTICLE_LOCK", CancelledOnTheWay())
    call.start()
    _finish([call])

    assert "cancelled" in call.result and served == []


def test_a_call_the_client_withdraws_leaves_the_line(served):
    import server

    async def run():
        waiting = [
            asyncio.ensure_future(server.article_to_markdown(_url(number)))
            for number in range(2)
        ]
        while len(article2md._WAITING_CALLS) < 2:
            await asyncio.sleep(0.002)
        waiting[0].cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiting[0]
        for _ in range(500):
            if len(article2md._WAITING_CALLS) == 1:
                break
            await asyncio.sleep(0.002)
        assert len(article2md._WAITING_CALLS) == 1
        article2md._ARTICLE_LOCK.release()
        return await waiting[1]

    assert article2md._ARTICLE_LOCK.acquire(blocking=False)
    try:
        result = asyncio.run(asyncio.wait_for(run(), PATIENCE))
    finally:
        if article2md._ARTICLE_LOCK.locked():
            article2md._ARTICLE_LOCK.release()

    assert "The council met." in result
    assert len(served) == 1


def test_waiting_calls_leave_the_server_s_own_threads_free(served):
    import server

    async def run():
        loop = asyncio.get_running_loop()
        loop.set_default_executor(concurrent.futures.ThreadPoolExecutor(1))
        waiting = [
            asyncio.ensure_future(server.article_to_markdown(_url(number)))
            for number in range(20)
        ]
        while len(article2md._WAITING_CALLS) < 20:  # each has its thread already
            await asyncio.sleep(0.002)
        assert await asyncio.to_thread(lambda: "free") == "free"
        article2md._ARTICLE_LOCK.release()
        return await asyncio.gather(*waiting)

    assert article2md._ARTICLE_LOCK.acquire(blocking=False)
    try:
        results = asyncio.run(asyncio.wait_for(run(), PATIENCE))
    finally:
        if article2md._ARTICLE_LOCK.locked():
            article2md._ARTICLE_LOCK.release()

    assert len(served) == 20
    assert all("The council met." in result for result in results)


def test_a_call_that_waits_too_long_says_what_to_do_and_leaves_the_line(
        monkeypatch, served):
    monkeypatch.setattr(article2md, "_LOCK_WAIT_SECONDS", 0.06)
    with article2md._ARTICLE_LOCK:
        with pytest.raises(article2md.Article2MdError) as failure:
            article2md.fetch_article(_url(0))
        assert not article2md._WAITING_CALLS

    reason = str(failure.value)
    assert reason.startswith("another article request is running")
    assert "Nothing was fetched" in reason
    assert re.search(r"Repeat the call once the other one has finished$", reason)
    # server.py writes the first 160 characters of a reason's first line to the
    # call log.
    assert "\n" not in reason and served == []


def test_a_call_that_gives_up_does_not_hold_up_the_next(monkeypatch, served):
    with article2md._ARTICLE_LOCK:
        monkeypatch.setattr(article2md, "_LOCK_WAIT_SECONDS", 0.6)
        first = _line_up([0])
        monkeypatch.setattr(article2md, "_LOCK_WAIT_SECONDS", PATIENCE)
        second = _Call(1)
        second.start()
        first[0].join(PATIENCE)
    _finish([*first, second])

    assert "another article request is running" in first[0].result
    assert second.result == "A Story" and served == [_url(1)]


def test_a_failed_read_passes_the_lock_on(monkeypatch, served):
    read = article2md._read_archive

    def failing(url, cancel_event, snapshot):
        if url == _url(0):
            raise article2md.Article2MdError("archive.is returned HTTP 503")
        return read(url, cancel_event, snapshot)

    monkeypatch.setattr(article2md, "_read_archive", failing)
    with article2md._ARTICLE_LOCK:
        calls = _line_up(range(2))
    _finish(calls)

    assert calls[0].result == "archive.is returned HTTP 503"
    assert calls[1].result == "A Story"
