import logging

from pydantic import BaseModel, field_validator

from crawler_jus.util import (
    calculate_check_digits,
    format_cnj,
    normalize_npu_to_20_digits,
)

logger = logging.getLogger(__name__)


class SearchInput(BaseModel):
    """Input schema of the case search.

    Attributes:
        npu (str): Case number in the CNJ format, normalized and validated before use.
    """
    npu: str

    @field_validator("npu", mode="before")
    @classmethod
    def normalize_and_validate_npu(cls, npu):
        """Normalizes and validates the NPU received by the API.

        Args:
            npu: Case number given by the client.

        Returns:
            str: NPU in the CNJ format.

        Raises:
            ValueError: When the value is not a string or its check digits are invalid.
        """
        if not isinstance(npu, str):
            raise ValueError("NPU must be a string")

        digits20 = normalize_npu_to_20_digits(npu)  # with or without punctuation

        expected_check_digits = calculate_check_digits(digits20)
        given_check_digits = digits20[7:9]

        if given_check_digits != expected_check_digits:
            logger.warning(
                f"Invalid NPU check digits. Expected: {expected_check_digits}"
            )
            raise ValueError("The number is not a valid CNJ case number (NPU)")

        return format_cnj(digits20)


class AskIAInput(BaseModel):
    """Input schema of the endpoint for questions to the legal agent.

    Attributes:
        thread_id (str): Conversation identifier used by the checkpoint.
        question (str): Question sent by the user.
    """
    thread_id: str
    question: str


class AskIAResponse(BaseModel):
    """Response schema of the legal agent endpoint.

    Includes the text answer, thread identifier, current NPU, execution counters
    and error information, when there is any.
    """
    answer: str
    thread_id: str

    npu: str | None = None
    llm_calls: int | None = None
    tool_calls: int | None = None
    external_calls: int | None = None
    cache_hits: int | None = None

    error: str | None = None
    error_type: str | None = None
