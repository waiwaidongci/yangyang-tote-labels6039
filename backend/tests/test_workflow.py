"""端到端工作流（内存仓储，服务层直调）。"""
import pytest

from src.domain.contract import BatchInput, CorrectionInput, LabelInput, ScanResult
from src.enums import ReleaseState
from src.errors import Problem
from src.services import batches, labels as labels_service
from src.models import get_repository
from src.services import releases, reprints, scanning


def make_batch(users, name="batch-A", models=("MX-1", "MX-2"), per_model=10, threshold=10.0):
    rows = [
        LabelInput(label_code=f"{model.lower()}-{i:02d}", gun_model=model)
        for model in models for i in range(per_model)
    ]
    batch = batches.create_batch(BatchInput(name=name, threshold_pct=threshold, labels=rows),
                                 users["analyst"]["id"])
    return str(batch["id"])


def test_partial_rescan_routes_model_back_to_rescan(users):
    batch_id = make_batch(users)
    # MX-2: only 3 of 10 scanned, one bad -> upper bound 80%.
    for i, result in enumerate(["ok", "ok", "bad"]):
        scanning.record_scan(batch_id, f"mx-2-{i:02d}",
                             ScanResult(result=result, note="partial"), users["analyst"]["id"])
    for i in range(10):
        scanning.record_scan(batch_id, f"mx-1-{i:02d}",
                             ScanResult(result="ok", note="full"), users["analyst"]["id"])
    evaluation = releases.recompute(batch_id, users["analyst"]["id"])
    assert evaluation["decision"] == "rescan_required"
    assert evaluation["failing_models"] == ["MX-2"]
    mx2 = next(item for item in evaluation["model_stats"] if item["gun_model"] == "MX-2")
    assert mx2["lower_bound_pct"] == 10.0 and mx2["upper_bound_pct"] == 80.0
    # Publishing while the gate fails is refused.
    with pytest.raises(Problem) as exc:
        releases.publish(batch_id, users["reviewer"]["id"])
    assert exc.value.code == "gate_not_met"


def test_completing_rescan_then_publish_restores_labels(users):
    batch_id = make_batch(users)
    for i in range(10):
        scanning.record_scan(batch_id, f"mx-1-{i:02d}", ScanResult(result="ok", note="x"),
                             users["analyst"]["id"])
    for i in range(10):
        scanning.record_scan(batch_id, f"mx-2-{i:02d}", ScanResult(result="ok", note="x"),
                             users["analyst"]["id"])
    release = releases.publish(batch_id, users["reviewer"]["id"])
    assert release["version"] == 1
    assert release["state"] == ReleaseState.ACTIVE.value
    assert release["watermark_current"] is True
    dispositions = {item["label_code"]: item["disposition"] for item in release["dispositions"]}
    assert all(value == "released" for value in dispositions.values())
    listing = labels_service.list_labels(batch_id, 50, 0)
    assert all(item["in_use_release"] == 1 for item in listing["items"])


def _two_model_batch(users, name, size_a, size_b):
    rows = [LabelInput(label_code=f"mx-1-{i:02d}", gun_model="MX-1") for i in range(size_a)]
    rows += [LabelInput(label_code=f"mx-2-{i:02d}", gun_model="MX-2") for i in range(size_b)]
    batch = batches.create_batch(BatchInput(name=name, threshold_pct=10.0, labels=rows),
                                 users["analyst"]["id"])
    return str(batch["id"])


def test_bad_verdict_dispatches_reprint_even_while_model_suspended(users):
    # MX-1 has 8 labels: one late bad means 12.5% > 10%, so the gate re-fails.
    batch_id = _two_model_batch(users, "batch-suspend", 8, 10)
    for i in range(8):
        scanning.record_scan(batch_id, f"mx-1-{i:02d}", ScanResult(result="ok", note="x"),
                             users["analyst"]["id"])
    for i in range(10):
        scanning.record_scan(batch_id, f"mx-2-{i:02d}", ScanResult(result="ok", note="x"),
                             users["analyst"]["id"])
    release = releases.publish(batch_id, users["reviewer"]["id"])
    # Late correction flips an ok label to bad: v1 suspends MX-1, reprint still goes out.
    correction = scanning.record_correction(
        batch_id, "mx-1-07", CorrectionInput(result="bad", note="late QC correction"),
        users["analyst"]["id"],
    )
    assert correction["reprint_id"] is not None
    assert correction["suspended"][0]["version"] == release["version"]
    view = releases.release_view(get_repository(), batch_id, 1)
    assert view["state"] == ReleaseState.SUSPENDED.value
    assert view["suspended_models"] == ["MX-1"]
    held = next(item for item in view["dispositions"] if item["label_code"] == "mx-1-00")
    other_model = next(item for item in view["dispositions"] if item["label_code"] == "mx-2-00")
    assert held["disposition"] == "held"
    # 其他型号照常。
    assert other_model["disposition"] == "released"
    reprint = next(item for item in reprints.list_reprints(batch_id, 50, 0)["items"]
                   if item["label_code"] == "mx-1-07")
    assert reprint["state"] == "dispatched"


