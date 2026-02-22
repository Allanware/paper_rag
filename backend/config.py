from pathlib import Path
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    anthropic_api_key: str = ""
    telegram_bot_token: str = ""
    telegram_allowed_user_ids: list[int] = []
    llm_model: str = "claude-sonnet-4-6-20250620"
    embedding_model: str = "BAAI/bge-m3"
    reranker_model: str = "BAAI/bge-reranker-v2-m3"
    data_dir: Path = Path("./data")
    crossref_email: str = ""
    rcs_relevance_threshold: int = 3
    rcs_max_chunks_per_paper: int = 3

    model_config = {"env_file": ".env"}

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
    def projects_path(self) -> Path:
        return self.data_dir / "projects.json"


settings = Settings()
