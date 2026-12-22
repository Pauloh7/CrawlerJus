import re

from langchain.messages import HumanMessage

from legal_ai.state import AgentState

NPU_IN_TEXT_PATTERN = re.compile(r"\b\d{1,7}-\d{2}\.\d{4}\.\d\.\d{2}\.\d{4}\b")


def get_user_npu(
    state: AgentState,
) -> str | None:
    """Extracts an NPU explicitly given in the most recent human message.

    Args:
        state (AgentState): Current agent state, with the message history.

    Returns:
        str | None: NPU found in the last human message, or None.
    """
    for message in reversed(state["messages"]):
        if not isinstance(message, HumanMessage):
            continue

        match = NPU_IN_TEXT_PATTERN.search(str(message.content))

        if match:
            return match.group(0)

        # Stop at the most recent human message.
        break

    return None


def select_npu(
    user_npu: str | None,
    state_npu: str | None,
    llm_npu: str | None,
) -> str | None:
    """Selects the NPU by the agent's order of trust.

    Priority: the NPU given by the user, then the one persisted in the state and,
    last, the one suggested by the LLM.

    Args:
        user_npu (str | None): NPU extracted from the user's message.
        state_npu (str | None): NPU stored in the conversation state.
        llm_npu (str | None): NPU sent by the model in the tool call.

    Returns:
        str | None: NPU selected for the search.
    """
    if user_npu:
        return user_npu

    if state_npu:
        return state_npu

    return llm_npu


def classify_question(question: str) -> str:
    """Classifies the question to define which case context it needs.

    Args:
        question (str): Current question from the user.

    Returns:
        str: Type of question: classe (class), partes (parties), movimentos
        (movements) or geral (general).
    """
    text = question.lower()

    if any(
        term in text
        for term in (
            "classe",
            "classificação",
            "tipo do processo",
        )
    ):
        return "classe"

    if any(
        term in text
        for term in (
            "parte",
            "partes",
            "exequente",
            "executado",
            "autor",
            "réu",
        )
    ):
        return "partes"

    if any(
        term in text
        for term in (
            "movimentação",
            "movimentações",
            "andamento",
            "andamentos",
            "última movimentação",
            "últimas movimentações",
        )
    ):
        return "movimentos"

    return "geral"


def get_last_user_question(
    state: AgentState,
) -> str | None:
    """Returns the content of the most recent human message.

    Args:
        state (AgentState): Current agent state.

    Returns:
        str | None: Last human question, or None when there is no user message.
    """
    for message in reversed(state["messages"]):
        if isinstance(
            message,
            HumanMessage,
        ):
            return str(message.content)

    return None
