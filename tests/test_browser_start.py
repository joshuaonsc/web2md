"""A browser that does not start leaves nothing behind. Playwright's driver is a
process of its own, started before the browser, and the next call would start
another (no browser here: Playwright is stood in for)."""

import asyncio

import pytest

pytest.importorskip("playwright")

import playwright.async_api  # noqa: E402

from reddit2md_playwright import PlaywrightFetcher  # noqa: E402


class FakePlaywright:
    """Playwright as _ensure_context uses it, failing at the step named."""

    def __init__(self, fails_at=None, error=None):
        self.fails_at, self.error = fails_at, error
        self.running = 0  # drivers started and not stopped
        self.stops = 0
        self.chromium = self

    async def _step(self, name):
        await asyncio.sleep(0)
        if name == self.fails_at:
            if self.error is None:
                await asyncio.sleep(30)
            raise self.error
        return self

    async def start(self):
        self.running += 1
        return await self._step("start")

    async def __aexit__(self, *args):
        await asyncio.sleep(0.01)
        self.running -= 1
        self.stops += 1

    def is_connected(self):
        return True

    async def launch(self, **kwargs):
        return await self._step("launch")

    async def new_context(self, **kwargs):
        return await self._step("new_context")

    async def add_init_script(self, script):
        return await self._step("add_init_script")

    def on(self, event, listener):
        pass


@pytest.fixture
def driver(monkeypatch):
    fake = FakePlaywright()
    monkeypatch.setattr(playwright.async_api, "async_playwright", lambda: fake)
    return fake


@pytest.mark.parametrize("step", ["launch", "new_context", "add_init_script"])
def test_a_failed_start_stops_the_driver_and_the_next_call_starts_afresh(driver, step):
    fetcher = PlaywrightFetcher()

    async def run():
        driver.fails_at, driver.error = step, RuntimeError("Executable doesn't exist")
        for _ in range(3):
            with pytest.raises(RuntimeError, match="Executable doesn't exist"):
                await fetcher._ensure_context()
            assert driver.running == 0
            assert (fetcher._pw, fetcher._browser, fetcher._context) == (None, None, None)
        driver.fails_at = None
        await fetcher._ensure_context()
        assert driver.running == 1 and fetcher._context is driver
        await fetcher._ensure_context()  # warm: nothing is started again
        assert driver.running == 1 and driver.stops == 3

    asyncio.run(run())


def test_a_driver_that_will_not_stop_does_not_hide_why_the_start_failed(
        driver, monkeypatch):
    async def stop(self, *args):
        raise OSError("already gone")

    monkeypatch.setattr(FakePlaywright, "__aexit__", stop)
    driver.fails_at, driver.error = "launch", RuntimeError("Executable doesn't exist")
    with pytest.raises(RuntimeError, match="Executable doesn't exist"):
        asyncio.run(PlaywrightFetcher()._ensure_context())


@pytest.mark.parametrize("step", ["start", "launch", "new_context"])
def test_a_call_withdrawn_while_the_browser_starts_stays_cancelled_and_stops_the_driver(
        driver, step):
    async def run():
        driver.fails_at = step  # with no error: it hangs there
        fetcher = PlaywrightFetcher()
        start = asyncio.ensure_future(fetcher._ensure_context())
        await asyncio.sleep(0.05)
        assert driver.running == 1
        # The MCP library cancels a withdrawn call again at each of its waits.
        for _ in range(3):
            start.cancel()
            await asyncio.sleep(0)
        with pytest.raises(asyncio.CancelledError):
            await start
        await asyncio.sleep(0.05)
        assert driver.running == 0 and fetcher._pw is None

    asyncio.run(run())
