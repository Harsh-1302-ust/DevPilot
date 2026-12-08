"""One endpoint that gathers everything the dashboard page shows."""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends

from app.core.audit import recent_audit
from app.core.database import get_db
from app.core.security import get_current_user
from app.integrations.groq import client as groq

router = APIRouter(prefix="/api/dashboard", tags=["Dashboard"])


@router.get("")
def dashboard(current_user: dict = Depends(get_current_user)):
    db = get_db()
    user_id = current_user["user_id"]

    repos = list(db["repositories"].find({"owner_id": user_id}).sort("created_at", -1))
    files = functions = classes = chunks = 0
    for r in repos:
        stats = r.get("index_stats") or {}
        files += r.get("file_count", 0)
        functions += stats.get("functions", 0)
        classes += stats.get("classes", 0)
        chunks += r.get("rag_chunk_count", 0)

    names = {str(r["_id"]): r["name"] for r in repos}
    runs = db["agent_runs"].find({"owner_id": user_id}, {"steps": 0}).sort("created_at", -1).limit(6)
    today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    usage = list(db["llm_calls"].aggregate([
        {"$match": {"user_id": user_id, "created_at": {"$gte": today}}},
        {"$group": {"_id": None, "calls": {"$sum": 1},
                    "tokens": {"$sum": {"$add": ["$input_tokens", "$output_tokens"]}}}},
    ]))

    return {
        "llm_configured": groq.is_configured(),
        "counts": {
            "repositories": len(repos),
            "ready_repositories": sum(1 for r in repos if r.get("rag_status") == "ready"),
            "files": files,
            "functions": functions,
            "classes": classes,
            "chunks": chunks,
            "pending_approvals": db["change_proposals"].count_documents({"owner_id": user_id, "status": "pending"}),
            "conversations": db["conversations"].count_documents({"owner_id": user_id}),
            "guardrail_events": db["guardrail_events"].count_documents({"user_id": user_id}),
        },
        "today": {
            "llm_calls": usage[0]["calls"] if usage else 0,
            "tokens": usage[0]["tokens"] if usage else 0,
        },
        "repositories": [
            {
                "id": str(r["_id"]), "name": r["name"], "source_type": r["source_type"],
                "file_count": r.get("file_count", 0), "status": r["status"],
                "rag_status": r.get("rag_status", "none"), "rag_progress": r.get("rag_progress", 0),
                "created_at": r["created_at"],
            }
            for r in repos[:6]
        ],
        "recent_runs": [
            {
                "id": str(d["_id"]), "repo_id": d["repo_id"], "repo_name": names.get(d["repo_id"], "deleted"),
                "kind": d["kind"], "request": d["request"][:120], "status": d["status"],
                "created_at": d["created_at"],
            }
            for d in runs
        ],
        "activity": recent_audit(user_id, 10),
    }
