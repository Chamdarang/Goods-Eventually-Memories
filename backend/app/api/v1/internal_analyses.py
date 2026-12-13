from uuid import UUID

from fastapi import APIRouter, Depends, File, Header, Response, UploadFile, status
from sqlalchemy.orm import Session

from app.api.internal_deps import get_yume_shadow_user
from app.core.config import settings
from app.db.session import get_db
from app.models.user import User
from app.schemas.analysis import AnalysisCreateResponse, AnalysisDetailResponse
from app.services.analysis_service import (
    cancel_analysis_job,
    create_analysis_job,
    get_analysis_job_detail,
)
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
