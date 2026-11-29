"""印房留签复扫放行——领域术语与输入契约。"""
from pydantic import BaseModel, ConfigDict, Field

from src.enums import ScanStatus


SLUG = "print-room-label-rescan"
TITLE = "印房留签坏码复扫放行"
TEAM = "印房质检"
WORKFLOW = (
    "按码枪型号统计同批留签的坏码占比上下界，未复扫签计入上界；上界超过 10% 的型号改送复扫，"
    "晚到纠错暂停在用版本对应型号留签，重算达标后再放行。"
)
RESOURCE = "batches"
DEFAULT_THRESHOLD_PCT = "10"
MAX_LABELS = 10000
MAX_BATCH_NAME = 120


class LabelInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)
    label_code: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9._-]+$")
    gun_model: str = Field(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9._-]+$")
    scan_status: ScanStatus = ScanStatus.UNSCANNED


class BatchInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=3, max_length=MAX_BATCH_NAME, pattern=r"^[^/\\]+$")
    threshold_pct: float = Field(10.0, ge=0, le=100)
    labels: list[LabelInput] = Field(min_length=1, max_length=MAX_LABELS)


class ScanResult(BaseModel):
    result: str = Field(pattern=r"^(ok|bad)$")
    note: str = Field(default="", max_length=300)


class CorrectionInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    result: str = Field(pattern=r"^(ok|bad)$")
    note: str = Field(min_length=8, max_length=300)


class ReprintFulfillment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str = Field(default="", max_length=300)
