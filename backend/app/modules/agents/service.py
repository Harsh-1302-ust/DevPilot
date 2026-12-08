"""Agent runs: start a single-agent or team run, read its progress, build the report."""

from datetime import datetime, timedelta, timezone

from bson import ObjectId
from bson.errors import InvalidId
from fastapi import HTTPException, status

from app.core.audit import audit
from app.core.database import get_db
from app.integrations.groq import client as groq
from app.modules.agents.schemas import RunDetail, RunSummary
from app.modules.guardrails import service as guardrails
from app.modules.rag.service import require_ready

_STALE_AFTER = timedelta(minutes=30)


def _runs():
    return get_db()["agent_runs"]


def _oid(run_id: str) -> ObjectId:
    try:
        return ObjectId(run_id)
    except (InvalidId, TypeError):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Run not found")


def _owned(owner_id: str, run_id: str) -> dict:
    doc = _runs().find_one({"_id": _oid(run_id), "owner_id": owner_id})
    if not doc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Run not found")
    return doc


def _summary_fields(doc: dict) -> dict:
    return {
        "id": str(doc["_id"]),
        "repo_id": doc["repo_id"],
        "kind": doc["kind"],
        "request": doc["request"],
        "status": doc["status"],
        "usage": doc.get("usage", {}),
        "proposal_count": get_db()["change_proposals"].count_documents({"run_id": str(doc["_id"])}),
        "error": doc.get("error"),
        "cancel_requested": bool(doc.get("cancel_requested")),
        "created_at": doc["created_at"],
        "finished_at": doc.get("finished_at"),
    }


def _fail_stale_runs(owner_id: str) -> None:
    """A run left 'running' by a server restart would block new runs forever."""
    cutoff = datetime.now(timezone.utc) - _STALE_AFTER
    _runs().update_many(
        {"owner_id": owner_id, "status": {"$in": ["queued", "running"]}, "created_at": {"$lt": cutoff}},
        {"$set": {"status": "error", "error": "The run was interrupted (server restarted or timed out)."}},
    )


def start_run(owner_id: str, repo_id: str, request: str, kind: str) -> str:
    """Validate and create a run. The caller schedules the background job."""
    from app.modules.agents.runtime import create_run  # heavy imports (ADK) kept lazy

    groq.require_configured()
    require_ready(owner_id, repo_id)
    guardrails.check_user_input(request, user_id=owner_id, repo_id=repo_id)
    _fail_stale_runs(owner_id)
    if _runs().count_documents({"owner_id": owner_id, "status": {"$in": ["queued", "running"]}}):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "An agent run is already in progress. Wait for it to finish (the free LLM "
            "tier cannot serve two runs at once).",
        )
    run_id = create_run(owner_id, repo_id, kind, request)
    audit(owner_id, f"agent.run.{kind}", request[:120], repo_id=repo_id, run_id=run_id)
    return run_id


def execute_run(run_id: str, kind: str) -> None:
    """Background job: build the agent(s) and run them."""
    from app.modules.agents.runtime import run_agent_job

    if kind == "team":
        from app.modules.multi_agent.team import build_team

        run_agent_job(build_team, run_id, max_llm_calls=45, final_author="supervisor_report")
    else:
        from app.modules.agents.single import build_single_agent

        run_agent_job(build_single_agent, run_id, max_llm_calls=12, final_author="devpilot_agent")


def list_runs(owner_id: str, repo_id: str | None = None, limit: int = 30) -> list[RunSummary]:
    _fail_stale_runs(owner_id)
    query: dict = {"owner_id": owner_id}
    if repo_id:
        query["repo_id"] = repo_id
    docs = _runs().find(query, {"steps": 0}).sort("created_at", -1).limit(limit)
    return [RunSummary(**_summary_fields(d)) for d in docs]


def get_run(owner_id: str, run_id: str) -> RunDetail:
    doc = _owned(owner_id, run_id)
    return RunDetail(
        **_summary_fields(doc),
        steps=doc.get("steps", []),
        stages=doc.get("stages", []),
        final_answer=doc.get("final_answer", ""),
    )


def cancel_run(owner_id: str, run_id: str) -> RunDetail:
    """Ask a queued or running agent run to stop. It stops at its next step."""
    doc = _owned(owner_id, run_id)
    if doc["status"] not in ("queued", "running"):
        raise HTTPException(status.HTTP_409_CONFLICT, f"This run is already {doc['status']}")
    _runs().update_one({"_id": doc["_id"]}, {"$set": {"cancel_requested": True}})
    audit(owner_id, "agent.run.cancel", doc["request"][:120], repo_id=doc["repo_id"], run_id=run_id)
    return get_run(owner_id, run_id)


def delete_run(owner_id: str, run_id: str) -> dict:
    doc = _owned(owner_id, run_id)
    if doc["status"] in ("queued", "running"):
        raise HTTPException(status.HTTP_409_CONFLICT, "Cannot delete a run that is still in progress")
    _runs().delete_one({"_id": doc["_id"]})
    return {"detail": "Run deleted"}


def build_report(owner_id: str, run_id: str) -> str:
    """Engineering report (Markdown): the agents' answer plus proposals, tests and usage."""
    from app.modules.approvals import service as approvals
    from app.modules.approvals.testing import latest_test_run

    doc = _owned(owner_id, run_id)
    repo = get_db()["repositories"].find_one({"_id": ObjectId(doc["repo_id"])}) or {}
    usage = doc.get("usage", {})
    lines = [
        f"# DevPilot engineering report — {repo.get('name', 'repository')}",
        "",
        f"- **Request:** {doc['request']}",
        f"- **Run type:** {'multi-agent team' if doc['kind'] == 'team' else 'single agent'}",
        f"- **Status:** {doc['status']}",
        f"- **Started:** {doc['created_at']:%Y-%m-%d %H:%M} UTC",
        f"- **LLM usage:** {usage.get('llm_calls', 0)} calls, {usage.get('input_tokens', 0)} input tokens, "
        f"{usage.get('output_tokens', 0)} output tokens, {usage.get('tool_calls', 0)} tool calls",
        "",
        "## Agent findings",
        "",
        doc.get("final_answer") or f"_No final answer. {doc.get('error') or ''}_",
        "",
    ]
    if doc.get("stages"):
        lines += ["## Stages", "", "| Stage | Status |", "|---|---|"]
        lines += [f"| {s['title']} | {s['status']} |" for s in doc["stages"]]
        lines.append("")

    proposals = approvals.list_proposals(owner_id, run_id=run_id)
    lines += ["## Proposed changes", ""]
    if proposals:
        lines += ["| File | Type | Lines | Status |", "|---|---|---|---|"]
        lines += [f"| `{p.path}` | {p.kind} | +{p.additions} / -{p.deletions} | {p.status} |" for p in proposals]
        lines += ["", "Changes are applied only after human approval, to a separate working branch."]
    else:
        lines.append("No changes were proposed in this run.")
    lines.append("")

    test = latest_test_run(doc["repo_id"])
    lines += ["## Latest test run", ""]
    if test:
        lines.append(
            f"- **Result:** {test['status']} — {test.get('summary', '')} "
            f"({test['source']} files, {test.get('duration_seconds', '?')}s)"
        )
    else:
        lines.append("No tests have been run yet.")
    return "\n".join(lines) + "\n"
