import pytest
from curl_cffi.requests.exceptions import Timeout as CurlTimeout

from api.exceptions import TJRSNetworkError
from crawler_jus.crawler import Crawler

URL = "https://consulta-processual-service.tjrs.jus.br/api/test"


class FakeClientTimeout:
    """Client that always times out, the way curl_cffi really does."""

    def __init__(self):
        self.calls = []

    async def get(self, url, headers=None, timeout=None):
        self.calls.append(timeout)
        raise CurlTimeout("Operation timed out")

    async def close(self):
        pass


@pytest.fixture
def crawler(monkeypatch):
    crawler = Crawler()

    async def fake_get_auth(force_refresh=False):
        return "Basic test"

    async def no_sleep(attempt, base=0.5, cap=30.0):
        return None

    monkeypatch.setattr(crawler, "get_auth", fake_get_auth)
    monkeypatch.setattr(crawler, "sleep_backoff", no_sleep)
    crawler.client = FakeClientTimeout()
    return crawler


@pytest.mark.asyncio
async def test_curl_cffi_timeout_becomes_network_error(crawler):
    with pytest.raises(TJRSNetworkError):
        await crawler.request_page(URL)

    assert len(crawler.client.calls) == 4


@pytest.mark.asyncio
async def test_timeout_uses_a_format_curl_cffi_applies(crawler):
    # curl_cffi silently ignores anything that is not a number or a
    # (connect, read) tuple, leaving the request without a timeout.
    with pytest.raises(TJRSNetworkError):
        await crawler.request_page(URL)

    for timeout in crawler.client.calls:
        assert isinstance(timeout, (int, float, tuple))
        if isinstance(timeout, tuple):
            assert len(timeout) == 2
            assert all(isinstance(t, (int, float)) and t > 0 for t in timeout)
