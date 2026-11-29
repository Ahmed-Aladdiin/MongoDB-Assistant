"""
Application settings loaded from environment variables or SQLite settings store.
"""
from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = str(BASE_DIR / "chatbot.db")

# ---------------------------------------------------------------------------
# LLM – OpenRouter (reuse same key/model as the reference chatbot)
# ---------------------------------------------------------------------------
OPENROUTER_API_KEY: str = os.getenv("OPENROUTER_API_KEY", "")
OPENROUTER_BASE_URL: str = "https://openrouter.ai/api/v1"
LLM_MODEL: str = "openrouter/free"

# ---------------------------------------------------------------------------
# Schema inference
# ---------------------------------------------------------------------------
SCHEMA_SAMPLE_SIZE: int = 20          # documents to sample per collection
MAX_DB_OPS_PER_TURN: int = 10         # guard against infinite tool loops

# ---------------------------------------------------------------------------
# Settings store (SQLite table: app_settings)
# ---------------------------------------------------------------------------

def _get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS app_settings (
            key   TEXT PRIMARY KEY,
            value TEXT
        )
        """
    )
    conn.commit()
    return conn


def save_setting(key: str, value: str) -> None:
    conn = _get_conn()
    conn.execute(
        "INSERT OR REPLACE INTO app_settings (key, value) VALUES (?, ?)",
        (key, value),
    )
    conn.commit()
    conn.close()


def load_setting(key: str, default: str = "") -> str:
    conn = _get_conn()
    row = conn.execute(
        "SELECT value FROM app_settings WHERE key = ?", (key,)
    ).fetchone()
    conn.close()
    return row[0] if row else default


def get_mongodb_uri() -> str:
    """Return the MongoDB URI, preferring the user-saved setting."""
    return load_setting("mongodb_uri", os.getenv("MONGODB_URI", ""))


# ---------------------------------------------------------------------------
# Thread message persistence  (SQLite table: thread_messages)
# Stores the full rich chat_messages list (JSON) per thread so DB panels
# and operation details survive page reruns and thread switches.
# ---------------------------------------------------------------------------

def _ensure_thread_messages_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS thread_messages (
            thread_id    TEXT PRIMARY KEY,
            messages_json TEXT NOT NULL
        )
        """
    )
    conn.commit()


def save_thread_messages(thread_id: str, messages: list) -> None:
    """Persist the rich chat_messages list for a thread to SQLite."""
    conn = _get_conn()
    _ensure_thread_messages_table(conn)
    conn.execute(
        "INSERT OR REPLACE INTO thread_messages (thread_id, messages_json) VALUES (?, ?)",
        (thread_id, json.dumps(messages, default=str)),
    )
    conn.commit()
    conn.close()


def load_thread_messages(thread_id: str) -> list | None:
    """Return the persisted rich chat_messages for a thread, or None if not found."""
    conn = _get_conn()
    _ensure_thread_messages_table(conn)
    row = conn.execute(
        "SELECT messages_json FROM thread_messages WHERE thread_id = ?",
        (thread_id,),
    ).fetchone()
    conn.close()
    if row:
        try:
            return json.loads(row[0])
        except Exception:
            return None
    return None
