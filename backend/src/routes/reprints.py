from typing import Annotated

from fastapi import APIRouter, Depends, Query

from src.enums import Role
from src.principal import current_user, require
from src.services import reprints


router = APIRouter(prefix="/batches/{batch_id}/reprints", tags=["Reprint orders"])


@router.get("")
def list_reprints(
    batch_id: str,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
    _user=Depends(current_user),
):
    return reprints.list_reprints(batch_id, limit, offset)


@router.post("/{reprint_id}/fulfill", status_code=200)
def fulfill(batch_id: str, reprint_id: str, user=Depends(require(Role.ANALYST))):
    return reprints.fulfill(batch_id, reprint_id, user["id"])
