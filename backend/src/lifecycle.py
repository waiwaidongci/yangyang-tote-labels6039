"""Initialize storage and optional demo fixtures before reporting readiness."""
from contextlib import asynccontextmanager
import logging

from src.config import settings
from src.models import get_repository


@asynccontextmanager
async def lifespan(_app):
    settings.validate()
    if settings.repository_backend == "postgres":
        from src.database import migrate, pool
        pool.open(wait=True)
        try:
            migrate()
            if settings.seed_demo:
                from scripts.seed_demo import seed
                try:
                    seed()
                except Exception:
                    logging.getLogger(__name__).exception("Demo seed failed")
            yield
        finally:
            pool.close()
    else:
        get_repository()
        if settings.seed_demo:
            from scripts.seed_demo import seed
            seed()
        yield
