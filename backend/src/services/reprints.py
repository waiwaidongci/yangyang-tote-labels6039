"""Reprint orders. Bad verdicts dispatch reprints automatically ("重印照派");
this service exposes the queue and the fulfillment step."""
from src.enums import Disposition, ReprintState
from src.errors import Problem
from src.models import get_repository


def list_reprints(batch_id: str, limit: int, offset: int) -> dict:
    repo = get_repository()
    with repo.transaction(batch_id) as tx:
        if repo.get_batch(tx, batch_id) is None:
            raise Problem(404, "batch_missing", "Batch was not found.")
        rows = repo.list_reprints(tx, batch_id, limit, offset)
        labels = {item["id"]: item for item in repo.list_labels(tx, batch_id)}
    items = [{
        "reprint_id": row["id"], "label_id": row["label_id"],
        "label_code": labels.get(row["label_id"], {}).get("label_code"),
        "gun_model": labels.get(row["label_id"], {}).get("gun_model"),
        "scan_event": row["scan_event"], "state": row["state"],
        "created_at": row["created_at"], "fulfilled_at": row["fulfilled_at"],
    } for row in rows]
    return {"batch_id": batch_id, "offset": offset, "items": items}


def fulfill(batch_id: str, reprint_id: str, actor_id: str) -> dict:
    repo = get_repository()
    with repo.transaction(batch_id) as tx:
        if repo.get_batch(tx, batch_id) is None:
            raise Problem(404, "batch_missing", "Batch was not found.")
        order = repo.fulfill_reprint(tx, reprint_id)
        if order is None:
            existing = repo.get_reprint(reprint_id)
            if existing is None or existing["batch_id"] != batch_id:
                raise Problem(404, "reprint_missing", "Reprint order was not found.")
            raise Problem(409, "reprint_closed", "Reprint order is already fulfilled.")
        label = repo.get_label(tx, order["label_id"])
        repo.insert_label_event(
            tx, batch_id, label["id"], Disposition.REPRINT_FULFILLED.value,
            f"reprint {reprint_id} fulfilled", None, actor_id,
        )
    repo.record_audit(actor_id, "reprint.fulfilled", batch_id,
                      {"reprint_id": reprint_id, "label_id": order["label_id"]})
    return {"reprint_id": reprint_id, "state": ReprintState.FULFILLED.value,
            "fulfilled_at": order["fulfilled_at"]}
