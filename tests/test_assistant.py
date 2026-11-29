"""
Test suite for the MongoDB Database Assistant.
Uses mongomock for MongoDB and an in-memory SQLite checkpointer.
"""
from __future__ import annotations

import json
import sqlite3
import sys
import uuid
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

# Ensure project root is on path
_root = Path(__file__).resolve().parent.parent
if str(_root) not in sys.path:
    sys.path.insert(0, str(_root))

from chatbot.schemas import MongoOperation
from chatbot.state import ApprovalStatus, GraphState
from database.reviewer import review_operation
from database.schema_inference import (
    build_database_context,
    infer_collection_schema,
    infer_schema_from_document,
    infer_type,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def sample_db_context():
    return {
        "collections": ["users", "orders"],
        "schemas": {
            "users": {"_id": "ObjectId", "name": "string", "email": "string", "age": "number"},
            "orders": {"_id": "ObjectId", "user_id": "ObjectId", "total": "number", "status": "string"},
        },
    }


@pytest.fixture
def mongo_client():
    """Return a mongomock client with sample data."""
    mongomock = pytest.importorskip("mongomock")
    client = mongomock.MongoClient()
    db = client["testdb"]

    db["users"].insert_many([
        {"name": "Ahmed", "email": "ahmed@example.com", "age": 30},
        {"name": "Sara", "email": "sara@example.com", "age": 25},
    ])
    db["orders"].insert_many([
        {"user_id": "abc123", "total": 100.0, "status": "shipped"},
        {"user_id": "abc123", "total": 50.0, "status": "pending"},
    ])
    return client


@pytest.fixture
def mock_db(mongo_client):
    return mongo_client["testdb"]


# ---------------------------------------------------------------------------
# 1. Schema inference
# ---------------------------------------------------------------------------

class TestSchemaInference:
    def test_infer_type_string(self):
        assert infer_type("hello") == "string"

    def test_infer_type_int(self):
        assert infer_type(42) == "number"

    def test_infer_type_float(self):
        assert infer_type(3.14) == "number"

    def test_infer_type_bool(self):
        assert infer_type(True) == "boolean"

    def test_infer_type_none(self):
        assert infer_type(None) == "null"

    def test_infer_schema_simple_document(self):
        doc = {"name": "Ahmed", "age": 30, "active": True}
        schema = infer_schema_from_document(doc)
        assert schema["name"] == "string"
        assert schema["age"] == "number"
        assert schema["active"] == "boolean"

    def test_infer_schema_nested_document(self):
        doc = {"address": {"city": "Cairo", "zip": "12345"}}
        schema = infer_schema_from_document(doc)
        assert isinstance(schema["address"], dict)
        assert schema["address"]["city"] == "string"

    def test_infer_collection_schema_with_mock(self, mock_db):
        schema = infer_collection_schema(mock_db["users"])
        assert "name" in schema
        assert "email" in schema
        assert schema["name"] == "string"

    def test_empty_collection_returns_empty_schema(self, mock_db):
        schema = infer_collection_schema(mock_db["empty_col"])
        assert schema == {}

    def test_build_database_context(self, mock_db):
        with patch("database.schema_inference.SCHEMA_SAMPLE_SIZE", 5):
            context = build_database_context(mock_db)
        assert "users" in context["collections"]
        assert "orders" in context["collections"]
        assert "schemas" in context


# ---------------------------------------------------------------------------
# 2. MongoOperation validation
# ---------------------------------------------------------------------------

class TestMongoOperationSchema:
    def test_valid_find_operation(self):
        op = MongoOperation(
            collection="users",
            operation="find",
            filter={"name": "Ahmed"},
        )
        assert op.operation == "find"
        assert not op.is_write

    def test_valid_insert_one(self):
        op = MongoOperation(
            collection="users",
            operation="insert_one",
            document={"name": "New User"},
        )
        assert op.is_write

    def test_valid_update_one(self):
        op = MongoOperation(
            collection="users",
            operation="update_one",
            filter={"name": "Ahmed"},
            update={"$set": {"age": 31}},
        )
        assert op.is_write

    def test_unsupported_operation_raises(self):
        with pytest.raises(Exception):
            MongoOperation(collection="users", operation="drop_collection")

    def test_empty_filter_on_update_raises(self):
        with pytest.raises(Exception):
            MongoOperation(
                collection="users",
                operation="update_one",
                filter={},
                update={"$set": {"age": 31}},
            )

    def test_empty_filter_on_delete_raises(self):
        with pytest.raises(Exception):
            MongoOperation(
                collection="users",
                operation="delete_one",
                filter={},
            )

    def test_forbidden_operator_in_filter(self):
        with pytest.raises(Exception):
            MongoOperation(
                collection="users",
                operation="find",
                filter={"$where": "this.age > 25"},
            )

    def test_disallowed_update_operator(self):
        with pytest.raises(Exception):
            MongoOperation(
                collection="users",
                operation="update_one",
                filter={"name": "Ahmed"},
                update={"$eval": "malicious()"},
            )


# ---------------------------------------------------------------------------
# 3. Query Reviewer
# ---------------------------------------------------------------------------

class TestQueryReviewer:
    def test_valid_read_operation(self, sample_db_context):
        raw_op = {"collection": "users", "operation": "find", "filter": {"name": "Ahmed"}}
        result = review_operation(raw_op, sample_db_context)
        assert result["valid"] is True
        assert result["is_write"] is False
        assert result["rejection_reason"] is None

    def test_valid_write_operation(self, sample_db_context):
        raw_op = {
            "collection": "users",
            "operation": "update_one",
            "filter": {"name": "Ahmed"},
            "update": {"$set": {"age": 31}},
        }
        result = review_operation(raw_op, sample_db_context)
        assert result["valid"] is True
        assert result["is_write"] is True

    def test_invalid_collection(self, sample_db_context):
        raw_op = {"collection": "nonexistent", "operation": "find", "filter": {}}
        result = review_operation(raw_op, sample_db_context)
        assert result["valid"] is False
        assert "nonexistent" in result["rejection_reason"]

    def test_unsupported_operation(self, sample_db_context):
        raw_op = {"collection": "users", "operation": "drop"}
        result = review_operation(raw_op, sample_db_context)
        assert result["valid"] is False

    def test_empty_filter_delete_rejected(self, sample_db_context):
        raw_op = {"collection": "users", "operation": "delete_one", "filter": {}}
        result = review_operation(raw_op, sample_db_context)
        assert result["valid"] is False

    def test_aggregate_read_only(self, sample_db_context):
        raw_op = {
            "collection": "orders",
            "operation": "aggregate",
            "pipeline": [{"$group": {"_id": "$status", "count": {"$sum": 1}}}],
        }
        result = review_operation(raw_op, sample_db_context)
        assert result["valid"] is True
        assert result["is_write"] is False


# ---------------------------------------------------------------------------
# 4. MongoDB Operations Executor
# ---------------------------------------------------------------------------

class TestMongoOperations:
    def test_find_returns_documents(self, mock_db):
        from database.operations import execute_operation
        op = MongoOperation(collection="users", operation="find", filter={"name": "Ahmed"})
        with patch("database.operations.get_database", return_value=mock_db):
            result = execute_operation(op)
        assert result["success"] is True
        docs = result["result"]
        assert len(docs) == 1
        assert docs[0]["name"] == "Ahmed"

    def test_count_documents(self, mock_db):
        from database.operations import execute_operation
        op = MongoOperation(collection="users", operation="count_documents", filter={})
        with patch("database.operations.get_database", return_value=mock_db):
            result = execute_operation(op)
        assert result["success"] is True
        assert result["result"]["count"] == 2

    def test_insert_one(self, mock_db):
        from database.operations import execute_operation
        op = MongoOperation(
            collection="users",
            operation="insert_one",
            document={"name": "New User", "age": 22},
        )
        with patch("database.operations.get_database", return_value=mock_db):
            result = execute_operation(op)
        assert result["success"] is True
        assert "inserted_id" in result["result"]

    def test_update_one(self, mock_db):
        from database.operations import execute_operation
        op = MongoOperation(
            collection="users",
            operation="update_one",
            filter={"name": "Ahmed"},
            update={"$set": {"age": 35}},
        )
        with patch("database.operations.get_database", return_value=mock_db):
            result = execute_operation(op)
        assert result["success"] is True
        assert result["result"]["modified_count"] == 1

    def test_delete_one(self, mock_db):
        from database.operations import execute_operation
        op = MongoOperation(
            collection="users",
            operation="delete_one",
            filter={"name": "Sara"},
        )
        with patch("database.operations.get_database", return_value=mock_db):
            result = execute_operation(op)
        assert result["success"] is True
        assert result["result"]["deleted_count"] == 1


# ---------------------------------------------------------------------------
# 5. Routing
# ---------------------------------------------------------------------------

class TestRouting:
    def test_route_after_chat_no_operation(self):
        from chatbot.routing import route_after_chat
        state = GraphState(
            messages=[],
            database_context={},
            operation=None,
            operation_explanation=None,
            approval_status=None,
            execution_result=None,
            db_ops_this_turn=0,
            error=None,
        )
        assert route_after_chat(state) == "response_generator"

    def test_route_after_chat_with_operation(self):
        from chatbot.routing import route_after_chat
        state = GraphState(
            messages=[],
            database_context={},
            operation={"collection": "users", "operation": "find"},
            operation_explanation=None,
            approval_status=None,
            execution_result=None,
            db_ops_this_turn=0,
            error=None,
        )
        assert route_after_chat(state) == "query_reviewer"

    def test_route_after_chat_max_ops_reached(self):
        from chatbot.routing import route_after_chat
        from config.settings import MAX_DB_OPS_PER_TURN
        state = GraphState(
            messages=[],
            database_context={},
            operation={"collection": "users", "operation": "find"},
            operation_explanation=None,
            approval_status=None,
            execution_result=None,
            db_ops_this_turn=MAX_DB_OPS_PER_TURN,
            error=None,
        )
        assert route_after_chat(state) == "response_generator"

    def test_route_after_reviewer_read(self):
        from chatbot.routing import route_after_reviewer
        state = GraphState(
            messages=[],
            database_context={},
            operation={"collection": "users", "operation": "find"},
            operation_explanation=None,
            approval_status=ApprovalStatus.NOT_REQUIRED,
            execution_result=None,
            db_ops_this_turn=0,
            error=None,
        )
        assert route_after_reviewer(state) == "execute_mongodb"

    def test_route_after_reviewer_write(self):
        from chatbot.routing import route_after_reviewer
        state = GraphState(
            messages=[],
            database_context={},
            operation={"collection": "users", "operation": "update_one"},
            operation_explanation=None,
            approval_status=ApprovalStatus.PENDING,
            execution_result=None,
            db_ops_this_turn=0,
            error=None,
        )
        assert route_after_reviewer(state) == "generate_explanation"

    def test_route_after_reviewer_error(self):
        from chatbot.routing import route_after_reviewer
        state = GraphState(
            messages=[],
            database_context={},
            operation=None,
            operation_explanation=None,
            approval_status=None,
            execution_result=None,
            db_ops_this_turn=0,
            error="Invalid collection",
        )
        assert route_after_reviewer(state) == "chat_agent"

    def test_route_after_approval_approved(self):
        from chatbot.routing import route_after_approval
        state = GraphState(
            messages=[],
            database_context={},
            operation={},
            operation_explanation=None,
            approval_status=ApprovalStatus.APPROVED,
            execution_result=None,
            db_ops_this_turn=0,
            error=None,
        )
        assert route_after_approval(state) == "execute_mongodb"

    def test_route_after_approval_rejected(self):
        from chatbot.routing import route_after_approval
        state = GraphState(
            messages=[],
            database_context={},
            operation={},
            operation_explanation=None,
            approval_status=ApprovalStatus.REJECTED,
            execution_result=None,
            db_ops_this_turn=0,
            error=None,
        )
        assert route_after_approval(state) == "chat_agent"
