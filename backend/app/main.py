import os
from contextlib import asynccontextmanager

# Make Python's TLS use the OS (Windows) certificate store, so HTTPS calls work
# behind a corporate proxy like Zscaler that injects its own root CA. Must run
# before any library opens an HTTPS connection (Groq, Hugging Face downloads).
import truststore

truststore.inject_into_ssl()

# LiteLLM (used by the agents) tries to download a price list at import time.
# Behind the proxy that fails slowly, so make it use its bundled copy.
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
# Hugging Face tokenizers warn about forking when used from worker threads.
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

from fastapi import FastAPI  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402

from app.api.router import api_router  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.core.database import close_db, connect_db, ensure_indexes  # noqa: E402
from app.core.exceptions import add_exception_handlers  # noqa: E402
from app.core.logging import add_request_logging, setup_logging  # noqa: E402

setup_logging()


@asynccontextmanager
async def lifespan(app: FastAPI):
    connect_db()
    ensure_indexes()
    yield
    close_db()


app = FastAPI(
    title="DevPilot",
    description="Agentic AI Software Engineering Platform",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Request-ID", "Content-Disposition"],
)
add_request_logging(app)
add_exception_handlers(app)

app.include_router(api_router)
