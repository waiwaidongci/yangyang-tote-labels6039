"""Deterministic demo data exercising the full lifecycle:

* three gun models; MX-2 starts with an upper bound above 10% (unscanned labels
  count as potential bad codes) and is routed to rescan;
* after rescanning MX-2 the batch recompute passes and release v1 is published;
* a late correction overturns a cited verdict -> v1 suspends MX-2, the bad
  verdict also dispatches a reprint order;
* the correction-aware recompute passes again -> release v2 restores the hold.
"""
import json
from uuid import uuid4

from src.config import settings
from src.domain.contract import BatchInput, CorrectionInput, LabelInput, ScanResult
from src.enums import Role
from src.models import get_repository, reset_memory
from src.models.users import insert
from src.security import password_digest
from src.services import batches, labels as labels_service
from src.services import releases, reprints, scanning


BATCH_NAME = "print-batch-demo-Z17"


def _labels():
    rows = []
    # MX-1: 10 labels, one bad => 10% upper once all scanned.
    for i in range(10):
        rows.append(LabelInput(label_code=f"mx1-{i:02d}", gun_model="MX-1"))
    # MX-2: 10 labels; only three scanned initially, one bad -> upper 80% > 10%.
    for i in range(10):
        rows.append(LabelInput(label_code=f"mx2-{i:02d}", gun_model="MX-2"))
    # MX-3: 8 labels all clean.
    for i in range(8):
        rows.append(LabelInput(label_code=f"mx3-{i:02d}", gun_model="MX-3"))
    return rows


def seed():
    if len(settings.demo_password) < 12:
        raise RuntimeError("Set DEMO_PASSWORD before seeding.")
    if settings.repository_backend == "memory":
        reset_memory()
    repo = get_repository()
    for role in Role:
        repo.insert_user(str(uuid4()), role.value, role.value,
                         password_digest(settings.demo_password))
    if repo.get_batch_by_name(BATCH_NAME) is not None:
        return {"status": "already_seeded", "batch": BATCH_NAME}

    analyst = repo.user_by_username("analyst")
    reviewer = repo.user_by_username("reviewer")
    batch = batches.create_batch(
        BatchInput(name=BATCH_NAME, threshold_pct=10.0, labels=_labels()), analyst["id"],
    )
    batch_id = str(batch["id"])

    # Initial partial rescans: MX-1 fully scanned with one bad; MX-2 only 3 of 10.
    for i in range(10):
        scanning.record_scan(batch_id, f"mx1-{i:02d}",
                             ScanResult(result="bad" if i == 3 else "ok",
                                        note="initial rescan"), analyst["id"])
    for i, result in enumerate(["ok", "ok", "bad"]):
        scanning.record_scan(batch_id, f"mx2-{i:02d}",
                             ScanResult(result=result, note="partial rescan"), analyst["id"])
    for i in range(8):
        scanning.record_scan(batch_id, f"mx3-{i:02d}",
                             ScanResult(result="ok", note="initial rescan"), analyst["id"])

    blocked = releases.recompute(batch_id, analyst["id"])
    # Finish MX-2 rescans: all remaining are good, upper bound drops to 10%.
    for i in range(3, 10):
        scanning.record_scan(batch_id, f"mx2-{i:02d}",
                             ScanResult(result="ok", note="completing rescan"), analyst["id"])
    v1 = releases.publish(batch_id, reviewer["id"])

    # Late correction: an MX-1 'ok' was actually bad. v1 cited that event, so
    # MX-1 hold suspends; the new bad verdict dispatches a reprint.
    correction = scanning.record_correction(
        batch_id, "mx1-07",
        CorrectionInput(result="bad", note="late correction from QC re-check"), analyst["id"],
    )
    suspended_view = releases.release_view(repo, batch_id, v1["version"])

    # Recompute with the correction included: MX-1 now 2/10 bad = 20% -> the
    # gate fails again, proving a stale-but-passing recompute would be rejected.
    failed_again = releases.recompute(batch_id, analyst["id"])

    # 重印照派：the bad verdict already opened a reprint order while the model
    # was suspended. Fulfill it; the reprinted sticker scans clean, which is a
    # second correction that restores the verdict and lets the gate pass.
    order = next(item for item in reprints.list_reprints(batch_id, 50, 0)["items"]
                 if item["label_code"] == "mx1-07")
    reprints.fulfill(batch_id, order["reprint_id"], analyst["id"])
    scanning.record_correction(
        batch_id, "mx1-07",
        CorrectionInput(result="ok", note="reprinted sticker verified clean"), analyst["id"],
    )
    v2 = releases.publish(batch_id, reviewer["id"])

    return {
        "batch_id": batch_id,
        "first_recompute_decision": blocked["decision"],
        "first_failing_models": blocked["failing_models"],
        "v1_state_after_correction": suspended_view["state"],
        "correction_suspended": correction["suspended"],
        "second_recompute_decision": failed_again["decision"],
        "v2_version": v2["version"],
        "v2_state": v2["state"],
        "label_mx1_07": labels_service.label_detail(batch_id, "mx1-07")["where_now"],
    }


if __name__ == "__main__":
    print(json.dumps(seed(), default=str, ensure_ascii=False, indent=2))
