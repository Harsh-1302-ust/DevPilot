"""MongoDB connection layer.

One MongoClient is created at startup and shared by the whole app. PyMongo's
client keeps a connection pool internally, so every request reuses open
connections instead of opening a new one.
"""

from pymongo import ASCENDING, DESCENDING, MongoClient
from pymongo.database import Database

from app.core.config import settings

client: MongoClient | None = None
db: Database | None = None


def connect_db() -> None:
    global client, db
    client = MongoClient(
        settings.mongodb_url,
        maxPoolSize=50,
        serverSelectionTimeoutMS=5000,
        tz_aware=True,  # datetimes come back with UTC timezone attached
    )
    db = client[settings.mongodb_db_name]
    client.admin.command("ping")


def close_db() -> None:
    global client
    if client:
        client.close()


def get_db() -> Database:
    if db is None:
        raise RuntimeError("Database not connected")
    return db


def ensure_indexes() -> None:
    """Create the indexes the queries rely on. Safe to run on every startup."""
    d = get_db()
    d["users"].create_index("email", unique=True)
    d["refresh_tokens"].create_index("token_hash", unique=True)
    # TTL index: MongoDB deletes expired refresh tokens by itself.
    d["refresh_tokens"].create_index("expires_at", expireAfterSeconds=0)
    d["repositories"].create_index([("owner_id", ASCENDING), ("created_at", DESCENDING)])
    d["repo_files"].create_index([("repo_id", ASCENDING), ("path", ASCENDING)], unique=True)
    d["code_files"].create_index([("repo_id", ASCENDING), ("path", ASCENDING)])
    d["branch_files"].create_index(
        [("repo_id", ASCENDING), ("branch", ASCENDING), ("path", ASCENDING)], unique=True
    )
    d["conversations"].create_index([("owner_id", ASCENDING), ("repo_id", ASCENDING), ("updated_at", DESCENDING)])
    d["messages"].create_index([("conversation_id", ASCENDING), ("created_at", ASCENDING)])
    d["agent_runs"].create_index([("owner_id", ASCENDING), ("created_at", DESCENDING)])
    d["change_proposals"].create_index([("owner_id", ASCENDING), ("status", ASCENDING), ("created_at", DESCENDING)])
    d["change_proposals"].create_index("run_id")
    d["llm_calls"].create_index([("user_id", ASCENDING), ("created_at", DESCENDING)])
    d["llm_calls"].create_index("trace_id")
    d["tool_calls"].create_index([("user_id", ASCENDING), ("created_at", DESCENDING)])
    d["guardrail_events"].create_index([("user_id", ASCENDING), ("created_at", DESCENDING)])
    d["audit_logs"].create_index([("user_id", ASCENDING), ("created_at", DESCENDING)])
    d["prompts"].create_index([("name", ASCENDING), ("version", ASCENDING)], unique=True)
    d["a2a_tasks"].create_index([("owner_id", ASCENDING), ("created_at", DESCENDING)])

    # Accounts created before roles existed: make sure there is one admin.
    if d["users"].count_documents({}) and not d["users"].count_documents({"role": "admin"}):
        first = d["users"].find_one(sort=[("created_at", ASCENDING)])
        d["users"].update_one({"_id": first["_id"]}, {"$set": {"role": "admin"}})
