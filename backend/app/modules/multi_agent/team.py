"""The multi-agent team: a supervisor that delegates to specialist agents.

    Supervisor
      1. Planner                      -> writes the plan
      2. Code Analysis  ┐ in parallel -> bugs and code-quality findings
         Security       ┘             -> vulnerabilities
      3. Developer                    -> proposes fixes (never applies them)
      4. Tester                       -> proposes unit tests
      5. Reviewer                     -> reviews the proposals
      6. Supervisor report            -> combines everything into one report

Design notes:
- The supervisor is a custom ADK agent (BaseAgent). It runs the specialists in
  a fixed order, which is far more reliable with small open models than letting
  an LLM decide whom to call next. ADK's built-in SequentialAgent is deprecated
  in this ADK version, so the order lives in our own code.
- Shared state: every specialist writes its result to the ADK session state
  under an `output_key` (plan, analysis, security, ...). Later agents receive
  only the state they need, built into their instruction. They do not receive
  the whole conversation (include_contents="none"), which keeps each request
  small enough for the free LLM tier.
- Failure handling: each stage is retried once. If a non-critical stage still
  fails, the run continues and the report says what is missing.
- Least privilege: each specialist gets only the tools its job needs.
- Human in the loop: the developer and tester can only create proposals.
"""

import asyncio
from collections.abc import AsyncGenerator

from google.adk.agents import BaseAgent, LlmAgent, ParallelAgent
from google.adk.agents.invocation_context import InvocationContext
from google.adk.events import Event, EventActions

from app.core.config import settings
from app.core.logging import logger
from app.modules.agents import adk_tools as tools
from app.modules.agents.runtime import after_model, before_model, make_model, set_stage
from app.modules.approvals import service as approvals
from app.modules.guardrails import service as guardrails
from app.modules.llmops.prompts import get_prompt

_STATE_CHARS = 1800  # how much of an earlier agent's output is passed on


def _clip(value, limit: int = _STATE_CHARS) -> str:
    text = str(value or "(not available: this stage produced no output)")
    return text if len(text) <= limit else text[:limit] + " …"


def _instruction(prompt_name: str, *state_keys: str, with_proposals: bool = False):
    """Build an instruction provider: the versioned prompt + the shared state it needs."""

    def provider(ctx) -> str:
        text, _version = get_prompt(prompt_name)
        state = ctx.state
        sections = [text, f"USER REQUEST:\n{_clip(state.get('request'), 1200)}"]
        for key in state_keys:
            sections.append(f"{key.upper()}:\n{_clip(state.get(key))}")
        if with_proposals:
            sections.append("PROPOSED CHANGES:\n" + _proposal_summary(state.get("owner_id"), state.get("run_id")))
        return "\n\n".join(sections)

    return provider


def _proposal_summary(owner_id: str, run_id: str) -> str:
    proposals = approvals.list_proposals(owner_id, run_id=run_id)
    if not proposals:
        return "(no changes were proposed)"
    blocks = []
    for p in proposals[:5]:
        warning = f"\nAutomatic checks: {'; '.join(p.checks)}" if p.checks else ""
        blocks.append(
            f"{p.kind.upper()} {p.path} (+{p.additions}/-{p.deletions}) by {p.agent}\n"
            f"Why: {p.rationale[:200]}{warning}\n{p.diff[:900]}"
        )
    # A diff shows removed lines too, which may hold the very secret being removed.
    return guardrails.sanitize_for_llm("\n\n".join(blocks), where="proposals")


def _agent(name: str, description: str, model: str, prompt: str, state_keys: tuple,
           agent_tools: list, output_key: str, with_proposals: bool = False) -> LlmAgent:
    return LlmAgent(
        name=name,
        description=description,
        model=make_model(model),
        instruction=_instruction(prompt, *state_keys, with_proposals=with_proposals),
        include_contents="none",
        tools=agent_tools,
        output_key=output_key,
        before_model_callback=before_model,
        after_model_callback=after_model,
        before_tool_callback=tools.enforce_tool_policy,
    )


