"""Evaluation: measure how good retrieval and answers are, instead of guessing.

- Dataset: a list of questions, each with the file(s) that should be found.
  One can be generated automatically from the parsed code (docstrings and
  names), and questions can be added by hand.
- Retrieval evaluation: every question is run through four configurations
  (semantic, keyword, hybrid, hybrid + rerank) and scored with precision,
  recall, hit rate, MRR and nDCG. No LLM is needed, so it costs nothing.
- Answer evaluation (optional): for a few questions the full RAG answer is
  graded by an LLM judge for faithfulness (is it supported by the context?)
  and relevance. 1 - faithfulness is the hallucination rate.
- Each run stores the chunking strategy the index was built with, so runs can
  be compared across strategies (the experiment comparison table).
"""

import json
import random
import re
import time
from datetime import datetime, timezone

from bson import ObjectId
from bson.errors import InvalidId
from fastapi import HTTPException, status

from app.core.config import settings
from app.core.database import get_db
from app.integrations.groq import client as groq
from app.modules.evaluations import metrics
from app.modules.llmops.prompts import get_prompt
from app.modules.llmops.tracer import trace_context
from app.modules.rag import generator, retriever
from app.modules.rag.service import require_ready
from app.modules.repositories.service import get_repo_doc

CONFIGS = [
    {"name": "semantic", "mode": "semantic", "rerank": False},
    {"name": "keyword (BM25)", "mode": "keyword", "rerank": False},
    {"name": "hybrid", "mode": "hybrid", "rerank": False},
    {"name": "hybrid + rerank", "mode": "hybrid", "rerank": True},
]
JUDGE_SAMPLE = 3  # questions graded by the LLM judge (kept small for the free tier)


def _datasets():
    return get_db()["eval_datasets"]


def _runs():
    return get_db()["eval_runs"]


def _oid(value: str, what: str) -> ObjectId:
    try:
        return ObjectId(value)
    except (InvalidId, TypeError):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"{what} not found")


# --------------------------------------------------------------------------- #
# datasets
# --------------------------------------------------------------------------- #
def _dataset_out(doc: dict) -> dict:
    return {
        "id": str(doc["_id"]),
        "repo_id": doc["repo_id"],
        "name": doc["name"],
        "items": doc["items"],
        "created_at": doc["created_at"],
    }


def generate_dataset(owner_id: str, repo_id: str, size: int = 12) -> dict:
    """Build questions from the parsed code: docstrings first, names as a fallback."""
    get_repo_doc(owner_id, repo_id)
    candidates: list[dict] = []
    for cf in get_db()["code_files"].find({"repo_id": repo_id, "parsed": True}):
        if "test" in cf["path"].lower():
            continue
        units = list(cf.get("functions", [])) + list(cf.get("classes", []))
        for unit in units:
            if unit["name"].startswith("_"):
                continue
            doc = (unit.get("docstring") or "").strip().split("\n")[0].rstrip(".")
            if len(doc) > 25:
                # A meaning-based question that does not contain the symbol name.
                question = f"Which code is responsible for this: {doc}?"
            else:
                question = f"Where is `{unit['name']}` implemented and what does it do?"
            candidates.append(
                {"question": question, "expected_paths": [cf["path"]], "target": unit["name"]}
            )
    if not candidates:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "No functions or classes were found to build questions from.",
        )
    random.Random(42).shuffle(candidates)  # fixed seed: same dataset every time
    doc = {
        "owner_id": owner_id,
        "repo_id": repo_id,
        "name": f"Auto-generated ({min(size, len(candidates))} questions)",
        "items": candidates[:size],
        "created_at": datetime.now(timezone.utc),
    }
    doc["_id"] = _datasets().insert_one(doc).inserted_id
    return _dataset_out(doc)


def list_datasets(owner_id: str, repo_id: str) -> list[dict]:
    get_repo_doc(owner_id, repo_id)
    docs = _datasets().find({"owner_id": owner_id, "repo_id": repo_id}).sort("created_at", -1)
    return [_dataset_out(d) for d in docs]


def _owned_dataset(owner_id: str, dataset_id: str) -> dict:
    doc = _datasets().find_one({"_id": _oid(dataset_id, "Dataset"), "owner_id": owner_id})
    if not doc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Dataset not found")
    return doc


def add_item(owner_id: str, dataset_id: str, question: str, expected_paths: list[str]) -> dict:
    doc = _owned_dataset(owner_id, dataset_id)
    known = {
        d["path"] for d in get_db()["repo_files"].find(
            {"repo_id": doc["repo_id"], "path": {"$in": expected_paths}}, {"path": 1}
        )
    }
    missing = [p for p in expected_paths if p not in known]
    if missing:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Unknown file path: {missing[0]}")
    item = {"question": question, "expected_paths": expected_paths, "target": "custom"}
    _datasets().update_one({"_id": doc["_id"]}, {"$push": {"items": item}})
    return _dataset_out(_owned_dataset(owner_id, dataset_id))


def delete_dataset(owner_id: str, dataset_id: str) -> dict:
    doc = _owned_dataset(owner_id, dataset_id)
    _datasets().delete_one({"_id": doc["_id"]})
    return {"detail": "Dataset deleted"}


