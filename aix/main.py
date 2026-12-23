from contextlib import asynccontextmanager
from logging import getLogger
from os import environ
from pathlib import Path
from time import monotonic
from uuid import uuid4

from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi import FastAPI, HTTPException, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import func, select, text
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import attachments, catalog, covers, fulfillment, identity, market, messages, operations, procurement, purchasing, supplier_analytics, supplier_monitor, token, token_image, trust
from .audit import request_context
from .db import DB, database_url, engine, utcnow, verify_runtime_role
from .error_codes import error_code
from .portal import install_portal


requests_log = getLogger("uvicorn.error.aix.request")
API_PREFIX = "/api/v1"


@asynccontextmanager
async def pilot_lifespan(app: FastAPI):
    database_url()
    try:
        token.validate_provider_settings()
    except HTTPException:
        raise RuntimeError("Pilot requires a valid model provider configuration") from None

    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    expected = ScriptDirectory.from_config(config).get_heads()
    try:
        with engine().connect() as connection:
            revisions = connection.scalars(text("SELECT version_num FROM public.alembic_version")).all()
            if sorted(revisions) != sorted(expected):
                raise RuntimeError("Pilot database must be at the release Alembic revision")
            verify_runtime_role(connection)
            if connection.scalar(text("SELECT paused FROM public.pilot_intake WHERE id = 1")) is None:
                raise RuntimeError("Pilot intake control is unavailable")
    except SQLAlchemyError:
        raise RuntimeError("Pilot PostgreSQL or its Alembic schema is unavailable") from None

    try:
        attachments.scan_file(b"AIX pilot startup scan\n")
    except HTTPException:
        raise RuntimeError("Pilot requires an available attachment scanner") from None
    app.state.schema_revision = revisions[0]
    app.state.pilot_ready = True
    try:
        yield
    finally:
        app.state.pilot_ready = False


def create_app() -> FastAPI:
    app = FastAPI(title="AIX Marketplace API", version="0.1.0", lifespan=pilot_lifespan)

    origins = [origin.strip() for origin in environ.get("AIX_CORS_ORIGINS", "").split(",") if origin.strip()]
    if "*" in origins:
        raise ValueError("AIX_CORS_ORIGINS requires explicit frontend origins")
    if origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            allow_methods=["GET", "POST", "PATCH", "DELETE"],
            allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "X-Filename", "X-AIX-Workspace"],
            expose_headers=["X-Request-ID", token.USAGE_ID_HEADER],
        )

    @app.middleware("http")
    async def correlate(request: Request, call_next):
        request_id = str(uuid4())
        context = request_context.set((request_id, request.client.host if request.client else None))
        started = monotonic()
        status = 500
        try:
            if getattr(app.state, "pilot_ready", False):
                response = await call_next(request)
            else:
                response = JSONResponse({"detail": "Pilot startup checks have not completed"}, status_code=503,
                                        headers={"X-AIX-Error-Code": "error.unavailable"})
            status = response.status_code
            response.headers["X-Request-ID"] = request_id
            if "authorization" in request.headers or request.method not in {"GET", "HEAD", "OPTIONS"}:
                response.headers["Cache-Control"] = "no-store"
            return response
        finally:
            request_context.reset(context)
            route = getattr(request.scope.get("route"), "path", None)
            # Included routers may expose their local template without the API prefix.
            if route and request.scope["path"].startswith(f"{API_PREFIX}/") and not route.startswith(f"{API_PREFIX}/"):
                route = f"{API_PREFIX}{route}"
            requests_log.info(
                "method=%s route=%s status=%d duration_ms=%d request_id=%s",
                request.method, route or "unmatched", status,
                int((monotonic() - started) * 1000), request_id,
            )

    @app.get("/healthz")
    def health(db: DB):
        try:
            db.execute(text("SELECT 1"))
        except OperationalError:
            raise HTTPException(503, "Database unavailable") from None
        return {"status": "ok"}

    @app.get("/readyz")
    def readiness(db: DB):
        checks = {"database": "unavailable", "scanner": "unavailable"}
        try:
            revision = db.scalar(text(
                "SELECT version_num FROM public.alembic_version "
                "WHERE EXISTS (SELECT FROM public.pilot_intake WHERE id = 1)"
            ))
            if revision == app.state.schema_revision:
                checks["database"] = "ok"
        except SQLAlchemyError:
            pass
        try:
            attachments.scan_file(b"AIX pilot readiness scan\n")
            checks["scanner"] = "ok"
        except HTTPException:
            pass
        ready = all(status == "ok" for status in checks.values())
        return JSONResponse({"status": "ok" if ready else "unavailable", "checks": checks},
                            status_code=200 if ready else 503, headers={"Cache-Control": "no-store"})

    @app.get(f"{API_PREFIX}/admin/system/status")
    def system_status(db: DB, _operator: identity.Operator):
        queue = operations.exception_queue(utcnow())
        counts = dict(db.execute(select(queue.c.kind, func.count()).group_by(queue.c.kind)).tuples().all())
        return {"schema_revision": app.state.schema_revision, "exception_counts": counts}

    @app.exception_handler(StarletteHTTPException)
    async def api_error(request: Request, error: StarletteHTTPException):
        response = await http_exception_handler(request, error)
        if request.url.path.startswith(f"{API_PREFIX}/"):
            response.headers["X-AIX-Error-Code"] = error_code(error.status_code, error.detail)
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request: Request, error: RequestValidationError):
        errors = [
            {"loc": issue["loc"], "type": issue["type"], "msg": issue["msg"]}
            for issue in error.errors()
        ]
        return JSONResponse(status_code=422, content={"detail": errors}, headers={"X-AIX-Error-Code": "error.validation"})

    for module in (identity, catalog, procurement, purchasing, fulfillment, token, token_image, messages,
                   attachments, covers, market, operations, supplier_analytics, supplier_monitor, trust):
        app.include_router(module.router, prefix=API_PREFIX)
    return app


app = create_app()
install_portal(app)
