import asyncio
import logging
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .admissions import router as admissions_router
from .ai.routes import router as ai_router
from .audit import router as audit_router
from .auth import router as auth_router
from .config import allowed_origins, settings
from .db import check_db
from .errors import register_error_handlers
from .faculty import router as faculty_router
from .finance import router as finance_router
from .jobs import router as jobs_router
from .masters import router as masters_router
from .middleware import add_request_id
from .outbox import outbox_loop
from .overview import router as overview_router
from .parentconnect import router as parentconnect_router
from .public import router as public_router
from .timetable import router as timetable_router
from .users import router as users_router
from .workers import offer_expiry_loop

logger = logging.getLogger("campus")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Run the offer expiry worker and the outbox worker inside the API process."""
    tasks = (
        [asyncio.create_task(offer_expiry_loop()), asyncio.create_task(outbox_loop())]
        if settings.worker_enabled
        else []
    )
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task


app = FastAPI(title=settings.app_name, version=settings.version, lifespan=lifespan)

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
app.include_router(admissions_router, prefix="/api/v1")
app.include_router(public_router, prefix="/api/v1")
app.include_router(finance_router, prefix="/api/v1")
app.include_router(faculty_router, prefix="/api/v1")
app.include_router(timetable_router, prefix="/api/v1")
app.include_router(jobs_router, prefix="/api/v1")
app.include_router(parentconnect_router, prefix="/api/v1")
app.include_router(overview_router, prefix="/api/v1")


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
