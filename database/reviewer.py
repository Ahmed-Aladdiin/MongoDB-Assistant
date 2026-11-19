"""
Query Reviewer: validates a proposed MongoOperation using deterministic rules.
LLM is NOT used here for safety classification.
"""
from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from chatbot.schemas import (
    MongoOperation,
    ALL_OPERATIONS,
    READ_OPERATIONS,
    WRITE_OPERATIONS,
    ALLOWED_UPDATE_OPERATORS,
    FORBIDDEN_OPERATORS,
)


def review_operation(
    raw_op: dict[str, Any],
    database_context: dict[str, Any],
) -> dict[str, Any]:
    """
    Validate a raw operation dict against the allowlist and database context.

    Returns:
    {
        "valid": bool,
        "is_write": bool,
        "operation": MongoOperation | None,
        "rejection_reason": str | None,
    }
    """
    # 1. Parse and validate structure via Pydantic
    try:
        op = MongoOperation(**raw_op)
    except (ValidationError, TypeError) as exc:
        return {
            "valid": False,
            "is_write": False,
            "operation": None,
            "rejection_reason": f"Invalid operation structure: {exc}",
        }

    # 2. Collection must exist in the database context
    known_collections = database_context.get("collections", [])
    if known_collections and op.collection not in known_collections:
        return {
            "valid": False,
            "is_write": False,
            "operation": None,
            "rejection_reason": (
                f"Collection '{op.collection}' does not exist. "
                f"Known collections: {known_collections}"
            ),
        }

    # 3. All Pydantic-level validation passed — classify
    is_write = op.is_write
    return {
        "valid": True,
        "is_write": is_write,
        "operation": op,
        "rejection_reason": None,
    }
