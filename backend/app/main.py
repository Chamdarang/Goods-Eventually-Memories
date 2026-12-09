from fastapi import FastAPI, HTTPException, Query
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
from app.services.storage import verify_local_storage_signature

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
)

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
