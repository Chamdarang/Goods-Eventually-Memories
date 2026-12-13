from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppException
from app.core.security import decode_access_token
from app.db.session import get_db
from app.models.user import User

_bearer_scheme = HTTPBearer(auto_error=False)


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise AppException(
            status_code=401,
            code="UNAUTHORIZED",
            message="인증 토큰이 필요합니다.",
        )

    user_id = decode_access_token(credentials.credentials)
    if user_id is None:
        raise AppException(
            status_code=401,
            code="UNAUTHORIZED",
            message="유효하지 않거나 만료된 토큰입니다.",
        )

    user = db.scalar(select(User).where(User.id == user_id))
    if user is None:
        raise AppException(
            status_code=401,
            code="UNAUTHORIZED",
            message="사용자를 찾을 수 없습니다.",
        )
    if user.deleting_at is not None:
        raise AppException(
            status_code=401,
            code="ACCOUNT_DELETING",
            message="탈퇴 처리 중인 계정입니다.",
        )

    return user
