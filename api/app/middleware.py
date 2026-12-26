"""Request id on every call. The id is in the response header X-Request-Id
and in the audit log, so a user can quote it with an error."""

from uuid import uuid4

from fastapi import FastAPI, Request


def add_request_id(app: FastAPI) -> None:
    @app.middleware("http")
    async def request_id_middleware(request: Request, call_next):
        rid = request.headers.get("x-request-id") or str(uuid4())
        request.state.request_id = rid
        response = await call_next(request)
        response.headers["X-Request-Id"] = rid
        return response
