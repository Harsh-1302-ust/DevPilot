"""Monitoring numbers for the LLMOps dashboard, built with MongoDB aggregation pipelines."""

from datetime import datetime, timedelta, timezone

from app.core.database import get_db

DAILY_REQUEST_LIMIT = 1000   # Groq free tier, per model
TOKENS_PER_MINUTE_LIMIT = 8000


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, int(round(pct * (len(ordered) - 1))))
    return round(ordered[index], 1)


def overview(user_id: str, days: int = 14) -> dict:
    db = get_db()
    since = datetime.now(timezone.utc) - timedelta(days=days)
    match = {"user_id": user_id, "created_at": {"$gte": since}}

    totals = list(db["llm_calls"].aggregate([
        {"$match": match},
        {"$group": {
            "_id": None,
            "calls": {"$sum": 1},
            "input_tokens": {"$sum": "$input_tokens"},
            "output_tokens": {"$sum": "$output_tokens"},
            "errors": {"$sum": {"$cond": [{"$eq": ["$status", "error"]}, 1, 0]}},
            "avg_latency_ms": {"$avg": "$latency_ms"},
        }},
    ]))
    total = totals[0] if totals else {"calls": 0, "input_tokens": 0, "output_tokens": 0, "errors": 0, "avg_latency_ms": 0}
    latencies = [d["latency_ms"] for d in db["llm_calls"].find({**match, "status": "ok"}, {"latency_ms": 1})]

    def grouped(field: str) -> list[dict]:
        rows = db["llm_calls"].aggregate([
            {"$match": match},
            {"$group": {
                "_id": f"${field}",
                "calls": {"$sum": 1},
                "tokens": {"$sum": {"$add": ["$input_tokens", "$output_tokens"]}},
                "errors": {"$sum": {"$cond": [{"$eq": ["$status", "error"]}, 1, 0]}},
                "avg_latency_ms": {"$avg": "$latency_ms"},
            }},
            {"$sort": {"calls": -1}},
        ])
        return [
            {"name": r["_id"] or "other", "calls": r["calls"], "tokens": r["tokens"],
             "errors": r["errors"], "avg_latency_ms": round(r["avg_latency_ms"] or 0, 1)}
            for r in rows
        ]

    by_day = db["llm_calls"].aggregate([
        {"$match": match},
        {"$group": {
            "_id": {"$dateToString": {"format": "%Y-%m-%d", "date": "$created_at"}},
            "calls": {"$sum": 1},
            "tokens": {"$sum": {"$add": ["$input_tokens", "$output_tokens"]}},
            "errors": {"$sum": {"$cond": [{"$eq": ["$status", "error"]}, 1, 0]}},
        }},
        {"$sort": {"_id": 1}},
    ])

    # Requests so far today per model, against the free-tier daily limit.
    today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    today_rows = db["llm_calls"].aggregate([
        {"$match": {"user_id": user_id, "created_at": {"$gte": today}}},
        {"$group": {"_id": "$model", "calls": {"$sum": 1}}},
        {"$sort": {"calls": -1}},
    ])

    tools = db["tool_calls"].aggregate([
        {"$match": match},
        {"$group": {
            "_id": "$tool",
            "calls": {"$sum": 1},
            "errors": {"$sum": {"$cond": [{"$eq": ["$status", "error"]}, 1, 0]}},
            "avg_latency_ms": {"$avg": "$latency_ms"},
        }},
        {"$sort": {"calls": -1}},
    ])

    runs = list(db["agent_runs"].aggregate([
        {"$match": {"owner_id": user_id, "created_at": {"$gte": since}}},
        {"$group": {"_id": {"kind": "$kind", "status": "$status"}, "count": {"$sum": 1}}},
    ]))
    finished = sum(r["count"] for r in runs if r["_id"]["status"] in ("completed", "error"))
    completed = sum(r["count"] for r in runs if r["_id"]["status"] == "completed")

    retrieval = list(db["rag_traces"].aggregate([
        {"$match": match},
        {"$group": {"_id": "$mode", "count": {"$sum": 1},
                    "avg_retrieve_ms": {"$avg": "$retrieve_ms"}, "avg_rerank_ms": {"$avg": "$rerank_ms"}}},
    ]))

    return {
        "days": days,
        "totals": {
            "calls": total["calls"],
            "input_tokens": total["input_tokens"],
            "output_tokens": total["output_tokens"],
            "errors": total["errors"],
            "error_rate": round(total["errors"] / total["calls"], 3) if total["calls"] else 0,
            "avg_latency_ms": round(total["avg_latency_ms"] or 0, 1),
            "p50_latency_ms": _percentile(latencies, 0.5),
            "p95_latency_ms": _percentile(latencies, 0.95),
        },
        "by_kind": grouped("kind"),
        "by_model": grouped("model"),
        "by_day": [{"day": r["_id"], "calls": r["calls"], "tokens": r["tokens"], "errors": r["errors"]} for r in by_day],
        "today_by_model": [
            {"model": r["_id"], "calls": r["calls"], "daily_limit": DAILY_REQUEST_LIMIT} for r in today_rows
        ],
        "limits": {"requests_per_day": DAILY_REQUEST_LIMIT, "tokens_per_minute": TOKENS_PER_MINUTE_LIMIT},
        "tools": [
            {"tool": r["_id"], "calls": r["calls"], "errors": r["errors"],
             "avg_latency_ms": round(r["avg_latency_ms"] or 0, 1)}
            for r in tools
        ],
        "agent_runs": {
            "finished": finished,
            "completed": completed,
            "success_rate": round(completed / finished, 3) if finished else None,
            "breakdown": [{"kind": r["_id"]["kind"], "status": r["_id"]["status"], "count": r["count"]} for r in runs],
        },
        "retrieval": [
            {"mode": r["_id"], "count": r["count"],
             "avg_retrieve_ms": round(r["avg_retrieve_ms"] or 0, 1),
             "avg_rerank_ms": round(r["avg_rerank_ms"] or 0, 1)}
            for r in retrieval
        ],
    }


