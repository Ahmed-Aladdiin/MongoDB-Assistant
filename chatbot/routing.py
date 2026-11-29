"""
Conditional edge routing for the LangGraph workflow.
"""
from __future__ import annotations

from chatbot.state import ApprovalStatus, GraphState
from config.settings import MAX_DB_OPS_PER_TURN


def route_after_chat(state: GraphState) -> str:
    """
    After the Chat Agent (planner) runs, decide whether to:
    - query_reviewer      (LLM proposed a database operation)
    - response_generator  (no operation needed — generate the final answer)
    """
    op = state.get("operation")
    ops_count = state.get("db_ops_this_turn") or 0

    if op and ops_count < MAX_DB_OPS_PER_TURN:
        return "query_reviewer"

    # Safety cap reached or no operation — always go to response_generator
    return "response_generator"


def route_after_reviewer(state: GraphState) -> str:
    """
    After the Query Reviewer, decide whether to:
    - chat_agent          (invalid operation – send error back to agent)
    - execute_mongodb     (read operation – no approval needed)
    - generate_explanation (write operation – needs approval)
    """
    error = state.get("error")
    approval = state.get("approval_status")

    if error:
        return "chat_agent"

    if approval == ApprovalStatus.NOT_REQUIRED:
        return "execute_mongodb"

    # Write operation
    return "generate_explanation"


def route_after_approval(state: GraphState) -> str:
    """
    After HITL approval node, decide whether to:
    - execute_mongodb  (approved)
    - chat_agent       (rejected)
    """
    status = state.get("approval_status")
    if status == ApprovalStatus.APPROVED:
        return "execute_mongodb"
    return "chat_agent"
