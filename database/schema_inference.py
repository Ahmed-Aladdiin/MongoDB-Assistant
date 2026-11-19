"""
Schema inference: samples documents from each MongoDB collection and builds
a dict describing the inferred field types and structure.
"""
from __future__ import annotations

from typing import Any

from config.settings import SCHEMA_SAMPLE_SIZE


def infer_type(value: Any) -> str:
    """Return a human-readable type name for a single value."""
    if value is None:
        return "null"
    type_map = {
        bool: "boolean",
        int: "number",
        float: "number",
        str: "string",
        list: "array",
        dict: "object",
        bytes: "binary",
    }
    # Handle PyMongo-specific types gracefully
    type_name = type_map.get(type(value))
    if type_name:
        return type_name
    class_name = type(value).__name__
    if class_name == "ObjectId":
        return "ObjectId"
    if class_name == "datetime":
        return "datetime"
    if class_name == "Decimal128":
        return "decimal"
    return class_name


def merge_types(existing: Any, new: Any) -> Any:
    """Merge two type descriptions, producing a union string if they differ."""
    if existing is None:
        return new
    if isinstance(existing, str) and isinstance(new, str):
        if existing == new:
            return existing
        types = set(existing.split("|")) | {new}
        return "|".join(sorted(types))
    if isinstance(existing, dict) and isinstance(new, dict):
        return merge_schemas(existing, new)
    # Different structural types: stringify union
    return f"{existing}|{new}"


def merge_schemas(a: dict, b: dict) -> dict:
    """Deep-merge two schema dicts."""
    result = dict(a)
    for key, val in b.items():
        result[key] = merge_types(result.get(key), val)
    return result


def infer_schema_from_document(doc: dict) -> dict:
    """Recursively build a schema dict from a single document."""
    schema: dict = {}
    for key, value in doc.items():
        if isinstance(value, dict):
            schema[key] = infer_schema_from_document(value)
        elif isinstance(value, list):
            if value:
                # Infer from first non-None element
                for elem in value:
                    if elem is not None:
                        if isinstance(elem, dict):
                            schema[key] = [infer_schema_from_document(elem)]
                        else:
                            schema[key] = [infer_type(elem)]
                        break
                else:
                    schema[key] = ["null"]
            else:
                schema[key] = []
        else:
            schema[key] = infer_type(value)
    return schema


def infer_collection_schema(
    collection,  # pymongo Collection
    sample_size: int = SCHEMA_SAMPLE_SIZE,
) -> dict:
    """
    Sample up to `sample_size` documents from a collection and merge their schemas.
    Returns an empty dict for empty collections.
    """
    merged: dict = {}
    try:
        cursor = collection.aggregate([{"$sample": {"size": sample_size}}])
        for doc in cursor:
            doc_schema = infer_schema_from_document(doc)
            merged = merge_schemas(merged, doc_schema)
    except Exception:
        # Fallback: sequential find
        try:
            for doc in collection.find({}, limit=sample_size):
                doc_schema = infer_schema_from_document(doc)
                merged = merge_schemas(merged, doc_schema)
        except Exception:
            pass
    return merged


def build_database_context(db) -> dict[str, Any]:
    """
    Connect to a pymongo Database and build the full context dict:
    {
        "collections": ["col1", "col2"],
        "schemas": {
            "col1": { <inferred schema> },
            ...
        }
    }
    """
    try:
        collection_names: list[str] = db.list_collection_names()
    except Exception as exc:
        return {"collections": [], "schemas": {}, "error": str(exc)}

    schemas: dict[str, dict] = {}
    for name in collection_names:
        schemas[name] = infer_collection_schema(db[name])

    return {"collections": collection_names, "schemas": schemas}


def format_context_for_prompt(context: dict) -> str:
    """Format database context into a readable string for LLM prompts."""
    if not context or not context.get("collections"):
        return "No database connected or no collections found."

    lines = ["Available collections and their schemas:\n"]
    for col_name in context["collections"]:
        schema = context.get("schemas", {}).get(col_name, {})
        lines.append(f"Collection: {col_name}")
        if schema:
            for field, ftype in schema.items():
                lines.append(f"  - {field}: {ftype}")
        else:
            lines.append("  (empty collection – no schema inferred)")
        lines.append("")

    return "\n".join(lines)
