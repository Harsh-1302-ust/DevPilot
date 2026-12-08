"""Guardrail entry points used by chat, RAG and agents.

- check_user_input:  blocks clear prompt-injection attempts before any LLM call.
- scan_context:      flags injected instructions inside retrieved code (indirect
                     injection). The text is kept, because code may legitimately
                     contain such strings, but the event is logged and every
                     prompt tells the model to treat context as data.
- sanitize_for_llm:  removes secrets from text before it is sent to the LLM.
- sanitize_output:   removes secrets and government ids / card numbers from
                     model output before it is shown or stored.

Every finding is written to `guardrail_events` for the security dashboard.
"""

from datetime import datetime, timezone

from fastapi import HTTPException, status

from app.core.database import get_db
from app.modules.guardrails import detectors
from app.modules.llmops.tracer import current_context


def log_event(kind: str, action: str, findings: list[dict], *, user_id: str | None = None,
              repo_id: str | None = None, where: str = "") -> None:
    ctx = current_context()
    get_db()["guardrail_events"].insert_one(
        {
            "user_id": user_id or ctx.get("user_id"),
            "repo_id": repo_id or ctx.get("repo_id"),
            "kind": kind,          # prompt_injection | indirect_injection | secret | pii
            "action": action,      # blocked | flagged | redacted
            "where": where,        # input | context | output | tool:<name> | index
            "findings": findings[:10],
            "created_at": datetime.now(timezone.utc),
        }
    )


def check_user_input(text: str, *, user_id: str | None = None, repo_id: str | None = None) -> None:
    """Raise 400 if the user's message is a clear prompt-injection attempt."""
    findings = detectors.detect_injection(text)
    if not findings:
        return
    if detectors.has_high_severity(findings):
        log_event("prompt_injection", "blocked", findings, user_id=user_id, repo_id=repo_id, where="input")
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Your message looks like a prompt-injection attempt and was blocked. "
            "Please rephrase it as a question about the code.",
        )
    log_event("prompt_injection", "flagged", findings, user_id=user_id, repo_id=repo_id, where="input")


def scan_context(text: str, *, where: str = "context") -> bool:
    """Log indirect-injection patterns found in retrieved/tool content. Returns True if found."""
    findings = detectors.detect_injection(text)
    if findings:
        log_event("indirect_injection", "flagged", findings, where=where)
        return True
    return False


def sanitize_for_llm(text: str, *, where: str = "context") -> str:
    """Strip secrets from text that is about to be sent to the LLM."""
    cleaned, count = detectors.redact_secrets(text)
    if count:
        log_event("secret", "redacted", [{"count": count}], where=where)
    return cleaned


def sanitize_output(text: str, *, where: str = "output") -> str:
    """Strip secrets and sensitive ids from model output."""
    cleaned, secrets = detectors.redact_secrets(text)
    cleaned, pii = detectors.redact_pii(cleaned)
    if secrets:
        log_event("secret", "redacted", [{"count": secrets}], where=where)
    if pii:
        log_event("pii", "redacted", [{"count": pii}], where=where)
    return cleaned


def analyze_text(text: str) -> dict:
    """Run every detector on a piece of text (used by the guardrails playground)."""
    injection = detectors.detect_injection(text)
    redacted, _ = detectors.redact_secrets(text)
    redacted, _ = detectors.redact_pii(redacted)
    return {
        "injection": injection,
        "blocked": detectors.has_high_severity(injection),
        "secrets": detectors.detect_secrets(text),
        "pii": detectors.detect_pii(text),
        "redacted": redacted,
    }


def list_events(user_id: str, limit: int = 100) -> list[dict]:
    docs = get_db()["guardrail_events"].find({"user_id": user_id}).sort("created_at", -1).limit(limit)
    return [
        {
            "id": str(d["_id"]),
            "kind": d["kind"],
            "action": d["action"],
            "where": d.get("where", ""),
            "repo_id": d.get("repo_id"),
            "findings": d.get("findings", []),
            "created_at": d["created_at"],
        }
        for d in docs
    ]


def summary(user_id: str) -> dict:
    pipeline = [
        {"$match": {"user_id": user_id}},
        {"$group": {"_id": {"kind": "$kind", "action": "$action"}, "count": {"$sum": 1}}},
    ]
    rows = list(get_db()["guardrail_events"].aggregate(pipeline))
    return {
        "total": sum(r["count"] for r in rows),
        "by_kind": [
            {"kind": r["_id"]["kind"], "action": r["_id"]["action"], "count": r["count"]}
            for r in rows
        ],
    }
