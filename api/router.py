import logging
import os
import time
from contextlib import asynccontextmanager

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, Query
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

from api import schema
from api.enums import HealthStatus
from api.error_handlers import generic_exception_handler, tjrs_exception_handler
from api.exceptions import TJRSBaseError
from api.logging_config import configure_logging
from api.request_context import RequestContextMiddleware, request_id_context
from crawler_jus.crawler import Crawler
from crawler_jus.services.search_service import SearchService
from legal_ai.graph import create_legal_graph

load_dotenv()
configure_logging()

logger = logging.getLogger(__name__)

TJRS_URL = "https://www.tjrs.jus.br/novo/busca/?return=proc&client=wp_index#"


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Manages the resources shared during the API lifecycle.

    Creates the crawler, the SearchService, the PostgreSQL checkpointer and the
    legal graph, stores them in app.state and closes the crawler on shutdown.

    Args:
        app (FastAPI): FastAPI application instance.
    """
    crawler = Crawler()
    service = SearchService(crawler)
    db_url = os.getenv("LANGGRAPH_DB_URL")

    if not db_url:
        raise RuntimeError("LANGGRAPH_DB_URL is not set.")

    try:
        async with AsyncPostgresSaver.from_conn_string(db_url) as checkpointer:
            await checkpointer.setup()

            legal_graph = create_legal_graph(
                service,
                checkpointer,
            )

            app.state.crawler = crawler
            app.state.search_service = service
            app.state.legal_graph = legal_graph
            yield

    finally:
        await crawler.close()


app = FastAPI(lifespan=lifespan)

app.add_middleware(RequestContextMiddleware)

app.add_exception_handler(
    TJRSBaseError,
    tjrs_exception_handler,
)

app.add_exception_handler(
    Exception,
    generic_exception_handler,
)

@app.get("/status")
async def healthcheck():
    """Checks whether the API and the TJRS site are available.

    Returns:
        dict: Overall status, API status, court site status and the site's
        response time in milliseconds.
    """
    api_status = HealthStatus.OK
    site_status = HealthStatus.DOWN
    response_time_ms = None

    try:
        start = time.time()
        async with httpx.AsyncClient(timeout=5) as client:
            resp = await client.get(TJRS_URL)

        elapsed = (time.time() - start) * 1000
        response_time_ms = round(elapsed, 2)

        if resp.status_code < 500:
            site_status = HealthStatus.OK
    except Exception:
        site_status = HealthStatus.DOWN

    overall_status = (
        HealthStatus.OK if site_status == HealthStatus.OK else HealthStatus.DEGRADED
    )

    return {
        "status": overall_status,
        "api": api_status,
        "tribunal_site": site_status,
        "response_time_ms": response_time_ms,
    }


@app.post("/search_npu")
async def search_npu(
    payload: schema.SearchInput,
    force_refresh: bool = Query(False),
) -> dict:
    """Receives an NPU and queries the case data.

    Args:
        payload: Payload with the case number.
        force_refresh: If True, skips the Redis cache.

    Returns:
        Dictionary with the case data.
    """
    return await app.state.search_service.search_npu(
        payload.npu,
        force_refresh=force_refresh,
    )


@app.post(
    "/ask_ia",
    response_model=schema.AskIAResponse,
)
async def ask_ia(
    data: schema.AskIAInput,
):
    """Runs a question through the legal graph, keeping the thread's context.

    Args:
        data (schema.AskIAInput): Thread identifier and the user's question.

    Returns:
        dict: Agent answer, current NPU, execution counters and error data.
    """
    request_id = request_id_context.get()
    started_at = time.perf_counter()

    graph = app.state.legal_graph

    config = {
        "configurable": {
            "thread_id": data.thread_id,
        }
    }

    logger.info(
        "agent_request_started",
        extra={
            "request_id": request_id,
            "thread_id": data.thread_id,
        },
    )

    result = await graph.ainvoke(
        {
            "messages": [
                {
                    "role": "user",
                    "content": data.question,
                }
            ]
        },
        config=config,
    )

    answer = result["messages"][-1].content

    duration_ms = (
        time.perf_counter() - started_at
    ) * 1000

    logger.info(
        "agent_request_completed",
        extra={
            "request_id": request_id,
            "thread_id": data.thread_id,
            "npu": result.get("npu"),
            "duration_ms": round(duration_ms, 2),
            "llm_calls": result.get("llm_calls", 0),
            "tool_calls": result.get(
                "tool_calls_count",
                0,
            ),
            "external_calls": result.get(
                "external_calls_count",
                0,
            ),
            "cache_hits": result.get(
                "cache_hits",
                0,
            ),
            "error_type": result.get("error_type"),
        },
    )

    return {
        "answer": answer,
        "thread_id": data.thread_id,
        "npu": result.get("npu"),
        "llm_calls": result.get("llm_calls"),
        "tool_calls": result.get(
            "tool_calls_count"
        ),
        "external_calls": result.get(
            "external_calls_count"
        ),
        "cache_hits": result.get("cache_hits"),
        "error": result.get("error"),
        "error_type": result.get("error_type"),
    }