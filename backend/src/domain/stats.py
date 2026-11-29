"""印房留签坏码占比上下界与 10% 放行闸门。

口径（同批、同一码枪型号的全部留签，未复扫的也算进去）：

* 下界 = 已确认坏码数 / 留签总数。已确认好码与已确认坏码都确定了，未复扫的
  签最多只会让坏码数继续上升，因此当前确认坏码就是最坏情况下的下界起点。
* 上界 = (已确认坏码数 + 未复扫签数) / 留签总数。即把每一枚未复扫签都按坏码
  处理时的最悲观占比。
* 上界 > 10% 的型号必须改送复扫；全部型号上界 <= 10% 时整批评测达标可放行。

边界情形：没有留签的型号不参与评测（没有可估计的占比）。
"""
from decimal import ROUND_HALF_UP, Decimal

from src.enums import EvaluationDecision


def _ratio(numerator: int, denominator: int) -> Decimal:
    if denominator <= 0:
        raise ValueError("denominator must be positive")
    return Decimal(numerator) / Decimal(denominator)


def pct(part: int, whole: int, places: int = 4) -> Decimal:
    """Return the percentage rounded half-up to ``places`` decimals."""
    return (_ratio(part, whole) * Decimal(100)).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)


def model_bounds(total: int, scanned: int, bad: int) -> dict:
    """Bounds for one gun model.

    ``total``      该型号留签总数（含未复扫）
    ``scanned``    已复扫并得出当前有效结论的签数
    ``bad``        其中当前有效结论为坏码的签数
    """
    if total <= 0:
        raise ValueError("model label total must be positive")
    if not 0 <= bad <= scanned <= total:
        raise ValueError("require 0 <= bad <= scanned <= total")
    unscanned = total - scanned
    lower = pct(bad, total)
    upper = pct(bad + unscanned, total)
    return {
        "total": total,
        "scanned": scanned,
        "bad": bad,
        "unscanned": unscanned,
        "lower_bound_pct": lower,
        "upper_bound_pct": upper,
    }


def evaluate_models(groups: list[dict], threshold_pct: Decimal) -> dict:
    """Aggregate per-model bounds into a batch-level decision.

    ``groups`` items carry total/scanned/bad plus an identifying ``gun_model``.
    A model fails the gate exactly when its pessimistic upper bound is strictly
    greater than the threshold (默认 10%)。
    """
    threshold = Decimal(str(threshold_pct))
    stats = []
    for group in groups:
        bounds = model_bounds(group["total"], group["scanned"], group["bad"])
        stats.append({"gun_model": group["gun_model"], **bounds})
    stats.sort(key=lambda item: item["gun_model"])
    failing = [item["gun_model"] for item in stats if item["upper_bound_pct"] > threshold]
    return {
        "threshold_pct": threshold,
        "model_stats": stats,
        "failing_models": failing,
        "decision": EvaluationDecision.RESCAN_REQUIRED.value if failing else EvaluationDecision.RELEASE_ELIGIBLE.value,
    }
