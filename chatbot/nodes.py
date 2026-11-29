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
    RESPONSE_GENERATOR_SYSTEM,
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

_MONGO_FENCE_START_RE = re.compile(
    r'`{3,}[ \t]*\r?\n?[ \t]*mongo_operation\b[ \t]*',
    re.IGNORECASE,
)


def _extract_operation(text: str) -> dict | None:
    """Extract the first ```mongo_operation ... ``` block using JSONDecoder.raw_decode."""
    match = _MONGO_FENCE_START_RE.search(text)
    if not match:
        return None
    json_start = text.find("{", match.end())
    if json_start == -1:
        return None
    try:
        obj, _ = json.JSONDecoder().raw_decode(text, json_start)
        return obj if isinstance(obj, dict) else None
    except json.JSONDecodeError:
        return None


def _strip_operation_block(text: str) -> str:
    """
    Remove ALL ```mongo_operation ... ``` blocks from text, leaving only prose.
    Uses raw_decode to correctly handle nested JSON.
    """
    decoder = json.JSONDecoder()
    out_parts: list[str] = []
    cursor = 0
    n = len(text)

    while cursor < n:
        match = _MONGO_FENCE_START_RE.search(text, cursor)
        if not match:
            out_parts.append(text[cursor:])
            break

        before = text[cursor:match.start()].rstrip("`")
        if before:
            out_parts.append(before.rstrip() + "\n\n")

        json_start = text.find("{", match.end())
        if json_start == -1:
            out_parts.append(text[match.end():])
            break

        try:
            _, json_end = decoder.raw_decode(text, json_start)
        except json.JSONDecodeError:
            out_parts.append(text[match.start():])
            break

        # Skip closing fence
        tail = text[json_end:]
        close_match = re.match(r'[ \t]*\r?\n?[ \t]*(`{3,})[ \t]*\r?\n?', tail)
        if close_match:
            ticks = close_match.group(1)
            after_ticks = tail[close_match.end():]
            if re.match(r'[ \t]*mongo_operation\b', after_ticks, re.IGNORECASE):
                cursor = json_end
            elif len(ticks) >= 6 and re.search(
                r'\A[ \t]*\r?\n?[ \t]*mongo_operation\b',
                tail[close_match.start() + 3:],
                re.IGNORECASE,
            ):
                cursor = json_end + close_match.start() + 3
            else:
                cursor = json_end + close_match.end()
        else:
            cursor = json_end

    cleaned = "".join(out_parts)
    cleaned = re.sub(r'\n{3,}', '\n\n', cleaned)
    return cleaned.strip()


# ---------------------------------------------------------------------------
# Helper: strip raw <tool_call> / XML leakage from LLM responses
# ---------------------------------------------------------------------------

_TOOL_CALL_RE = re.compile(
    r'<tool_call\b[^>]*>.*?</tool_call>|'   # <tool_call>...</tool_call>
    r'<function\b[^>]*>.*?</function>|'      # <function>...</function>
    r'<parameter\b[^>]*>.*?</parameter>',    # stray <parameter> blocks
    re.DOTALL | re.IGNORECASE,
)


def _strip_tool_calls(text: str) -> str:
    """Remove any raw <tool_call> XML blocks the LLM may accidentally emit."""
    cleaned = _TOOL_CALL_RE.sub("", text)
    cleaned = re.sub(r'\n{3,}', '\n\n', cleaned)
    return cleaned.strip()


# ---------------------------------------------------------------------------
# Helper: format accumulated results for LLM context
# ---------------------------------------------------------------------------

def _format_collected_results(collected_results: list[dict]) -> str:
    """Render all query/result pairs from this turn as readable text for the LLM."""
    if not collected_results:
        return "No database operations have been run yet this turn."

    parts = []
    for i, item in enumerate(collected_results, 1):
        op = item.get("operation") or {}
        result = item.get("result")
        err = item.get("error")

        collection = op.get("collection", "?")
        operation = op.get("operation", "?")
        header = f"Query {i}: {operation} on '{collection}'"

        lines = [header, f"  Operation: {json.dumps(op, default=str)}"]
        if result is not None:
            lines.append(f"  Result: {json.dumps(result, indent=2, default=str)}")
        if err:
            lines.append(f"  Error: {err}")
        parts.append("\n".join(lines))

    return "\n\n".join(parts)


