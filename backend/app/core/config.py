from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    mongodb_url: str = "mongodb://localhost:27017"
    mongodb_db_name: str = "devpilot"

    jwt_secret_key: str = "devpilot-local-secret-change-in-production"
    jwt_algorithm: str = "HS256"
    jwt_access_token_expire_minutes: int = 60
    refresh_token_expire_days: int = 7

    # Comma-separated list of browser origins allowed to call the API.
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    # Groq: chat + agent LLM (free tier). Set GROQ_API_KEY in backend/.env only.
    groq_api_key: str = ""
    # The free tier allows 8,000 tokens/minute and 1,000 requests/day PER MODEL,
    # so different jobs use different models to spread the load.
    groq_model: str = "openai/gpt-oss-120b"        # chat / RAG answers, developer agent
    groq_fast_model: str = "openai/gpt-oss-20b"    # query rewrite, planner, reviewer, judge
    groq_alt_model: str = "qwen/qwen3.8-27b"       # analysis / security / testing agents

    # Embeddings + reranker run locally from Hugging Face (free, no key).
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"  # 384-dim, ~90 MB
    reranker_model: str = "cross-encoder/ms-marco-MiniLM-L-6-v2"     # ~90 MB
    rerank_enabled: bool = True

    # Contextual enrichment: an LLM "agent" step that, at index time, writes a one-line
    # context for every chunk (what it is + how it fits the file) and prepends it before
    # embedding. Improves retrieval, but costs one Groq call per chunk; turn off on the
    # free tier for large repos or when GROQ_API_KEY is unset (indexing then skips it).
    enrich_enabled: bool = True

    # Where ChromaDB persists its vector index on disk.
    chroma_dir: str = "chroma_db"

    # Approved changes are written to this virtual branch, never to the original files.
    working_branch: str = "devpilot/changes"

    # Test execution limits (tests run in a temp folder with a hard timeout).
    test_timeout_seconds: int = 120

    # Kept for a later switch to Azure OpenAI; not used by the current code.
    azure_openai_endpoint: str = ""
    azure_openai_api_key: str = ""
    azure_openai_api_version: str = "2024-10-21"
    azure_openai_deployment: str = ""
    azure_openai_embedding_deployment: str = ""

    model_config = {"env_file": ".env", "extra": "ignore"}

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


settings = Settings()
