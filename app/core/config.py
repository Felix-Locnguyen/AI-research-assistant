from pydantic_settings import BaseSettings

class Settings(BaseSettings):
    app_name: str = "Nexus AI"
    env: str = "development"
    database_url: str = ""   # T66: bắt buộc; fail-fast ở connection.py nếu trống
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash"
    alert_webhook_url: str = ""              # T69: để trống = tắt cảnh báo vận hành
    api_key: str = ""                        # REST API /api — để trống = tắt REST API
    model_config = {"env_file": ".env", "env_file_encoding": "utf-8", "extra": "ignore"}


settings = Settings()