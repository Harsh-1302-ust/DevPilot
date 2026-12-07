"""Aggregates every module's router into one object that main.py mounts.

Adding a new feature module = write its routes.py, then include it here.
main.py never changes again.
"""

from fastapi import APIRouter

from app.modules.health.routes import router as health_router
from app.modules.auth.routes import router as auth_router
from app.modules.users.routes import router as users_router
from app.modules.repositories.routes import router as repositories_router
from app.modules.ingestion.routes import router as ingestion_router

api_router = APIRouter()
api_router.include_router(health_router)
api_router.include_router(auth_router)
api_router.include_router(users_router)
api_router.include_router(repositories_router)
api_router.include_router(ingestion_router)
