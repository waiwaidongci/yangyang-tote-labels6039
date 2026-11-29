"""Batch creation and read-back."""
from uuid import uuid4

from psycopg.errors import UniqueViolation

from src.domain.contract import BatchInput
from src.errors import Problem
from src.models import get_repository


def create_batch(data: BatchInput, actor_id: str) -> dict:
    repo = get_repository()
    codes = [item.label_code for item in data.labels]
    if len(set(codes)) != len(codes):
        raise Problem(422, "duplicate_label", "label_code must be unique within a batch.")
    if repo.get_batch_by_name(data.name) is not None:
        raise Problem(409, "batch_name_conflict", "That batch name already exists.")
    labels = [item.model_dump() for item in data.labels]
    batch_id = str(uuid4())
    try:
        with repo.transaction(batch_id) as tx:
            batch = repo.create_batch(tx, batch_id, data.name, str(data.threshold_pct), labels, actor_id)
    except UniqueViolation:
        raise Problem(409, "batch_name_conflict", "That batch name already exists.") from None
    repo.record_audit(actor_id, "batch.created", batch_id,
                      {"name": data.name, "labels": len(labels),
                       "threshold_pct": float(data.threshold_pct)})
    return summarize(batch, len(labels))


def summarize(batch: dict, label_count: int) -> dict:
    return {
        "id": batch["id"],
        "name": batch["name"],
        "threshold_pct": float(batch["threshold_pct"]),
        "label_count": label_count,
        "last_event_seq": batch.get("last_event_seq", 0),
        "created_at": batch["created_at"],
    }


def get_batch(batch_id: str) -> dict:
    repo = get_repository()
    with repo.transaction(batch_id) as tx:
        batch = repo.get_batch(tx, batch_id)
        if batch is None:
            raise Problem(404, "batch_missing", "Batch was not found.")
        count = len(repo.list_labels(tx, batch_id))
    return summarize(batch, count)


def list_batches(limit: int, offset: int) -> list[dict]:
    return [
        {
            "id": row["id"], "name": row["name"],
            "threshold_pct": float(row["threshold_pct"]),
            "label_count": None,
            "last_event_seq": row["last_event_seq"], "created_at": row["created_at"],
        }
        for row in get_repository().list_batches(limit, offset)
    ]
