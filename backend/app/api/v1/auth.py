import logging
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.config import settings
from app.core.errors import AppException
from app.core.security import (
    create_access_token,
    generate_refresh_token,
    hash_password,
    hash_refresh_token,
    verify_password,
)
from app.db.session import get_db
from app.models.analysis_job import AnalysisJob
from app.models.enums import AnalysisJobStatus
from app.models.goods import GoodsItem, Tag
from app.models.user import RefreshToken, User
from app.schemas.auth import (
    ChangePasswordRequest,
    DeleteAccountRequest,
    LoginRequest,
    QuotaResponse,
    SignupRequest,
    SignupResponse,
    TokenResponse,
    UpdateProfileRequest,
    UserMeResponse,
)
from app.services.rate_limit import check_login_rate_limit, get_daily_analysis_quota
from app.services.storage import StorageClient, get_storage_client

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/auth", tags=["auth"])

REFRESH_COOKIE_NAME = "gem_refresh_token"
REFRESH_COOKIE_PATH = "/api/v1/auth"


def _set_refresh_cookie(response: Response, raw_refresh_token: str) -> None:
    response.set_cookie(
        key=REFRESH_COOKIE_NAME,
        value=raw_refresh_token,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path=REFRESH_COOKIE_PATH,
        max_age=settings.refresh_token_expire_days * 24 * 60 * 60,
    )


def _clear_refresh_cookie(response: Response) -> None:
    response.delete_cookie(
        key=REFRESH_COOKIE_NAME,
        path=REFRESH_COOKIE_PATH,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
    )


