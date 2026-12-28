import asyncio
import base64
import hashlib
import json
import logging
import random
import time
from typing import Optional, Tuple

import httpx
from curl_cffi.requests import AsyncSession
from curl_cffi.requests.exceptions import Timeout as CurlTimeout
from tenacity import (
    retry,
    stop_after_attempt,
    wait_fixed,
)

from api.exceptions import (
    ProcessNotFoundError,
    TJRSNetworkError,
    TJRSRateLimit,
    TJRSUnauthorized,
    TJRSUpstreamError,
)
from crawler_jus.util import find_obfuscate_and_extract_big_int

logger = logging.getLogger()

# How TJRS answers for a case that does not exist (read on Dec 27, 2026): HTTP 404,
# {"data": null, "exceptionKey": 404, "messages": [NOT_FOUND_MESSAGE], "uri": ...}
NOT_FOUND_MESSAGE = "Nenhum registro encontrado conforme os critérios selecionados."


class Crawler:
    """Extracts case data from the site of TJRS, the state court of Rio Grande do Sul.

    Attributes:
        request_headers: Default headers of the queries to the site.
        client: Async HTTP client that makes the requests.
        url_token_request: URL that issues the access challenge.
        url_token_submit: URL that receives the solved challenge.
        _bigints: Cached constants read from the site's JavaScript.
        _bigints_lock: Async lock around the constants' refresh.
        _auth_value: Cached Authorization header.
        _auth_expires_at: Time when the cached header expires.
        _auth_lock: Async lock around the header's refresh.
        _auth_ttl_seconds: How long a header is kept in the cache.
    """

    def __init__(self):
        """Initializes the crawler and the resources used to query TJRS.

        Sets the headers, the async HTTP client, the authentication URLs and the
        internal caches of the challenge.
        """
        self.request_headers = {
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7",
            "Origin": "https://consulta.tjrs.jus.br",
            "Referer": "https://consulta.tjrs.jus.br/",
        }
        self.client = AsyncSession(
            impersonate="chrome120",
            timeout=30,
            verify=True,
        )
        self.url_token_request = "https://consulta-processual-service.tjrs.jus.br/api/consulta-service/public/auth/token"
        self.url_token_submit = "https://consulta-processual-service.tjrs.jus.br/api/consulta-service/public/auth/submit"
        self._bigints: Optional[Tuple[int, int]] = None
        self._bigints_lock = asyncio.Lock()
        self._auth_value: Optional[str] = None
        self._auth_expires_at: float = 0.0
        self._auth_lock = asyncio.Lock()
        self._auth_ttl_seconds = 300

    async def close(self):
        """Closes the HTTP client."""
        await self.client.close()

    async def get_big_ints(self, force_refresh: bool = False) -> tuple[int, int]:
        """Returns the two integers passed to BigInt() in the site's main.js.

        Caches the result and only reads it again when force_refresh is True or the
        cache is empty.
        """
        if not force_refresh and self._bigints is not None:
            return self._bigints

        async with self._bigints_lock:
            if not force_refresh and self._bigints is not None:
                return self._bigints

            bigints = await find_obfuscate_and_extract_big_int()

            if not isinstance(bigints, (list, tuple)) or len(bigints) < 2:
                raise TJRSUpstreamError("Failed to extract the BigInt constants from main.js")

            self._bigints = (int(bigints[0]), int(bigints[1]))
            return self._bigints

    def is_rate_limited(self, text: str) -> tuple[bool, str]:
        """Checks whether the response body reports a 429 error.

        Args:
            text (str): JSON text returned by the site.

        Returns:
            tuple[bool, str]: Whether a 429 was found and the message that came with it.
        """
        try:
            text_json = json.loads(text)
        except Exception:
            return False, ""

        if text_json.get("exceptionKey") == 429:
            message = (text_json.get("messages") or [""])[0]
            return True, message

        return False, ""

    @staticmethod
    def is_not_found(text: str) -> bool:
        """Checks whether TJRS says, in its own words, that the case does not exist.

        Args:
            text (str): Body of the response.

        Returns:
            bool: True only for the site's exact answer. A bare 404 is not enough:
                a wrong address or a page that moved answers 404 too.
        """
        try:
            payload = json.loads(text)
        except ValueError:
            return False

        return (
            isinstance(payload, dict)
            and payload.get("exceptionKey") == 404
            and payload.get("messages") == [NOT_FOUND_MESSAGE]
            and not payload.get("data")
        )

    @staticmethod
    def payload_error(payload: object) -> str | None:
        """Says what is wrong with a response that came with HTTP 200.

        Args:
            payload (object): Decoded JSON.

        Returns:
            str | None: The problem, or None for a good answer: exceptionKey 0 and a
                list in "data".
        """
        if not isinstance(payload, dict):
            return f"TJRS returned a JSON {type(payload).__name__} instead of an object"

        if payload.get("exceptionKey") != 0:
            return (
                f"TJRS reported exceptionKey {payload.get('exceptionKey')!r}: "
                f"{payload.get('messages')}"
            )

        if not isinstance(payload.get("data"), list):
            return "TJRS returned no list of data"

        return None

    async def sleep_backoff(self, attempt: int, base: float = 0.5, cap: float = 30.0):
        """Waits a random time that grows with the number of attempts already made.

        Args:
            attempt (int): Attempt number.
            base (float): Initial limit of the wait, in seconds.
            cap (float): Maximum limit of the wait, in seconds.
        """
        exp = min(cap, base * (2**attempt))
        wait = random.uniform(0, exp)
        await asyncio.sleep(wait)

    async def get_auth(self, force_refresh: bool = False) -> str:
        """Returns the cached Authorization header, creating a new one when needed.

        Args:
            force_refresh (bool): If True, creates a new header even if the cached one
                is still valid.

        Returns:
            str: Value of the Authorization header.
        """
        now = time.time()

        if not force_refresh and self._auth_value and now < self._auth_expires_at:
            return self._auth_value

        async with self._auth_lock:
            now = time.time()
            if not force_refresh and self._auth_value and now < self._auth_expires_at:
                return self._auth_value

            auth = await self.create_authorization()
            self._auth_value = auth
            self._auth_expires_at = now + self._auth_ttl_seconds
            return auth

    async def obfuscate(self, auth: str) -> str:
        """Calculates the secret derived from the ID and joins both, as the site does.

        Args:
            auth (str): ID returned by the site for the solved challenge.

        Returns:
            str: ID and secret, encoded in Base64.
        """
        big0, big1 = await self.get_big_ints()

        id_num = int(auth.replace("ChaAnon_", ""))

        n = (id_num % big0) + big1

        me = id_num * n

        se = f"@{n}@{me}!"

        ie = hashlib.sha256(se.encode()).hexdigest()

        final_str = f"{auth}:{ie}"

        return base64.b64encode(final_str.encode()).decode()

    def solve_challenge(self, salt: str, challenge: str, maxnumber: int) -> int:
        """Finds the number that solves the proof-of-work challenge.

        Args:
            salt (str): Prefix of the text to be hashed.
            challenge (str): Expected SHA-256 hash.
            maxnumber (int): Highest number to try.

        Returns:
            int: Number that produces the expected hash.

        Raises:
            TJRSUpstreamError: No number up to maxnumber produces the hash.
        """

        for i in range(maxnumber + 1):
            attempt = (salt + str(i)).encode("utf-8")
            result = hashlib.sha256(attempt).hexdigest()
            if result == challenge:

                return i

        raise TJRSUpstreamError(
            f"Could not solve the challenge (maxnumber={maxnumber})"
        )

    @retry(wait=wait_fixed(1), stop=stop_after_attempt(5), reraise=True)
    async def create_authorization(self) -> str:
        """Runs the whole authentication: requests the challenge, solves it, submits the
        solution and builds the header that gives access to the site.

        Returns:
            str: Authorization header ready to be sent in the queries.

        Raises:
            RuntimeError: The challenge request failed.
        """
        challenge_token = await self.client.get(self.url_token_request)
        if challenge_token.status_code != 200:
            raise RuntimeError(
                f"Challenge request failed: {challenge_token.status_code}"
            )
        challenge_data = json.loads(challenge_token.text)
        challenge_result = await asyncio.to_thread(
            self.solve_challenge,
            challenge_data["salt"],
            challenge_data["challenge"],
            challenge_data["maxnumber"],
        )
        payload = {
            "algorithm": challenge_data["algorithm"],
            "challenge": challenge_data["challenge"],
            "number": challenge_result,
            "salt": challenge_data["salt"],
            "signature": challenge_data["signature"],
        }
        json_str = json.dumps(payload, separators=(",", ":"))
        token_base64 = base64.b64encode(json_str.encode()).decode()
        form_data = {"altcha": token_base64}
        authorization_response = await self.client.post(
            self.url_token_submit, data=form_data
        )
        authorization_json = json.loads(authorization_response.text)
        authorization_obfuscated = await self.obfuscate(authorization_json["username"])
        authorization = f"Basic {authorization_obfuscated}"

        return authorization

    async def request_page(self, url: str) -> str:
        """Requests a data or movements page with the cached authorization.

        If the access is refused, creates a new authorization and tries once more.

        Args:
            url (str): URL to request.

        Returns:
            str: JSON text returned by the site.

        Raises:
            TJRSRateLimit: Persistent rate limit.
            TJRSUnauthorized: Authorization refused even after a refresh.
            ProcessNotFoundError: TJRS says the case does not exist.
            TJRSNetworkError: Timeout while querying TJRS.
            TJRSUpstreamError: TJRS answered with something unusable (HTML, invalid
                JSON, persistent 5xx and so on).
        """

        max_attempts = 4
        last_error: str | None = None
        rate_limit_hits = 0
        # curl_cffi only applies a float or a (connect, read) tuple; an
        # httpx.Timeout would be ignored, leaving the request without a limit.
        timeout = (10.0, 20.0)
        timeout_hits = 0
        resp = None
        for attempt in range(max_attempts):
            try:
                auth = await self.get_auth()
                headers = {**self.request_headers, "Authorization": auth}

                resp = await self.client.get(url, headers=headers, timeout=timeout)
                text = resp.text or ""

                # 401/403 -> refresh and try again
                if resp.status_code in (401, 403):
                    self._auth_value = None
                    self._auth_expires_at = 0

                    self._bigints = None  # invalidate the cache
                    await self.get_big_ints(force_refresh=True)

                    auth = await self.get_auth(force_refresh=True)
                    headers["Authorization"] = auth
                    resp = await self.client.get(url, headers=headers, timeout=timeout)
                    text = resp.text or ""

                    if resp.status_code in (401, 403):
                        raise TJRSUnauthorized(
                            "Authorization still rejected after a refresh, try again later."
                        )

                # rate limit by status
                if resp.status_code == 429:
                    rate_limit_hits += 1
                    last_error = "HTTP 429 Too Many Requests"
                    await self.sleep_backoff(attempt, base=2, cap=60)
                    continue

                # HTML (block page or captcha)
                ctype = (resp.headers.get("Content-Type") or "").lower()
                if "text/html" in ctype or text.lstrip().startswith("<"):
                    last_error = "TJRS returned HTML instead of JSON"
                    await self.sleep_backoff(attempt, base=2, cap=10)
                    continue

                # rate limit inside the payload
                is429, msg = self.is_rate_limited(text)
                if is429:
                    rate_limit_hits += 1
                    last_error = f"Rate limit: {msg}"
                    await self.sleep_backoff(attempt, base=2, cap=60)
                    continue

                # 5xx
                if resp.status_code >= 500:
                    last_error = f"TJRS 5xx ({resp.status_code})"
                    await self.sleep_backoff(attempt, base=2, cap=10)
                    continue

                # the case does not exist
                if self.is_not_found(text):
                    raise ProcessNotFoundError("TJRS has no record of this case.")

                # 4xx (except 401/403/429)
                if 400 <= resp.status_code < 500 and resp.status_code not in (
                    401,
                    403,
                    429,
                ):
                    raise TJRSUpstreamError(
                        message=f"TJRS returned error {resp.status_code}"
                    )

                # empty response
                if not text.strip():
                    last_error = "Empty response"
                    await self.sleep_backoff(attempt, base=2, cap=10)
                    continue

                # invalid or partial JSON
                try:
                    payload = json.loads(text)
                except Exception:
                    last_error = "Invalid or partial JSON"
                    await self.sleep_backoff(attempt, base=2, cap=10)
                    continue

                # an error inside a 200 response: never "no case" or "no movements"
                error = self.payload_error(payload)
                if error:
                    last_error = error
                    await self.sleep_backoff(attempt, base=2, cap=10)
                    continue

                return text

            except ProcessNotFoundError:
                raise
            except TJRSUnauthorized:
                logger.warning(
                    f"Not authorized by TJRS | url={url} | attempt={attempt+1}"
                )
                raise
            except TJRSUpstreamError as e:
                status = getattr(resp, "status_code", None)
                logger.warning(f"TJRS upstream 4xx | status={status} | detail={e}")
                raise
            except (CurlTimeout, httpx.TimeoutException):
                timeout_hits += 1
                last_error = "Timeout while querying TJRS"
                await self.sleep_backoff(attempt, base=2, cap=5)
                continue
            except Exception as e:
                last_error = f"Unexpected exception: {type(e).__name__}: {e}"
                await self.sleep_backoff(attempt, base=2, cap=5)
                continue

        if rate_limit_hits >= 1:
            logger.warning(f"TJRS rate limit | url={url} | hits={rate_limit_hits}")
            raise TJRSRateLimit("Rate limit reached (TJRS).", retry_after=30)
        if timeout_hits >= 1:
            logger.warning(
                f"TJRS timeout | url={url} | hits={timeout_hits} | last_error={last_error}"
            )
            raise TJRSNetworkError(last_error or "Timeout while querying TJRS")

        logger.warning(
            f"Unexpected TJRS upstream response | url={url} | last_error={last_error}"
        )
        raise TJRSUpstreamError(
            f"Failed to query TJRS after {max_attempts} attempts. Last error: {last_error}"
        )

    def extract_basic_data_and_parties(
        self,
        basic_data_json: str,
    ) -> dict:
        """Extracts the basic data and the parties of a case returned by TJRS.

        Args:
            basic_data_json: JSON returned by TJRS.

        Returns:
            Dictionary with the case data, or {} when no case is found.
        """

        data_dict = json.loads(basic_data_json)

        items = data_dict.get("data") or []

        # No case found
        if not items:
            return {}

        basic = items[0]

        parties = basic.get("partes", {}).get("parte", [])

        parties_list = [
            {
                "descricaoTipo": p.get("descricaoTipo"),
                "nome": p.get("nome"),
            }
            for p in parties
        ]

        linked_processes = [
            {
                "numeroProcesso": linked.get("numeroCNJ"),
                "numeroFormatado": linked.get("numeroCNJFormatado"),
                "classe": linked.get("classeCNJ"),
                "assunto": linked.get("assuntoCNJ"),
                "comarca": linked.get("codigoComarca"),
                "orgaoJulgador": linked.get("nomeOrgaoJulgador"),
                "ultimaMovimentacao": linked.get("dataUltimaMovimentacao"),
            }
            for linked in basic.get(
                "processosVinculados",
                [],
            )
        ]

        data = {
            "numeroProcesso": basic.get("numeroCNJFormatado"),
            "numeroProcessoCNJ": basic.get("numeroCNJ"),
            "classeCNJ": basic.get("classeCNJ"),
            "assuntoCNJ": basic.get("assuntoCNJ"),
            "nomeClasse": basic.get("nomeClasse"),
            "nomeNatureza": basic.get("nomeNatureza"),
            "comarca": (basic.get("comarca", {}).get("nome")),
            "codigoComarca": basic.get("codigoComarca"),
            "dataDistribuicao": basic.get("dataDistribuicao"),
            "dataPropositura": basic.get("dataPropositura"),
            "situacaoProcesso": basic.get("situacaoProcesso"),
            "segredoJustica": basic.get("segredoJustica"),
            "tipoProcesso": basic.get("tipoProcesso"),
            "orgaoJulgador": (basic.get("orgaoJulgador", {}).get("nome")),
            "partes": parties_list,
            "processosVinculados": (linked_processes),
        }

        return data

    def extract_movements(self, movements_json: str) -> list[dict[str]]:
        """Extracts the movements of the case.

        Args:
            movements_json (str): JSON with the movements returned by the site.

        Returns:
            list[dict]: Date and description of each movement.
        """
        movements_data = json.loads(movements_json)
        movements = movements_data.get("data") or []

        movements_list = [
            {
                "data": m.get("data"),
                "descricao": m.get("descricao"),
            }
            for m in movements
        ]

        return movements_list
