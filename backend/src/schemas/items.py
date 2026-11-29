from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class BatchItem(BaseModel):
    id: UUID
    name: str
    threshold_pct: float
    label_count: int | None
    last_event_seq: int
    created_at: datetime


class BatchDetail(BatchItem):
    pass


class ScanPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    result: str = Field(pattern=r"^(ok|bad)$")
    note: str = Field(default="", max_length=300)


class SuspensionItem(BaseModel):
    event_seq: int
    gun_model: str
    reason: str
    created_at: datetime


class ModelStat(BaseModel):
    gun_model: str
    total: int
    scanned: int
    bad: int
    unscanned: int
    lower_bound_pct: float
    upper_bound_pct: float
    gate_failed: bool | None = None
    suspended: bool | None = None


class EvaluationView(BaseModel):
    evaluation_id: UUID
    batch_id: UUID
    watermark_seq: int
    latest_event_seq: int
    watermark_current: bool
    threshold_pct: float
    decision: str
    failing_models: list[str]
    model_stats: list[ModelStat]


class DispositionItem(BaseModel):
    label_id: UUID
    label_code: str
    gun_model: str
    scan_status: str
    latest_scan_event: int | None
    disposition: str
    reason: str | None = None
    in_use_release: int | None = None
    in_use_release_state: str | None = None


class ReleaseItem(BaseModel):
    release_id: UUID
    version: int
    state: str
    watermark_seq: int
    threshold_pct: float
    suspended_models: list[str]
    created_at: datetime


class ReleaseDetail(BaseModel):
    release_id: UUID
    batch_id: UUID
    version: int
    state: str
    watermark_seq: int
    latest_event_seq: int
    watermark_current: bool
    threshold_pct: float
    basis: dict
    suspensions: list[SuspensionItem]
    suspended_models: list[str]
    dispositions: list[DispositionItem]
    created_at: datetime
    updated_at: datetime


class LabelHistoryItem(BaseModel):
    disposition: str
    reason: str
    release_id: UUID | None
    created_at: datetime


class LabelDetail(BaseModel):
    batch_id: UUID
    label_id: UUID
    label_code: str
    gun_model: str
    scan_status: str
    latest_scan_event: int | None
    in_use_release: int | None
    in_use_release_state: str | None
    where_now: str
    history: list[LabelHistoryItem]


class ReprintItem(BaseModel):
    reprint_id: UUID
    label_id: UUID
    label_code: str | None
    gun_model: str | None
    scan_event: int
    state: str
    created_at: datetime
    fulfilled_at: datetime | None
