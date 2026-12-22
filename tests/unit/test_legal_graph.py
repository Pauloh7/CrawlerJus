import pytest
from langchain.messages import (
    AIMessage,
    ToolMessage,
)
from langchain_core.runnables import RunnableLambda
from langgraph.checkpoint.memory import InMemorySaver

from legal_ai.graph import create_legal_graph

NPU = "5001646-66.2026.8.21.0008"
NPU_2 = "5001983-12.2013.8.21.0008"


class FakeSearchService:
    def __init__(self):
        self.calls = []

    async def search_npu(
        self,
        npu: str,
        force_refresh: bool = False,
    ):
        self.calls.append(npu)

        return {
            "numeroProcesso": npu,
            "classeCNJ": "CUMPRIMENTO DE SENTENÇA",
            "partes": [
                {
                    "descricaoTipo": "EXEQUENTE",
                    "nome": "UNIFERTIL",
                }
            ],
        }


class FakeModelWithTools:
    def __init__(self, responses):
        self.responses = iter(responses)

    def bind_tools(self, tools):
        async def fake_invoke(messages):
            return next(self.responses)

        return RunnableLambda(fake_invoke)


@pytest.mark.asyncio
async def test_legal_graph_runs_full_flow():
    service = FakeSearchService()

    model = FakeModelWithTools(
        responses=[
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "consultar_processo",
                        "args": {
                            "npu": NPU,
                        },
                        "id": "tool-1",
                        "type": "tool_call",
                    }
                ],
            ),
            AIMessage(content=("A classe do processo é " "CUMPRIMENTO DE SENTENÇA.")),
        ]
    )

    checkpointer = InMemorySaver()

    graph = create_legal_graph(
        service=service,
        checkpointer=checkpointer,
        model=model,
    )

    config = {"configurable": {"thread_id": "test-graph-1"}}

    result = await graph.ainvoke(
        {
            "messages": [
                {
                    "role": "user",
                    "content": (f"Consulte o processo {NPU} " "e me diga a classe."),
                }
            ]
        },
        config=config,
    )

    assert service.calls == [NPU]

    assert result["npu"] == NPU

    assert result["process_data"]["classeCNJ"] == "CUMPRIMENTO DE SENTENÇA"

    assert result["llm_calls"] == 2
    assert result["tool_calls_count"] == 1
    assert result["external_calls_count"] == 1
    assert result["cache_hits"] == 0

    tool_messages = [
        message
        for message in result["messages"]
        if isinstance(
            message,
            ToolMessage,
        )
    ]

    assert len(tool_messages) == 1

    assert result["messages"][-1].content == (
        "A classe do processo é " "CUMPRIMENTO DE SENTENÇA."
    )
    assert (
        result["active_skill"]
        == "consulta-processual"
    )

@pytest.mark.asyncio
async def test_legal_graph_ends_without_tool_call():
    service = FakeSearchService()

    model = FakeModelWithTools(
        responses=[
            AIMessage(
                content=(
                    "Conclusão para decisão significa "
                    "que o processo está com o juiz."
                )
            )
        ]
    )

    graph = create_legal_graph(
        service=service,
        checkpointer=InMemorySaver(),
        model=model,
    )

    result = await graph.ainvoke(
        {
            "messages": [
                {
                    "role": "user",
                    "content": ("O que significa conclusão " "para decisão?"),
                }
            ]
        },
        config={"configurable": {"thread_id": "test-without-tool"}},
    )

    assert service.calls == []

    assert result["llm_calls"] == 1

    assert result["messages"][-1].content == (
        "Conclusão para decisão significa " "que o processo está com o juiz."
    )

    assert result.get("tool_calls_count") is None
    assert result.get("external_calls_count") is None


