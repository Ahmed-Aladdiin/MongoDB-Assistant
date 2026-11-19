"""
MongoDB connection management.
"""
from __future__ import annotations

from typing import Optional

import pymongo
from pymongo import MongoClient
from pymongo.database import Database

from config.settings import get_mongodb_uri

_client: Optional[MongoClient] = None


def get_client(uri: Optional[str] = None) -> MongoClient:
    """Return a cached MongoClient, reconnecting if the URI changes."""
    global _client
    target_uri = uri or get_mongodb_uri()
    if not target_uri:
        raise ValueError(
            "MongoDB URI is not configured. "
            "Please set it in the Settings section of the sidebar."
        )
    if _client is None:
        _client = MongoClient(target_uri, serverSelectionTimeoutMS=5000)
    return _client


def get_database(uri: Optional[str] = None) -> Database:
    """Return the default database from the connection URI."""
    client = get_client(uri)
    # Use the database name embedded in the URI, or fall back to 'default'
    db_name = client.get_default_database(default="default").name
    return client[db_name]


def reset_client() -> None:
    """Force a reconnect on next call (e.g., when URI changes)."""
    global _client
    if _client is not None:
        try:
            _client.close()
        except Exception:
            pass
        _client = None


def test_connection(uri: str) -> tuple[bool, str]:
    """
    Test a MongoDB URI. Returns (success, message).
    Does NOT cache the result.
    """
    try:
        client = MongoClient(uri, serverSelectionTimeoutMS=5000)
        client.admin.command("ping")
        db_name = client.get_default_database(default="default").name
        collections = client[db_name].list_collection_names()
        client.close()
        return True, (
            f"Connected successfully to database '{db_name}'. "
            f"Found {len(collections)} collection(s)."
        )
    except Exception as exc:
        return False, f"Connection failed: {exc}"
