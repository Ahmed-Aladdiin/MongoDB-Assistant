"""
LangGraph nodes for the MongoDB Database Assistant.
"""
from __future__ import annotations

import json
import re
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from langgraph.types import interrupt

from chatbot.prompts import (
    CHAT_AGENT_SYSTEM,
    EXPLANATION_SYSTEM,
)
from chatbot.schemas import MongoOperation
from chatbot.state import ApprovalStatus, GraphState
from config.settings import (
    LLM_MODEL,
    OPENROUTER_API_KEY,
    OPENROUTER_BASE_URL,
    MAX_DB_OPS_PER_TURN,
)
from database.mongodb import get_database
from database.operations import execute_operation
from database.reviewer import review_operation
from database.schema_inference import build_database_context, format_context_for_prompt


# ---------------------------------------------------------------------------
# LLM factory
# ---------------------------------------------------------------------------

def _make_llm() -> ChatOpenAI:
    return ChatOpenAI(
        model=LLM_MODEL,
        base_url=OPENROUTER_BASE_URL,
        api_key=OPENROUTER_API_KEY,
        temperature=0,
    )


# ---------------------------------------------------------------------------
# Helper: parse a mongo_operation block from LLM text
# ---------------------------------------------------------------------------

_MONGO_FENCE_RE = re.compile(
    r"```mongo_operation\s*\n(.*?)```",
    re.DOTALL | re.IGNORECASE,
)


def _extract_operation(text: str) -> dict | None:
    """Extract the first ```mongo_operation ... ``` block from text."""
    match = _MONGO_FENCE_RE.search(text)
    if not match:
        return None
    try:
        return json.loads(match.group(1).strip())
    except json.JSONDecodeError:
        return None


def _strip_operation_block(text: str) -> str:
    """Remove the mongo_operation fence from the text."""
    return _MONGO_FENCE_RE.sub("", text).strip()


# ---------------------------------------------------------------------------
# Node: db_init
# ---------------------------------------------------------------------------

def db_init(state: GraphState) -> dict:
    """
    Initialize database context once per thread.
    If already populated, skip to avoid repeated sampling.
    """
    if state.get("database_context"):
        return {}  # already initialised

    try:
        db = get_database()
        context = build_database_context(db)
    except Exception as exc:
        context = {
            "collections": [],
            "schemas": {},
            "error": str(exc),
        }

    return {
        "database_context": context,
        "db_ops_this_turn": 0,
        "operation": None,
        "operation_explanation": None,
        "approval_status": None,
        "execution_result": None,
        "error": None,
    }


# ---------------------------------------------------------------------------
# Node: chat_agent
# ---------------------------------------------------------------------------

def chat_agent(state: GraphState) -> dict:
    """
    Main conversational agent.
    Decides whether to answer directly or generate a MongoDB operation.
    """
    db_context = state.get("database_context") or {}
    exec_result = state.get("execution_result")
    error = state.get("error")
    approval_status = state.get("approval_status")

    # Build execution result context string
    if exec_result is not None:
        result_str = json.dumps(exec_result, indent=2, default=str)
    elif error:
        result_str = f"ERROR: {error}"
    elif approval_status == ApprovalStatus.REJECTED:
        result_str = "The user rejected the proposed operation. Do not retry it automatically."
    else:
        result_str = "No database operation has been executed yet."

    system_content = CHAT_AGENT_SYSTEM.format(
        database_context=format_context_for_prompt(db_context),
        execution_result=result_str,
        error=error or "None",
    )

    # Build message list
    messages = [SystemMessage(content=system_content)] + list(state["messages"])

    llm = _make_llm()
    response: AIMessage = llm.invoke(messages)

    # Check whether the LLM embedded a mongo operation
    text = response.content if isinstance(response.content, str) else ""
    raw_op = _extract_operation(text)

    updates: dict[str, Any] = {
        "messages": [response],
        "execution_result": None,
        "error": None,
    }

    if raw_op is not None:
        updates["operation"] = raw_op
        # Strip the operation block from the displayed message
        clean_text = _strip_operation_block(text)
        if clean_text:
            # Replace the AI message content with the clean version
            clean_msg = AIMessage(
                content=clean_text,
                id=response.id,
                additional_kwargs=response.additional_kwargs,
            )
            updates["messages"] = [clean_msg]
        else:
            # No visible text – don't add an empty message
            updates["messages"] = []
    else:
        updates["operation"] = None
        # Reset turn counter when we have a final response
        updates["db_ops_this_turn"] = 0
        updates["approval_status"] = None

    return updates