def _is_duplicate_op(raw_op: dict, collected_results: list[dict]) -> bool:
    """Return True if this exact operation was already executed this turn."""
    for item in collected_results:
        prev = item.get("operation") or {}
        if (
            raw_op.get("collection") == prev.get("collection")
            and raw_op.get("operation") == prev.get("operation")
            and raw_op.get("filter") == prev.get("filter")
            and raw_op.get("pipeline") == prev.get("pipeline")
        ):
            return True
    return False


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
        "collected_results": [],
    }


# ---------------------------------------------------------------------------
# Node: chat_agent
# ---------------------------------------------------------------------------

def chat_agent(state: GraphState) -> dict:
    """
    Planner node: decides whether another MongoDB operation is needed.
    Sees all collected_results from previous executions this turn so it can
    decide whether to issue another query or signal that it has enough data.
    Does NOT generate the final user-facing answer — that is done by
    response_generator.
    """
    db_context = state.get("database_context") or {}
    error = state.get("error")
    approval_status = state.get("approval_status")
    collected = list(state.get("collected_results") or [])

    if approval_status == ApprovalStatus.REJECTED:
        extra_error = "The user rejected the proposed operation. Do not retry it."
    else:
        extra_error = error or "None"

    system_content = CHAT_AGENT_SYSTEM.format(
        database_context=format_context_for_prompt(db_context),
        collected_results=_format_collected_results(collected),
        error=extra_error,
    )

    messages = [SystemMessage(content=system_content)] + list(state["messages"])
    llm = _make_llm()
    response: AIMessage = llm.invoke(messages)

    text = response.content if isinstance(response.content, str) else ""
    text = _strip_tool_calls(text)
    raw_op = _extract_operation(text)

    # Deduplication guard: if the model proposes an operation already executed
    # this turn, treat it as "done" to prevent identical-query loops.
    if raw_op is not None and _is_duplicate_op(raw_op, collected):
        raw_op = None

    if raw_op is not None:
        return {
            "operation": raw_op,
            "error": None,
        }
    else:
        # No new operation needed — route to response_generator.
        return {
            "operation": None,
            "db_ops_this_turn": 0,
            "approval_status": None,
        }


# ---------------------------------------------------------------------------
# Node: response_generator
# ---------------------------------------------------------------------------

def response_generator(state: GraphState) -> dict:
    """
    Generates the final human-readable answer for the user.
    Uses all collected_results accumulated across this turn.
    """
    db_context = state.get("database_context") or {}
    error = state.get("error")
    collected = list(state.get("collected_results") or [])

    system_content = RESPONSE_GENERATOR_SYSTEM.format(
        database_context=format_context_for_prompt(db_context),
        collected_results=_format_collected_results(collected),
        error=error or "None",
    )

    messages = [SystemMessage(content=system_content)] + list(state["messages"])
    llm = _make_llm()
    response: AIMessage = llm.invoke(messages)

    text = response.content if isinstance(response.content, str) else ""
    text = _strip_tool_calls(text)

    return {
        "messages": [
            AIMessage(
                content=text,
                id=response.id,
                additional_kwargs=response.additional_kwargs,
            )
        ],
        # Clean up all transient turn state so the next user turn starts fresh
        "execution_result": None,
        "error": None,
        "operation": None,
        "db_ops_this_turn": 0,
        "approval_status": None,
        "collected_results": [],
    }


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
    Appends the result to collected_results for the full turn history.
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
    exec_error = result.get("error") if not result["success"] else None

    # Accumulate this result into the turn's history
    collected = list(state.get("collected_results") or [])
    collected.append({
        "operation": op.model_dump(),
        "result": result,
        "error": exec_error,
    })

    return {
        "execution_result": result,
        "db_ops_this_turn": ops_count,
        "error": exec_error,
        "operation": None,
        "approval_status": None,
        "collected_results": collected,
    }
