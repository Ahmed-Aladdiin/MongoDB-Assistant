"""
MongoDB Database Assistant – Streamlit UI
"""
from __future__ import annotations

import json
import re
import sys
import uuid
from pathlib import Path

# ---------------------------------------------------------------------------
# Ensure the project root is on sys.path so internal imports work
# ---------------------------------------------------------------------------
_root = Path(__file__).resolve().parent
if str(_root) not in sys.path:
    sys.path.insert(0, str(_root))

import streamlit as st
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.types import Command

from chatbot.graph import chatbot, get_thread_ids
from config.settings import (
    get_mongodb_uri,
    load_setting,
    load_thread_messages,
    save_setting,
    save_thread_messages,
)
from database.mongodb import reset_client, test_connection


# ---------------------------------------------------------------------------
# Page config + typing indicator CSS
# ---------------------------------------------------------------------------
st.set_page_config(
    page_title="MongoDB Database Assistant",
    page_icon="🍃",
    layout="wide",
)

st.markdown(
    """
    <style>
    /* Three-dot typing indicator */
    .typing-indicator {
        display: inline-flex;
        align-items: center;
        gap: 4px;
        padding: 4px 0;
    }
    .typing-indicator span {
        width: 7px;
        height: 7px;
        border-radius: 50%;
        background-color: #888;
        animation: typing-bounce 1.2s infinite ease-in-out;
    }
    .typing-indicator span:nth-child(1) { animation-delay: 0s; }
    .typing-indicator span:nth-child(2) { animation-delay: 0.2s; }
    .typing-indicator span:nth-child(3) { animation-delay: 0.4s; }

    @keyframes typing-bounce {
        0%, 60%, 100% { transform: translateY(0); opacity: 0.4; }
        30%            { transform: translateY(-6px); opacity: 1; }
    }

    /* When chat input textarea is disabled (e.g. during LLM turn or HITL) */
    div[data-testid="stChatInput"]:has(textarea:disabled) button[data-testid="stChatInputSubmitButton"] svg {
        display: none !important;
    }
    div[data-testid="stChatInput"]:has(textarea:disabled) button[data-testid="stChatInputSubmitButton"]::after {
        content: "⏳" !important;
        font-size: 18px !important;
        display: inline-block !important;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

TYPING_HTML = (
    '<div class="typing-indicator">'
    '<span></span><span></span><span></span>'
    "</div>"
)

if st.session_state.get("is_generating", False):
    st.markdown(
        """
        <style>
        button[data-testid="stChatInputSubmitButton"] svg {
            display: none !important;
        }
        button[data-testid="stChatInputSubmitButton"]::after {
            content: "⏳" !important;
            font-size: 18px !important;
            display: inline-block !important;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def generate_id() -> str:
    return str(uuid.uuid4())


def normalize_content(content) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                text = item.get("text") or item.get("content")
                if text:
                    parts.append(str(text))
        return "".join(parts)
    if isinstance(content, dict):
        text = content.get("text") or content.get("content")
        return str(text) if text else ""
    return str(content)


def extract_message_text(message) -> str:
    return normalize_content(getattr(message, "content", ""))


# ---------------------------------------------------------------------------
# Fix Issue 1: LLM writes text immediately after a closing ``` on the same line.
# Example: ```Based on the results... → ``` \nBased on the results...
# ---------------------------------------------------------------------------

_FENCE_GLUE_RE = re.compile(r"```([^\n`\s])")


def _fix_fence_newlines(text: str) -> str:
    """
    Ensure a closing ``` is never immediately followed by non-whitespace text
    on the same line, which breaks markdown code-block rendering.

    ```Based on...   →   ```\nBased on...
    """
    return _FENCE_GLUE_RE.sub(r"```\n\1", text)


def get_thread_messages(thread_id: str):
    state = chatbot.get_state(config={"configurable": {"thread_id": thread_id}})
    if state is None or not state.values:
        return []
    return state.values.get("messages", [])


# ---------------------------------------------------------------------------
# Rich message history
#
# Each entry in chat_messages is a dict:
#   role       : "user" | "ai"
#   content    : str  (the LLM's conversational text, fence-newline-fixed)
#   db_results : list[dict]  – each panel has:
#                  operation : dict | None  (the query that was sent)
#                  result    : dict | None  (MongoDB response)
#                  warning   : str  | None  (error / rejection reason)
#
# The list is persisted to SQLite after every assistant response so it
# survives page reruns and thread switches.
# ---------------------------------------------------------------------------

def _empty_rich_msg(role: str, content: str) -> dict:
    return {"role": role, "content": content, "db_results": []}


def convert_messages(messages) -> list[dict]:
    """Convert LangGraph message history into our rich chat_messages format."""
    converted: list[dict] = []
    for msg in messages:
        if isinstance(msg, HumanMessage):
            converted.append(_empty_rich_msg("user", normalize_content(msg.content)))
        elif isinstance(msg, AIMessage):
            if msg.tool_calls:
                continue
            content = normalize_content(msg.content)
            if content:
                converted.append(_empty_rich_msg("ai", _fix_fence_newlines(content)))
    return converted


def load_thread(thread_id: str):
    """
    Load a thread into session state.
    Priority: SQLite-persisted rich history → LangGraph message history (text only).
    """
    persisted = load_thread_messages(thread_id)
    if persisted is not None:
        rich = persisted
    else:
        raw_messages = get_thread_messages(thread_id)
        rich = convert_messages(raw_messages)

    st.session_state["current_thread"] = thread_id
    st.session_state["chat_messages"] = rich
    st.session_state["pending_interrupt"] = None
    st.session_state["is_generating"] = False
    st.session_state["pending_user_input"] = None
    st.session_state["pending_approval_decision"] = None
    st.rerun()


def reset_chat():
    new_id = generate_id()
    st.session_state["current_thread"] = new_id
    st.session_state["chat_messages"] = []
    st.session_state["pending_interrupt"] = None
    st.session_state["is_generating"] = False
    st.session_state["pending_user_input"] = None
    st.session_state["pending_approval_decision"] = None
    if new_id not in st.session_state["chat_threads"]:
        st.session_state["chat_threads"].insert(0, new_id)


# ---------------------------------------------------------------------------
# Robust mongo_operation block extraction using JSONDecoder.raw_decode
# ---------------------------------------------------------------------------

_FENCE_START_RE = re.compile(r'`{3,}[ \t]*\r?\n?[ \t]*mongo_operation\b[ \t]*', re.IGNORECASE)


def extract_operation_blocks(text: str) -> tuple[list[dict], str]:
    """
    Extract ALL ```mongo_operation ... ``` blocks from text, returning
    (list_of_operation_dicts, cleaned_prose_text).

    Handles:
    - Nested JSON (uses raw_decode, not regex brace-matching)
    - Glued backticks: }``````mongo_operation or text.```mongo_operation
    - Blocks appearing anywhere in the text (not just at the start)
    - Malformed JSON (leaves remaining text intact)
    """
    decoder = json.JSONDecoder()
    operations: list[dict] = []
    out_parts: list[str] = []
    cursor = 0
    n = len(text)

    while cursor < n:
        match = _FENCE_START_RE.search(text, cursor)
        if not match:
            out_parts.append(text[cursor:])
            break

        # Capture prose before the fence, stripping any glued closing backticks
        before = text[cursor:match.start()].rstrip("`")
        if before:
            out_parts.append(before.rstrip() + "\n\n")

        json_start = text.find("{", match.end())
        if json_start == -1:
            out_parts.append(text[match.start():])
            break

        try:
            obj, json_end = decoder.raw_decode(text, json_start)
        except json.JSONDecodeError:
            # Malformed JSON — leave remaining text intact
            out_parts.append(text[match.start():])
            break

        if isinstance(obj, dict):
            operations.append(obj)

        # Advance past the closing fence, handling glued ``````mongo_operation
        tail = text[json_end:]
        close_match = re.match(r'[ \t]*\r?\n?[ \t]*(`{3,})[ \t]*\r?\n?', tail)
        if close_match:
            ticks = close_match.group(1)
            after_ticks = tail[close_match.end():]
            if re.match(r'[ \t]*mongo_operation\b', after_ticks, re.IGNORECASE):
                # These ticks open the NEXT fence — don't consume them
                cursor = json_end
            elif len(ticks) >= 6 and re.search(
                r'\A[ \t]*\r?\n?[ \t]*mongo_operation\b',
                tail[close_match.start() + 3:],
                re.IGNORECASE,
            ):
                # Glued closing+opening: skip only the closing 3 backticks
                cursor = json_end + close_match.start() + 3
            else:
                cursor = json_end + close_match.end()
        else:
            cursor = json_end

    cleaned_text = "".join(out_parts).strip()
    return operations, cleaned_text


# ---------------------------------------------------------------------------
# Render a single rich message
# ---------------------------------------------------------------------------

def render_message(msg: dict):
    """Render one rich message dict inside the caller's st.chat_message block."""
    content = msg.get("content", "")
    if content:
        msg_content: str = _fix_fence_newlines(content)
        ops, msg_content = extract_operation_blocks(msg_content)

        for op in ops:
            with st.expander("🗄️ Database operation request", expanded=False):
                st.code(json.dumps(op, indent=2, default=str), language="json")

        if msg_content:
            st.markdown(msg_content)

    for panel in msg.get("db_results", []):
        operation = panel.get("operation")
        result = panel.get("result")
        warning = panel.get("warning")

        if warning:
            st.warning(f"⚠️ {warning}")

        if not operation and not result:
            continue
        with st.expander("🗄️ Database operation", expanded=False):
            if operation:
                st.markdown("**Query sent to MongoDB:**")
                st.code(json.dumps(operation, indent=2, default=str), language="json")
            if result is not None:
                st.markdown("**Result:**")
                st.code(json.dumps(result, indent=2, default=str), language="json")

# ---------------------------------------------------------------------------
# Graph streaming helper
# ---------------------------------------------------------------------------

GRAPH_TIMEOUT_SECONDS = 150  # 2.5 minutes


def _run_graph(
    *,
    input_data=None,
    command=None,
    config: dict,
    response_placeholder,
    db_panels_container,
) -> tuple[str, list[dict]]:
    """
    Stream from the graph (new message or resume after HITL).

    Returns:
        (final_text, db_results)
        db_results: list of panel dicts {operation, result, warning}
    Sets st.session_state["pending_interrupt"] if an interrupt is encountered.

    A per-chunk timeout of GRAPH_TIMEOUT_SECONDS is enforced: if no chunk
    arrives within that window the stream is abandoned and the user is notified.
    """
    import queue
    import threading

    response_parts: list[str] = []
    db_results: list[dict] = []

    # Track the last reviewed operation so we can attach it to the execution result
    _pending_op: dict | None = None

    # Show typing indicator immediately
    response_placeholder.markdown(TYPING_HTML, unsafe_allow_html=True)

    def _stream_iter():
        if command is not None:
            return chatbot.stream(
                command,
                config=config,
                stream_mode=["messages", "updates"],
            )
        return chatbot.stream(
            input_data,
            config=config,
            stream_mode=["messages", "updates"],
        )

    # Run the blocking iterator in a background thread, feeding chunks into a
    # queue.  A sentinel value of None signals that iteration is done.
    _SENTINEL = object()
    chunk_queue: queue.Queue = queue.Queue()

    def _producer():
        try:
            for item in _stream_iter():
                chunk_queue.put(item)
        except Exception as exc:  # noqa: BLE001
            chunk_queue.put(exc)
        finally:
            chunk_queue.put(_SENTINEL)

    producer_thread = threading.Thread(target=_producer, daemon=True)
    producer_thread.start()

    def _next_chunk():
        """Block until the next chunk arrives, raising TimeoutError if too slow."""
        item = chunk_queue.get(timeout=GRAPH_TIMEOUT_SECONDS)
        if item is _SENTINEL:
            return None  # signals end-of-stream
        if isinstance(item, Exception):
            raise item
        return item

    try:
        while True:
            chunk_item = _next_chunk()
            if chunk_item is None:
                break
            mode, chunk = chunk_item
            if mode == "messages":
                msg_chunk, metadata = chunk
                node = metadata.get("langgraph_node", "")
                if node not in {"response_generator"}:
                    continue
                text = extract_message_text(msg_chunk)
                if text:
                    response_parts.append(text)
                    # Show growing text + typing indicator while streaming
                    response_placeholder.markdown(
                        "".join(response_parts) + TYPING_HTML,
                        unsafe_allow_html=True,
                    )

            elif mode == "updates":
                for node_name, node_update in chunk.items():
                    # ---- HITL interrupt ----
                    if node_name == "__interrupt__":
                        interrupt_value = node_update
                        if isinstance(interrupt_value, (list, tuple)) and interrupt_value:
                            payload = (
                                interrupt_value[0].value
                                if hasattr(interrupt_value[0], "value")
                                else interrupt_value[0]
                            )
                        else:
                            payload = interrupt_value
                        st.session_state["pending_interrupt"] = payload
                        final = _fix_fence_newlines("".join(response_parts))
                        response_placeholder.markdown(final)
                        return final, db_results

                    # ---- Capture the validated operation (before execution) ----
                    if node_name == "query_reviewer":
                        err = node_update.get("error")
                        reviewed_op = node_update.get("operation")
                        if reviewed_op:
                            _pending_op = reviewed_op
                        if err:
                            panel: dict = {
                                "operation": None,
                                "result": None,
                                "warning": err,
                            }
                            db_results.append(panel)
                            with db_panels_container:
                                st.warning(f"⚠️ Query rejected: {err}")

                    # ---- Execution result ----
                    if node_name == "execute_mongodb":
                        exec_result = node_update.get("execution_result")
                        err = node_update.get("error")
                        if exec_result or err:
                            panel = {
                                "operation": _pending_op,
                                "result": exec_result,
                                "warning": err,
                            }
                            db_results.append(panel)
                            _pending_op = None  # consumed

                            # Render live panel immediately
                            with db_panels_container:
                                if err:
                                    st.warning(f"⚠️ {err}")
                                with st.expander("🗄️ Database operation", expanded=False):
                                    if panel["operation"]:
                                        st.markdown("**Query sent to MongoDB:**")
                                        st.code(
                                            json.dumps(panel["operation"], indent=2, default=str),
                                            language="json",
                                        )
                                    if exec_result is not None:
                                        st.markdown("**Result:**")
                                        st.code(
                                            json.dumps(exec_result, indent=2, default=str),
                                            language="json",
                                        )

    except queue.Empty:
        # No chunk arrived within the timeout window
        timeout_msg = (
            "⚠️ The assistant did not respond within 2.5 minutes. "
            "Something may have gone wrong — please try again."
        )
        response_placeholder.warning(timeout_msg)
        return timeout_msg, db_results

    except Exception as exc:
        st.error(f"Graph error: {exc}")

    final = _fix_fence_newlines("".join(response_parts))
    response_placeholder.markdown(final)
    return final, db_results


def _handle_approval(decision: str):
    """Trigger resuming the graph after HITL approval/rejection."""
    st.session_state["pending_approval_decision"] = decision
    st.session_state["pending_interrupt"] = None
    st.session_state["is_generating"] = True
    st.rerun()


# ---------------------------------------------------------------------------
# Session state initialisation
# ---------------------------------------------------------------------------

if "chat_messages" not in st.session_state:
    st.session_state["chat_messages"] = []

if "current_thread" not in st.session_state:
    st.session_state["current_thread"] = generate_id()

if "chat_threads" not in st.session_state:
    # get_thread_ids() returns sorted by last-updated DESC
    existing = list(dict.fromkeys(get_thread_ids()))
    cur = st.session_state.get("current_thread", generate_id())
    if cur not in existing:
        existing.insert(0, cur)
    st.session_state["chat_threads"] = existing

if "pending_interrupt" not in st.session_state:
    st.session_state["pending_interrupt"] = None

if "is_generating" not in st.session_state:
    st.session_state["is_generating"] = False

if "pending_user_input" not in st.session_state:
    st.session_state["pending_user_input"] = None

if "pending_approval_decision" not in st.session_state:
    st.session_state["pending_approval_decision"] = None


# ---------------------------------------------------------------------------
# Sidebar
# ---------------------------------------------------------------------------

with st.sidebar:
    st.title("🍃 DB Assistant")

    if st.button("➕ New Chat", use_container_width=True):
        reset_chat()
        st.rerun()

    st.divider()

    # ---- Settings ----
    with st.expander("⚙️ Settings", expanded=False):
        st.markdown("**MongoDB Connection**")
        current_uri = get_mongodb_uri()
        new_uri = st.text_input(
            "MongoDB URI",
            value=current_uri,
            type="password",
            placeholder="mongodb+srv://user:pass@host/dbname",
            help=(
                "Enter your full MongoDB connection string including the database name. "
                "It is stored locally in SQLite (never sent anywhere else)."
            ),
        )
        col_save, col_test = st.columns(2)
        with col_save:
            if st.button("💾 Save", use_container_width=True):
                save_setting("mongodb_uri", new_uri)
                reset_client()
                st.success("URI saved.")
        with col_test:
            if st.button("🔌 Test", use_container_width=True):
                if new_uri:
                    ok, msg = test_connection(new_uri)
                    if ok:
                        st.success(msg)
                    else:
                        st.error(msg)
                else:
                    st.warning("Enter a URI first.")

    st.divider()
    st.markdown("**Conversations**")

    # Threads sorted newest-first
    for tid in st.session_state.get("chat_threads", []):
        msgs = get_thread_messages(tid)
        label = normalize_content(msgs[0].content)[:40] if msgs else "New chat"
        is_active = tid == st.session_state["current_thread"]
        button_label = f"{'▶ ' if is_active else ''}{label}"
        if st.button(button_label, key=f"thread_{tid}", use_container_width=True):
            load_thread(tid)


# ---------------------------------------------------------------------------
# Main area – title and existing messages
# ---------------------------------------------------------------------------

st.title("🍃 MongoDB Database Assistant")

for message in st.session_state["chat_messages"]:
    with st.chat_message(message["role"]):
        render_message(message)


# ---------------------------------------------------------------------------
# HITL Approval UI
# ---------------------------------------------------------------------------

pending = st.session_state.get("pending_interrupt")
is_generating = st.session_state.get("is_generating", False)

if pending and not is_generating:
    explanation = pending.get("explanation", "No explanation available.")
    operation = pending.get("operation", {})

    with st.chat_message("assistant"):
        st.warning("⚠️ **Approval Required for Database Write Operation**")
        st.markdown(explanation)

        with st.expander("🔍 Operation Details"):
            st.code(
                json.dumps(operation, indent=2, default=str),
                language="json",
            )

        col_approve, col_reject = st.columns(2)
        with col_approve:
            if st.button("✅ Approve", use_container_width=True, type="primary", key="approve_btn"):
                _handle_approval("approved")
        with col_reject:
            if st.button("❌ Reject", use_container_width=True, key="reject_btn"):
                _handle_approval("rejected")


# ---------------------------------------------------------------------------
# Chat input
# ---------------------------------------------------------------------------

is_input_disabled = bool(is_generating or pending)
placeholder_text = (
    "Please respond to the approval request above..."
    if pending
    else "Ask anything about your database..."
)

user_input = st.chat_input(placeholder_text, disabled=is_input_disabled)

if user_input and not is_input_disabled:
    thread_id = st.session_state["current_thread"]

    # Ensure thread is tracked at top of list
    if thread_id in st.session_state["chat_threads"]:
        st.session_state["chat_threads"].remove(thread_id)
    st.session_state["chat_threads"].insert(0, thread_id)

    user_msg = _empty_rich_msg("user", user_input)
    st.session_state["chat_messages"].append(user_msg)
    save_thread_messages(thread_id, st.session_state["chat_messages"])

    st.session_state["pending_user_input"] = user_input
    st.session_state["is_generating"] = True
    st.rerun()


# ---------------------------------------------------------------------------
# LLM Turn Execution (streams response while input field is disabled with ⏳)
# ---------------------------------------------------------------------------

if is_generating:
    thread_id = st.session_state["current_thread"]
    config = {"configurable": {"thread_id": thread_id}}

    pending_input = st.session_state.get("pending_user_input")
    pending_decision = st.session_state.get("pending_approval_decision")

    with st.chat_message("assistant"):
        response_placeholder = st.empty()
        db_panels_container = st.container()

        try:
            if pending_input:
                response_text, db_results = _run_graph(
                    input_data={"messages": [HumanMessage(content=pending_input)]},
                    config=config,
                    response_placeholder=response_placeholder,
                    db_panels_container=db_panels_container,
                )
            elif pending_decision:
                response_text, db_results = _run_graph(
                    command=Command(resume=pending_decision),
                    config=config,
                    response_placeholder=response_placeholder,
                    db_panels_container=db_panels_container,
                )
            else:
                response_text, db_results = "", []

            if response_text or db_results:
                ai_msg = _empty_rich_msg("ai", response_text)
                ai_msg["db_results"] = db_results
                st.session_state["chat_messages"].append(ai_msg)
                save_thread_messages(thread_id, st.session_state["chat_messages"])
        finally:
            st.session_state["pending_user_input"] = None
            st.session_state["pending_approval_decision"] = None
            st.session_state["is_generating"] = False

    st.rerun()