# ---------------------------------------------------------------------------
# Node: query_reviewer
# ---------------------------------------------------------------------------

def query_reviewer(state: GraphState) -> dict:
    """
    Deterministic validator for the proposed MongoDB operation.
    """
    raw_op = state.get("operation")
    db_context = state.get("database_context") or {}

    if not raw_op:
        return {
            "error": "No operation to review.",
            "operation": None,
        }

    result = review_operation(raw_op, db_context)

    if not result["valid"]:
        return {
            "error": result["rejection_reason"],
            "operation": None,
            "approval_status": None,
        }

    op: MongoOperation = result["operation"]

    return {
        "operation": op.model_dump(),
        "approval_status": (
            ApprovalStatus.NOT_REQUIRED if not result["is_write"]
            else ApprovalStatus.PENDING
        ),
        "error": None,
    }


# ---------------------------------------------------------------------------
# Node: generate_explanation
# ---------------------------------------------------------------------------

def generate_explanation(state: GraphState) -> dict:
    """
    Use the LLM to produce a plain-language explanation of a write operation.
    """
    raw_op = state.get("operation") or {}
    db_context = state.get("database_context") or {}

    system = EXPLANATION_SYSTEM.format(
        database_context=format_context_for_prompt(db_context)
    )
    user_msg = (
        f"Explain what this MongoDB operation will do:\n\n"
        f"```json\n{json.dumps(raw_op, indent=2, default=str)}\n```"
    )

    llm = _make_llm()
    response = llm.invoke([SystemMessage(content=system), HumanMessage(content=user_msg)])
    explanation = response.content if isinstance(response.content, str) else str(response.content)

    return {"operation_explanation": explanation}


# ---------------------------------------------------------------------------
# Node: hitl_approval  (uses LangGraph interrupt)
# ---------------------------------------------------------------------------

def hitl_approval(state: GraphState) -> dict:
    """
    Pause graph execution and wait for the user to approve or reject the write operation.
    The Streamlit UI resumes execution via Command(resume=...).
    """
    explanation = state.get("operation_explanation", "No explanation available.")
    op = state.get("operation") or {}

    # interrupt() pauses here and returns control to the caller.
    # The value passed in is what the UI can read from GraphInterrupt.
    decision = interrupt(
        {
            "explanation": explanation,
            "operation": op,
            "type": "approval_required",
        }
    )

    # `decision` is whatever was passed via Command(resume=decision)
    approved = str(decision).lower() in {"approved", "approve", "yes", "true", "1"}

    return {
        "approval_status": (
            ApprovalStatus.APPROVED if approved else ApprovalStatus.REJECTED
        )
    }


# ---------------------------------------------------------------------------
# Node: execute_mongodb
# ---------------------------------------------------------------------------

def execute_mongodb(state: GraphState) -> dict:
    """
    Execute the validated and approved MongoDB operation.
    """
    raw_op = state.get("operation")
    if not raw_op:
        return {"error": "No operation to execute.", "execution_result": None}

    try:
        op = MongoOperation(**raw_op)
    except Exception as exc:
        return {"error": f"Cannot reconstruct operation: {exc}", "execution_result": None}

    result = execute_operation(op)
    ops_count = (state.get("db_ops_this_turn") or 0) + 1

    return {
        "execution_result": result,
        "db_ops_this_turn": ops_count,
        "error": result.get("error") if not result["success"] else None,
        "operation": None,
        "approval_status": None,
    }
