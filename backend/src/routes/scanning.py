from fastapi import APIRouter, Depends

from src.domain.contract import CorrectionInput, ScanResult
from src.enums import Role
from src.principal import require
from src.services import scanning


router = APIRouter(prefix="/batches/{batch_id}/labels/{label_code}", tags=["Rescan and corrections"])


@router.put("/scan", status_code=201)
def scan(batch_id: str, label_code: str, payload: ScanResult, user=Depends(require(Role.ANALYST))):
    return scanning.record_scan(batch_id, label_code, payload, user["id"])


@router.put("/correction", status_code=201)
def correct(batch_id: str, label_code: str, payload: CorrectionInput, user=Depends(require(Role.ANALYST))):
    return scanning.record_correction(batch_id, label_code, payload, user["id"])
