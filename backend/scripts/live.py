"""Small helpers for live tests against a running DevPilot server."""

import json
import os
import time

import httpx

BASE = os.environ.get("DEVPILOT_URL", "http://localhost:8000")
STATE_FILE = os.path.join(os.path.dirname(__file__), ".itest.json")
PASSWORD = "secret12"


def wait_for_server(seconds: int = 60) -> None:
    for _ in range(seconds * 2):
        try:
            if httpx.get(BASE + "/api/health", timeout=2).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.5)
    raise SystemExit(f"Server at {BASE} is not responding")


def client() -> httpx.Client:
    return httpx.Client(base_url=BASE, timeout=180)


def load_state() -> dict:
    with open(STATE_FILE, encoding="utf-8") as fh:
        return json.load(fh)


def save_state(state: dict) -> None:
    with open(STATE_FILE, "w", encoding="utf-8") as fh:
        json.dump(state, fh)


def login(c: httpx.Client, email: str) -> dict:
    r = c.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    r.raise_for_status()
    return {"Authorization": "Bearer " + r.json()["access_token"]}


def poll(fn, done, interval: float = 1.5, timeout: float = 600):
    """Call fn() until done(result) is true; return the last result."""
    deadline = time.time() + timeout
    while True:
        result = fn()
        if done(result) or time.time() > deadline:
            return result
        time.sleep(interval)
