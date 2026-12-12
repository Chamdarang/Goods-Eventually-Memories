from collections import defaultdict
from datetime import datetime, timezone
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy import exists, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.errors import AppException
from app.db.session import get_db
from app.models.analysis_job import AnalysisJob
from app.models.enums import AnalysisJobStatus, GoodsCategory
from app.models.goods import GoodsItem, GoodsItemTag, Tag
from app.models.user import User
from app.schemas.goods import (
    GoodsCreateRequest,
    GoodsDetailResponse,
    GoodsListItem,
    GoodsListResponse,
    GoodsUpdateRequest,
    PaginationMeta,
    is_valid_goods_category,
)
from app.services.storage import StorageClient, get_storage_client
from app.services.tags import normalize_single_tag, normalize_tags, sync_goods_item_tags

router = APIRouter(prefix="/goods", tags=["goods"])


def _validate_goods_category_or_400(category: str) -> GoodsCategory:
    if not is_valid_goods_category(category):
        raise AppException(
            status_code=400,
            code="INVALID_CATEGORY",
            message="굿즈 저장 시 확정된 종류(KEYRING~OTHER) 중 하나를 선택해야 합니다.",
        )
    return GoodsCategory(category)


def _fetch_tags_map(db: Session, goods_ids: list[UUID]) -> dict[UUID, list[str]]:
    if not goods_ids:
        return {}
    rows = db.execute(
        select(GoodsItemTag.goods_item_id, Tag.name)
        .join(Tag, Tag.id == GoodsItemTag.tag_id)
        .where(GoodsItemTag.goods_item_id.in_(goods_ids))
        .order_by(Tag.name.asc())
    ).all()
    tags_map: dict[UUID, list[str]] = defaultdict(list)
    for gid, tag_name in rows:
        tags_map[gid].append(tag_name)
    return tags_map


@router.post("", response_model=GoodsDetailResponse, status_code=status.HTTP_201_CREATED)
def create_goods(
    payload: GoodsCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    storage: StorageClient = Depends(get_storage_client),
) -> GoodsDetailResponse:
    category = _validate_goods_category_or_400(payload.category)
    normalized_tags = normalize_tags(payload.tags)
    now = datetime.now(timezone.utc)

    # 단일 DB 트랜잭션 내에서 AnalysisJob 행 잠금(FOR UPDATE)으로 중복 저장·만료 배치 경쟁 차단
    job = db.scalar(
        select(AnalysisJob)
        .where(
            AnalysisJob.id == payload.analysis_job_id,
            AnalysisJob.user_id == current_user.id,
        )
        .with_for_update()
    )
    if job is None:
        raise AppException(
            status_code=404,
            code="ANALYSIS_NOT_FOUND",
            message="연결할 분석 작업을 찾을 수 없습니다.",
        )

    if job.status == AnalysisJobStatus.SAVED.value:
        raise AppException(
            status_code=409,
            code="ANALYSIS_ALREADY_SAVED",
            message="이미 컬렉션에 저장된 분석 작업입니다.",
        )

    if job.status in (AnalysisJobStatus.EXPIRING.value, AnalysisJobStatus.EXPIRED.value) or (
        job.expires_at is not None and job.expires_at <= now
    ):
        raise AppException(
            status_code=410,
            code="ANALYSIS_EXPIRED",
            message="만료된 분석 작업은 저장할 수 없습니다. 사진을 다시 촬영해 주세요.",
        )

    if job.status not in (AnalysisJobStatus.SUCCEEDED.value, AnalysisJobStatus.FAILED.value):
        raise AppException(
            status_code=409,
            code="ANALYSIS_NOT_READY",
            message="아직 분석이 진행 중인 작업입니다. 완료 후 저장해 주세요.",
        )

    item = GoodsItem(
        user_id=current_user.id,
        analysis_job_id=job.id,
        name=payload.name,
        category=category.value,
        image_key=job.image_key,
        image_sha256=job.image_sha256,
        features=payload.features,
        memo=payload.memo,
        acquired_date=payload.acquired_date,
        acquired_place=payload.acquired_place,
        is_favorite=payload.is_favorite,
    )
    db.add(item)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise AppException(
            status_code=409,
            code="ANALYSIS_ALREADY_SAVED",
            message="이미 컬렉션에 저장된 분석 작업입니다.",
        )

    sync_goods_item_tags(db, current_user.id, item.id, normalized_tags)
    job.status = AnalysisJobStatus.SAVED.value
    job.expires_at = None

    db.commit()
    db.refresh(item)

    return GoodsDetailResponse(
        id=item.id,
        analysis_job_id=item.analysis_job_id,
        name=item.name,
        category=GoodsCategory(item.category),
        image_url=storage.generate_presigned_get_url(item.image_key),
        features=item.features,
        tags=normalized_tags,
        memo=item.memo,
        acquired_date=item.acquired_date,
        acquired_place=item.acquired_place,
        is_favorite=item.is_favorite,
        created_at=item.created_at,
        updated_at=item.updated_at,
    )


