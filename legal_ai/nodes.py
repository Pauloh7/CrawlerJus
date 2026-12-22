import logging
import time
from typing import Literal

from langchain.messages import ToolMessage
from langgraph.graph import END

from api.exceptions import TJRSBaseError
from api.request_context import request_id_context
from crawler_jus.util import is_valid_npu
from legal_ai.skill_loader import load_skill
from legal_ai.skill_selector import (
    select_skill_name,
)
from legal_ai.state import AgentState
from legal_ai.util import (
    classify_question,
    get_last_user_question,
    get_user_npu,
    select_npu,
)

logger = logging.getLogger(__name__)


# The prompts, skills and tool messages stay in Portuguese: users ask, and the agent
# answers, in Portuguese.
SYSTEM_PROMPT = """
Você é um assistente especializado em processos judiciais brasileiros.

Quando o usuário fornecer um número de processo e solicitar
informações concretas sobre esse processo, use a ferramenta
consultar_processo.

IMPORTANTE:
- Não tente validar, corrigir ou deduzir o formato do NPU por conta própria.
- A validação do NPU é responsabilidade da aplicação.
- Se o usuário fornecer um número de processo, passe esse número
  para a ferramenta consultar_processo.
- Nunca invente números de processo.
- Nunca substitua o número fornecido pelo usuário por outro número.

Se uma ferramenta retornar que o NPU é inválido, informe
ao usuário que o número fornecido é inválido.

Se uma ferramenta retornar erro, não invente uma resposta.
Informe claramente que a consulta não pôde ser concluída.

Nunca invente informações processuais.

Responda usando apenas os dados disponíveis na conversa
ou retornados pelas ferramentas.
"""

async def select_skill(
    state: AgentState,
):
    question = (
        get_last_user_question(state)
        or ""
    )

    skill_name = select_skill_name(
        question
    )

    skill = load_skill(
        skill_name
    )

    logger.info(
        "agent_skill_selected",
        extra={
            "request_id": (
                request_id_context.get()
            ),
            "skill": skill.name,
        },
    )

    return {
        "active_skill": skill.name,
        "skill_instructions": (
            skill.instructions
        ),
    }

def has_cached_process(
    state: AgentState,
    requested_npu: str,
) -> bool:
    """Checks whether the state already has the data of the requested NPU.

    Args:
        state (AgentState): Current agent state.
        requested_npu (str): NPU selected for the search.

    Returns:
        bool: True when the NPU matches the state and process_data is filled.
    """
    return state.get("npu") == requested_npu and state.get("process_data") is not None


