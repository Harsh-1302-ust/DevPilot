"""Live check of the multi-agent team against a running server.

    python -m scripts.team_check            (server on http://localhost:8000)

Uploads the sample project, runs the team, and prints stages, steps and proposals.
"""

import time

from scripts.live import PASSWORD, client, load_state, login, poll, save_state, wait_for_server
from scripts.sample_repo import build_zip

REQUEST = (
    "Analyse this project, identify bugs and security vulnerabilities, "
    "propose fixes, and generate unit tests."
)


def main() -> None:
    wait_for_server()
    c = client()
    try:
        state = load_state()
        headers = login(c, state["email"])
    except Exception:  # noqa: BLE001 - first run: create the test user
        email = f"itest_{int(time.time())}@example.com"
        c.post("/api/auth/register", json={"name": "Itest", "email": email, "password": PASSWORD}).raise_for_status()
        state = {"email": email}
        headers = login(c, email)

    r = c.post("/api/repositories/upload", headers=headers, data={"name": "Sample Shop"},
               files={"file": ("s.zip", build_zip(), "application/zip")})
    r.raise_for_status()
    rid = r.json()["id"]
    repo = poll(lambda: c.get(f"/api/repositories/{rid}", headers=headers).json(),
                lambda x: x["rag_status"] in ("ready", "error") or x["status"] == "error")
    print("ANALYSIS", repo["status"], repo["rag_status"], repo["rag_chunk_count"], repo["error"])
    print("TOP-LEVEL", [n["name"] for n in c.get(f"/api/repositories/{rid}/files", headers=headers).json()])

    r = c.post(f"/api/repositories/{rid}/agent-runs", headers=headers, json={"request": REQUEST, "kind": "team"})
    print("START", r.status_code, r.json().get("status") or r.json())
    run = r.json()["id"]
    save_state({**state, "rid": rid, "team_run": run})

    started = time.time()
    d = poll(lambda: c.get(f"/api/agent-runs/{run}", headers=headers).json(),
             lambda x: x["status"] in ("completed", "error"), interval=4, timeout=1500)
    print("STATUS", d["status"], "secs", round(time.time() - started), "usage", d["usage"], "error", d["error"])
    print("STAGES", [(x["name"], x["status"], x.get("detail", "")[:140]) for x in d["stages"]])
    for step in d["steps"]:
        if step["type"] == "tool_call":
            print("  CALL", step["agent"], step["name"], str(step["args"])[:90])
        elif step["type"] == "tool_result" and step["name"].startswith("propose"):
            print("  RESULT", step["name"], "->", step["text"][:150].replace("\n", " "))
        elif step["type"] == "message":
            print("  MESSAGE", step["agent"], ":", step["text"][:260].replace("\n", " "))
    proposals = c.get(f"/api/proposals?run_id={run}", headers=headers).json()
    print("PROPOSALS", [(p["path"], p["kind"], p["agent"], p["status"], p["additions"], p["deletions"], p["checks"])
                        for p in proposals])
    for p in proposals:
        print("---- DIFF", p["path"])
        print(p["diff"][:1500])
    print("==== FINAL REPORT ====")
    print(d["final_answer"][:2500])


if __name__ == "__main__":
    main()
