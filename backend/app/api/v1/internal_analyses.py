from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, File, Header, Response, UploadFile, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.internal_deps import get_yume_shadow_user
from app.core.config import settings
from app.core.errors import AppException
from app.db.session import get_db
from app.models.analysis_job import AnalysisJob
from app.models.enums import AnalysisJobStatus
from app.models.user import User
from app.schemas.analysis import AnalysisCreateResponse, AnalysisDetailResponse
from app.schemas.goods import CropRectInput
from app.services.analysis_service import (
    cancel_analysis_job,
    create_analysis_job,
    get_analysis_job_detail,
)
from app.services.image_validator import crop_image_bytes
from app.services.storage import StorageClient, get_storage_client
from app.services.yume_mapper import YumePurchaseSuggestion, to_yume_suggestion

router = APIRouter(prefix="/internal/analyses", tags=["internal-yume"])


class InternalAnalysisDetailResponse(AnalysisDetailResponse):
    yume_suggestion: YumePurchaseSuggestion | None = None


@router.post("", response_model=AnalysisCreateResponse, status_code=status.HTTP_202_ACCEPTED)
def create_internal_analysis(
    image: UploadFile = File(...),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=100),
    yume_user: User = Depends(get_yume_shadow_user),
    db: Session = Depends(get_db),
    storage: StorageClient = Depends(get_storage_client),
) -> AnalysisCreateResponse:
    """YUME Spring Boot 서버에서 호출하는 비동기 굿즈 이미지 분석 요청."""
    raw_bytes = image.file.read(settings.max_image_size_bytes + 1)
    return create_analysis_job(
        raw_bytes=raw_bytes,
        idempotency_key=idempotency_key,
        user_id=yume_user.id,
        db=db,
        storage=storage,
    )


@router.get("/{job_id}", response_model=InternalAnalysisDetailResponse)
def get_internal_analysis_detail(
    job_id: UUID,
    yume_user: User = Depends(get_yume_shadow_user),
    db: Session = Depends(get_db),
    storage: StorageClient = Depends(get_storage_client),
) -> InternalAnalysisDetailResponse:
    """YUME Spring Boot 서버에서 분석 상태 및 YUME SpotPurchase 호환 제안 결과를 조회한다."""
    detail = get_analysis_job_detail(
        job_id=job_id,
        user_id=yume_user.id,
        db=db,
        storage=storage,
    )
    yume_suggestion = to_yume_suggestion(detail.suggestion) if detail.suggestion is not None else None
    return InternalAnalysisDetailResponse(
        **detail.model_dump(),
        yume_suggestion=yume_suggestion,
    )


@router.post("/{job_id}/crop")
def crop_internal_analysis_image(
    job_id: UUID,
    payload: CropRectInput,
    yume_user: User = Depends(get_yume_shadow_user),
    db: Session = Depends(get_db),
    storage: StorageClient = Depends(get_storage_client),
) -> Response:
    """YUME가 자체 저장소(collection_photo)에 저장할 크롭 이미지 바이트를 내려받는다."""
    now = datetime.now(timezone.utc)
    job = db.scalar(
        select(AnalysisJob).where(
            AnalysisJob.id == job_id,
            AnalysisJob.user_id == yume_user.id,
        )
    )
    if job is None:
        raise AppException(
            status_code=404,
            code="ANALYSIS_NOT_FOUND",
            message="분석 작업을 찾을 수 없습니다.",
        )
    if job.status in (AnalysisJobStatus.EXPIRING.value, AnalysisJobStatus.EXPIRED.value) or (
        job.expires_at is not None and job.expires_at <= now
    ):
        raise AppException(
            status_code=410,
            code="ANALYSIS_EXPIRED",
            message="만료되어 이미지를 사용할 수 없는 분석 작업입니다.",
        )
    if job.status not in (AnalysisJobStatus.SUCCEEDED.value, AnalysisJobStatus.FAILED.value):
        raise AppException(
            status_code=409,
            code="ANALYSIS_NOT_READY",
            message="아직 분석이 진행 중인 작업입니다.",
        )
    image_key = job.image_key
    db.rollback()

    try:
        raw_bytes = storage.download_bytes(image_key)
    except FileNotFoundError as exc:
        raise AppException(
            status_code=410,
            code="ANALYSIS_EXPIRED",
            message="이미지가 만료되었거나 삭제되어 크롭할 수 없습니다.",
        ) from exc
    except Exception as exc:
        raise AppException(
            status_code=503,
            code="STORAGE_UNAVAILABLE",
            message="이미지 저장소에서 원본 이미지를 불러오지 못했습니다.",
        ) from exc

    cropped = crop_image_bytes(
        raw_bytes,
        x=payload.x,
        y=payload.y,
        width=payload.width,
        height=payload.height,
    )
    return Response(content=cropped.data, media_type=cropped.mime_type)


@router.delete("/{job_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_internal_analysis(
    job_id: UUID,
    yume_user: User = Depends(get_yume_shadow_user),
    db: Session = Depends(get_db),
    storage: StorageClient = Depends(get_storage_client),
) -> Response:
    """YUME에서 저장 완료 또는 취소 후 GEM의 임시 분석 이미지를 즉시 정리할 때 호출한다."""
    cancel_analysis_job(
        job_id=job_id,
        user_id=yume_user.id,
        db=db,
        storage=storage,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
