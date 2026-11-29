from typing import Annotated

from fastapi import APIRouter, Depends, Query

from src.config import settings
from src.domain import contract
from src.enums import Role
from src.models import audit
from src.principal import require


router = APIRouter(tags=["Operations"])


@router.get("/healthz")
def health():
    if settings.repository_backend == "postgres":
        from src.database import pool
        with pool.connection() as conn:
            conn.execute("SELECT 1").fetchone()
        return {"status": "healthy", "project": contract.SLUG, "backend": "postgres"}
    return {"status": "healthy", "project": contract.SLUG, "backend": "memory"}


@router.get("/api/workflow")
def workflow():
    return {
        "project": contract.SLUG, "title": contract.TITLE, "team": contract.TEAM,
        "workflow": contract.WORKFLOW, "resource": f"/api/{contract.RESOURCE}",
        "threshold_pct": float(contract.DEFAULT_THRESHOLD_PCT),
        "rules": [
            "同批留签按码枪型号计算坏码占比上下界，未复扫签计入上界",
            "上界严格大于阈值（默认 10%）的型号改送复扫",
            "晚到纠错命中在用版本引用的结论时，暂停该版本对应型号的留签",
            "重印照派：坏码结论立即下重印单，不受暂停影响",
            "发布重算必须覆盖全部已到事件（水位线闸门），漏纠错的重算不得恢复留签",
            "重算达标后发布新版本，旧版本转为 superseded，可回读原放行依据与标签去向",
        ],
    }


@router.get("/api/audit")
def recent_audit(
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    _user=Depends(require(Role.REVIEWER)),
):
    return audit.recent(limit)
