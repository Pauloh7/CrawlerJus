from dataclasses import dataclass


@dataclass
class TJRSBaseError(Exception):
    """Base exception for known errors related to TJRS.

    Attributes:
        message (str): Description of the error.
        status_code (int): HTTP status associated with the error.
    """
    message: str = "TJRS error"
    status_code: int = 500

    def __str__(self) -> str:
        """Returns the readable message of the exception.

        Returns:
            str: Message set for the error.
        """
        return self.message


@dataclass
class TJRSUnauthorized(TJRSBaseError):
    """Authentication or authorization error when accessing TJRS."""
    message: str = "Not authorized by TJRS"
    status_code: int = 401


@dataclass
class TJRSRateLimit(TJRSBaseError):
    """Raised when TJRS limits the number of requests.

    Attributes:
        retry_after (int): Suggested time, in seconds, before a new attempt.
    """
    message: str = "Rate limited by TJRS"
    status_code: int = 429
    retry_after: int = 30


@dataclass
class TJRSNetworkError(TJRSBaseError):
    """Timeout or network error while querying TJRS."""

    message: str = "Network error while querying TJRS"
    status_code: int = 504


@dataclass
class TJRSUpstreamError(TJRSBaseError):
    """TJRS answered, but with a persistent error or an unexpected response."""

    message: str = "Failed to query TJRS"
    status_code: int = 502


@dataclass
class TJRSParseError(TJRSBaseError):
    """Error while parsing the response returned by TJRS."""

    message: str = "Failed to parse the TJRS response"
    status_code: int = 502


@dataclass
class ProcessNotFoundError(TJRSBaseError):
    """Case not found or without available data."""

    message: str = "Case not found"
    status_code: int = 404
