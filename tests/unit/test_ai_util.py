from langchain.messages import (
    AIMessage,
    HumanMessage,
)

from legal_ai.util import classify_question, get_user_npu


def test_extracts_npu_from_last_human_message():
    state = {
        "messages": [
            HumanMessage(
                content=(
                    "Consulte o processo "
                    "5001646-66.2026.8.21.0008 "
                    "e me diga a classe."
                )
            )
        ]
    }

    result = get_user_npu(state)

    assert result == "5001646-66.2026.8.21.0008"


def test_does_not_use_npu_from_ai_message():
    state = {
        "messages": [
            HumanMessage(content="Quais são as partes dele?"),
            AIMessage(content=("Talvez seja o processo " "5001646-66.2026.8.21.0008")),
        ]
    }

    result = get_user_npu(state)

    assert result is None


def test_considers_only_last_human_message():
    state = {
        "messages": [
            HumanMessage(content=("Consulte " "5001646-66.2026.8.21.0008")),
            AIMessage(content="Ok."),
            HumanMessage(content="E quais são as partes dele?"),
        ]
    }

    result = get_user_npu(state)

    assert result is None


def test_classify_question_class():
    result = classify_question("Qual é a classe do processo?")

    assert result == "classe"


def test_classify_question_parties():
    result = classify_question("Quais são as partes do processo?")

    assert result == "partes"


def test_classify_question_movements():
    result = classify_question("Quais foram as últimas movimentações?")

    assert result == "movimentos"


def test_classify_question_general():
    result = classify_question("Me explique esse processo.")

    assert result == "geral"