@router.get("", response_model=GoodsListResponse)
def list_goods(
    category: GoodsCategory | None = Query(default=None),
    tag: str | None = Query(default=None),
    q: str | None = Query(default=None),
    favorite: bool | None = Query(default=None),
    sort: Literal["latest", "oldest", "name"] = Query(default="latest"),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=50),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    storage: StorageClient = Depends(get_storage_client),
) -> GoodsListResponse:
    base_stmt = select(GoodsItem).where(GoodsItem.user_id == current_user.id)

    if category is not None:
        base_stmt = base_stmt.where(GoodsItem.category == category.value)

    if favorite is not None:
        base_stmt = base_stmt.where(GoodsItem.is_favorite.is_(favorite))

    if tag is not None and tag.strip():
        normalized_tag = normalize_single_tag(tag)
        base_stmt = (
            base_stmt.join(GoodsItemTag, GoodsItemTag.goods_item_id == GoodsItem.id)
            .join(Tag, Tag.id == GoodsItemTag.tag_id)
            .where(Tag.user_id == current_user.id, Tag.name == normalized_tag)
        )

    if q is not None and q.strip():
        escaped = (
            q.strip()
            .replace("\\", "\\\\")
            .replace("%", "\\%")
            .replace("_", "\\_")
        )
        keyword = f"%{escaped}%"
        tag_match_exists = exists(
            select(1)
            .select_from(GoodsItemTag)
            .join(Tag, Tag.id == GoodsItemTag.tag_id)
            .where(
                GoodsItemTag.goods_item_id == GoodsItem.id,
                Tag.user_id == current_user.id,
                Tag.name.ilike(keyword, escape="\\"),
            )
        )
        base_stmt = base_stmt.where(
            or_(
                GoodsItem.name.ilike(keyword, escape="\\"),
                GoodsItem.memo.ilike(keyword, escape="\\"),
                GoodsItem.acquired_place.ilike(keyword, escape="\\"),
                tag_match_exists,
            )
        )

    total = db.scalar(select(func.count()).select_from(base_stmt.subquery())) or 0

    if sort == "oldest":
        order_clauses = (GoodsItem.created_at.asc(), GoodsItem.id.asc())
    elif sort == "name":
        order_clauses = (GoodsItem.name.asc(), GoodsItem.id.asc())
    else:
        order_clauses = (GoodsItem.created_at.desc(), GoodsItem.id.desc())

    items = db.scalars(
        base_stmt.order_by(*order_clauses)
        .offset((page - 1) * size)
        .limit(size)
    ).all()

    tags_map = _fetch_tags_map(db, [item.id for item in items])

    return GoodsListResponse(
        items=[
            GoodsListItem(
                id=item.id,
                name=item.name,
                category=GoodsCategory(item.category),
                image_url=storage.generate_presigned_get_url(item.image_key),
                tags=tags_map.get(item.id, []),
                acquired_date=item.acquired_date,
                acquired_place=item.acquired_place,
                is_favorite=item.is_favorite,
                created_at=item.created_at,
            )
            for item in items
        ],
        pagination=PaginationMeta(
            page=page,
            size=size,
            total=total,
            has_next=(page * size) < total,
        ),
    )


