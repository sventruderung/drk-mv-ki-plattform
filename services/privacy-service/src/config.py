from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    log_level: str = "INFO"
    postgres_host: str = "postgres"
    postgres_port: int = 5432
    postgres_db: str = "drk_platform"
    postgres_user: str = "drk_app"
    postgres_password: str = ""
    ollama_base_url: str = "http://ollama:11434"
    ollama_default_model: str = "qwen3:30b-a3b-instruct-2507-q4_K_M"
    privacy_hmac_key: str = ""
    gliner_model: str = "urchade/gliner_multi_pii-v1"
    gliner_threshold: float = 0.4
    chunk_chars: int = 1200
    classify_timeout: float = 5.0
    report_ttl: float = 900