def test_correction_on_unscanned_label_impacts_no_release(users):
    batch_id = make_batch(users)
    for i in range(10):
        scanning.record_scan(batch_id, f"mx-1-{i:02d}", ScanResult(result="ok", note="x"),
                             users["analyst"]["id"])
    for i in range(10):
        scanning.record_scan(batch_id, f"mx-2-{i:02d}", ScanResult(result="ok", note="x"),
                             users["analyst"]["id"])
    releases.publish(batch_id, users["reviewer"]["id"])
    # mx-1-09 was scanned, so first simulate a never-scanned label by using a fresh batch path:
    # correction endpoint refuses unscanned labels outright.
    fresh = make_batch(users, name="batch-B")
    with pytest.raises(Problem) as exc:
        scanning.record_correction(fresh, "mx-1-00",
                                   CorrectionInput(result="bad", note="no prior verdict"),
                                   users["analyst"]["id"])
    assert exc.value.code == "label_not_scanned"


def test_recompute_watermark_and_republish_after_correction(users):
    # 8-label MX-1: a late bad yields 12.5% > 10% and blocks republish until clean.
    batch_id = _two_model_batch(users, "batch-recompute", 8, 10)
    for i in range(8):
        scanning.record_scan(batch_id, f"mx-1-{i:02d}", ScanResult(result="ok", note="x"),
                             users["analyst"]["id"])
    for i in range(10):
        scanning.record_scan(batch_id, f"mx-2-{i:02d}", ScanResult(result="ok", note="x"),
                             users["analyst"]["id"])
    v1 = releases.publish(batch_id, users["reviewer"]["id"])
    scanning.record_correction(batch_id, "mx-1-07",
                               CorrectionInput(result="bad", note="late correction"),
                               users["analyst"]["id"])
    recomputed = releases.recompute(batch_id, users["analyst"]["id"])
    assert recomputed["watermark_current"] is True  # recompute always reads latest state
    assert recomputed["decision"] == "rescan_required"
    with pytest.raises(Problem):
        releases.publish(batch_id, users["reviewer"]["id"])
    # Re-verify clean after reprint; the second correction restores the ok verdict.
    order = next(item for item in reprints.list_reprints(batch_id, 50, 0)["items"]
                 if item["label_code"] == "mx-1-07")
    reprints.fulfill(batch_id, order["reprint_id"], users["analyst"]["id"])
    scanning.record_correction(batch_id, "mx-1-07",
                               CorrectionInput(result="ok", note="reprinted and clean"),
                               users["analyst"]["id"])
    v2 = releases.publish(batch_id, users["reviewer"]["id"])
    assert v2["version"] == 2 and v2["state"] == ReleaseState.ACTIVE.value
    history = releases.list_releases(batch_id)
    assert [item["state"] for item in history] == ["active", "superseded"]
    detail = labels_service.label_detail(batch_id, "mx-1-07")
    assert detail["where_now"] == "released"
    assert detail["in_use_release"] == 2
    assert any(event["disposition"] == "reprint_fulfilled" for event in detail["history"])


def test_unreleased_failing_model_labels_read_as_rescan_routed(users):
    batch_id = make_batch(users, name="batch-routing")
    # MX-2 only partly scanned with a bad verdict -> gate fails, no release exists.
    for i, result in enumerate(["ok", "ok", "bad"]):
        scanning.record_scan(batch_id, f"mx-2-{i:02d}",
                             ScanResult(result=result, note="partial"), users["analyst"]["id"])
    for i in range(10):
        scanning.record_scan(batch_id, f"mx-1-{i:02d}", ScanResult(result="ok", note="full"),
                             users["analyst"]["id"])
    releases.recompute(batch_id, users["analyst"]["id"])
    routed = labels_service.list_labels(batch_id, 50, 0, gun_model="MX-2")
    # Non-bad labels of the failing model are routed back to rescan.
    codes = {item["label_code"]: item["disposition"] for item in routed["items"]}
    assert codes["mx-2-00"] == "rescan_routed"
    assert codes["mx-2-02"] == "reprint_dispatched"  # bad verdict still wins
    # The other model, itself within the gate, reads as released even pre-publish.
    other = labels_service.list_labels(batch_id, 50, 0, gun_model="MX-1")
    assert all(item["disposition"] == "released" for item in other["items"])


def test_release_basis_and_label_whereabouts_are_readable(users):
    batch_id = make_batch(users)
    for i in range(10):
        scanning.record_scan(batch_id, f"mx-1-{i:02d}", ScanResult(result="ok", note="x"),
                             users["analyst"]["id"])
    for i in range(10):
        scanning.record_scan(batch_id, f"mx-2-{i:02d}", ScanResult(result="ok", note="x"),
                             users["analyst"]["id"])
    release = releases.publish(batch_id, users["reviewer"]["id"])
    view = releases.release_view(get_repository(), batch_id, release["version"])
    assert view["basis"]["evaluation_id"]
    assert len(view["basis"]["cited_event_seqs"]) == 20
    assert all(item["latest_scan_event"] in view["basis"]["cited_event_seqs"]
               for item in view["dispositions"])
    status = labels_service.model_status(batch_id)
    assert {item["gun_model"] for item in status["models"]} == {"MX-1", "MX-2"}
    assert all(item["gate_failed"] is False for item in status["models"])