def _call_row(d: dict) -> dict:
    return {
        "id": str(d["_id"]),
        "kind": d.get("kind"),
        "agent": d.get("agent"),
        "model": d.get("model"),
        "prompt": f"{d['prompt_name']} v{d['prompt_version']}" if d.get("prompt_name") else None,
        "input_tokens": d.get("input_tokens", 0),
        "output_tokens": d.get("output_tokens", 0),
        "latency_ms": d.get("latency_ms", 0),
        "status": d.get("status"),
        "error": d.get("error"),
        "trace_id": d.get("trace_id"),
        "input_preview": d.get("input_preview", ""),
        "output_preview": d.get("output_preview", ""),
        "created_at": d["created_at"],
    }


def recent_calls(user_id: str, limit: int = 50) -> list[dict]:
    docs = get_db()["llm_calls"].find({"user_id": user_id}).sort("created_at", -1).limit(limit)
    return [_call_row(d) for d in docs]


def trace(user_id: str, trace_id: str) -> dict:
    """Everything recorded under one trace id: LLM calls and tool calls, in time order."""
    db = get_db()
    calls = [_call_row(d) for d in db["llm_calls"].find({"user_id": user_id, "trace_id": trace_id}).sort("created_at", 1)]
    tools = [
        {"tool": d["tool"], "agent": d.get("agent"), "args": d.get("args", {}), "status": d["status"],
         "latency_ms": d["latency_ms"], "result_preview": d.get("result_preview", ""), "created_at": d["created_at"]}
        for d in db["tool_calls"].find({"user_id": user_id, "trace_id": trace_id}).sort("created_at", 1)
    ]
    return {"trace_id": trace_id, "llm_calls": calls, "tool_calls": tools}
