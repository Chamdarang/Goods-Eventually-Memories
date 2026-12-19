from dataclasses import dataclass
from io import BytesIO

from PIL import Image, ImageOps, UnidentifiedImageError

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


def crop_image_bytes(
    data: bytes,
    *,
    x: float,
    y: float,
    width: float,
    height: float,
) -> ValidatedImage:
    """0~1 정규화 좌표로 이미지를 크롭하고 원본 포맷(WebP/JPEG/PNG)으로 재인코딩한다."""
    try:
        with Image.open(BytesIO(data)) as raw_img:
            img_format = (raw_img.format or "WEBP").upper()
            if img_format not in _ALLOWED_FORMATS:
                img_format = "WEBP"
            img = ImageOps.exif_transpose(raw_img)
            src_w, src_h = img.size
            sx = max(0, min(src_w - 1, int(round(x * src_w))))
            sy = max(0, min(src_h - 1, int(round(y * src_h))))
            sw = max(1, min(src_w - sx, int(round(width * src_w))))
            sh = max(1, min(src_h - sy, int(round(height * src_h))))

            cropped = img.crop((sx, sy, sx + sw, sy + sh))
            if img_format == "JPEG" and cropped.mode not in ("RGB", "L"):
                cropped = cropped.convert("RGB")

            buf = BytesIO()
            save_kwargs: dict[str, object] = {}
            if img_format in ("WEBP", "JPEG"):
                save_kwargs["quality"] = 85
            cropped.save(buf, format=img_format, **save_kwargs)
            out_bytes = buf.getvalue()
            out_w, out_h = cropped.size
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise AppException(
            status_code=400,
            code="INVALID_IMAGE",
            message="이미지 크롭 처리에 실패했습니다.",
        ) from exc

    mime_type, ext = _ALLOWED_FORMATS[img_format]
    return ValidatedImage(
        data=out_bytes,
        mime_type=mime_type,
        extension=ext,
        size_bytes=len(out_bytes),
        width=out_w,
        height=out_h,
    )
