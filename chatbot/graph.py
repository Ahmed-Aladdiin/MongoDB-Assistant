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
    response_generator,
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
    g.add_node("response_generator", response_generator)

    # Edges
    g.add_edge(START, "db_init")
    g.add_edge("db_init", "chat_agent")

    # After chat agent: either query the DB or generate a final answer
    g.add_conditional_edges(
        "chat_agent",
        route_after_chat,
        {"query_reviewer": "query_reviewer", "response_generator": "response_generator"},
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

    # After execution → back to chat_agent so it can decide whether more
    # queries are needed or we have enough data to answer the user.
    g.add_edge("execute_mongodb", "chat_agent")

    # response_generator always ends the turn
    g.add_edge("response_generator", END)

    return g.compile(checkpointer=checkpointer, interrupt_before=[])


# Compiled graph – import this everywhere
chatbot = build_graph()


def get_thread_ids() -> list[str]:
    """Return thread IDs sorted by most-recently updated (descending)."""
    try:
        cursor = _connection.execute(
            """
            SELECT thread_id, MAX(checkpoint_id) as last_id
            FROM checkpoints
            GROUP BY thread_id
            ORDER BY last_id DESC
            """
        )
        return [row[0] for row in cursor.fetchall()]
    except Exception:
        return []
