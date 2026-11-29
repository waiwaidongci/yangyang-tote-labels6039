"""Label-level read-back: current whereabouts plus the full disposition trail,
including the release basis that produced each entry."""
from src.domain import lifecycle
from src.errors import Problem
from src.models import get_repository
from src.services.releases import _suspended_models, live_failing_models


def _gate_context(repo, tx, batch_id, batch):
    """Return (current_release, models_that_block_release_now).

    With an in-use release, blocking means a cited correction suspended the
    model. Without one, blocking means the live recompute gate still fails,
    i.e. those labels are routed back to rescan rather than merely held.
    """
    releases = repo.active_releases(tx, batch_id)
    current = releases[0] if releases else None
    if current is not None:
        return current, sorted(_suspended_models(current))
    labels = repo.list_labels(tx, batch_id)
    return None, live_failing_models(labels, batch["threshold_pct"])


def list_labels(batch_id: str, limit: int, offset: int, gun_model: str | None = None) -> dict:
    repo = get_repository()
    with repo.transaction(batch_id) as tx:
        batch = repo.get_batch(tx, batch_id)
        if batch is None:
            raise Problem(404, "batch_missing", "Batch was not found.")
        labels = repo.list_labels(tx, batch_id)
        current, blocking = _gate_context(repo, tx, batch_id, batch)
        items = []
        for label in labels:
            if gun_model and label["gun_model"] != gun_model:
                continue
            if current is not None:
                disposition = lifecycle.label_disposition(label, [], blocking)
            else:
                disposition = lifecycle.label_disposition(label, blocking, [])
            items.append({
                "label_id": label["id"], "label_code": label["label_code"],
                "gun_model": label["gun_model"], "scan_status": label["scan_status"],
                "latest_scan_event": label["latest_scan_event"],
                "in_use_release": current["version"] if current else None,
                "in_use_release_state": current["state"] if current else None,
                "disposition": disposition,
            })
        total = len(items)
        page = items[offset:offset + limit]
    return {"batch_id": batch_id, "total": total, "offset": offset, "items": page}


def label_detail(batch_id: str, label_code: str) -> dict:
    repo = get_repository()
    with repo.transaction(batch_id) as tx:
        batch = repo.get_batch(tx, batch_id)
        if batch is None:
            raise Problem(404, "batch_missing", "Batch was not found.")
        label = repo.get_label_by_code(tx, batch_id, label_code)
        if label is None:
            raise Problem(404, "label_missing", "That label is not part of the batch.")
        current, blocking = _gate_context(repo, tx, batch_id, batch)
        if current is not None:
            where_now = lifecycle.label_disposition(label, [], blocking)
        else:
            where_now = lifecycle.label_disposition(label, blocking, [])
        history = repo.label_history(tx, label["id"])
    return {
        "batch_id": batch_id,
        "label_id": label["id"],
        "label_code": label["label_code"],
        "gun_model": label["gun_model"],
        "scan_status": label["scan_status"],
        "latest_scan_event": label["latest_scan_event"],
        "in_use_release": current["version"] if current else None,
        "in_use_release_state": current["state"] if current else None,
        "where_now": where_now,
        "history": [
            {"disposition": event["disposition"], "reason": event["reason"],
             "release_id": event["release_id"], "created_at": event["created_at"]}
            for event in history
        ],
    }


def model_status(batch_id: str) -> dict:
    """Live per-model view: bounds under the current effective verdicts and the
    suspension flag inherited from any cited late correction."""
    from src.domain.stats import evaluate_models
    from src.services.releases import _group_stats
    repo = get_repository()
    with repo.transaction(batch_id) as tx:
        batch = repo.get_batch(tx, batch_id)
        if batch is None:
            raise Problem(404, "batch_missing", "Batch was not found.")
        labels = repo.list_labels(tx, batch_id)
        result = evaluate_models(_group_stats(labels), batch["threshold_pct"])
        releases = repo.active_releases(tx, batch_id)
        current = releases[0] if releases else None
        suspended = _suspended_models(current) if current else set()
    models = []
    for stat in result["model_stats"]:
        models.append({
            "gun_model": stat["gun_model"],
            "total": stat["total"], "scanned": stat["scanned"], "bad": stat["bad"],
            "unscanned": stat["unscanned"],
            "lower_bound_pct": float(stat["lower_bound_pct"]),
            "upper_bound_pct": float(stat["upper_bound_pct"]),
            "gate_failed": stat["upper_bound_pct"] > result["threshold_pct"],
            "suspended": stat["gun_model"] in suspended,
        })
    return {"batch_id": batch_id, "threshold_pct": float(batch["threshold_pct"]),
            "latest_event_seq": batch["last_event_seq"], "models": models}
