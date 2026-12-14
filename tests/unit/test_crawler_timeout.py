import pytest
from curl_cffi.requests.exceptions import Timeout as CurlTimeout

from api.exceptions import TJRSNetworkError
from crawler_jus.crawler import Crawler

URL = "https://consulta-processual-service.tjrs.jus.br/api/teste"


class FakeClientTimeout:
    """Cliente que sempre estoura o timeout, como o curl_cffi faz de verdade."""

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
        return "Basic teste"

    async def no_sleep(attempt, base=0.5, cap=30.0):
        return None

    monkeypatch.setattr(crawler, "get_auth", fake_get_auth)
    monkeypatch.setattr(crawler, "sleep_backoff", no_sleep)
    crawler.client = FakeClientTimeout()
    return crawler


@pytest.mark.asyncio
async def test_timeout_do_curl_cffi_vira_erro_de_rede(crawler):
    with pytest.raises(TJRSNetworkError):
        await crawler.request_page(URL)

    assert len(crawler.client.calls) == 4


@pytest.mark.asyncio
async def test_timeout_em_formato_que_o_curl_cffi_aplica(crawler):
    # curl_cffi ignora silenciosamente o que não for número ou tupla
    # (connect, read), e a requisição ficaria sem timeout.
    with pytest.raises(TJRSNetworkError):
        await crawler.request_page(URL)

    for timeout in crawler.client.calls:
        assert isinstance(timeout, (int, float, tuple))
        if isinstance(timeout, tuple):
            assert len(timeout) == 2
            assert all(isinstance(t, (int, float)) and t > 0 for t in timeout)
