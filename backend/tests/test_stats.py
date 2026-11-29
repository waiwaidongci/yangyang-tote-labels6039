"""坏码占比上下界与 10% 闸门的纯函数测试。"""
from decimal import Decimal

import pytest

from src.domain.stats import evaluate_models, model_bounds, pct


def test_bounds_all_unscanned_span_zero_to_hundred():
    stats = model_bounds(total=10, scanned=0, bad=0)
    assert stats["lower_bound_pct"] == Decimal("0.0000")
    assert stats["upper_bound_pct"] == Decimal("100.0000")
    assert stats["unscanned"] == 10


def test_bounds_fully_scanned_converge():
    stats = model_bounds(total=10, scanned=10, bad=1)
    assert stats["lower_bound_pct"] == stats["upper_bound_pct"] == Decimal("10.0000")


def test_bounds_partial_scan_counts_unscanned_in_upper_bound():
    # 3 scanned, 1 bad, 7 unscanned: lower 10%, upper 80%.
    stats = model_bounds(total=10, scanned=3, bad=1)
    assert stats["lower_bound_pct"] == Decimal("10.0000")
    assert stats["upper_bound_pct"] == Decimal("80.0000")


def test_pct_rounds_half_up():
    assert pct(1, 3) == Decimal("33.3333")
    assert pct(2, 3) == Decimal("66.6667")


def test_invariant_arguments_rejected():
    with pytest.raises(ValueError):
        model_bounds(total=0, scanned=0, bad=0)
    with pytest.raises(ValueError):
        model_bounds(total=5, scanned=6, bad=0)
    with pytest.raises(ValueError):
        model_bounds(total=5, scanned=4, bad=5)


def test_gate_uses_strict_inequality_at_threshold():
    # Exactly 10% passes; 10.0001% fails.
    groups = [
        {"gun_model": "MX-1", "total": 10, "scanned": 10, "bad": 1},
        {"gun_model": "MX-2", "total": 10000, "scanned": 10000, "bad": 1001},
    ]
    result = evaluate_models(groups, Decimal("10"))
    assert result["decision"] == "rescan_required"
    assert result["failing_models"] == ["MX-2"]
    mx1 = next(item for item in result["model_stats"] if item["gun_model"] == "MX-1")
    assert mx1["upper_bound_pct"] == Decimal("10.0000")


def test_all_models_within_threshold_release_eligible():
    groups = [
        {"gun_model": "MX-1", "total": 10, "scanned": 9, "bad": 0},   # upper 10%
        {"gun_model": "MX-2", "total": 20, "scanned": 20, "bad": 1},  # 5%
    ]
    result = evaluate_models(groups, Decimal("10"))
    assert result["decision"] == "release_eligible"
    assert result["failing_models"] == []


def test_unscanned_labels_keep_upper_bound_pessimistic():
    # 20 labels, only one bad among 19 scanned; the single unscanned label could
    # be bad too -> upper bound 10%, still eligible at exactly 10%.
    groups = [{"gun_model": "MX-9", "total": 20, "scanned": 19, "bad": 1}]
    result = evaluate_models(groups, Decimal("10"))
    stat = result["model_stats"][0]
    assert stat["lower_bound_pct"] == Decimal("5.0000")
    assert stat["upper_bound_pct"] == Decimal("10.0000")
    assert result["decision"] == "release_eligible"
