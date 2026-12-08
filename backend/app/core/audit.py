"""Audit trail: an append-only record of who did what, and when.

Used for approvals, applied changes, test runs, role changes and tool calls
that need accountability. Documents are only ever inserted, never updated.
"""

from datetime import datetime, timezone

from app.core.database import get_db


def audit(user_id: str | None, action: str, target: str = "", **details) -> None:
    get_db()["audit_logs"].insert_one(
        {
            "user_id": user_id,
            "action": action,
            "target": target,
            "details": details,
            "created_at": datetime.now(timezone.utc),
        }
    )


def recent_audit(user_id: str | None, limit: int = 100, repo_id: str | None = None) -> list[dict]:
    query: dict = {}
    if user_id:
        query["user_id"] = user_id
    if repo_id:
        query["details.repo_id"] = repo_id
    docs = get_db()["audit_logs"].find(query).sort("created_at", -1).limit(limit)
    return [
        {
            "id": str(d["_id"]),
            "action": d["action"],
            "target": d.get("target", ""),
            "details": d.get("details", {}),
            "created_at": d["created_at"],
        }
        for d in docs
    ]
