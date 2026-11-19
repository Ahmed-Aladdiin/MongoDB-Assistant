"""
MongoDB Database Assistant – Streamlit UI
"""
from __future__ import annotations

import json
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
from config.settings import load_setting, save_setting, get_mongodb_uri
from database.mongodb import reset_client, test_connection


# ---------------------------------------------------------------------------
# Page config
# ---------------------------------------------------------------------------
st.set_page_config(
    page_title="MongoDB Database Assistant",
    page_icon="🍃",
    layout="wide",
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


def get_thread_messages(thread_id: str):
    state = chatbot.get_state(config={"configurable": {"thread_id": thread_id}})
    if state is None or not state.values:
        return []
    return state.values.get("messages", [])


def convert_messages(messages) -> list[dict]:
    converted = []
    for msg in messages:
        if isinstance(msg, HumanMessage):
            converted.append({"role": "user", "content": normalize_content(msg.content)})
        elif isinstance(msg, AIMessage):
            if msg.tool_calls:
                continue
            content = normalize_content(msg.content)
            if content:
                converted.append({"role": "ai", "content": content})
    return converted


def reset_chat():
    new_id = generate_id()
    st.session_state["current_thread"] = new_id
    st.session_state["chat_messages"] = []
    st.session_state["pending_interrupt"] = None
    if new_id not in st.session_state["chat_threads"]:
        st.session_state["chat_threads"].insert(0, new_id)


def load_thread(thread_id: str):
    st.session_state["current_thread"] = thread_id
    st.session_state["chat_messages"] = convert_messages(get_thread_messages(thread_id))
    st.session_state["pending_interrupt"] = None
    st.rerun()


# ---------------------------------------------------------------------------
# Graph streaming helper
# ---------------------------------------------------------------------------

def _run_graph(
    *,
    input_data=None,
    command=None,
    config: dict,
    response_placeholder,
) -> str:
    """
    Stream from the graph (new message or resume after HITL).
    Returns the final assistant text.
    Sets st.session_state["pending_interrupt"] if an interrupt is encountered.
    """
    response_parts: list[str] = []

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

    try:
        for mode, chunk in _stream_iter():
            if mode == "messages":
                msg_chunk, metadata = chunk
                node = metadata.get("langgraph_node", "")
                if node not in {"chat_agent"}:
                    continue
                text = extract_message_text(msg_chunk)
                if text:
                    response_parts.append(text)
                    response_placeholder.markdown("".join(response_parts) + "▌")

            elif mode == "updates":
                for node_name, node_update in chunk.items():
                    # Interrupt from HITL node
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
                        final = "".join(response_parts)
                        response_placeholder.markdown(final)
                        return final

                    # Show execution results
                    if node_name == "execute_mongodb":
                        exec_result = node_update.get("execution_result")
                        if exec_result:
                            with st.status(
                                "🗄️ Database operation executed",
                                expanded=False,
                                state="complete",
                            ):
                                st.code(
                                    json.dumps(exec_result, indent=2, default=str),
                                    language="json",
                                )

                    # Show reviewer rejections
                    if node_name == "query_reviewer":
                        err = node_update.get("error")
                        if err:
                            st.warning(f"⚠️ Query rejected: {err}")

    except Exception as exc:
        st.error(f"Graph error: {exc}")

    final = "".join(response_parts)
    response_placeholder.markdown(final)
    return final


def _handle_approval(decision: str):
    """Resume the graph after HITL approval/rejection."""
    thread_id = st.session_state["current_thread"]
    config = {"configurable": {"thread_id": thread_id}}
    st.session_state["pending_interrupt"] = None

    with st.chat_message("assistant"):
        response_placeholder = st.empty()
        response_text = _run_graph(
            command=Command(resume=decision),
            config=config,
            response_placeholder=response_placeholder,
        )

    if response_text:
        st.session_state["chat_messages"].append(
            {"role": "ai", "content": response_text}
        )

    st.rerun()


# ---------------------------------------------------------------------------
# Session state initialisation
# ---------------------------------------------------------------------------

if "chat_messages" not in st.session_state:
    st.session_state["chat_messages"] = []

if "current_thread" not in st.session_state:
    st.session_state["current_thread"] = generate_id()

if "chat_threads" not in st.session_state:
    existing = list(dict.fromkeys(get_thread_ids()))
    # Always ensure the current thread is in the list
    cur = st.session_state.get("current_thread", generate_id())
    if cur not in existing:
        existing.insert(0, cur)
    st.session_state["chat_threads"] = existing

if "pending_interrupt" not in st.session_state:
    st.session_state["pending_interrupt"] = None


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

    for tid in reversed(st.session_state.get("chat_threads", [])):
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
        st.markdown(message["content"])


# ---------------------------------------------------------------------------
# HITL Approval UI
# ---------------------------------------------------------------------------

pending = st.session_state.get("pending_interrupt")

if pending:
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
# Chat input – only show when not waiting for approval
# ---------------------------------------------------------------------------

if not pending:
    user_input = st.chat_input("Ask anything about your database...")

    if user_input:
        thread_id = st.session_state["current_thread"]

        # Ensure thread is tracked
        if thread_id not in st.session_state["chat_threads"]:
            st.session_state["chat_threads"].insert(0, thread_id)

        st.session_state["chat_messages"].append(
            {"role": "user", "content": user_input}
        )
        with st.chat_message("user"):
            st.markdown(user_input)

        config = {"configurable": {"thread_id": thread_id}}

        with st.chat_message("assistant"):
            response_placeholder = st.empty()
            response_text = _run_graph(
                input_data={"messages": [HumanMessage(content=user_input)]},
                config=config,
                response_placeholder=response_placeholder,
            )

        if response_text:
            st.session_state["chat_messages"].append(
                {"role": "ai", "content": response_text}
            )

        # If a HITL interrupt was triggered, rerun to show the approval UI
        if st.session_state.get("pending_interrupt"):
            st.rerun()
