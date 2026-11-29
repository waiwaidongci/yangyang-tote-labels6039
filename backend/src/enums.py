from enum import StrEnum


class Role(StrEnum):
    ANALYST = "analyst"
    REVIEWER = "reviewer"
    READER = "reader"


class ScanStatus(StrEnum):
    UNSCANNED = "unscanned"
    OK = "ok"
    BAD = "bad"


class ScanKind(StrEnum):
    INITIAL = "initial"
    CORRECTION = "correction"


class EvaluationDecision(StrEnum):
    RELEASE_ELIGIBLE = "release_eligible"
    RESCAN_REQUIRED = "rescan_required"


class ReleaseState(StrEnum):
    ACTIVE = "active"
    SUSPENDED = "suspended"
    SUPERSEDED = "superseded"


class Disposition(StrEnum):
    HELD = "held"
    RELEASED = "released"
    RESCAN_ROUTED = "rescan_routed"
    REPRINT_DISPATCHED = "reprint_dispatched"
    REPRINT_FULFILLED = "reprint_fulfilled"


class ReprintState(StrEnum):
    DISPATCHED = "dispatched"
    FULFILLED = "fulfilled"
