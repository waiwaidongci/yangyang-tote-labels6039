"""Audit facade over the active repository."""
from src.models import get_repository


def record(actor_id, action, resource, details):
    get_repository().record_audit(actor_id, action, resource, details)


def recent(size):
    return get_repository().recent_audit(size)
