from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .config import allowed_origins, settings
from .db import check_db

app = FastAPI(title=settings.app_name, version=settings.version)

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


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
