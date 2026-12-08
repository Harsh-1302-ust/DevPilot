"""A2A client: discover an agent, delegate a task to it, wait for the result.

This is what one agent uses to work with another, independent agent. It only
knows the other agent's URL: everything else comes from the agent card.

Timeout handling: the client polls `tasks/get`. If the task is not finished
within the time limit, it sends `tasks/cancel` so the remote agent stops, and
reports the timeout to the caller.
"""

import time
import uuid

import httpx

POLL_INTERVAL_SECONDS = 1.0
TERMINAL_STATES = {"completed", "failed", "canceled", "rejected"}


class A2AClientError(Exception):
    pass


def fetch_card(card_url: str) -> dict:
    """Agent discovery: download an agent card."""
    try:
        response = httpx.get(card_url, timeout=10)
        response.raise_for_status()
        return response.json()
    except httpx.HTTPError as exc:
        raise A2AClientError(f"Could not fetch the agent card: {exc}") from exc


def _rpc(url: str, token: str, method: str, params: dict) -> dict:
    payload = {"jsonrpc": "2.0", "id": uuid.uuid4().hex, "method": method, "params": params}
    try:
        response = httpx.post(url, json=payload, headers={"Authorization": f"Bearer {token}"}, timeout=30)
        response.raise_for_status()
        body = response.json()
    except httpx.HTTPError as exc:
        raise A2AClientError(f"A2A request failed: {exc}") from exc
    if "error" in body:
        raise A2AClientError(f"A2A error {body['error'].get('code')}: {body['error'].get('message')}")
    return body["result"]


def delegate(card: dict, token: str, text: str, timeout_seconds: float = 60) -> dict:
    """Send a task to the agent described by `card` and wait for it to finish."""
    url = card["url"]
    message = {
        "kind": "message", "role": "user", "messageId": uuid.uuid4().hex,
        "parts": [{"kind": "text", "text": text}],
    }
    task = _rpc(url, token, "message/send", {"message": message})
    deadline = time.monotonic() + timeout_seconds
    timed_out = False
    while task["status"]["state"] not in TERMINAL_STATES:
        if time.monotonic() >= deadline:
            timed_out = True
            try:
                task = _rpc(url, token, "tasks/cancel", {"id": task["id"]})
            except A2AClientError:
                task = _rpc(url, token, "tasks/get", {"id": task["id"]})  # finished meanwhile
            break
        time.sleep(POLL_INTERVAL_SECONDS)
        task = _rpc(url, token, "tasks/get", {"id": task["id"]})

    artifacts = task.get("artifacts") or []
    result_text = "\n\n".join(
        part.get("text", "") for artifact in artifacts for part in artifact.get("parts", [])
        if part.get("kind") == "text"
    )
    return {"task": task, "result_text": result_text, "timed_out": timed_out}