async def search_process(
    state: AgentState,
    tools_by_name: dict,
):
    """Runs or reuses the case search requested by the agent.

    Selects the NPU by order of trust, validates the tool and the case number,
    reuses the state's data when available and keeps the counters of tool calls,
    cache hits and external calls.

    Args:
        state (AgentState): Current agent state.
        tools_by_name (dict): Available tools, by name.

    Returns:
        dict: Partial state update with the ToolMessage, case data, counters
        and errors.
    """
    request_id = request_id_context.get()
    started_at = time.perf_counter()

    last_message = state["messages"][-1]
    tool_call = last_message.tool_calls[0]

    tool_name = tool_call["name"]
    tool_args = tool_call["args"]
    tool_call_id = tool_call["id"]

    tool_calls_count = state.get(
        "tool_calls_count",
        0,
    ) + 1

    current_external_calls = state.get(
        "external_calls_count",
        0,
    )

    current_cache_hits = state.get(
        "cache_hits",
        0,
    )

    llm_npu = tool_args.get("npu")
    user_npu = get_user_npu(state)
    state_npu = state.get("npu")

    requested_npu = select_npu(
        user_npu=user_npu,
        state_npu=state_npu,
        llm_npu=llm_npu,
    )

    logger.info(
        "agent_tool_started",
        extra={
            "request_id": request_id,
            "tool": tool_name,
            "npu": requested_npu,
            "tool_call_number": tool_calls_count,
        },
    )

    tool = tools_by_name.get(tool_name)

    if tool is None:
        logger.warning(
            "agent_unknown_tool",
            extra={
                "request_id": request_id,
                "tool": tool_name,
                "tool_call_number": tool_calls_count,
            },
        )

        return {
            "messages": [
                ToolMessage(
                    content=(
                        f"A ferramenta '{tool_name}' "
                        "não está disponível."
                    ),
                    tool_call_id=tool_call_id,
                    name=tool_name,
                )
            ],
            "tool_calls_count": tool_calls_count,
            "error": f"Unknown tool: {tool_name}",
            "error_type": "UNKNOWN_TOOL",
        }

    if not requested_npu:
        logger.warning(
            "agent_missing_npu",
            extra={
                "request_id": request_id,
                "tool": tool_name,
                "tool_call_number": tool_calls_count,
            },
        )

        return {
            "messages": [
                ToolMessage(
                    content=(
                        "Nenhum número de processo foi informado."
                    ),
                    tool_call_id=tool_call_id,
                    name=tool_name,
                )
            ],
            "tool_calls_count": tool_calls_count,
            "error": "NPU not provided",
            "error_type": "MISSING_NPU",
        }

    if not is_valid_npu(requested_npu):
        logger.warning(
            "agent_invalid_npu",
            extra={
                "request_id": request_id,
                "tool": tool_name,
                "npu": requested_npu,
                "tool_call_number": tool_calls_count,
            },
        )

        return {
            "messages": [
                ToolMessage(
                    content=f"NPU inválido: {requested_npu}",
                    tool_call_id=tool_call_id,
                    name=tool_name,
                )
            ],
            "tool_calls_count": tool_calls_count,
            "error": f"Invalid NPU: {requested_npu}",
            "error_type": "INVALID_NPU",
        }

    tool_args["npu"] = requested_npu

    if has_cached_process(
        state,
        requested_npu,
    ):
        result = state["process_data"]

        cache_hits = current_cache_hits + 1
        external_calls = current_external_calls
        source = "checkpoint"

        logger.info(
            "agent_tool_cache_hit",
            extra={
                "request_id": request_id,
                "tool": tool_name,
                "npu": requested_npu,
                "cache_hits": cache_hits,
            },
        )

    else:
        external_calls = current_external_calls + 1
        cache_hits = current_cache_hits
        source = "external"

        logger.info(
            "agent_tool_external_call",
            extra={
                "request_id": request_id,
                "tool": tool_name,
                "npu": requested_npu,
                "external_calls": external_calls,
            },
        )

        try:
            result = await tool.ainvoke(
                tool_args
            )

        except TJRSBaseError as exc:
            duration_ms = (
                time.perf_counter() - started_at
            ) * 1000

            logger.warning(
                "agent_tool_failed",
                extra={
                    "request_id": request_id,
                    "tool": tool_name,
                    "npu": requested_npu,
                    "error_type": type(exc).__name__,
                    "duration_ms": round(
                        duration_ms,
                        2,
                    ),
                },
            )

            return {
                "messages": [
                    ToolMessage(
                        content=(
                            "Não foi possível consultar "
                            "o processo no TJRS."
                        ),
                        tool_call_id=tool_call_id,
                        name=tool_name,
                    )
                ],
                "tool_calls_count": tool_calls_count,
                "external_calls_count": external_calls,
                "cache_hits": cache_hits,
                "error": str(exc),
                "error_type": type(exc).__name__,
            }

    duration_ms = (
        time.perf_counter() - started_at
    ) * 1000

    logger.info(
        "agent_tool_completed",
        extra={
            "request_id": request_id,
            "tool": tool_name,
            "npu": requested_npu,
            "source": source,
            "duration_ms": round(
                duration_ms,
                2,
            ),
            "tool_calls": tool_calls_count,
            "external_calls": external_calls,
            "cache_hits": cache_hits,
        },
    )

    return {
        "messages": [
            ToolMessage(
                content=(
                    "Consulta realizada com sucesso. "
                    "Os dados foram armazenados no estado."
                ),
                tool_call_id=tool_call_id,
                name=tool_name,
            )
        ],
        "npu": requested_npu,
        "process_data": result,
        "tool_calls_count": tool_calls_count,
        "external_calls_count": external_calls,
        "cache_hits": cache_hits,
        "error": None,
        "error_type": None,
    }