@router.get("/{goods_id}", response_model=GoodsDetailResponse)
def get_goods_detail(
    goods_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    storage: StorageClient = Depends(get_storage_client),
) -> GoodsDetailResponse:
    item = db.scalar(
        select(GoodsItem).where(
            GoodsItem.id == goods_id,
            GoodsItem.user_id == current_user.id,
        )
    )
    if item is None:
        raise AppException(
            status_code=404,
            code="GOODS_NOT_FOUND",
            message="굿즈를 찾을 수 없습니다.",
        )

    tags = _fetch_tags_map(db, [item.id]).get(item.id, [])
    return GoodsDetailResponse(
        id=item.id,
        analysis_job_id=item.analysis_job_id,
        name=item.name,
        category=GoodsCategory(item.category),
        image_url=storage.generate_presigned_get_url(item.image_key),
        features=item.features,
        tags=tags,
        memo=item.memo,
        acquired_date=item.acquired_date,
        acquired_place=item.acquired_place,
        is_favorite=item.is_favorite,
        created_at=item.created_at,
        updated_at=item.updated_at,
    )


@router.patch("/{goods_id}", response_model=GoodsDetailResponse)
def update_goods(
    goods_id: UUID,
    payload: GoodsUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    storage: StorageClient = Depends(get_storage_client),
) -> GoodsDetailResponse:
    item = db.scalar(
        select(GoodsItem)
        .where(
            GoodsItem.id == goods_id,
            GoodsItem.user_id == current_user.id,
        )
        .with_for_update()
    )
    if item is None:
        raise AppException(
            status_code=404,
            code="GOODS_NOT_FOUND",
            message="굿즈를 찾을 수 없습니다.",
        )

    fields_set = payload.model_fields_set
    if "name" in fields_set and payload.name is not None:
        item.name = payload.name
    if "category" in fields_set and payload.category is not None:
        item.category = _validate_goods_category_or_400(payload.category).value
    if "features" in fields_set and payload.features is not None:
        item.features = payload.features
    if "memo" in fields_set:
        item.memo = payload.memo
    if "acquired_date" in fields_set:
        item.acquired_date = payload.acquired_date
    if "acquired_place" in fields_set:
        item.acquired_place = payload.acquired_place
    if "is_favorite" in fields_set and payload.is_favorite is not None:
        item.is_favorite = payload.is_favorite

    if "tags" in fields_set and payload.tags is not None:
        normalized = normalize_tags(payload.tags)
        sync_goods_item_tags(db, current_user.id, item.id, normalized)

    db.commit()
    db.refresh(item)
    tags = _fetch_tags_map(db, [item.id]).get(item.id, [])

    return GoodsDetailResponse(
        id=item.id,
        analysis_job_id=item.analysis_job_id,
        name=item.name,
        category=GoodsCategory(item.category),
        image_url=storage.generate_presigned_get_url(item.image_key),
        features=item.features,
        tags=tags,
        memo=item.memo,
        acquired_date=item.acquired_date,
        acquired_place=item.acquired_place,
        is_favorite=item.is_favorite,
        created_at=item.created_at,
        updated_at=item.updated_at,
    )


@router.delete("/{goods_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_goods(
    goods_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    storage: StorageClient = Depends(get_storage_client),
) -> Response:
    item = db.scalar(
        select(GoodsItem)
        .where(
            GoodsItem.id == goods_id,
            GoodsItem.user_id == current_user.id,
        )
        .with_for_update()
    )
    if item is None:
        raise AppException(
            status_code=404,
            code="GOODS_NOT_FOUND",
            message="굿즈를 찾을 수 없습니다.",
        )

    linked_job_id = item.analysis_job_id
    image_key = item.image_key

    # 1단계: 단일 DB 트랜잭션에서 굿즈 삭제 + 연결 작업을 EXPIRING 선점 후 커밋
    db.delete(item)
    if linked_job_id is not None:
        db.execute(
            update(AnalysisJob)
            .where(AnalysisJob.id == linked_job_id, AnalysisJob.user_id == current_user.id)
            .values(status=AnalysisJobStatus.EXPIRING.value, expires_at=None)
        )
    db.commit()

    # 2단계: DB 커밋 완료 후 즉시 S3 DELETE 시도 → 성공 시 EXPIRED 마감 (실패 시 EXPIRING 유지해 배치가 재시도)
    try:
        storage.delete_object(image_key)
    except Exception:
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    if linked_job_id is not None:
        db.execute(
            update(AnalysisJob)
            .where(
                AnalysisJob.id == linked_job_id,
                AnalysisJob.status == AnalysisJobStatus.EXPIRING.value,
            )
            .values(status=AnalysisJobStatus.EXPIRED.value)
        )
        db.commit()

    return Response(status_code=status.HTTP_204_NO_CONTENT)
