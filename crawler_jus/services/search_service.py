import asyncio
import logging
import time

from api.exceptions import (
    ProcessNotFoundError,
    TJRSNetworkError,
    TJRSParseError,
    TJRSRateLimit,
    TJRSUnauthorized,
    TJRSUpstreamError,
)
from api.request_context import request_id_context
from crawler_jus.cache import get_cache, set_cache
from crawler_jus.crawler import Crawler
from crawler_jus.util import (
    build_movements_url,
    build_process_url,
    extract_district_code,
    normalize_npu_to_20_digits,
)

logger = logging.getLogger(__name__)


class SearchService:
    """Orchestrates case searches on TJRS."""

    def __init__(
        self,
        crawler: Crawler,
    ):
        self.crawler = crawler

    async def search_npu(
        self,
        raw_npu: str,
        force_refresh: bool = False,
    ) -> dict:
        """Queries a case on TJRS, with cache and failure handling."""

        started_at = time.perf_counter()

        request_id = request_id_context.get()

        npu_digits20 = normalize_npu_to_20_digits(
            raw_npu
        )

        district_code = extract_district_code(npu_digits20)

        cache_key = (
            f"tjrs:{district_code}:{npu_digits20}"
        )

        logger.info(
            "process_search_started",
            extra={
                "request_id": request_id,
                "npu": npu_digits20,
                "district_code": district_code,
                "force_refresh": force_refresh,
            },
        )

        # --------------------------------------------------
        # CACHE
        # --------------------------------------------------

        if not force_refresh:
            cache_started_at = time.perf_counter()

            try:
                cached = await get_cache(cache_key)

                cache_duration_ms = (
                    time.perf_counter()
                    - cache_started_at
                ) * 1000

                if cached:
                    logger.info(
                        "process_cache_hit",
                        extra={
                            "request_id": request_id,
                            "npu": npu_digits20,
                            "cache_key": cache_key,
                            "duration_ms": round(
                                cache_duration_ms,
                                2,
                            ),
                        },
                    )

                    total_duration_ms = (
                        time.perf_counter()
                        - started_at
                    ) * 1000

                    logger.info(
                        "process_search_completed",
                        extra={
                            "request_id": request_id,
                            "npu": npu_digits20,
                            "source": "cache",
                            "duration_ms": round(
                                total_duration_ms,
                                2,
                            ),
                        },
                    )

                    return cached

                logger.info(
                    "process_cache_miss",
                    extra={
                        "request_id": request_id,
                        "npu": npu_digits20,
                        "cache_key": cache_key,
                        "duration_ms": round(
                            cache_duration_ms,
                            2,
                        ),
                    },
                )

            except Exception:
                logger.exception(
                    "process_cache_read_failed",
                    extra={
                        "request_id": request_id,
                        "cache_key": cache_key,
                        "npu": npu_digits20,
                    },
                )

        else:
            logger.info(
                "process_cache_bypassed",
                extra={
                    "request_id": request_id,
                    "npu": npu_digits20,
                },
            )

        # --------------------------------------------------
        # URLs
        # --------------------------------------------------

        process_url = build_process_url(
            npu_digits20,
            district_code,
        )

        movements_url = build_movements_url(
            npu_digits20,
            district_code,
        )

        # --------------------------------------------------
        # TJRS
        # --------------------------------------------------

        upstream_started_at = time.perf_counter()

        logger.info(
            "tjrs_requests_started",
            extra={
                "request_id": request_id,
                "npu": npu_digits20,
            },
        )

        basic_data_response, movements_response = (
            await asyncio.gather(
                self.crawler.request_page(
                    process_url
                ),
                self.crawler.request_page(
                    movements_url
                ),
                return_exceptions=True,
            )
        )

        upstream_duration_ms = (
            time.perf_counter()
            - upstream_started_at
        ) * 1000

        logger.info(
            "tjrs_requests_completed",
            extra={
                "request_id": request_id,
                "npu": npu_digits20,
                "duration_ms": round(
                    upstream_duration_ms,
                    2,
                ),
            },
        )

        # --------------------------------------------------
        # UPSTREAM ERRORS
        # --------------------------------------------------

        if isinstance(
            basic_data_response,
            ProcessNotFoundError,
        ):
            logger.warning(
                "process_not_found",
                extra={
                    "request_id": request_id,
                    "npu": npu_digits20,
                },
            )

            raise basic_data_response

        if isinstance(
            movements_response,
            ProcessNotFoundError,
        ) and not isinstance(
            basic_data_response,
            Exception,
        ):
            # The case exists, so this is a contradiction, not an answer.
            raise TJRSUpstreamError(
                "TJRS found the case but "
                "not its movements."
            )

        for response in (
            basic_data_response,
            movements_response,
        ):
            if isinstance(
                response,
                (
                    TJRSUnauthorized,
                    TJRSRateLimit,
                    TJRSUpstreamError,
                    TJRSNetworkError,
                ),
            ):
                logger.warning(
                    "tjrs_known_error",
                    extra={
                        "request_id": request_id,
                        "npu": npu_digits20,
                        "error_type": (
                            type(response).__name__
                        ),
                    },
                )

                raise response

            if isinstance(
                response,
                Exception,
            ):
                logger.exception(
                    "tjrs_unexpected_error",
                    extra={
                        "request_id": request_id,
                        "npu": npu_digits20,
                        "error_type": (
                            type(response).__name__
                        ),
                    },
                    exc_info=(
                        type(response),
                        response,
                        response.__traceback__,
                    ),
                )

                raise TJRSUpstreamError(
                    "Unexpected error while "
                    "querying TJRS: "
                    f"{type(response).__name__}"
                ) from response

        # --------------------------------------------------
        # PARSING
        # --------------------------------------------------

        parse_started_at = time.perf_counter()

        try:
            basic_data = (
                self.crawler
                .extract_basic_data_and_parties(
                    basic_data_response
                )
            )

            movements = (
                self.crawler.extract_movements(
                    movements_response
                )
            )

        except Exception as exc:
            logger.exception(
                "tjrs_parse_failed",
                extra={
                    "request_id": request_id,
                    "npu": npu_digits20,
                    "error_type": (
                        type(exc).__name__
                    ),
                },
            )

            raise TJRSParseError(
                "Failed to process the "
                "TJRS response: "
                f"{type(exc).__name__}"
            ) from exc

        parse_duration_ms = (
            time.perf_counter()
            - parse_started_at
        ) * 1000

        logger.info(
            "tjrs_parse_completed",
            extra={
                "request_id": request_id,
                "npu": npu_digits20,
                "duration_ms": round(
                    parse_duration_ms,
                    2,
                ),
                "movements_count": len(
                    movements
                ),
            },
        )

        # --------------------------------------------------
        # CASE NOT FOUND
        # --------------------------------------------------

        if not basic_data:
            logger.warning(
                "process_not_found",
                extra={
                    "request_id": request_id,
                    "npu": npu_digits20,
                },
            )

            raise ProcessNotFoundError(
                "TJRS returned no data for "
                "the given case."
            )

        # --------------------------------------------------
        # RESULT
        # --------------------------------------------------

        results = {
            **basic_data,
            "movimentos": movements,
        }

        # --------------------------------------------------
        # CACHE WRITE
        # --------------------------------------------------

        try:
            await set_cache(
                cache_key,
                results,
            )

            logger.info(
                "process_cache_written",
                extra={
                    "request_id": request_id,
                    "npu": npu_digits20,
                    "cache_key": cache_key,
                },
            )

        except Exception:
            logger.exception(
                "process_cache_write_failed",
                extra={
                    "request_id": request_id,
                    "cache_key": cache_key,
                    "npu": npu_digits20,
                },
            )

        # --------------------------------------------------
        # FINAL
        # --------------------------------------------------

        total_duration_ms = (
            time.perf_counter()
            - started_at
        ) * 1000

        logger.info(
            "process_search_completed",
            extra={
                "request_id": request_id,
                "npu": npu_digits20,
                "source": "tjrs",
                "duration_ms": round(
                    total_duration_ms,
                    2,
                ),
            },
        )

        return results