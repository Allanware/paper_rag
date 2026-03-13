from pathlib import Path

import anthropic
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    anthropic_api_key: str = ""
    anthropic_auth_token: str = ""
    anthropic_base_url: str = ""
    llm_model: str = "claude-sonnet-4-6"
    llm_temperature: float = 0.1
    verifier_model: str = "claude-haiku-4-5-20251001"
    embedding_model: str = "BAAI/bge-m3"
    reranker_model: str = "BAAI/bge-reranker-v2-m3"
    data_dir: Path = Path("./data")
    crossref_email: str = ""
    max_feedback_rounds: int = 1
    feedback_top_k: int = 5
    parse_timeout: int = 300
    jwt_secret: str = ""
    admin_username: str = "admin"
    admin_password: str = ""
    allowed_origins: str = "http://localhost:5173"

    model_config = {"env_file": ".env", "extra": "ignore"}

    @property
    def chroma_dir(self) -> Path:
        return self.data_dir / "chroma"

    @property
    def raw_dir(self) -> Path:
        return self.data_dir / "raw"

    @property
    def bm25_index_path(self) -> Path:
        return self.data_dir / "bm25_index.json"

    @property
    def core_papers_path(self) -> Path:
        return self.data_dir / "core_papers.json"

    @property
    def projects_dir(self) -> Path:
        return self.data_dir / "projects"

    @property
    def ingestion_log_path(self) -> Path:
        return self.data_dir / "ingestion_log.json"

    @property
    def metadata_db_path(self) -> Path:
        return self.data_dir / "metadata.db"

    @property
    def users_db_path(self) -> Path:
        return self.data_dir / "users.db"

    def get_anthropic_client(self) -> anthropic.Anthropic:
        kwargs: dict = {}
        if self.anthropic_base_url:
            kwargs["base_url"] = self.anthropic_base_url
        if self.anthropic_auth_token:
            kwargs["auth_token"] = self.anthropic_auth_token
        elif self.anthropic_api_key:
            kwargs["api_key"] = self.anthropic_api_key
        return anthropic.Anthropic(**kwargs)


settings = Settings()

if not settings.jwt_secret:
    raise RuntimeError("JWT_SECRET must be set in .env — generate with: openssl rand -base64 32")
