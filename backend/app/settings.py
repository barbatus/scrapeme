from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    env_name: str = "development"
    log_level: str = "INFO"

    # Database
    app_db_host: str = "localhost"
    app_db_port: int = 5432
    app_db_username: str = "postgres"
    app_db_password: str = "postgres"  # noqa S105
    app_db_database: str = "scrapeme"
    app_db_ssl: bool = False
    app_db_pool_size: int = 20

    # RabbitMQ
    rabbitmq_host: str = "localhost"
    rabbitmq_port: int = 5672
    rabbitmq_username: str = "guest"
    rabbitmq_password: str = "guest"  # noqa S105
    rabbitmq_vhost: str = "/"

    # Redis
    redis_host: str = "localhost"
    redis_port: int = 6379
    redis_database: int = 0
    redis_password: str = ""

    # LLM Providers
    openrouter_api_key: str
    llm_response_timeout_sec: int = 300
    agent_task_timeout_sec: int = 420

    # Scraper
    proxy_url: str
    proxy_username: str
    proxy_pwd: str
    capsolver_api_key: str
    captcha_token: str
    cdp_url: str  # CDP WebSocket endpoint
    scrape_task_timeout_sec: int = 180

    # Browser sessions
    foxbridge_token: str = ""  # shared by session workers (Foxbridge) and the gateway
    gateway_public_url: str = "ws://localhost:9223"  # where clients reach the CDP gateway
    browser_virtual_display: bool = True  # session browsers run headed on Xvfb (headless if False)

    # FingerprintJS Pro (bot detection testing)
    fpjs_public_key: str = ""
    fpjs_secret_key: str = ""
    fpjs_region: str = "eu"

    # Observability
    sentry_dsn: str = ""
    logfire_token: str = ""

    @property
    def database_url(self) -> str:
        return (
            f"postgresql://{self.app_db_username}:{self.app_db_password}"
            f"@{self.app_db_host}:{self.app_db_port}/{self.app_db_database}"
        )

    @property
    def async_database_url(self) -> str:
        return (
            f"postgresql+asyncpg://{self.app_db_username}:{self.app_db_password}"
            f"@{self.app_db_host}:{self.app_db_port}/{self.app_db_database}"
        )

    @property
    def rabbitmq_url(self) -> str:
        return (
            f"amqp://{self.rabbitmq_username}:{self.rabbitmq_password}"
            f"@{self.rabbitmq_host}:{self.rabbitmq_port}/{self.rabbitmq_vhost}"
        )

    @property
    def redis_url(self) -> str:
        auth = f":{self.redis_password}@" if self.redis_password else ""
        return f"redis://{auth}{self.redis_host}:{self.redis_port}/{self.redis_database}"

    @property
    def is_production(self) -> bool:
        return self.env_name == "production"

    model_config = {"env_file": (".env", ".env.local"), "env_file_encoding": "utf-8", "extra": "ignore"}


settings = Settings()