@router.post("/signup", response_model=SignupResponse, status_code=status.HTTP_201_CREATED)
def signup(payload: SignupRequest, db: Session = Depends(get_db)) -> SignupResponse:
    user = User(
        username=payload.username,
        password_hash=hash_password(payload.password),
        nickname=payload.nickname,
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise AppException(
            status_code=409,
            code="USERNAME_ALREADY_EXISTS",
            message="이미 사용 중인 아이디입니다.",
        )
    db.refresh(user)
    return SignupResponse(
        id=user.id,
        username=user.username,
        nickname=user.nickname,
        created_at=user.created_at,
    )


@router.post("/login", response_model=TokenResponse)
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> TokenResponse:
    client_ip = request.client.host if request.client else "unknown"
    check_login_rate_limit(client_ip=client_ip, username=payload.username)

    user = db.scalar(select(User).where(User.username == payload.username.strip()))
    if user is None or user.deleting_at is not None or not verify_password(payload.password, user.password_hash):
        raise AppException(
            status_code=401,
            code="INVALID_CREDENTIALS",
            message="아이디 또는 비밀번호가 올바르지 않습니다.",
        )

    access_token, expires_in = create_access_token(user.id)
    raw_refresh_token, refresh_hash = generate_refresh_token()
    expires_at = datetime.now(timezone.utc) + timedelta(days=settings.refresh_token_expire_days)

    db.add(
        RefreshToken(
            user_id=user.id,
            token_hash=refresh_hash,
            expires_at=expires_at,
        )
    )
    db.commit()

    _set_refresh_cookie(response, raw_refresh_token)
    return TokenResponse(access_token=access_token, expires_in=expires_in)


@router.post("/refresh", response_model=TokenResponse)
def refresh_token(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> TokenResponse:
    raw_token = request.cookies.get(REFRESH_COOKIE_NAME)
    if not raw_token:
        raise AppException(
            status_code=401,
            code="INVALID_REFRESH_TOKEN",
            message="리프레시 토큰이 없습니다.",
        )

    now = datetime.now(timezone.utc)
    token_hash = hash_refresh_token(raw_token)

    # 단일 트랜잭션에서 유효·미폐기 토큰을 원자적으로 1회 소비(Rotation)
    consumed_user_id = db.execute(
        update(RefreshToken)
        .where(
            RefreshToken.token_hash == token_hash,
            RefreshToken.revoked_at.is_(None),
            RefreshToken.expires_at > now,
        )
        .values(revoked_at=now)
        .returning(RefreshToken.user_id)
    ).scalar_one_or_none()

    if consumed_user_id is None:
        db.rollback()
        _clear_refresh_cookie(response)
        raise AppException(
            status_code=401,
            code="INVALID_REFRESH_TOKEN",
            message="유효하지 않거나 이미 사용된 리프레시 토큰입니다.",
        )

    active_user = db.scalar(select(User.id).where(User.id == consumed_user_id, User.deleting_at.is_(None)))
    if active_user is None:
        db.commit()
        _clear_refresh_cookie(response)
        raise AppException(
            status_code=401,
            code="ACCOUNT_DELETING",
            message="탈퇴 처리 중인 계정입니다.",
        )

    new_access_token, expires_in = create_access_token(consumed_user_id)
    new_raw_refresh, new_refresh_hash = generate_refresh_token()
    new_expires_at = now + timedelta(days=settings.refresh_token_expire_days)

    db.add(
        RefreshToken(
            user_id=consumed_user_id,
            token_hash=new_refresh_hash,
            expires_at=new_expires_at,
        )
    )
    db.commit()

    _set_refresh_cookie(response, new_raw_refresh)
    return TokenResponse(access_token=new_access_token, expires_in=expires_in)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> Response:
    raw_token = request.cookies.get(REFRESH_COOKIE_NAME)
    if raw_token:
        now = datetime.now(timezone.utc)
        db.execute(
            update(RefreshToken)
            .where(
                RefreshToken.token_hash == hash_refresh_token(raw_token),
                RefreshToken.revoked_at.is_(None),
            )
            .values(revoked_at=now)
        )
        db.commit()

    _clear_refresh_cookie(response)
    response.status_code = status.HTTP_204_NO_CONTENT
    return response


@router.get("/me", response_model=UserMeResponse)
def get_me(current_user: User = Depends(get_current_user)) -> UserMeResponse:
    quota_dict = get_daily_analysis_quota(current_user.id)
    quota = QuotaResponse(**quota_dict) if quota_dict is not None else None
    return UserMeResponse(
        id=current_user.id,
        username=current_user.username,
        nickname=current_user.nickname,
        quota=quota,
    )


@router.patch("/me", response_model=UserMeResponse)
def update_profile(
    payload: UpdateProfileRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> UserMeResponse:
    user = db.scalar(
        select(User)
        .where(User.id == current_user.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if user is None:
        raise AppException(status_code=404, code="USER_NOT_FOUND", message="사용자를 찾을 수 없습니다.")
    user.nickname = payload.nickname
    db.commit()
    db.refresh(user)
    quota_dict = get_daily_analysis_quota(user.id)
    quota = QuotaResponse(**quota_dict) if quota_dict is not None else None
    return UserMeResponse(
        id=user.id,
        username=user.username,
        nickname=user.nickname,
        quota=quota,
    )


@router.post("/change-password", response_model=TokenResponse)
def change_password(
    payload: ChangePasswordRequest,
    response: Response,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TokenResponse:
    user = db.scalar(
        select(User)
        .where(User.id == current_user.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if user is None or not verify_password(payload.current_password, user.password_hash):
        raise AppException(
            status_code=401,
            code="INVALID_CREDENTIALS",
            message="현재 비밀번호가 올바르지 않습니다.",
        )
    if payload.current_password == payload.new_password:
        raise AppException(
            status_code=400,
            code="SAME_PASSWORD",
            message="새 비밀번호는 현재 비밀번호와 다르게 설정해 주세요.",
        )

    now = datetime.now(timezone.utc)
    user.password_hash = hash_password(payload.new_password)
    # 보안: 기존 모든 기기의 Refresh Token을 폐기하고 현재 세션용 토큰만 새로 발급
    db.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )

    access_token, expires_in = create_access_token(user.id)
    raw_refresh, refresh_hash = generate_refresh_token()
    db.add(
        RefreshToken(
            user_id=user.id,
            token_hash=refresh_hash,
            expires_at=now + timedelta(days=settings.refresh_token_expire_days),
        )
    )
    db.commit()

    _set_refresh_cookie(response, raw_refresh)
    return TokenResponse(access_token=access_token, expires_in=expires_in)


@router.delete("/me", status_code=status.HTTP_204_NO_CONTENT)
def delete_account(
    payload: DeleteAccountRequest,
    response: Response,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    storage: StorageClient = Depends(get_storage_client),
) -> Response:
    user = db.scalar(
        select(User)
        .where(User.id == current_user.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if user is None or not verify_password(payload.password, user.password_hash):
        raise AppException(
            status_code=401,
            code="INVALID_CREDENTIALS",
            message="비밀번호가 올바르지 않습니다.",
        )

    # 1) 탈퇴 진행 상태(deleting_at) 기록 + 모든 세션 폐기 + 미정리 이미지 EXPIRING 선점을 단일 트랜잭션 커밋
    #    이후 다른 탭에서의 로그인·재발급·신규 업로드가 즉시 차단된다.
    now = datetime.now(timezone.utc)
    user.deleting_at = now
    db.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user.id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    pending_rows = list(
        db.execute(
            select(AnalysisJob.id, AnalysisJob.image_key).where(
                AnalysisJob.user_id == user.id,
                AnalysisJob.status != AnalysisJobStatus.EXPIRED.value,
            )
        ).all()
    )
    claimed_job_ids = [row[0] for row in pending_rows]
    image_keys = {row[1] for row in pending_rows}
    if claimed_job_ids:
        db.execute(
            update(AnalysisJob)
            .where(AnalysisJob.id.in_(claimed_job_ids))
            .values(status=AnalysisJobStatus.EXPIRING.value, expires_at=None)
        )
    db.commit()

    # 2) 커밋 완료 후 S3(또는 로컬 스토리지) 객체 삭제
    deleted_keys: set[str] = set()
    failed_keys: list[str] = []
    for key in image_keys:
        try:
            storage.delete_object(key)
            deleted_keys.add(key)
        except Exception as exc:
            logger.warning("Account deletion storage cleanup failed for key=%s: %s", key, exc)
            failed_keys.append(key)

    # 삭제 성공한 작업들은 EXPIRED로 마감
    if deleted_keys:
        db.execute(
            update(AnalysisJob)
            .where(
                AnalysisJob.user_id == user.id,
                AnalysisJob.status == AnalysisJobStatus.EXPIRING.value,
                AnalysisJob.image_key.in_(deleted_keys),
            )
            .values(status=AnalysisJobStatus.EXPIRED.value)
        )
        db.commit()

    # 일부 S3 삭제가 실패했더라도 계정은 이미 deleting_at + 세션 폐기 상태이므로
    # 즉시 로그아웃(204) 처리하고, 남은 S3 정리 및 DB 레코드 삭제는 만료 배치가 이어서 완료한다.
    if failed_keys:
        _clear_refresh_cookie(response)
        response.status_code = status.HTTP_204_NO_CONTENT
        return response

    # 3) 모든 스토리지 정리가 완료되었고 신규 미정리 작업이 없을 때만 DB 레코드 일괄 삭제
    locked_user = db.scalar(
        select(User)
        .where(User.id == current_user.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_user is not None:
        remaining_uncleaned = db.scalar(
            select(AnalysisJob.id)
            .where(
                AnalysisJob.user_id == locked_user.id,
                AnalysisJob.status != AnalysisJobStatus.EXPIRED.value,
            )
            .limit(1)
        )
        if remaining_uncleaned is None:
            db.execute(delete(GoodsItem).where(GoodsItem.user_id == locked_user.id))
            db.execute(delete(Tag).where(Tag.user_id == locked_user.id))
            db.execute(delete(AnalysisJob).where(AnalysisJob.user_id == locked_user.id))
            db.execute(delete(RefreshToken).where(RefreshToken.user_id == locked_user.id))
            db.execute(delete(User).where(User.id == locked_user.id))
            db.commit()
        else:
            db.rollback()

    _clear_refresh_cookie(response)
    response.status_code = status.HTTP_204_NO_CONTENT
    return response
