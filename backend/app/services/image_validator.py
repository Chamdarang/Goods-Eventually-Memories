from dataclasses import dataclass
from io import BytesIO

from PIL import Image, UnidentifiedImageError

from app.core.config import settings
from app.core.errors import AppException

_ALLOWED_FORMATS: dict[str, tuple[str, str]] = {
    "WEBP": ("image/webp", "webp"),
    "JPEG": ("image/jpeg", "jpg"),
    "PNG": ("image/png", "png"),
}


@dataclass(frozen=True)
class ValidatedImage:
    data: bytes
    mime_type: str
    extension: str
    size_bytes: int
    width: int
    height: int


def validate_uploaded_image(data: bytes) -> ValidatedImage:
    size_bytes = len(data)
    if size_bytes == 0:
        raise AppException(
            status_code=400,
            code="INVALID_IMAGE",
            message="비어 있는 이미지 파일입니다.",
        )

    if size_bytes > settings.max_image_size_bytes:
        raise AppException(
            status_code=400,
            code="IMAGE_TOO_LARGE",
            message="이미지 용량은 최대 2MB까지 업로드할 수 있습니다.",
        )

    try:
        # 1) 헤더만 열어 포맷과 해상도(2048px)를 먼저 검사 (Decompression Bomb 방어)
        with Image.open(BytesIO(data)) as img:
            img_format = (img.format or "").upper()
            width, height = img.size

        if img_format not in _ALLOWED_FORMATS:
            raise AppException(
                status_code=400,
                code="UNSUPPORTED_IMAGE_FORMAT",
                message="WebP, JPEG, PNG 형식의 이미지만 업로드할 수 있습니다.",
            )

        max_dim = settings.max_image_dimension
        if width > max_dim or height > max_dim:
            raise AppException(
                status_code=400,
                code="IMAGE_RESOLUTION_TOO_LARGE",
                message=f"이미지 가로·세로 크기는 최대 {max_dim}px 이하이어야 합니다.",
            )

        # 2) 치수 검증 통과 후에만 실제 픽셀 디코딩 검증
        with Image.open(BytesIO(data)) as verify_img:
            verify_img.verify()
        with Image.open(BytesIO(data)) as decoded:
            decoded.load()
    except AppException:
        raise
    except (UnidentifiedImageError, OSError, ValueError):
        raise AppException(
            status_code=400,
            code="INVALID_IMAGE",
            message="유효한 이미지 파일이 아닙니다. (WebP, JPEG, PNG만 지원)",
        )

    mime_type, ext = _ALLOWED_FORMATS[img_format]
    return ValidatedImage(
        data=data,
        mime_type=mime_type,
        extension=ext,
        size_bytes=size_bytes,
        width=width,
        height=height,
    )