@pytest.mark.asyncio
async def test_legal_graph_reuses_checkpoint_cache():
    service = FakeSearchService()

    model = FakeModelWithTools(
        responses=[
            # 1st run - the agent asks for the tool
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "consultar_processo",
                        "args": {
                            "npu": NPU,
                        },
                        "id": "tool-1",
                        "type": "tool_call",
                    }
                ],
            ),
            # 1st run - final answer
            AIMessage(content=("A classe é " "CUMPRIMENTO DE SENTENÇA.")),
            # 2nd run - the agent asks
            # for the same tool again
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "consultar_processo",
                        "args": {
                            "npu": NPU,
                        },
                        "id": "tool-2",
                        "type": "tool_call",
                    }
                ],
            ),
            # 2nd run - final answer
            AIMessage(content=("A parte exequente é UNIFERTIL.")),
        ]
    )

    checkpointer = InMemorySaver()

    graph = create_legal_graph(
        service=service,
        checkpointer=checkpointer,
        model=model,
    )

    config = {"configurable": {"thread_id": "test-cache-1"}}

    # -------------------------
    # FIRST RUN
    # -------------------------

    result1 = await graph.ainvoke(
        {
            "messages": [
                {
                    "role": "user",
                    "content": (f"Consulte o processo {NPU} " "e me diga a classe."),
                }
            ]
        },
        config=config,
    )

    # The court was queried
    assert service.calls == [NPU]

    assert result1["external_calls_count"] == 1
    assert result1["tool_calls_count"] == 1
    assert result1["cache_hits"] == 0

    # -------------------------
    # SECOND RUN
    # -------------------------

    result2 = await graph.ainvoke(
        {
            "messages": [
                {
                    "role": "user",
                    "content": ("E quais são as partes dele?"),
                }
            ]
        },
        config=config,
    )

    # IMPORTANT:
    # there must still be only ONE
    # call to FakeSearchService.
    assert service.calls == [NPU]

    # The model asked for the tool a second time
    assert result2["tool_calls_count"] == 2

    # But external calls stay at 1
    assert result2["external_calls_count"] == 1

    # The second access was served by the cache
    assert result2["cache_hits"] == 1

    # The NPU is still persisted
    assert result2["npu"] == NPU

    # The case data is still in the state too
    assert result2["process_data"]["classeCNJ"] == "CUMPRIMENTO DE SENTENÇA"

    # Final answer of the second run
    assert result2["messages"][-1].content == "A parte exequente é UNIFERTIL."


@pytest.mark.asyncio
async def test_legal_graph_switches_npu_in_same_thread():
    service = FakeSearchService()

    model = FakeModelWithTools(
        responses=[
            # First question:
            # queries the original NPU
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "consultar_processo",
                        "args": {
                            "npu": NPU,
                        },
                        "id": "tool-1",
                        "type": "tool_call",
                    }
                ],
            ),
            AIMessage(content="Primeiro processo consultado."),
            # Second question:
            # the user explicitly gives another NPU
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "consultar_processo",
                        "args": {
                            "npu": NPU_2,
                        },
                        "id": "tool-2",
                        "type": "tool_call",
                    }
                ],
            ),
            AIMessage(content="Segundo processo consultado."),
        ]
    )

    graph = create_legal_graph(
        service=service,
        checkpointer=InMemorySaver(),
        model=model,
    )

    config = {"configurable": {"thread_id": "test-npu-switch"}}

    # First query
    result1 = await graph.ainvoke(
        {
            "messages": [
                {
                    "role": "user",
                    "content": (f"Consulte o processo {NPU}."),
                }
            ]
        },
        config=config,
    )

    assert result1["npu"] == NPU
    assert service.calls == [NPU]

    # Second query, SAME THREAD,
    # but an explicitly different NPU.
    result2 = await graph.ainvoke(
        {
            "messages": [
                {
                    "role": "user",
                    "content": (f"Agora consulte o processo {NPU_2}."),
                }
            ]
        },
        config=config,
    )

    # The new NPU must replace the previous one.
    assert result2["npu"] == NPU_2

    # Since it is another case, the first one's
    # process_data must not be used as cache.
    assert service.calls == [
        NPU,
        NPU_2,
    ]

    assert result2["tool_calls_count"] == 2

    # Two external queries were needed:
    # one per case.
    assert result2["external_calls_count"] == 2

    # There was no cache hit.
    assert result2["cache_hits"] == 0

    assert result2["messages"][-1].content == "Segundo processo consultado."


@pytest.mark.asyncio
async def test_legal_graph_invalid_npu_does_not_call_service():
    service = FakeSearchService()

    invalid_npu = "123"

    model = FakeModelWithTools(
        responses=[
            # The model asks for the tool with an invalid NPU.
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "consultar_processo",
                        "args": {
                            "npu": invalid_npu,
                        },
                        "id": "tool-invalid",
                        "type": "tool_call",
                    }
                ],
            ),
            # After search_process returns
            # an error ToolMessage, the agent answers.
            AIMessage(content=("O número do processo informado " "é inválido.")),
        ]
    )

    graph = create_legal_graph(
        service=service,
        checkpointer=InMemorySaver(),
        model=model,
    )

    result = await graph.ainvoke(
        {
            "messages": [
                {
                    "role": "user",
                    "content": ("Consulte o processo 123."),
                }
            ]
        },
        config={"configurable": {"thread_id": "test-invalid-npu"}},
    )

    # SearchService must never be called.
    assert service.calls == []

    assert result["error_type"] == "INVALID_NPU"

    assert result["error"] == "Invalid NPU: 123"

    # The model asked for the tool.
    assert result["tool_calls_count"] == 1

    # But there was no external call.
    assert (
        result.get(
            "external_calls_count",
            0,
        )
        == 0
    )

    assert (
        result.get(
            "cache_hits",
            0,
        )
        == 0
    )

    # The model was called twice:
    # 1. tool call
    # 2. answer after receiving the error
    assert result["llm_calls"] == 2

    assert result["messages"][-1].content == (
        "O número do processo informado " "é inválido."
    )
