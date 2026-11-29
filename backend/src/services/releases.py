"""Recompute and publish.

Recompute builds per-model bounds from every label's *current effective*
verdict. Publish is only allowed when the recompute watermark equals the
batch's last scan event: a recompute that missed any correction is rejected, so
a stale calculation can never restore held labels. All batch writes are
serialized by the repository transaction lock.
"""
from uuid import uuid4

from src.domain import lifecycle
from src.domain.stats import evaluate_models
from src.enums import Disposition, EvaluationDecision
from src.errors import Problem
from src.models import get_repository


def _group_stats(labels: list[dict]) -> list[dict]:
    groups: dict[str, dict] = {}
    for label in labels:
        group = groups.setdefault(label["gun_model"],
                                  {"gun_model": label["gun_model"], "total": 0, "scanned": 0, "bad": 0})
        group["total"] += 1
        if label["scan_status"] in ("ok", "bad"):
            group["scanned"] += 1
        if label["scan_status"] == "bad":
            group["bad"] += 1
    return sorted(groups.values(), key=lambda item: item["gun_model"])


def recompute(batch_id: str, actor_id: str) -> dict:
    repo = get_repository()
    with repo.transaction(batch_id) as tx:
        batch = repo.get_batch(tx, batch_id)
        if batch is None:
            raise Problem(404, "batch_missing", "Batch was not found.")
        labels = repo.list_labels(tx, batch_id)
        watermark = batch["last_event_seq"]
        result = evaluate_models(_group_stats(labels), batch["threshold_pct"])
        evaluation = repo.insert_evaluation(
            tx, str(uuid4()), batch_id, watermark, str(batch["threshold_pct"]),
            result["decision"], result["model_stats"], actor_id,
        )
        # 改送复扫：上界超阈值的型号，其非坏码签记录复扫去向（坏码签已走重印）。
        for label in labels:
            if label["gun_model"] in result["failing_models"] and label["scan_status"] != "bad":
                repo.insert_label_event(
                    tx, batch_id, label["id"], Disposition.RESCAN_ROUTED.value,
                    f"model {label['gun_model']} upper bound exceeded "
                    f"{float(batch['threshold_pct'])}% at watermark {watermark}; routed to rescan",
                    None, actor_id,
                )
    repo.record_audit(actor_id, "evaluation.computed", batch_id,
                      {"evaluation_id": evaluation["id"], "watermark_seq": watermark,
                       "decision": result["decision"],
                       "failing_models": result["failing_models"]})
    return _evaluation_view(batch, evaluation, result)


def _evaluation_view(batch, evaluation, result):
    return {
        "evaluation_id": evaluation["id"],
        "batch_id": batch["id"],
        "watermark_seq": evaluation["watermark_seq"],
        "latest_event_seq": batch["last_event_seq"],
        "watermark_current": lifecycle.watermark_covers(
            evaluation["watermark_seq"], batch["last_event_seq"]),
        "threshold_pct": float(evaluation["threshold_pct"]),
        "decision": result["decision"],
        "failing_models": result["failing_models"],
        "model_stats": [_stat_view(item) for item in result["model_stats"]],
    }


def _stat_view(item):
    return {
        "gun_model": item["gun_model"],
        "total": item["total"], "scanned": item["scanned"], "bad": item["bad"],
        "unscanned": item["unscanned"],
        "lower_bound_pct": float(item["lower_bound_pct"]),
        "upper_bound_pct": float(item["upper_bound_pct"]),
    }


def publish(batch_id: str, actor_id: str) -> dict:
    repo = get_repository()
    with repo.transaction(batch_id) as tx:
        batch = repo.get_batch(tx, batch_id)
        if batch is None:
            raise Problem(404, "batch_missing", "Batch was not found.")
        labels = repo.list_labels(tx, batch_id)
        watermark = batch["last_event_seq"]
        result = evaluate_models(_group_stats(labels), batch["threshold_pct"])
        if result["decision"] != EvaluationDecision.RELEASE_ELIGIBLE.value:
            raise Problem(
                409, "gate_not_met",
                "Upper bound exceeds threshold for models: "
                + ", ".join(result["failing_models"]) + ". Route them to rescan first.",
            )
        evaluation = repo.insert_evaluation(
            tx, str(uuid4()), batch_id, watermark, str(batch["threshold_pct"]),
            result["decision"], result["model_stats"], actor_id,
        )
        prior = repo.active_releases(tx, batch_id)
        predecessor_ids = {release["id"] for release in prior}
        version = (max((release["version"] for release in repo.list_releases(tx, batch_id)), default=0) + 1)
        release_id = str(uuid4())
        citations = lifecycle.cited_event_seqs(labels)
        release = repo.insert_release(
            tx, release_id, batch_id, version, evaluation["id"], watermark,
            str(batch["threshold_pct"]), result["model_stats"], citations, actor_id,
        )
        # Only versions that were in use before this insert are superseded; the
        # newly created release must never supersede itself.
        superseded = repo.supersede_releases(tx, batch_id, release_id, predecessor_ids)

        # Current dispositions under the new release. Gate-passing means no model
        # is in failing_models; bad labels still go to reprint, the rest release.
        dispositions = _write_dispositions(repo, tx, batch_id, labels, result["failing_models"],
                                           suspended_models=set(), release_id=release_id, actor_id=actor_id)
    repo.record_audit(actor_id, "release.published", batch_id,
                      {"release_id": release_id, "version": version,
                       "watermark_seq": watermark, "cited_events": sorted(citations),
                       "superseded_versions": superseded})
    return release_view(repo, batch_id, version)


