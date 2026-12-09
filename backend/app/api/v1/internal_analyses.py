from uuid import UUID

from fastapi import APIRouter, Depends, File, Header, Response, UploadFile, status
from sqlalchemy.orm import Session

from app.api.internal_deps import get_yume_shadow_user
from app.api.v1.analyses import cancel_analysis, create_analysis, get_analysis_detail
from app.db.session import get_db
from app.models.user import User
from app.schemas.analysis import AnalysisCreateResponse, AnalysisDetailResponse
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
    return create_analysis(
        image=image,
        idempotency_key=idempotency_key,
        current_user=yume_user,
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
    detail = get_analysis_detail(
        job_id=job_id,
        current_user=yume_user,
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
    return cancel_analysis(
        job_id=job_id,
        current_user=yume_user,
        db=db,
        storage=storage,
    )
