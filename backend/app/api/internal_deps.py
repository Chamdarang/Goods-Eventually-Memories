import hmac
import re

from fastapi import Depends, Header
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppException
from app.db.session import get_db
from app.models.user import User

_EXTERNAL_USER_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,40}$")
_DISABLED_PASSWORD_HASH = "!internal-service-account-login-disabled!"


def verify_internal_api_key(
    x_internal_api_key: str | None = Header(default=None, alias="X-Internal-Api-Key"),
) -> None:
    expected = settings.internal_api_key.strip()
    if not expected:
        raise AppException(
            status_code=503,
            code="INTERNAL_INTEGRATION_DISABLED",
            message="내부 서비스 연동이 비활성화되어 있습니다.",
        )
    if not x_internal_api_key or not hmac.compare_digest(x_internal_api_key, expected):
        raise AppException(
            status_code=401,
            code="INVALID_INTERNAL_API_KEY",
            message="유효하지 않은 내부 서비스 인증 키입니다.",
        )


def get_yume_shadow_user(
    _: None = Depends(verify_internal_api_key),
    x_external_user_id: str | None = Header(default=None, alias="X-External-User-Id"),
    db: Session = Depends(get_db),
) -> User:
    """YUME 사용자 ID를 GEM 내부 전용 섀도우 계정(`yume:<id>`)으로 매핑한다.
    일반 회원가입은 콜론(:)을 허용하지 않으므로 일반 계정과 충돌하지 않으며 직접 로그인도 불가하다.
    """
    cleaned = x_external_user_id.strip() if x_external_user_id else ""
    if not _EXTERNAL_USER_ID_RE.match(cleaned):
        raise AppException(
            status_code=400,
            code="INVALID_EXTERNAL_USER_ID",
            message="유효한 X-External-User-Id 헤더가 필요합니다.",
        )

    shadow_username = f"yume:{cleaned}"
    user = db.scalar(select(User).where(User.username == shadow_username))
    if user is not None:
        return user

    user = User(
        username=shadow_username,
        password_hash=_DISABLED_PASSWORD_HASH,
        nickname=f"yume_{cleaned}",
    )
    db.add(user)
    try:
        db.commit()
        db.refresh(user)
        return user
    except IntegrityError:
        db.rollback()
        existing = db.scalar(select(User).where(User.username == shadow_username))
        if existing is not None:
            return existing
        raise
