from contextlib import asynccontextmanager

# Make Python's TLS use the OS (Windows) certificate store, so HTTPS calls work
# behind a corporate proxy like Zscaler that injects its own root CA. Must run
# before any library opens an HTTPS connection (e.g. the Azure OpenAI client).
import truststore

truststore.inject_into_ssl()

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.database import connect_db, close_db
from app.api.router import api_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    connect_db()
    yield
    close_db()


app = FastAPI(
    title="DevPilot",
    description="Agentic AI Software Engineering Platform",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router)
