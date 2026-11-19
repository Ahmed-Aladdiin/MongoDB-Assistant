"""
LangGraph graph construction and compiled chatbot instance.
"""
from __future__ import annotations

import sqlite3

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph

from chatbot.nodes import (
    chat_agent,
    db_init,
    execute_mongodb,
    generate_explanation,
    hitl_approval,
    query_reviewer,
)
from chatbot.routing import (
    route_after_approval,
    route_after_chat,
    route_after_reviewer,
)
from chatbot.state import GraphState
from config.settings import DB_PATH


# ---------------------------------------------------------------------------
# Checkpointer
# ---------------------------------------------------------------------------

_connection = sqlite3.connect(DB_PATH, check_same_thread=False)
checkpointer = SqliteSaver(_connection)


# ---------------------------------------------------------------------------
# Graph definition
# ---------------------------------------------------------------------------

def build_graph():
    g = StateGraph(GraphState)

    # Nodes
    g.add_node("db_init", db_init)
    g.add_node("chat_agent", chat_agent)
    g.add_node("query_reviewer", query_reviewer)
    g.add_node("generate_explanation", generate_explanation)
    g.add_node("hitl_approval", hitl_approval)
    g.add_node("execute_mongodb", execute_mongodb)

    # Edges
    g.add_edge(START, "db_init")
    g.add_edge("db_init", "chat_agent")

    # After chat agent
    g.add_conditional_edges(
        "chat_agent",
        route_after_chat,
        {"query_reviewer": "query_reviewer", "END": END},
    )

    # After reviewer
    g.add_conditional_edges(
        "query_reviewer",
        route_after_reviewer,
        {
            "chat_agent": "chat_agent",
            "execute_mongodb": "execute_mongodb",
            "generate_explanation": "generate_explanation",
        },
    )

    # Write path: explanation → approval → execute or back to chat
    g.add_edge("generate_explanation", "hitl_approval")
    g.add_conditional_edges(
        "hitl_approval",
        route_after_approval,
        {"execute_mongodb": "execute_mongodb", "chat_agent": "chat_agent"},
    )

    # After execution → chat agent (may need another operation or final response)
    g.add_edge("execute_mongodb", "chat_agent")

    return g.compile(checkpointer=checkpointer, interrupt_before=[])


# Compiled graph – import this everywhere
chatbot = build_graph()


def get_thread_ids() -> list[str]:
    """Return all thread IDs stored in the checkpoint database."""
    try:
        cursor = _connection.execute(
            "SELECT DISTINCT thread_id FROM checkpoints"
        )
        return [row[0] for row in cursor.fetchall()]
    except Exception:
        return []
