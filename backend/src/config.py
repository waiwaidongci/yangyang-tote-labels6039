"""Configuration is read once by each process."""
import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    database_url: str = os.getenv("DATABASE_URL", "postgresql://lab:lab@localhost:5432/lab")
    jwt_secret: str = os.getenv("JWT_SECRET", "")
    token_seconds: int = int(os.getenv("TOKEN_SECONDS", "3600"))
    seed_demo: bool = os.getenv("SEED_DEMO", "").lower() == "true"
    demo_password: str = os.getenv("DEMO_PASSWORD", "")
    repository_backend: str = os.getenv("REPOSITORY_BACKEND", "postgres").lower()

    def validate(self) -> None:
        if self.repository_backend == "postgres" and len(self.jwt_secret) < 32:
            raise RuntimeError("JWT_SECRET must contain at least 32 characters")
        if self.seed_demo and len(self.demo_password) < 12:
            raise RuntimeError("DEMO_PASSWORD must contain at least 12 characters")


settings = Settings()
