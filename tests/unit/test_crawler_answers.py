"""What TJRS answers, and what the crawler makes of it."""

import json

import pytest

from api.exceptions import ProcessNotFoundError, TJRSUpstreamError
from crawler_jus.crawler import NOT_FOUND_MESSAGE, Crawler
from crawler_jus.services.search_service import SearchService

NPU = "5001646-66.2026.8.21.0008"
CASE = {"data": [{"numeroCNJ": "1"}], "exceptionKey": 0, "messages": None, "uri": None}
MOVEMENTS = {"data": [], "exceptionKey": 0, "messages": None, "uri": None}
# Recorded on Dec 27, 2026, with a case number that does not exist.
NOT_FOUND = {"data": None, "exceptionKey": 404, "messages": [NOT_FOUND_MESSAGE], "uri": None}
ERROR = {"data": None, "exceptionKey": 500, "messages": ["Erro interno"], "uri": None}


class FakeResponse:
    headers = {"Content-Type": "application/json"}

    def __init__(self, status_code, payload):
        self.status_code = status_code
        self.text = json.dumps(payload)


class FakeClient:
    """Answers the movements address with one response and any other with another."""

    def __init__(self, case, movements):
        self.case = case
        self.movements = movements
        self.calls = 0

    async def get(self, url, headers=None, timeout=None):
        self.calls += 1
        return self.movements if "moviment" in url.lower() else self.case


@pytest.fixture
def search(monkeypatch):
    """Runs a whole search over two fake responses and says what was cached."""
    cached = []

    async def no_cache(key):
        return None

    async def save(key, value, *args):
        cached.append(value)

    monkeypatch.setattr("crawler_jus.services.search_service.get_cache", no_cache)
    monkeypatch.setattr("crawler_jus.services.search_service.set_cache", save)

    async def run(case, movements):
        crawler = Crawler()

        async def auth(force_refresh=False):
            return "Basic test"

        async def no_sleep(*args, **kwargs):
            return None

        monkeypatch.setattr(crawler, "get_auth", auth)
        monkeypatch.setattr(crawler, "sleep_backoff", no_sleep)
        crawler.client = FakeClient(FakeResponse(*case), FakeResponse(*movements))
        return await SearchService(crawler).search_npu(NPU)

    run.cached = cached
    return run


@pytest.mark.asyncio
async def test_a_good_answer_is_returned_and_cached(search):
    result = await search((200, CASE), (200, MOVEMENTS))

    assert result["numeroProcessoCNJ"] == "1" and result["movimentos"] == []
    assert search.cached == [result]


@pytest.mark.asyncio
async def test_a_case_that_does_not_exist_is_not_found(search):
    with pytest.raises(ProcessNotFoundError):
        await search((404, NOT_FOUND), (404, NOT_FOUND))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad",
    [
        (200, ERROR),
        (200, {"data": None, "exceptionKey": 0}),
        (200, {"exceptionKey": 0}),
        (200, {"data": []}),
        (200, []),
        (404, {"error": "Not Found"}),
        (404, {**NOT_FOUND, "messages": ["Outra mensagem"]}),
    ],
    ids=[
        "error in a 200",
        "null data",
        "no data",
        "no exceptionKey",
        "not an object",
        "bare 404",
        "404 with other words",
    ],
)
async def test_an_error_is_never_an_empty_answer(search, bad):
    # As the case, it is not "case not found"; as the movements, it is not "no movements".
    for case, movements in ((bad, (200, MOVEMENTS)), ((200, CASE), bad)):
        with pytest.raises(TJRSUpstreamError):
            await search(case, movements)

    assert search.cached == []


@pytest.mark.asyncio
async def test_movements_not_found_for_a_case_that_exists_is_an_error(search):
    with pytest.raises(TJRSUpstreamError):
        await search((200, CASE), (404, NOT_FOUND))
