from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy import select, update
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
from app.models.user import RefreshToken, User
from app.schemas.auth import (
    LoginRequest,
    QuotaResponse,
    SignupRequest,
    SignupResponse,
    TokenResponse,
    UserMeResponse,
)
from app.services.rate_limit import check_login_rate_limit, get_daily_analysis_quota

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
    if user is None or not verify_password(payload.password, user.password_hash):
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
