from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .ai.routes import router as ai_router
from .audit import router as audit_router
from .auth import router as auth_router
from .config import allowed_origins, settings
from .db import check_db
from .errors import register_error_handlers
from .masters import router as masters_router
from .middleware import add_request_id
from .users import router as users_router

app = FastAPI(title=settings.app_name, version=settings.version)

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

add_request_id(app)
register_error_handlers(app)
app.include_router(auth_router, prefix="/api/v1")
app.include_router(users_router, prefix="/api/v1")
app.include_router(masters_router, prefix="/api/v1")
app.include_router(audit_router, prefix="/api/v1")
app.include_router(ai_router, prefix="/api/v1")


@app.get("/")
def root() -> dict:
    return {"name": settings.app_name, "version": settings.version, "health": "/api/v1/health", "docs": "/docs"}


@app.get("/api/v1/health")
def health() -> dict:
    ok, detail = check_db()
    return {
        "status": "ok" if ok else "degraded",
        "service": settings.app_name,
        "version": settings.version,
        "environment": settings.environment,
        "database": detail,
    }
