"""阈值边界与领域状态机的补充用例。"""
from decimal import Decimal

from src.domain import lifecycle
from src.domain.stats import evaluate_models, model_bounds
from src.enums import Disposition


def test_numeric_column_precision_boundary_matches_gate():
    # numeric(6,3) 阈值列可表达 10.000；10001/100000 坏码率 = 10.001% 严格超阈。
    threshold = Decimal("10.000")
    passing = evaluate_models(
        [{"gun_model": "G", "total": 100000, "scanned": 100000, "bad": 10000}], threshold)
    failing = evaluate_models(
        [{"gun_model": "G", "total": 100000, "scanned": 100000, "bad": 10001}], threshold)
    assert passing["decision"] == "release_eligible"
    assert failing["decision"] == "rescan_required"
    assert failing["model_stats"][0]["upper_bound_pct"] == Decimal("10.0010")


def test_disposition_priority_bad_over_rescan_over_hold_over_release():
    bad = {"scan_status": "bad", "gun_model": "G", "latest_scan_event": 3}
    assert lifecycle.label_disposition(bad, ["G"], ["G"]) == Disposition.REPRINT_DISPATCHED.value
    rescan = {"scan_status": "ok", "gun_model": "G", "latest_scan_event": 2}
    assert lifecycle.label_disposition(rescan, ["G"], []) == Disposition.RESCAN_ROUTED.value
    held = {"scan_status": "ok", "gun_model": "G", "latest_scan_event": 2}
    assert lifecycle.label_disposition(held, [], ["G"]) == Disposition.HELD.value
    released = {"scan_status": "ok", "gun_model": "G", "latest_scan_event": 2}
    assert lifecycle.label_disposition(released, [], []) == Disposition.RELEASED.value
    # 未复扫签在无暂停/无失败型号下按可放行处理（型号整体已过闸门）。
    unscanned = {"scan_status": "unscanned", "gun_model": "G", "latest_scan_event": None}
    assert lifecycle.label_disposition(unscanned, [], []) == Disposition.RELEASED.value


def test_correction_impact_requires_cited_event():
    citations = {10, 11}
    # 纠错针对被引用事件 -> 命中。
    assert lifecycle.correction_impacts_release(
        {"label_id": "L1", "corrects_seq": 10}, citations, []) is True
    # 纠错针对未被任何在用版本引用的事件 -> 不命中。
    assert lifecycle.correction_impacts_release(
        {"label_id": "L2", "corrects_seq": 99}, citations, []) is False


def test_watermark_gate():
    assert lifecycle.watermark_covers(5, 5) is True
    assert lifecycle.watermark_covers(4, 5) is False
    assert lifecycle.watermark_covers(6, 5) is True


def test_zero_bad_fully_unscanned_is_never_eligible():
    # 一枚都没复扫：上界 100%，必须先复扫，不能因为"已知坏码为 0"就放行。
    result = evaluate_models(
        [{"gun_model": "G", "total": 10, "scanned": 0, "bad": 0}], Decimal("10"))
    assert result["decision"] == "rescan_required"
    assert result["model_stats"][0]["upper_bound_pct"] == Decimal("100.0000")


def test_bounds_input_validation():
    import pytest
    with pytest.raises(ValueError):
        model_bounds(0, 0, 0)
