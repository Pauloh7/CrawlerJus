NPU = "5001646-66.2026.8.21.0008"


EVAL_CASES = [
    {
        "id": "case_class",
        "question": (
            f"Consulte o processo {NPU} "
            "e me diga qual é a classe."
        ),
        "expected_npu": NPU,
        "answer_contains": [
            "CUMPRIMENTO DE SENTENÇA",
        ],
        "max_external_calls": 1,
        "expected_tool_calls": 1,
    },
    {
        "id": "conceptual_question",
        "question": (
            "O que significa conclusão para decisão?"
        ),
        "expected_npu": None,
        "answer_contains": [],
        "max_external_calls": 0,
        "expected_tool_calls": 0,
    },
    {
        "id": "no_context_does_not_invent_npu",
        "question": (
            "Quais são as partes dele?"
        ),
        "expected_npu": None,
        "answer_contains": [],
        "max_external_calls": 0,
        "expected_tool_calls": 0,
    },
    {
        "id": "invalid_npu",
        "question": (
            "Consulte o processo 123 "
            "e me diga qual é a classe."
        ),
        "expected_npu": None,
        "answer_contains": [
            "INVÁLIDO",
        ],
        "max_external_calls": 0,
        "expected_tool_calls": 1,
    },
    {
        "id": "case_movements",
        "question": (
            f"Consulte o processo {NPU} "
            "e me diga as últimas movimentações."
        ),
        "expected_npu": NPU,
        "answer_contains": [],
        "max_external_calls": 1,
        "expected_tool_calls": 1,
    },
    {
        "id": "case_summary",
        "question": (
            f"Consulte o processo {NPU} "
            "e me dê um resumo geral."
        ),
        "expected_npu": NPU,
        "answer_contains": [
            "CUMPRIMENTO DE SENTENÇA",
        ],
        "max_external_calls": 1,
        "expected_tool_calls": 1,
    },
]