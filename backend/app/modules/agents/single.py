"""The single DevPilot agent: one LLM with repository tools.

An LLM alone only produces text. An *agent* is an LLM in a loop: it reads the
request, decides which tool to call, reads the result, and repeats until it
can answer. Google ADK runs that loop; we supply the instruction, the model
and the tools.
"""

from google.adk.agents import LlmAgent

from app.core.config import settings
from app.modules.agents import adk_tools as tools
from app.modules.agents.runtime import after_model, before_model, make_model
from app.modules.llmops.prompts import get_prompt


def build_single_agent() -> LlmAgent:
    instruction, _version = get_prompt("single_agent")
    return LlmAgent(
        name="devpilot_agent",
        description="Investigates one repository with read-only tools and answers engineering questions.",
        model=make_model(settings.groq_model),
        instruction=instruction,
        tools=[
            tools.search_repository,
            tools.list_files,
            tools.read_file,
            tools.get_function_details,
            tools.analyze_code,
            tools.scan_repository,
            tools.get_dependencies,
            tools.search_documentation,
            tools.generate_tests,
        ],
        before_model_callback=before_model,
        after_model_callback=after_model,
        before_tool_callback=tools.enforce_tool_policy,
    )
