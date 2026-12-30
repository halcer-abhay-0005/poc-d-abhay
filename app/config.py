from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", case_sensitive=False, extra="ignore")

    postgres_db: str = "project_d"
    postgres_user: str = "project_d_admin"
    postgres_password: str = "change-me-local-db-admin-password"

    app_database_url: str = "postgresql+asyncpg://app_api:change-me-local-app-api-password@localhost:5432/project_d"
    worker_database_url: str = "postgresql+asyncpg://app_worker:change-me-local-app-worker-password@localhost:5432/project_d"
    migration_database_url: str = "postgresql+asyncpg://project_d_admin:change-me-local-db-admin-password@localhost:5432/project_d"

    jwt_secret: str = "change-me-generate-a-long-random-secret"
    jwt_expires_minutes: int = 30

    seed_admin_email: str = "admin@example.test"
    seed_admin_password: str = "change-me-local-admin-password"

    ollama_base_url: str = "http://localhost:11434"
    ollama_chat_model: str = "qwen3:8b"
    ollama_embed_model: str = "nomic-embed-text:v1.5"

    embedding_provider: str = "ollama"
    llm_provider: str = "ollama"

    retrieval_mode: str = "hybrid"
    retrieval_threshold: float = 0.35
    retrieval_top_k: int = 5
    classification_batch_size: int = 10
    assessment_max_attempts: int = 2
    chunk_size_tokens: int = 400
    chunk_overlap_tokens: int = 60

    upload_dir: str = "./uploads"
    max_upload_mb: int = 20

    login_rate_limit_email: int = 10
    login_rate_limit_ip: int = 50
    login_rate_window_minutes: int = 15

    log_level: str = "INFO"
    langsmith_tracing: bool = False

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024


_settings: Settings | None = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = Settings()
    return _settings


def reset_settings() -> None:
    global _settings
    _settings = None
