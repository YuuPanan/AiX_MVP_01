from contextlib import asynccontextmanager
from logging import getLogger
from os import environ
from time import monotonic
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import func, select, text
from sqlalchemy.exc import OperationalError, SQLAlchemyError, TimeoutError as PoolTimeout
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import (
    attachments, catalog, covers, fulfillment, identity, market, messages, operations, procurement, purchasing,
    regions, supplier_analytics, supplier_monitor, token, token_image, trust,
)
from .adapters.provider import validate_provider_settings
from .adapters.scanner import scan_file
from .audit import request_context
from .db import database_url, engine, SchemaMismatch, utcnow, verify_runtime_role, verify_schema
from .dependencies import DB, OperationsOperator
from .domain.usage import USAGE_ID_HEADER
from .error_codes import error_code
from .errors import BusinessError
from .portal import install_portal
from .readiness import system_checks
from .release import release_identity, schema_head
from .services.operations import exception_queue
from .settings import enabled_markets, verified_regions_required


requests_log = getLogger("uvicorn.error.aix.request")
API_PREFIX = "/api/v1"


@asynccontextmanager
async def pilot_lifespan(app: FastAPI):
    database_url()
    verified_regions_required()
    try:
        if "TOKEN_API" in enabled_markets():
            validate_provider_settings()
    except BusinessError:
        raise RuntimeError("Pilot requires a valid model provider configuration") from None

    schema = schema_head()
    app.state.release = release_identity(schema)
    try:
        with engine().connect() as connection:
            verify_schema(connection, schema)
            verify_runtime_role(connection)
    except SQLAlchemyError:
        raise RuntimeError("Pilot PostgreSQL or its Alembic schema is unavailable") from None

    try:
        scan_file(b"AIX pilot startup scan\n")
    except BusinessError:
        raise RuntimeError("Pilot requires an available attachment scanner") from None
    app.state.schema_revision = schema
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
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
            allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "X-Filename", "X-AIX-Workspace"],
            expose_headers=["X-Request-ID", "X-AIX-Release", USAGE_ID_HEADER],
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
            if getattr(app.state, "pilot_ready", False):
                response.headers["X-AIX-Release"] = app.state.release["release"]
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
        except SQLAlchemyError:
            raise HTTPException(503, "Database unavailable") from None
        return {"status": "ok"}

    @app.get("/readyz")
    def readiness(db: DB):
        checks = {"database": "unavailable", "scanner": "unavailable"}
        try:
            verify_schema(db, app.state.schema_revision)
            checks["database"] = "ok"
        except (SQLAlchemyError, SchemaMismatch):
            pass
        try:
            scan_file(b"AIX pilot readiness scan\n")
            checks["scanner"] = "ok"
        except BusinessError:
            pass
        ready = all(status == "ok" for status in checks.values())
        return JSONResponse({"status": "ok" if ready else "unavailable", "checks": checks},
                            status_code=200 if ready else 503, headers={"Cache-Control": "no-store"})

    @app.get(f"{API_PREFIX}/admin/system/status")
    def system_status(db: DB, _operator: OperationsOperator):
        queue = exception_queue(utcnow())
        counts = dict(db.execute(select(queue.c.kind, func.count()).group_by(queue.c.kind)).tuples().all())
        return {"schema_revision": app.state.schema_revision, "exception_counts": counts}

    @app.get(f"{API_PREFIX}/admin/system/checks")
    def checks(db: DB, _operator: OperationsOperator):
        return system_checks(db, app.state.schema_revision, app.state.release)

    @app.exception_handler(StarletteHTTPException)
    async def api_error(request: Request, error: StarletteHTTPException):
        response = await http_exception_handler(request, error)
        if request.url.path.startswith(f"{API_PREFIX}/"):
            response.headers["X-AIX-Error-Code"] = error_code(error.status_code, error.detail)
        return response

    @app.exception_handler(BusinessError)
    async def business_error(request: Request, error: BusinessError):
        return await api_error(request, HTTPException(error.status_code, error.detail, headers=error.headers))

    @app.exception_handler(OperationalError)
    @app.exception_handler(PoolTimeout)
    async def database_interrupted(request: Request, _error: SQLAlchemyError):
        # A lost connection at commit cannot tell the caller whether the write took effect.
        reading = request.method in ("GET", "HEAD", "OPTIONS")
        return JSONResponse(
            {"detail": "Database unavailable" if reading else "Submission outcome unknown"},
            status_code=503, headers={
                "Cache-Control": "no-store",
                "X-AIX-Error-Code": "error.unavailable" if reading else "error.submission_unknown",
            },
        )

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request: Request, error: RequestValidationError):
        errors = [
            {"loc": issue["loc"], "type": issue["type"], "msg": issue["msg"]}
            for issue in error.errors()
        ]
        return JSONResponse(status_code=422, content={"detail": errors}, headers={"X-AIX-Error-Code": "error.validation"})

    for module in (identity, catalog, regions, procurement, purchasing, fulfillment, token, token_image, messages,
                   attachments, covers, market, operations, supplier_analytics, supplier_monitor, trust):
        app.include_router(module.router, prefix=API_PREFIX)
    return app


app = create_app()
install_portal(app)
