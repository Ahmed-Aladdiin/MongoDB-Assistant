
# MongoDB Database Assistant

A multi-agent conversational chatbot that lets you query and modify a MongoDB database using natural language. Built with **LangGraph**, **LangChain**, **Streamlit**, and **PyMongo**.

---

## Architecture

```mermaid
flowchart TD
    START --> db_init
    db_init --> chat_agent

    chat_agent -->|"operation generated"| query_reviewer
    chat_agent -->|"generate answer"| response_generator

    query_reviewer -->|"invalid"| chat_agent
    query_reviewer -->|"read op"| execute_mongodb
    query_reviewer -->|"write op"| generate_explanation

    generate_explanation --> hitl_approval

    hitl_approval -->|"approved"| execute_mongodb
    hitl_approval -->|"rejected"| chat_agent

    execute_mongodb --> chat_agent

    response_generator -->|"final answer"| END
```

### Nodes

| Node | Responsibility |
|---|---|
| `db_init` | Connects to MongoDB, infers collection schemas, caches context in state |
| `chat_agent` | Understands user messages, generates MongoDB operations |
| `response_generator` | Generate the final human readable response |
| `query_reviewer` | Deterministic validation — collection exists, operation on allowlist, no forbidden operators, non-empty filters for modifying ops |
| `generate_explanation` | Produces a plain-language explanation of a write op for the user |
| `hitl_approval` | Uses LangGraph `interrupt()` to pause and wait for user approval |
| `execute_mongodb` | Executes the validated/approved operation via PyMongo |

---

## Project Structure

```
database_assistant/
├── app.py                      # Streamlit entry point
├── chatbot/
│   ├── graph.py                # LangGraph graph + SQLite checkpointer
│   ├── state.py                # GraphState TypedDict
│   ├── nodes.py                # All node implementations
│   ├── routing.py              # Conditional edge routing functions
│   ├── prompts.py              # System prompts for all agents
│   └── schemas.py              # Pydantic MongoOperation + validation
├── database/
│   ├── mongodb.py              # Connection management
│   ├── operations.py           # PyMongo executor
│   ├── reviewer.py             # Deterministic query reviewer
│   └── schema_inference.py     # Schema sampling utility
├── config/
│   └── settings.py             # Settings (env + SQLite-backed UI settings)
├── tests/
│   └── test_assistant.py       # Pytest test suite
├── .env                        # API keys (never commit to git)
├── pyproject.toml
└── chatbot.db                  # SQLite: LangGraph checkpoints + app settings
```

---

## Setup

### Prerequisites
- Python 3.11+
- `uv` package manager
- A MongoDB instance (local or Atlas)

### Install

```bash
cd database_assistant
uv sync
uv add --optional dev pytest mongomock pytest-asyncio   # for tests
```

### Configure

1. Copy your OpenRouter API key into `.env`:
   ```
   OPENROUTER_API_KEY=sk-or-v1-...
   ```

2. Either set `MONGODB_URI` in `.env` **or** paste it in the **Settings** panel inside the app sidebar.

### Run

```bash
uv run streamlit run app.py
```

The app will open at `http://localhost:8501`.

---

## Features

- **Natural language queries** – ask "Find all orders with status pending" or "How many users are from Cairo?"
- **Multi-step reasoning** – the agent can chain multiple MongoDB operations in a single turn.
- **Human-in-the-loop approval** – every insert/update/delete pauses and asks you to approve before execution.
- **Schema inference** – the agent automatically discovers your collection structure on the first message.
- **Persistent conversations** – LangGraph SQLite checkpointing stores full conversation state; threads survive restarts.
- **Settings panel** – paste your MongoDB URI in the sidebar; it is stored in the local SQLite database.

---

## Supported MongoDB Operations

| Operation | Type |
|---|---|
| `find` | Read |
| `aggregate` | Read |
| `count_documents` | Read |
| `insert_one` | Write (approval required) |
| `insert_many` | Write (approval required) |
| `update_one` | Write (approval required) |
| `update_many` | Write (approval required) |
| `replace_one` | Write (approval required) |
| `delete_one` | Write (approval required) |
| `delete_many` | Write (approval required) |

### Security guardrails

- Operation allowlist – no arbitrary commands
- Empty filters blocked for modifying operations
- `$where`, `$expr` and JavaScript operators are forbidden
- Update operator allowlist (only `$set`, `$unset`, `$inc`, `$push`, etc.)
- Result size capped at 200 documents per query
- Database collection validation at review time

---

## Running Tests

```bash
uv run pytest tests/ -v
```

> Tests use `mongomock` for MongoDB. No real database needed.

---

## LLM Configuration

Uses **OpenRouter** (free tier) via the `langchain-openai` provider. Same credentials as the reference chatbot.

```
model:    openrouter/free
base_url: https://openrouter.ai/api/v1
```
