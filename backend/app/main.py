import logging
import re
import time
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from app.api.v1.analyses import router as analyses_router
from app.api.v1.auth import router as auth_router
from app.api.v1.goods import router as goods_router
from app.api.v1.health import router as health_router
from app.api.v1.internal_analyses import router as internal_analyses_router
from app.api.v1.tags import router as tags_router
from app.core.config import BACKEND_DIR, settings
from app.core.errors import AppException, app_exception_handler
from app.core.logging_config import configure_logging, request_id_var
from app.services.storage import verify_local_storage_signature

configure_logging()
logger = logging.getLogger("app.http")
_REQUEST_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")

app = FastAPI(
    title=settings.app_name,
    version="0.1.0",
)

app.add_exception_handler(AppException, app_exception_handler)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Request-Id"],
)


@app.middleware("http")
async def request_context_middleware(request: Request, call_next):  # type: ignore[no-untyped-def]
    incoming_id = request.headers.get("X-Request-Id", "").strip()
    req_id = incoming_id if _REQUEST_ID_RE.match(incoming_id) else str(uuid4())
    token = request_id_var.set(req_id)
    started = time.perf_counter()
    try:
        response = await call_next(request)
        duration_ms = round((time.perf_counter() - started) * 1000, 1)
        response.headers["X-Request-Id"] = req_id
        logger.info(
            "http_request",
            extra={
                "method": request.method,
                "path": request.url.path,
                "status_code": response.status_code,
                "duration_ms": duration_ms,
            },
        )
        return response
    finally:
        request_id_var.reset(token)

app.include_router(health_router, prefix="/api/v1")
app.include_router(auth_router, prefix="/api/v1")
app.include_router(analyses_router, prefix="/api/v1")
app.include_router(internal_analyses_router, prefix="/api/v1")
app.include_router(goods_router, prefix="/api/v1")
app.include_router(tags_router, prefix="/api/v1")

if settings.storage_backend.lower() == "local":
    _local_storage_root = (BACKEND_DIR / ".local_storage").resolve()

    @app.get("/api/v1/local-storage/{file_path:path}", include_in_schema=False)
    def serve_local_storage(
        file_path: str,
        exp: int = Query(...),
        sig: str = Query(...),
    ) -> FileResponse:
        if not verify_local_storage_signature(file_path, exp, sig):
            raise HTTPException(status_code=403, detail="Invalid or expired signature")
        target = (_local_storage_root / file_path).resolve()
        if not target.is_relative_to(_local_storage_root) or not target.is_file():
            raise HTTPException(status_code=404, detail="Not found")
        return FileResponse(target)
