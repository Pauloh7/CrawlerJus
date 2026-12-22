import os

from langchain_ollama import ChatOllama
from langgraph.graph import (
    START,
    StateGraph,
)

from crawler_jus.services.search_service import (
    SearchService,
)
from legal_ai.nodes import (
    call_model,
    prepare_context,
    search_process,
    select_skill,
    should_continue,
)
from legal_ai.state import AgentState
from legal_ai.tools import create_process_tools


async def prepare_context_node(
    state: AgentState,
):
    """Adapts prepare_context to the node signature expected by LangGraph.

    Args:
        state (AgentState): Current graph state.

    Returns:
        dict: Update produced by the context preparation node.
    """
    return await prepare_context(state)


def create_legal_graph(
    service: SearchService,
    checkpointer,
    model=None,
):
    """Creates and compiles the LangGraph workflow of the legal assistant.

    Sets up the model, tools, nodes, conditional routing and the persistence checkpoint.

    Args:
        service (SearchService): Service used by the case tools.
        checkpointer: Checkpoint implementation that persists the state per thread.
        model: Optional model injected into the graph. Uses ChatOllama with Qwen when omitted.

    Returns:
        Compiled LangGraph graph, ready to run.
    """
    tools = create_process_tools(service)

    tools_by_name = {tool.name: tool for tool in tools}
    if model is None:
        model = ChatOllama(
            model="qwen3:8b",
            temperature=0,
            base_url=os.getenv(
                "OLLAMA_BASE_URL",
                "http://localhost:11434",
            ),
        )

    model_with_tools = model.bind_tools(tools)


    async def select_skill_node(
        state: AgentState,
    ):
        return await select_skill(state)

    
    async def agent_node(
        state: AgentState,
    ):
        """Adapts the model call to the LangGraph node signature.

        Args:
            state (AgentState): Current graph state.

        Returns:
            dict: Update produced by the model call.
        """
        return await call_model(
            state,
            model_with_tools,
        )

    async def search_process_node(
        state: AgentState,
    ):
        """Adapts search_process to the LangGraph node signature.

        Args:
            state (AgentState): Current graph state.

        Returns:
            dict: Update produced by the search tool.
        """
        return await search_process(
            state,
            tools_by_name,
        )

    graph_builder = StateGraph(AgentState)

    graph_builder.add_node(
        "prepare_context",
        prepare_context_node,
    )

    graph_builder.add_node(
        "select_skill",
        select_skill_node,
    )

    graph_builder.add_node(
        "agent",
        agent_node,
    )

    graph_builder.add_node(
        "search_process",
        search_process_node,
    )

    graph_builder.add_edge(
        START,
        "select_skill",
    )

    graph_builder.add_edge(
        "select_skill",
        "prepare_context",
    )

    graph_builder.add_conditional_edges(
        "agent",
        should_continue,
    )

    graph_builder.add_edge(
        "search_process",
        "prepare_context",
    )

    graph_builder.add_edge(
        "prepare_context",
        "agent",
    )

    return graph_builder.compile(checkpointer=checkpointer)
