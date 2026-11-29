"""Repository selection. Tests point REPOSITORY_BACKEND=memory at an isolated
in-memory adapter; production defaults to PostgreSQL."""
import os

from src.models.base import Repository
from src.models.memory import MemoryRepository


_backend: Repository | None = None
_memory: MemoryRepository | None = None


def get_repository() -> Repository:
    global _backend, _memory
    if _backend is not None:
        return _backend
    backend = os.getenv("REPOSITORY_BACKEND", "postgres").lower()
    if backend == "memory":
        _memory = MemoryRepository()
        _backend = _memory
    elif backend == "postgres":
        from src.models.postgres import PostgresRepository
        _backend = PostgresRepository()
    else:
        raise RuntimeError(f"Unknown REPOSITORY_BACKEND: {backend}")
    return _backend


def reset_memory() -> None:
    """Test helper: replace the in-memory store with a clean one."""
    global _backend, _memory
    _memory = MemoryRepository()
    _backend = _memory


def shared_memory() -> MemoryRepository:
    repo = get_repository()
    if not isinstance(repo, MemoryRepository):
        raise RuntimeError("shared_memory is only available with REPOSITORY_BACKEND=memory")
    return repo
