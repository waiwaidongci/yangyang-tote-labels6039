"""Rescan intake and late-arriving corrections.

Every scan event is an append-only ledger row; labels always point at their
latest effective verdict. A correction that overturns a verdict cited by an
in-use release suspends that release for the label's gun model immediately,
inside the same batch lock. Reprint orders are created on every effective bad
verdict and never blocked by suspension ("重印照派").
"""
from uuid import uuid4

from src.domain import lifecycle
from src.domain.contract import CorrectionInput, ScanResult
from src.enums import Disposition, ScanKind
from src.errors import Problem
from src.models import get_repository


def record_scan(batch_id: str, label_code: str, payload: ScanResult, actor_id: str) -> dict:
    repo = get_repository()
    with repo.transaction(batch_id) as tx:
        batch = _require_batch(repo, tx, batch_id)
        label = _require_label(repo, tx, batch_id, label_code)
        if label["scan_status"] != "unscanned":
            raise Problem(409, "label_already_scanned",
                          "Use the correction endpoint to overturn an existing verdict.")
        event = repo.insert_scan_event(
            tx, batch_id, label["id"], label["gun_model"], payload.result,
            ScanKind.INITIAL.value, None, actor_id, payload.note,
        )
        repo.update_label_scan(tx, label["id"], payload.result, event["seq"])
        reprint = _dispatch_reprint_if_bad(repo, tx, batch, label, event, actor_id)
        if payload.result == "bad":
            repo.insert_label_event(
                tx, batch_id, label["id"], Disposition.REPRINT_DISPATCHED.value,
                f"initial scan event {event['seq']} verdict bad; reprint order dispatched",
                None, actor_id,
            )
    repo.record_audit(actor_id, "scan.recorded", batch_id,
                      {"label_code": label_code, "seq": event["seq"], "result": payload.result,
                       "reprint_id": reprint["id"] if reprint else None})
    return {"event_seq": event["seq"], "label_code": label_code,
            "scan_status": payload.result, "reprint_id": reprint["id"] if reprint else None}


def record_correction(batch_id: str, label_code: str, payload: CorrectionInput, actor_id: str) -> dict:
    repo = get_repository()
    with repo.transaction(batch_id) as tx:
        batch = _require_batch(repo, tx, batch_id)
        label = _require_label(repo, tx, batch_id, label_code)
        if label["scan_status"] == "unscanned" or label["latest_scan_event"] is None:
            raise Problem(409, "label_not_scanned",
                          "Nothing to correct: the label has no prior verdict.")
        previous_seq = label["latest_scan_event"]
        previous = repo.get_event(previous_seq)
        if previous["result"] == payload.result:
            raise Problem(409, "correction_no_change",
                          "The correction must change the effective verdict.")
        event = repo.insert_scan_event(
            tx, batch_id, label["id"], label["gun_model"], payload.result,
            ScanKind.CORRECTION.value, previous_seq, actor_id, payload.note,
        )
        repo.update_label_scan(tx, label["id"], payload.result, event["seq"])
        reprint = _dispatch_reprint_if_bad(repo, tx, batch, label, event, actor_id)

        label_snapshot = [
            {"id": item["id"], "latest_scan_event": item["latest_scan_event"]}
            for item in repo.list_labels(tx, batch_id)
        ]
        suspensions = []
        for release in repo.active_releases(tx, batch_id):
            citations = repo.release_citations(tx, release["id"])
            if lifecycle.correction_impacts_release(
                {"label_id": label["id"], "corrects_seq": previous_seq}, citations, label_snapshot,
            ):
                reason = (f"event {event['seq']} corrected cited event {previous_seq} "
                          f"({previous['result']} -> {payload.result})")
                repo.suspend_release(tx, release["id"], event["seq"], label["gun_model"], reason)
                suspensions.append({"release_id": release["id"], "version": release["version"],
                                    "gun_model": label["gun_model"], "reason": reason})
                repo.insert_label_event(
                    tx, batch_id, label["id"], Disposition.HELD.value,
                    f"release v{release['version']} suspended for model {label['gun_model']}: {reason}",
                    release["id"], actor_id,
                )
        repo.insert_label_event(
            tx, batch_id, label["id"],
            Disposition.REPRINT_DISPATCHED.value if payload.result == "bad" else Disposition.RELEASED.value,
            f"correction event {event['seq']} overturned {previous_seq}: "
            f"{previous['result']} -> {payload.result}",
            None, actor_id,
        )
    repo.record_audit(actor_id, "scan.corrected", batch_id,
                      {"label_code": label_code, "seq": event["seq"],
                       "corrects_seq": previous_seq, "result": payload.result,
                       "suspended_versions": [item["version"] for item in suspensions],
                       "reprint_id": reprint["id"] if reprint else None})
    return {
        "event_seq": event["seq"], "corrects_seq": previous_seq, "label_code": label_code,
        "previous_result": previous["result"], "scan_status": payload.result,
        "suspended": suspensions,
        "reprint_id": reprint["id"] if reprint else None,
    }


def _require_batch(repo, tx, batch_id):
    batch = repo.get_batch(tx, batch_id)
    if batch is None:
        raise Problem(404, "batch_missing", "Batch was not found.")
    return batch


def _require_label(repo, tx, batch_id, label_code):
    label = repo.get_label_by_code(tx, batch_id, label_code)
    if label is None:
        raise Problem(404, "label_missing", "That label is not part of the batch.")
    return label


def _dispatch_reprint_if_bad(repo, tx, batch, label, event, actor_id):
    """重印照派：a bad effective verdict always opens a reprint order, even when
    the model's release is suspended. A flipped bad->ok leaves existing orders
    untouched (they were validly dispatched against the verdict at the time)."""
    if event["result"] != "bad":
        return None
    existing = repo.open_reprint_for_label(tx, label["id"])
    if existing is not None:
        return existing
    return repo.insert_reprint(tx, str(uuid4()), batch["id"], label["id"], event["seq"], actor_id)
