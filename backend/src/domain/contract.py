"""Input contract for 周转箱码标复印优先序."""
from pydantic import BaseModel, ConfigDict, Field


SLUG = 'yangyang-tote-labels'
TITLE = '周转箱码标复印优先序'
METHOD = '自适应提升分类'
TEAM = '迁羽剧场巡演道具仓'
WORKFLOW = '把条码对比度、褶皱面积、扫码延迟和涂胶龄关联到标签重印结论。'
DOWNSTREAM = '供装车岗按重印风险派单，保留弱分类器权重和漏判结果。'
RESOURCE = 'tote-labels'
SAMPLE_FILE = 'tour-tote-Z17.csv'
MIN_ROWS = 35


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False, strict=True)
    id: str = Field(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9._-]+$")
    contrast: float = Field(ge=0, le=100)
    wrinkle_pct: float = Field(ge=0, le=100)
    scan_ms: float = Field(ge=20, le=2500)
    print_age: float = Field(ge=0, le=700)
    relabel: int = Field(ge=0, le=1)


class Parameters(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)
    rounds: int = Field(28, ge=5, le=75)


def normalize(rows):
    identifiers = {row["id"] for row in rows}
    if len(identifiers) != len(rows):
        raise ValueError("Observation IDs must be unique within a batch.")
    return rows
