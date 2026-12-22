import logging

from fastapi import Request
from fastapi.responses import JSONResponse

from api.exceptions import TJRSBaseError
from api.request_context import request_id_context

logger = logging.getLogger(__name__)


async def tjrs_exception_handler(
    request: Request,
    exc: TJRSBaseError,
):
    """Converts known TJRS errors into standard HTTP responses.

    Args:
        request (Request): Request that caused the error.
        exc (TJRSBaseError): Known application exception.

    Returns:
        JSONResponse: Response with the status and details set by the exception.
    """
    request_id = request_id_context.get()

    logger.warning(
        "tjrs_error",
        extra={
            "request_id": request_id,
            "path": request.url.path,
            "error_type": type(exc).__name__,
            "status_code": exc.status_code,
        },
    )

    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": type(exc).__name__,
            "detail": str(exc),
            "request_id": request_id,
        },
    )


async def generic_exception_handler(
    request: Request,
    exc: Exception,
):
    """Handles unexpected exceptions without exposing internal details to the client.

    Args:
        request (Request): Request that caused the error.
        exc (Exception): Exception not handled by a specific handler.

    Returns:
        JSONResponse: HTTP 500 response with a generic message.
    """
    request_id = request_id_context.get()

    logger.exception(
        "unhandled_error",
        extra={
            "request_id": request_id,
            "path": request.url.path,
            "error_type": type(exc).__name__,
        },
    )

    return JSONResponse(
        status_code=500,
        content={
            "error": "INTERNAL_SERVER_ERROR",
            "detail": "Unexpected internal error",
            "request_id": request_id,
        },
    )