# (stage name, title shown in the UI, state keys it fills, critical?)
# A failed critical stage stops the run; a failed non-critical stage is skipped.
STAGES = [
    ("planner", "Planning", ("plan",), True),
    ("investigation", "Code analysis + security review", ("analysis", "security"), False),
    ("developer", "Proposing fixes", ("development",), False),
    ("tester", "Writing tests", ("testing",), False),
    ("reviewer", "Reviewing proposals", ("review",), False),
    ("supervisor_report", "Final report", ("report",), True),
]


# Stages that only look at proposals. They are skipped when the run has none.
REVIEW_ONLY_STAGES = {"reviewer"}


class SupervisorAgent(BaseAgent):
    """Runs the specialist agents in order, with retries and stage tracking."""

    async def _run_async_impl(self, ctx: InvocationContext) -> AsyncGenerator[Event, None]:
        run_id = ctx.session.state.get("run_id")
        by_name = {agent.name: agent for agent in self.sub_agents}

        for name, title, state_keys, critical in STAGES:
            agent = by_name[name]
            if name in REVIEW_ONLY_STAGES and not approvals.list_proposals(
                ctx.session.state["owner_id"], run_id=run_id
            ):
                set_stage(run_id, name, title, "skipped", "No changes were proposed, so there is nothing to review.")
                continue
            set_stage(run_id, name, title, "running")
            for attempt in (1, 2):
                try:
                    async for event in agent.run_async(ctx):
                        yield event
                    set_stage(run_id, name, title, "completed")
                    break
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Stage %s failed (attempt %s): %s", name, attempt, exc)
                    if attempt == 1:
                        set_stage(run_id, name, title, "retrying", str(exc))
                        await asyncio.sleep(15)
                        continue
                    set_stage(run_id, name, title, "failed", str(exc))
                    if critical:
                        raise
                    # Tell the later agents plainly that this result is missing,
                    # so nobody (including the final report) invents it.
                    missing = {
                        key: f"(The {title.lower()} stage failed and produced no output.)"
                        for key in state_keys if not ctx.session.state.get(key)
                    }
                    if missing:
                        yield Event(
                            author=self.name, invocation_id=ctx.invocation_id,
                            actions=EventActions(state_delta=missing),
                        )


def build_team() -> SupervisorAgent:
    fast, main, alt = settings.groq_fast_model, settings.groq_model, settings.groq_alt_model
    read_only = [tools.search_repository, tools.list_files, tools.read_file,
                 tools.get_function_details, tools.analyze_code, tools.scan_repository]

    planner = _agent(
        "planner", "Breaks the request into a short plan.", fast, "planner_agent", (),
        [tools.list_files, tools.get_dependencies], "plan",
    )
    analysis = _agent(
        "code_analysis", "Finds bugs and code-quality problems.", alt, "analysis_agent", ("plan",),
        read_only, "analysis",
    )
    security = _agent(
        "security", "Finds security vulnerabilities.", fast, "security_agent", ("plan",),
        read_only, "security",
    )
    investigation = ParallelAgent(
        name="investigation",
        description="Runs code analysis and the security review at the same time.",
        sub_agents=[analysis, security],
    )
    developer = _agent(
        "developer", "Proposes code fixes for human approval.", main, "developer_agent",
        ("analysis", "security"),
        [tools.read_file, tools.get_function_details, tools.search_repository,
         tools.propose_edit, tools.propose_new_file],
        "development",
    )
    tester = _agent(
        "tester", "Proposes unit tests for human approval.", alt, "testing_agent", ("development",),
        [tools.read_file, tools.get_function_details, tools.list_files, tools.propose_new_file],
        "testing", with_proposals=True,
    )
    reviewer = _agent(
        "reviewer", "Reviews the proposed changes and tests.", fast, "reviewer_agent", (),
        [tools.read_file], "review", with_proposals=True,
    )
    report = _agent(
        "supervisor_report", "Combines all results into the final report.", main, "supervisor_agent",
        ("plan", "analysis", "security", "development", "testing", "review"), [], "report",
    )
    return SupervisorAgent(
        name="supervisor",
        description="Delegates work to specialist agents and combines their results.",
        sub_agents=[planner, investigation, developer, tester, reviewer, report],
    )
