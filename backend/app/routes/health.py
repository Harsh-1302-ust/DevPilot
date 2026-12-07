from fastapi import APIRouter

from app.db.mongodb import get_db

router = APIRouter(tags=["Health"])


@router.get("/api/health")
def health_check():
    db = get_db()
    db.command("ping")
    return {"status": "healthy", "database": "connected"}
