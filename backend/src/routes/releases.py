from typing import Annotated

from fastapi import APIRouter, Depends, Query

from src.enums import Role
from src.principal import current_user, require
from src.models import get_repository
from src.schemas.items import (
    EvaluationView, LabelDetail, ReleaseDetail, ReleaseItem,
)
from src.services import labels as labels_service
from src.services import releases


router = APIRouter(prefix="/batches/{batch_id}", tags=["Evaluation and release"])


@router.post("/evaluations", response_model=EvaluationView, status_code=201)
def evaluate(batch_id: str, user=Depends(require(Role.ANALYST))):
    return releases.recompute(batch_id, user["id"])


@router.post("/releases", response_model=ReleaseDetail, status_code=201)
def publish(batch_id: str, user=Depends(require(Role.REVIEWER))):
    return releases.publish(batch_id, user["id"])


@router.get("/releases", response_model=list[ReleaseItem])
def list_releases(batch_id: str, _user=Depends(current_user)):
    return releases.list_releases(batch_id)


@router.get("/releases/{version}", response_model=ReleaseDetail)
def release(batch_id: str, version: int, _user=Depends(current_user)):
    return releases.release_view(get_repository(), batch_id, version)


@router.get("/model-status")
def model_status(batch_id: str, _user=Depends(current_user)):
    return labels_service.model_status(batch_id)


@router.get("/labels")
def list_labels(
    batch_id: str,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
    gun_model: Annotated[str | None, Query(max_length=48)] = None,
    _user=Depends(current_user),
):
    return labels_service.list_labels(batch_id, limit, offset, gun_model)


@router.get("/labels/{label_code}", response_model=LabelDetail)
def label_detail(batch_id: str, label_code: str, _user=Depends(current_user)):
    return labels_service.label_detail(batch_id, label_code)
