# DevPilot

DevPilot is an AI engineering assistant for code repositories. Add a repository (public GitHub URL or ZIP upload), then:

- **Chat with the code.** Ask questions and get answers grounded in your files, with citations.
- **Run AI agents.** A single agent or a multi-agent team reviews the code for bugs, security issues and missing tests.
- **Approve every change.** Agents never edit your files. They create proposals (diffs) that you approve, reject, or ask to revise. Approved changes go to a separate working branch that you can roll back or export as a ZIP.
- **Monitor the AI.** Track LLM calls, token usage, latency, guardrail events and retrieval quality.

## Tech stack

| Layer | Technology |
|---|---|
| Frontend | React 18, Vite, Tailwind CSS v4, React Router, Axios (plain JavaScript) |
| Backend | FastAPI, PyMongo, Pydantic |
| Database | MongoDB (users, repositories, files, chats, agent runs, proposals, logs) |
| Auth | JWT (HS256) with bcrypt password hashing |
| LLM | Groq (`openai/gpt-oss-120b`, `openai/gpt-oss-20b`, `qwen/qwen3.8-27b`) |
| RAG framework | LangChain: `ChatGroq`, prompt templates, `Chroma`, `EnsembleRetriever`, `HuggingFaceEmbeddings`, `HuggingFaceCrossEncoder`, text splitters |
| Agents | Google ADK, with LiteLLM as the bridge to Groq (agents do not use LangChain) |
| Embeddings and reranking | Local Hugging Face models (`all-MiniLM-L6-v2`, `ms-marco-MiniLM-L-6-v2`), no API key |
| Vector store | ChromaDB (persisted locally), through LangChain's `Chroma` wrapper |
| Keyword search | BM25 scoring with `rank-bm25`, wrapped in a LangChain retriever |
| Hybrid search | LangChain `EnsembleRetriever`, using Reciprocal Rank Fusion (rank positions only) |
| Protocols | MCP (tool server and client), A2A (agent cards and JSON-RPC tasks) |

## How it works

1. **Add a repository.** The backend clones a public GitHub repo (shallow, into a temp folder) or extracts an uploaded ZIP. Visible text files are stored in MongoDB. Secret files (`.env`, `*.pem`, `*.key`, `id_rsa`, and similar) are never stored. The temp folder is deleted.
2. **Analyze.** In the background:
   - **Ingestion** scans the files and parses Python with `ast`, recording functions, classes, imports and line ranges.
   - **Indexing** splits the code into chunks (one per function or class where possible), embeds them locally through LangChain, and stores them in ChromaDB.
3. **Chat.** Each question is rewritten to be standalone (using the last few messages), searched with hybrid retrieval (semantic plus BM25), optionally reranked, and answered by a LangChain chain (prompt, then `ChatGroq`, then parser) using only the retrieved chunks. Answers stream to the browser. The backend stores the citations with each answer, but the chat page does not display them. Recent messages of each conversation are cached in the backend process, so follow-up questions do not re-read the history from MongoDB every time.
4. **Agents.** A run executes in a background thread and records each thought, tool call and result, so the UI can show progress live.
   - *Single agent:* one agent with read-only tools.
   - *Team:* a Planner, then Code Analysis and Security in parallel, then a Developer, a Tester, a Reviewer, and a Supervisor report. Each agent has only the tools it needs.
5. **Review.** Proposals are checked automatically (Python syntax, possible secrets) and shown as diffs. Apply writes to `devpilot/changes`, with a conflict check. Rollback restores the previous content. Tests can be run on the working branch in a subprocess with a timeout, only after you confirm.
6. **Guardrails and audit.** Prompt-injection attempts are blocked. Secrets are redacted before text reaches the LLM and from its output. Every action is written to an audit log.

## Project structure

```
DevPilot/
├── backend/
│   ├── app/
│   │   ├── main.py              # FastAPI app, CORS, lifespan
│   │   ├── api/router.py        # Mounts every module's router
│   │   ├── core/                # config, database, security, logging, audit
│   │   ├── integrations/        # groq (client + LangChain chat_models), huggingface (embeddings, reranker)
│   │   └── modules/             # one folder per feature: routes, service, schemas
│   │       ├── auth/  users/  repositories/  ingestion/  rag/  chat/
│   │       ├── agents/  multi_agent/  approvals/  guardrails/
│   │       ├── llmops/  evaluations/  mcp_a2a/  dashboard/
│   ├── mcp_server/              # MCP server exposing repo tools
│   ├── scripts/                 # helper scripts
│   ├── tests/                   # pytest suites
│   └── requirements.txt
└── frontend/
    └── src/
        ├── api/client.js        # Axios instance with JWT interceptor
        ├── auth/AuthContext.jsx
        ├── components/          # Layout, RagPanel, RepoPicker, ui
        └── pages/               # Dashboard, Repositories, RepoDetail, Chat,
                                 # Agents, Approvals, Monitoring, Login, Register
```

