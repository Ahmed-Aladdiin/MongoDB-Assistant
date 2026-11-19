"""
Pydantic schemas for validated MongoDB operations.
"""
from __future__ import annotations

from typing import Any, Dict, Literal, Optional, Union
from pydantic import BaseModel, Field, model_validator

# Supported operations allowlist
READ_OPERATIONS = {"find", "aggregate", "count_documents"}
WRITE_OPERATIONS = {
    "insert_one",
    "insert_many",
    "update_one",
    "update_many",
    "replace_one",
    "delete_one",
    "delete_many",
}
ALL_OPERATIONS = READ_OPERATIONS | WRITE_OPERATIONS

# Allowed update operators
ALLOWED_UPDATE_OPERATORS = {
    "$set", "$unset", "$inc", "$push", "$pull",
    "$addToSet", "$pop", "$rename", "$mul", "$min", "$max",
}

# Forbidden query operators (security)
FORBIDDEN_OPERATORS = {"$where", "$expr"}


class MongoOperation(BaseModel):
    """Structured representation of a MongoDB operation."""

    collection: str = Field(description="Target collection name.")
    operation: str = Field(description="MongoDB operation name.")
    filter: Optional[Dict[str, Any]] = Field(
        default=None,
        description="Query filter document.",
    )
    projection: Optional[Dict[str, Any]] = Field(
        default=None,
        description="Fields to include/exclude (find only).",
    )
    update: Optional[Dict[str, Any]] = Field(
        default=None,
        description="Update document (update operations only).",
    )
    replacement: Optional[Dict[str, Any]] = Field(
        default=None,
        description="Replacement document (replace_one only).",
    )
    document: Optional[Dict[str, Any]] = Field(
        default=None,
        description="Document to insert (insert_one).",
    )
    documents: Optional[list[Dict[str, Any]]] = Field(
        default=None,
        description="Documents to insert (insert_many).",
    )
    pipeline: Optional[list[Dict[str, Any]]] = Field(
        default=None,
        description="Aggregation pipeline (aggregate only).",
    )
    limit: Optional[int] = Field(
        default=100,
        description="Maximum documents to return (find / aggregate).",
        le=500,
    )
    sort: Optional[Dict[str, Any]] = Field(
        default=None,
        description="Sort specification.",
    )
    upsert: Optional[bool] = Field(
        default=False,
        description="Enable upsert for update operations.",
    )

    @model_validator(mode="after")
    def validate_operation(self) -> "MongoOperation":
        op = self.operation
        if op not in ALL_OPERATIONS:
            raise ValueError(
                f"Unsupported operation '{op}'. Allowed: {sorted(ALL_OPERATIONS)}"
            )

        # Reject forbidden query operators anywhere in the filter
        if self.filter:
            _check_forbidden_operators(self.filter)

        # write-op specific guards
        if op in WRITE_OPERATIONS:
            # Disallow empty filters for modifying operations (not insert)
            if op in {
                "update_one", "update_many",
                "replace_one",
                "delete_one", "delete_many",
            }:
                if not self.filter:
                    raise ValueError(
                        f"Operation '{op}' requires a non-empty filter to prevent "
                        "accidental bulk modifications."
                    )

            # Validate update operators
            if op in {"update_one", "update_many"} and self.update:
                for key in self.update:
                    if key.startswith("$") and key not in ALLOWED_UPDATE_OPERATORS:
                        raise ValueError(
                            f"Update operator '{key}' is not allowed. "
                            f"Allowed: {sorted(ALLOWED_UPDATE_OPERATORS)}"
                        )

        return self

    @property
    def is_write(self) -> bool:
        return self.operation in WRITE_OPERATIONS


def _check_forbidden_operators(doc: Any) -> None:
    """Recursively scan a document for forbidden operators."""
    if isinstance(doc, dict):
        for key, value in doc.items():
            if key in FORBIDDEN_OPERATORS:
                raise ValueError(
                    f"Operator '{key}' is not permitted for security reasons."
                )
            _check_forbidden_operators(value)
    elif isinstance(doc, list):
        for item in doc:
            _check_forbidden_operators(item)
