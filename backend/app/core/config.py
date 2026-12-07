from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    mongodb_url: str = "mongodb://localhost:27017"
    mongodb_db_name: str = "devpilot"

    jwt_secret_key: str = "devpilot-local-secret-change-in-production"
    jwt_algorithm: str = "HS256"
    jwt_access_token_expire_minutes: int = 60

    # Where uploaded / downloaded repositories are extracted on disk.
    storage_dir: str = "storage"

    azure_openai_endpoint: str = ""
    azure_openai_api_key: str = ""
    azure_openai_api_version: str = "2024-10-21"
    azure_openai_deployment: str = ""
    azure_openai_embedding_deployment: str = ""

    model_config = {"env_file": ".env", "extra": "ignore"}


settings = Settings()
