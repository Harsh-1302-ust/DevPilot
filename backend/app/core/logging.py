"""Application logging: one consistent format, plus a per-request log line.

Every request gets a short request id. It is returned in the X-Request-ID
response header and written on the log line, so a user-reported error can be
matched to the server log.
"""

import logging
import time
import uuid

from fastapi import FastAPI, Request

logger = logging.getLogger("devpilot")


def setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s | %(message)s",
        datefmt="%H:%M:%S",
    )
    # These libraries are very chatty at INFO level.
    for noisy in ("httpx", "httpcore", "LiteLLM", "litellm", "chromadb", "sentence_transformers"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def add_request_logging(app: FastAPI) -> None:
    @app.middleware("http")
    async def log_requests(request: Request, call_next):
        request_id = uuid.uuid4().hex[:8]
        request.state.request_id = request_id
        start = time.perf_counter()
        response = await call_next(request)
        elapsed_ms = (time.perf_counter() - start) * 1000
        response.headers["X-Request-ID"] = request_id
        logger.info(
            "%s %s -> %s (%.0f ms) [%s]",
            request.method, request.url.path, response.status_code, elapsed_ms, request_id,
        )
        return response
