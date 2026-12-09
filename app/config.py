import ssl

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    model_config = {"env_file": ".env", "extra": "ignore"}
    database_url: str = "sqlite:///jobs.db"
    # LLM provider: "anthropic" (Claude, via the anthropic SDK) or "openai" (any OpenAI-compatible
    # chat/completions endpoint: Gemini, OpenAI, OpenRouter, Groq, Ollama, LM Studio, ...).
    llm_provider: str = "anthropic"
    llm_base_url: str = ""  # required for "openai", e.g. https://generativelanguage.googleapis.com/v1beta/openai/
    llm_api_key: str = ""  # key for the chosen provider; may be empty for local servers like Ollama
    anthropic_api_key: str = ""  # still honored for llm_provider=anthropic when llm_api_key is empty
    model: str = "claude-sonnet-5-5"  # must be a model ID your provider serves
    scoring_model: str = ""  # empty = use `model`
    min_score: int = 60  # at or above: "To apply"; below: "Not a fit"
    auto_prepare_score: int = 75  # at or above: tailored CV + email made automatically after scoring
    daily_apply_cap: int = 15
    profile_path: str = "profile.json"
    companies_path: str = "companies.json"
    output_dir: str = "output"
    ssl_cert_file: str = ""  # CA bundle for HTTPS-inspecting networks; empty = library defaults
    # Gmail drafts (never sends): address + App Password from Google Account > Security > App passwords
    gmail_address: str = ""
    gmail_app_password: str = ""
    imap_host: str = "imap.gmail.com"
    smtp_host: str = "smtp.gmail.com"  # Send buttons only: used after you review and confirm each email
    smtp_port: int = 465
    followup_days: int = 3  # draft a follow-up this many days after an application is marked applied
    followup_check_seconds: int = 900  # how often the server looks for due follow-ups; 0 disables the loop


settings = Settings()


def tls_verify() -> ssl.SSLContext | bool:
    """`verify=` value for httpx/httpx2 clients: the SSL_CERT_FILE bundle if set, else default."""
    if settings.ssl_cert_file:
        return ssl.create_default_context(cafile=settings.ssl_cert_file)
    return True
