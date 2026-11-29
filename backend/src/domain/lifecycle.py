"""放行版本与单签去向的状态机（纯函数，便于并发推理与测试）。

发布版本生命周期：

    active ──引用结论被晚到纠错命中──> suspended ──新达标版本发布──> superseded
      └────────新达标版本发布──────────────────────────────────> superseded

单签去向（在某次版本快照下）：

* 当前有效结论为坏码      -> reprint_dispatched（重印照派，型号暂停不影响）
* 型号改送复扫（闸门不过） -> rescan_routed
* 型号过闸门且未暂停       -> released
* 型号过闸门但版本被该型号纠错暂停 -> held（暂停留签，等重算达标）
"""
from src.enums import Disposition, ReleaseState


def cited_event_seqs(label_rows: list[dict]) -> set[int]:
    """Release citations = the scan events that are the current effective verdict
    of every label at publication time."""
    return {
        row["latest_scan_event"]
        for row in label_rows
        if row.get("latest_scan_event") is not None
    }


def correction_impacts_release(correction: dict, citations: set[int], label_rows: list[dict]) -> bool:
    """A late correction impacts a release if it overturns a verdict that release
    still relies on. Citations are event-level; labels not yet scanned when the
    release was published have no cited verdict and cannot overturn anything."""
    if correction["corrects_seq"] in citations:
        return True
    # Defensive: also match by the label's currently cited event so a malformed
    # correction row can never silently skip suspension.
    for row in label_rows:
        if row["id"] == correction["label_id"] and row.get("latest_scan_event") in citations:
            return True
    return False


def label_disposition(label: dict, failing_models: list[str], suspended_models: list[str]) -> str:
    if label["scan_status"] == "bad":
        return Disposition.REPRINT_DISPATCHED.value
    if label["gun_model"] in failing_models:
        return Disposition.RESCAN_ROUTED.value
    if label["gun_model"] in suspended_models:
        return Disposition.HELD.value
    return Disposition.RELEASED.value


def next_release_state(existing_state: str) -> str:
    """A freshly published version starts active; only later corrections suspend it."""
    return ReleaseState.ACTIVE.value


def disposition_reason(label: dict, failing_models: list[str], suspended_models: list[str]) -> str:
    disposition = label_disposition(label, failing_models, suspended_models)
    if disposition == Disposition.REPRINT_DISPATCHED.value:
        return f"scan event {label['latest_scan_event']} verdict bad; reprint order dispatched"
    if disposition == Disposition.RESCAN_ROUTED.value:
        return f"gun model {label['gun_model']} upper bound exceeded threshold; routed to rescan"
    if disposition == Disposition.HELD.value:
        return f"gun model {label['gun_model']} suspended pending correction-aware recompute"
    return "model bounds within threshold; released"


def watermark_covers(watermark_seq: int, latest_event_seq: int) -> bool:
    """A recompute must observe every scan event that existed when publishing.
    This is the gate that makes '漏掉任一笔纠错的重算都不得恢复留签' enforceable:
    the storage layer serializes batch writes, and a stale recompute simply fails
    this comparison and is rejected."""
    return watermark_seq >= latest_event_seq