# --------------------------------------------------------------------------- #
# runs
# --------------------------------------------------------------------------- #
def start_run(owner_id: str, repo_id: str, dataset_id: str, top_k: int, with_judge: bool) -> dict:
    repo = require_ready(owner_id, repo_id)
    dataset = _owned_dataset(owner_id, dataset_id)
    if with_judge:
        groq.require_configured()
    doc = {
        "owner_id": owner_id,
        "repo_id": repo_id,
        "dataset_id": dataset_id,
        "dataset_name": dataset["name"],
        "questions": len(dataset["items"]),
        "top_k": top_k,
        "with_judge": with_judge,
        "chunk_strategy": repo.get("rag_strategy", "code_aware"),
        "chunk_count": repo.get("rag_chunk_count", 0),
        "status": "running",
        "results": [],
        "judge": None,
        "error": None,
        "created_at": datetime.now(timezone.utc),
    }
    doc["_id"] = _runs().insert_one(doc).inserted_id
    return _run_out(doc)


def _judge(owner_id: str, repo_id: str, items: list[dict], top_k: int) -> dict:
    """Grade a few full RAG answers with an LLM judge."""
    system, version = get_prompt("eval_judge")
    scores, details = [], []
    for item in items[:JUDGE_SAMPLE]:
        hits, _ = retriever.retrieve(repo_id, item["question"], top_k, mode="hybrid", rerank=True)
        with trace_context(user_id=owner_id, repo_id=repo_id, kind="eval_answer"):
            answer = generator.answer(item["question"], hits)
        context = generator.build_context(hits)[:5000]
        with trace_context(user_id=owner_id, repo_id=repo_id, kind="eval_judge",
                           prompt_name="eval_judge", prompt_version=version):
            raw = groq.generate(
                f"QUESTION: {item['question']}\n\nCONTEXT:\n{context}\n\nANSWER:\n{answer[:2000]}",
                system=system, model=settings.groq_fast_model, temperature=0.0,
            )
        match = re.search(r"\{.*\}", raw, re.DOTALL)
        try:
            graded = json.loads(match.group(0)) if match else {}
            faithfulness = max(0.0, min(1.0, float(graded["faithfulness"])))
            relevance = max(0.0, min(1.0, float(graded["relevance"])))
        except (ValueError, KeyError, TypeError):
            continue  # the judge did not return usable JSON for this question
        scores.append((faithfulness, relevance))
        details.append({"question": item["question"], "faithfulness": faithfulness, "relevance": relevance})
    if not scores:
        return {"graded": 0}
    faith = sum(s[0] for s in scores) / len(scores)
    return {
        "graded": len(scores),
        "faithfulness": round(faith, 3),
        "answer_relevance": round(sum(s[1] for s in scores) / len(scores), 3),
        "hallucination_rate": round(1 - faith, 3),
        "details": details,
    }


def execute_run(run_id: str) -> None:
    """Background job: score every question under each retrieval configuration."""
    doc = _runs().find_one({"_id": ObjectId(run_id)})
    if not doc:
        return
    try:
        dataset = _datasets().find_one({"_id": ObjectId(doc["dataset_id"])})
        items = dataset["items"]
        results = []
        for config in CONFIGS:
            rows, latencies, per_question = [], [], []
            for item in items:
                start = time.perf_counter()
                hits, _ = retriever.retrieve(
                    doc["repo_id"], item["question"], doc["top_k"],
                    mode=config["mode"], rerank=config["rerank"],
                )
                latencies.append((time.perf_counter() - start) * 1000)
                retrieved = [h["metadata"]["path"] for h in hits]
                row = metrics.score(retrieved, set(item["expected_paths"]))
                rows.append(row)
                per_question.append({
                    "question": item["question"], "expected": item["expected_paths"],
                    "retrieved": retrieved, "hit": bool(row["hit_rate"]),
                })
            results.append({
                "config": config["name"],
                **metrics.average(rows),
                "avg_latency_ms": round(sum(latencies) / len(latencies), 1) if latencies else 0,
                "questions": per_question,
            })
            _runs().update_one({"_id": doc["_id"]}, {"$set": {"results": results}})

        judge = None
        if doc["with_judge"]:
            judge = _judge(doc["owner_id"], doc["repo_id"], items, doc["top_k"])
        _runs().update_one(
            {"_id": doc["_id"]},
            {"$set": {"status": "completed", "results": results, "judge": judge,
                      "finished_at": datetime.now(timezone.utc)}},
        )
    except Exception as exc:  # noqa: BLE001
        _runs().update_one(
            {"_id": doc["_id"]},
            {"$set": {"status": "error", "error": f"{type(exc).__name__}: {exc}"[:300]}},
        )


def _run_out(doc: dict, with_questions: bool = False) -> dict:
    results = doc.get("results", [])
    if not with_questions:
        results = [{k: v for k, v in r.items() if k != "questions"} for r in results]
    return {
        "id": str(doc["_id"]),
        "repo_id": doc["repo_id"],
        "dataset_id": doc["dataset_id"],
        "dataset_name": doc.get("dataset_name", ""),
        "questions": doc.get("questions", 0),
        "top_k": doc["top_k"],
        "chunk_strategy": doc.get("chunk_strategy"),
        "chunk_count": doc.get("chunk_count", 0),
        "status": doc["status"],
        "results": results,
        "judge": doc.get("judge"),
        "error": doc.get("error"),
        "created_at": doc["created_at"],
    }


def list_runs(owner_id: str, repo_id: str) -> list[dict]:
    get_repo_doc(owner_id, repo_id)
    docs = _runs().find({"owner_id": owner_id, "repo_id": repo_id}).sort("created_at", -1).limit(30)
    return [_run_out(d) for d in docs]


def get_run(owner_id: str, run_id: str) -> dict:
    doc = _runs().find_one({"_id": _oid(run_id, "Evaluation run"), "owner_id": owner_id})
    if not doc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Evaluation run not found")
    return _run_out(doc, with_questions=True)