## Prerequisites

- Python 3.11+ (the project uses a virtual environment at `DevPilot/venv`)
- Node.js 18+ and npm
- MongoDB running locally on `mongodb://localhost:27017`
- `git` on the PATH (used to clone GitHub repositories)
- A free Groq API key from [console.groq.com](https://console.groq.com)
- About 8 GB RAM. The first run downloads two small Hugging Face models (~180 MB total).

## Setup

### 1. Backend

```bash
cd DevPilot
python -m venv venv
venv\Scripts\activate          # Windows
pip install -r backend/requirements.txt
```

Create `backend/.env`:

```env
MONGODB_URL=mongodb://localhost:27017
MONGODB_DB_NAME=devpilot
JWT_SECRET_KEY=replace-with-a-long-random-string
GROQ_API_KEY=your-groq-key
```

Start the API:

```bash
cd backend
../venv/Scripts/python.exe -m uvicorn app.main:app --port 8000
```

Interactive API docs are at http://localhost:8000/docs.

### 2. Frontend

```bash
cd frontend
npm install
```

Create `frontend/.env` so the frontend knows where the API is:

```env
VITE_API_URL=http://localhost:8000
```

Start the dev server:

```bash
npm run dev
```

Open http://localhost:5173. The backend's CORS allowlist includes this origin by default. If you run the API on a different port, update `VITE_API_URL` to match.

## Configuration

All settings live in `backend/app/core/config.py` and can be overridden in `backend/.env`.

| Setting | Default | Purpose |
|---|---|---|
| `MONGODB_URL` / `MONGODB_DB_NAME` | `mongodb://localhost:27017` / `devpilot` | Database connection |
| `JWT_SECRET_KEY` | placeholder | **Change this.** Signs login tokens |
| `JWT_ACCESS_TOKEN_EXPIRE_MINUTES` | `60` | Login token lifetime |
| `CORS_ORIGINS` | `http://localhost:5173,http://127.0.0.1:5173` | Browser origins allowed to call the API |
| `GROQ_API_KEY` | empty | Required for chat and agents |
| `GROQ_MODEL` / `GROQ_FAST_MODEL` / `GROQ_ALT_MODEL` | see config | Models for answers, quick tasks and analysis |
| `RERANK_ENABLED` | `true` | Set `false` on low-memory machines |
| `CHROMA_DIR` | `chroma_db` | Where the vector index is stored |
| `WORKING_BRANCH` | `devpilot/changes` | Name of the branch that approved changes go to |
| `TEST_TIMEOUT_SECONDS` | `120` | Hard limit for test runs |

Never commit `.env` files or print API keys in logs.

## Using DevPilot

1. Register, then log in.
2. On **Repositories**, add a public GitHub URL or upload a ZIP. Wait for status to reach *indexed*.
3. On the repository page, build the **RAG index** and wait for *ready*.
4. Use **Chat** to ask questions about the code.
5. On **Agents**, start a single-agent or team run. Watch its steps and stages live.
6. On **Approvals**, review each proposed change: approve, reject, request a revision, apply, or roll back.
7. On **Monitoring**, review LLM usage, guardrail events and evaluation results.

## Running tests

```bash
cd backend
../venv/Scripts/python.exe -m pytest
```

The test suites cover auth, repositories, ingestion, RAG and chat, approvals, guardrails, and evaluations, LLMOps and A2A. The tests replace the embedding model and the chat model with fakes, and they turn the reranker off, so they run without downloads or API calls.

Known failing test: `tests/test_guardrails.py::test_sensitive_id_redaction_uses_checksum`. The PII redaction counts two matches where the test expects one. This is not yet fixed.

## Security notes

- Use **public repositories only** with the free Groq tier. Retrieved code is sent to Groq for answers and agent runs. Embeddings and reranking run locally.
- Agents cannot modify repository files. Only approved proposals reach the working branch, and only after a human decision.
- Every API call is scoped to the logged-in user through an `owner_id` check.
- Test execution runs repository code, so it requires explicit confirmation and runs under a timeout.

## Status

Built: authentication with access and refresh tokens (refresh tokens rotate, and logout revokes them), repository ingestion, RAG chat with hybrid retrieval and reranking (built on LangChain), single and multi-agent runs, human-in-the-loop approvals, guardrails, LLMOps tracing, evaluations, MCP and A2A endpoints. Some admin-only endpoints, such as prompt versioning, are restricted to admins.

Not yet done:
- Reranking is built but off in the chat page (the page sends `rerank: false`).
- Advanced RAG steps: multi-query or HyDE retrieval, parent-child context (returning the whole class or file around a match), MMR diversity, context compression, a faithfulness check on answers, and a corrective retry when retrieval is weak.
- JavaScript and TypeScript deep parsing. Only file-level metadata is stored for non-Python files, even though the chunker mentions those languages.