def _write_dispositions(repo, tx, batch_id, labels, failing_models, suspended_models,
                        release_id, actor_id):
    outcomes = []
    for label in labels:
        disposition = lifecycle.label_disposition(label, failing_models, list(suspended_models))
        reason = lifecycle.disposition_reason(label, failing_models, list(suspended_models))
        repo.insert_label_event(tx, batch_id, label["id"], disposition, reason, release_id, actor_id)
        outcomes.append({"label_id": label["id"], "label_code": label["label_code"],
                         "gun_model": label["gun_model"], "scan_status": label["scan_status"],
                         "disposition": disposition, "reason": reason})
    return outcomes


def release_view(repo, batch_id, version):
    with repo.transaction(batch_id) as tx:
        release = next((item for item in repo.list_releases(tx, batch_id)
                        if item["version"] == version), None)
        if release is None:
            raise Problem(404, "release_missing", "Release version was not found.")
        labels = repo.list_labels(tx, batch_id)
        batch = repo.get_batch(tx, batch_id)
        suspended_models = _suspended_models(release)
        dispositions = []
        for label in labels:
            disposition = lifecycle.label_disposition(label, _failing_models(release), suspended_models)
            dispositions.append({
                "label_id": label["id"], "label_code": label["label_code"],
                "gun_model": label["gun_model"], "scan_status": label["scan_status"],
                "latest_scan_event": label["latest_scan_event"],
                "disposition": disposition,
                "reason": lifecycle.disposition_reason(label, _failing_models(release), suspended_models),
            })
    return {
        "release_id": release["id"],
        "batch_id": batch_id,
        "version": release["version"],
        "state": release["state"],
        "watermark_seq": release["watermark_seq"],
        "latest_event_seq": batch["last_event_seq"],
        "watermark_current": lifecycle.watermark_covers(release["watermark_seq"],
                                                        batch["last_event_seq"]),
        "threshold_pct": float(release["threshold_pct"]),
        "basis": {
            "evaluation_id": release["evaluation_id"],
            "model_stats": [_stat_view(item) for item in release["model_stats"]],
            "cited_event_seqs": sorted(release["citations"]),
        },
        "suspensions": [
            {"event_seq": item["event_seq"], "gun_model": item["gun_model"],
             "reason": item["reason"], "created_at": item["created_at"]}
            for item in release.get("suspensions", [])
        ],
        "suspended_models": sorted(suspended_models),
        "dispositions": sorted(dispositions, key=lambda item: item["label_code"]),
        "created_at": release["created_at"],
        "updated_at": release["updated_at"],
    }


def _failing_models(release):
    # A release row only exists when every model passed the gate at publication,
    # so its snapshot never contains a failing model. Later gate failures are
    # expressed as suspensions (tracked separately), not as release-level stats.
    return []


def live_failing_models(labels, threshold_pct):
    """Models whose current-effective-verdict bounds fail the gate right now."""
    return evaluate_models(_group_stats(labels), threshold_pct)["failing_models"]


def _suspended_models(release):
    return {item["gun_model"] for item in release.get("suspensions", [])}


def list_releases(batch_id: str):
    repo = get_repository()
    with repo.transaction(batch_id) as tx:
        if repo.get_batch(tx, batch_id) is None:
            raise Problem(404, "batch_missing", "Batch was not found.")
        rows = repo.list_releases(tx, batch_id)
        result = []
        for release in rows:
            result.append({
                "release_id": release["id"], "version": release["version"],
                "state": release["state"], "watermark_seq": release["watermark_seq"],
                "threshold_pct": float(release["threshold_pct"]),
                "suspended_models": sorted(_suspended_models(release)),
                "created_at": release["created_at"],
            })
    return result
