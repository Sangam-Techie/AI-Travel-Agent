
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """
    Application settings loaded from environment variables.

    These can be set in .env file or as environment variables.
    """
    # API settings
    app_name: str = "AI Travel Agent API"
    app_version: str = "1.0.0"
    debug: bool = False

    # Server Settings
    host: str = "0.0.0.0"
    port: int = 8000

    # API keys (already in .env)
    groq_api_key: str
    groq_model: str = "llama-3.3-70b-versatile"
    serpapi_api_key: str  # flight search (Google Flights via SerpApi)
    openweather_api_key: str

    # SerpApi's free plan allows 250 searches a month, so flight searches are capped per day
    # (8 a day is about 240 a month). 0 or less removes the cap.
    flight_searches_per_day: int = 8

    # Agent Settings
    max_agent_iterations: int = 5
    agent_temperature: float = 0.7
    llm_max_tokens: int = 1500

    # Database. Local default matches docker-compose.yml; override with DATABASE_URL in .env
    database_url: str = "postgresql+asyncpg://travel:travel@localhost:5432/travel"

    # Auth. JWT_SECRET has no default on purpose: the app refuses to start without a strong one.
    # Generate one with:  openssl rand -hex 32
    jwt_secret: str = Field(min_length=32)
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 60

    # Rate limits (requests per minute)
    rate_limit_chat_per_minute: int = 20  # per user
    rate_limit_login_per_minute: int = 10  # per IP + email

    # CORS - restrict this in production via the ALLOWED_ORIGINS env var,
    # e.g. ALLOWED_ORIGINS=["https://your-frontend.onrender.com"]
    allowed_origins: list[str]

    model_config = SettingsConfigDict(env_file=".env", case_sensitive=False)


# Create global settings instance
settings = Settings()
