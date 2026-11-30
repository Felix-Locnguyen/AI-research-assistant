from pydantic_settings import BaseSettings

class Settings(BaseSettings):
    app_name: str = "Nexus AI"
    env: str = "development"
    database_url: str = ""   # T66: bắt buộc; fail-fast ở connection.py nếu trống
    # T78: local LLM qua OpenAI-compatible endpoint (Ollama mặc định / LM Studio:1234)
    llm_base_url: str = "http://localhost:11434/v1"
    llm_model: str = "qwen2.5:7b"            # Ollama tag (Q4_K_M); LM Studio: id model đã load
    llm_api_key: str = "local"               # server local không kiểm tra — openai lib bắt buộc key
    llm_timeout_seconds: float = 120         # inference local chậm hơn cloud nhiều
    alert_webhook_url: str = ""              # T69: để trống = tắt cảnh báo vận hành
    api_key: str = ""                        # REST API /api — để trống = tắt REST API
    model_config = {"env_file": ".env", "env_file_encoding": "utf-8", "extra": "ignore"}


settings = Settings()