from typing import Annotated

from fastapi import APIRouter, Depends, Query

from src.domain.contract import BatchInput
from src.enums import Role
from src.principal import current_user, require
from src.schemas.items import BatchDetail, BatchItem
from src.services import batches


router = APIRouter(prefix="/batches", tags=["Batches"])


@router.post("", response_model=BatchItem, status_code=201)
def create(data: BatchInput, user=Depends(require(Role.ANALYST))):
    return batches.create_batch(data, user["id"])


@router.get("", response_model=list[BatchItem])
def list_batches(
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
    _user=Depends(current_user),
):
    return batches.list_batches(limit, offset)


@router.get("/{batch_id}", response_model=BatchDetail)
def detail(batch_id: str, _user=Depends(current_user)):
    return batches.get_batch(batch_id)
