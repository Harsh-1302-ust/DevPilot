"""Aggregates every module's router into one object that main.py mounts.

Adding a new feature module = write its routes.py, then include it here.
main.py never changes again.
"""

from fastapi import APIRouter

from app.modules.agents.routes import router as agents_router
from app.modules.approvals.routes import router as approvals_router
from app.modules.auth.routes import router as auth_router
from app.modules.chat.routes import router as chat_router
from app.modules.dashboard.routes import router as dashboard_router
from app.modules.evaluations.routes import router as evaluations_router
from app.modules.guardrails.routes import router as guardrails_router
from app.modules.health.routes import router as health_router
from app.modules.ingestion.routes import router as ingestion_router
from app.modules.llmops.routes import router as llmops_router
from app.modules.mcp_a2a.routes import router as mcp_a2a_router
from app.modules.rag.routes import router as rag_router
from app.modules.repositories.routes import router as repositories_router
from app.modules.users.routes import router as users_router

api_router = APIRouter()
api_router.include_router(health_router)
api_router.include_router(auth_router)
api_router.include_router(users_router)
api_router.include_router(dashboard_router)
api_router.include_router(repositories_router)
api_router.include_router(ingestion_router)
api_router.include_router(rag_router)
api_router.include_router(chat_router)
api_router.include_router(agents_router)
api_router.include_router(approvals_router)
api_router.include_router(evaluations_router)
api_router.include_router(guardrails_router)
api_router.include_router(llmops_router)
api_router.include_router(mcp_a2a_router)
