"""
MongoDB operation executor.

Receives a validated MongoOperation and runs it against the database,
returning a JSON-serialisable result.
"""
from __future__ import annotations

import json
from typing import Any

import pymongo

from chatbot.schemas import MongoOperation
from database.mongodb import get_database

# Maximum documents returned by a find/aggregate
MAX_RESULT_DOCS = 200


def _serialize(value: Any) -> Any:
    """Make pymongo results JSON-serialisable."""
    if isinstance(value, dict):
        return {k: _serialize(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_serialize(i) for i in value]
    # Handle ObjectId, datetime, Decimal128, etc.
    type_name = type(value).__name__
    if type_name in {"ObjectId", "datetime", "Decimal128", "UUID"}:
        return str(value)
    return value


def execute_operation(op: MongoOperation, uri: str | None = None) -> dict[str, Any]:
    """
    Execute a MongoOperation and return a dict with:
    {
        "success": bool,
        "result": <serialisable data>,
        "error": str | None
    }
    """
    try:
        db = get_database(uri)
        collection = db[op.collection]

        result = _dispatch(collection, op)
        return {"success": True, "result": _serialize(result), "error": None}

    except Exception as exc:
        return {"success": False, "result": None, "error": str(exc)}


def _dispatch(collection, op: MongoOperation) -> Any:
    """Route to the correct PyMongo method."""
    name = op.operation

    # ---- Read ----
    if name == "find":
        cursor = collection.find(
            op.filter or {},
            op.projection,
        )
        if op.sort:
            sort_list = [(k, v) for k, v in op.sort.items()]
            cursor = cursor.sort(sort_list)
        limit = min(op.limit or MAX_RESULT_DOCS, MAX_RESULT_DOCS)
        return list(cursor.limit(limit))

    if name == "count_documents":
        return {"count": collection.count_documents(op.filter or {})}

    if name == "aggregate":
        pipeline = op.pipeline or []
        # Inject $limit if not already present
        has_limit = any("$limit" in stage for stage in pipeline)
        if not has_limit:
            limit = min(op.limit or MAX_RESULT_DOCS, MAX_RESULT_DOCS)
            pipeline = pipeline + [{"$limit": limit}]
        return list(collection.aggregate(pipeline))

    # ---- Write ----
    if name == "insert_one":
        r = collection.insert_one(op.document or {})
        return {"inserted_id": str(r.inserted_id)}

    if name == "insert_many":
        r = collection.insert_many(op.documents or [])
        return {"inserted_ids": [str(i) for i in r.inserted_ids]}

    if name == "update_one":
        r = collection.update_one(
            op.filter or {},
            op.update or {},
            upsert=op.upsert or False,
        )
        return {
            "matched_count": r.matched_count,
            "modified_count": r.modified_count,
            "upserted_id": str(r.upserted_id) if r.upserted_id else None,
        }

    if name == "update_many":
        r = collection.update_many(
            op.filter or {},
            op.update or {},
            upsert=op.upsert or False,
        )
        return {
            "matched_count": r.matched_count,
            "modified_count": r.modified_count,
        }

    if name == "replace_one":
        r = collection.replace_one(
            op.filter or {},
            op.replacement or {},
            upsert=op.upsert or False,
        )
        return {
            "matched_count": r.matched_count,
            "modified_count": r.modified_count,
        }

    if name == "delete_one":
        r = collection.delete_one(op.filter or {})
        return {"deleted_count": r.deleted_count}

    if name == "delete_many":
        r = collection.delete_many(op.filter or {})
        return {"deleted_count": r.deleted_count}

    raise ValueError(f"Unhandled operation: {name}")