async def call_model(
    state: AgentState,
    model_with_tools,
):
    """Calls the model with the system prompt, the reduced context and the history.

    Args:
        state (AgentState): Current agent state.
        model_with_tools: Model configured with the available tools.

    Returns:
        dict: State update with the model's response and the LLM call counter.
    """
    request_id = request_id_context.get()
    started_at = time.perf_counter()

    current_llm_calls = state.get("llm_calls", 0)

    logger.info(
        "llm_call_started",
        extra={
            "request_id": request_id,
            "llm_call_number": current_llm_calls + 1,
        },
    )

    messages = [
        {
            "role": "system",
            "content": SYSTEM_PROMPT,
        }
    ]

    skill_instructions = state.get(
        "skill_instructions"
    )

    if skill_instructions:
        messages.append(
            {
                "role": "system",
                "content": (
                    "Instruções da skill ativa "
                    f"'{state.get('active_skill')}':\n\n"
                    f"{skill_instructions}"
                ),
            }
        )

    context_data = state.get("context_data")

    if context_data:
        messages.append(
            {
                "role": "system",
                "content": (
                    "Dados processuais disponíveis para "
                    "responder à pergunta atual:\n"
                    f"{context_data}"
                ),
            }
        )

    messages.extend(state["messages"])

    try:
        response = await model_with_tools.ainvoke(
            messages
        )
    except Exception as exc:
        duration_ms = (
            time.perf_counter() - started_at
        ) * 1000

        logger.exception(
            "llm_call_failed",
            extra={
                "request_id": request_id,
                "llm_call_number": current_llm_calls + 1,
                "duration_ms": round(
                    duration_ms,
                    2,
                ),
                "error_type": type(exc).__name__,
            },
        )

        raise

    duration_ms = (
        time.perf_counter() - started_at
    ) * 1000

    logger.info(
        "llm_call_completed",
        extra={
            "request_id": request_id,
            "llm_call_number": current_llm_calls + 1,
            "duration_ms": round(
                duration_ms,
                2,
            ),
            "has_tool_calls": bool(
                getattr(
                    response,
                    "tool_calls",
                    None,
                )
            ),
        },
    )

    return {
        "messages": [response],
        "llm_calls": current_llm_calls + 1,
    }


def should_continue(
    state: AgentState,
) -> Literal[
    "search_process",
    "__end__",
]:
    """Chooses the next step of the graph after a model response.

    Args:
        state (AgentState): Current agent state.

    Returns:
        Literal: The search_process node when there is a tool call, or END when
        the response is final.
    """
    last_message = state["messages"][-1]

    if last_message.tool_calls:
        return "search_process"

    return END


async def prepare_context(
    state: AgentState,
):
    """Prepares only the case data that is relevant to the current question.

    Keeps the full process_data in the state and creates a reduced context_data
    according to the type of question, so the model gets no unnecessary data.

    Args:
        state (AgentState): Current agent state, with process_data and messages.

    Returns:
        dict: Type of question and the case context prepared for the model.
    """
    process_data = state.get("process_data")

    if not process_data:
        return {
            "context_data": None,
            "question_type": None,
        }

    question = get_last_user_question(state)

    question_type = classify_question(question or "")

    context_data = {"numeroProcesso": process_data.get("numeroProcesso")}

    if question_type == "classe":
        context_data.update(
            {
                "classeCNJ": process_data.get("classeCNJ"),
                "assuntoCNJ": process_data.get("assuntoCNJ"),
                "nomeClasse": process_data.get("nomeClasse"),
                "nomeNatureza": process_data.get("nomeNatureza"),
            }
        )

    elif question_type == "partes":
        context_data["partes"] = process_data.get(
            "partes",
            [],
        )

    elif question_type == "movimentos":
        movements = process_data.get(
            "movimentos",
            [],
        )

        context_data["movimentos"] = movements[:5]

    else:
        context_data = process_data

    return {
        "context_data": context_data,
        "question_type": question_type,
    }
