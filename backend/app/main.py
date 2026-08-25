from __future__ import annotations

import json
import hashlib
import logging
import re
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal
from datetime import datetime, timezone

from fastapi import Depends, FastAPI, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from . import __version__
from .config import Settings, get_settings
from .database import Base, SessionLocal, engine, get_db
from .auth import (
    AggregateReader,
    BusinessReader,
    BusinessWriter,
    CSRF_COOKIE,
    CurrentPrincipal,
    OIDCClient,
    SESSION_COOKIE,
    _clear_session_cookies,
    _audit,
    create_session,
    get_oidc_client,
    get_principal,
    oidc_callback,
    oidc_login,
    verify_csrf_request,
)
from .models import AuthSession, CustomerAlert
from .schemas import (
    AlertDetail,
    AlertListResponse,
    ClaimAlertRequest,
    DashboardOverview,
    DashboardTrend,
    HealthResponse,
    RankingsResponse,
    UpdateAlertResultRequest,
)
from .seed import seed_demo_data
from .services.alerts import WorkflowError, claim_alert, get_alert, list_alerts, update_result
from .services.dashboard import get_overview, get_rankings, get_trend

settings = get_settings()
logger = logging.getLogger("fod.api")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "timestamp": time.time(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key in ("request_id", "method", "path", "status_code", "duration_ms"):
            if hasattr(record, key):
                payload[key] = getattr(record, key)
        return json.dumps(payload, ensure_ascii=False)


def configure_logging() -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=settings.log_level.upper(), handlers=[handler], force=True)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    configure_logging()
    settings.validate_auth()
    if settings.auto_create_schema:
        Base.metadata.create_all(bind=engine)
    if settings.seed_on_start:
        with SessionLocal() as db:
            created = seed_demo_data(db, settings.timezone)
            logger.info("seed_checked", extra={"seed_created": created})
    yield


app = FastAPI(
    title=settings.app_name,
    version=__version__,
    docs_url="/api/docs",
    redoc_url=None,
    openapi_url="/api/openapi.json",
    lifespan=lifespan,
)

if settings.cors_origin_list:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "OPTIONS"],
        allow_headers=["Content-Type", "X-CSRF-Token", "X-Request-ID"],
    )


@app.middleware("http")
async def request_context(request: Request, call_next):
    supplied_request_id = request.headers.get("x-request-id", "")
    request_id = supplied_request_id if re.fullmatch(r"[A-Za-z0-9._-]{1,80}", supplied_request_id) else str(uuid.uuid4())
    request.state.request_id = request_id
    started = time.perf_counter()
    response = await call_next(request)
    duration_ms = round((time.perf_counter() - started) * 1000, 1)
    response.headers["X-Request-ID"] = request_id
    logger.info(
        "request_complete",
        extra={
            "request_id": request_id,
            "method": request.method,
            "path": request.url.path,
            "status_code": response.status_code,
            "duration_ms": duration_ms,
        },
    )
    return response


@app.exception_handler(WorkflowError)
async def workflow_error_handler(_request: Request, exc: WorkflowError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": {"code": exc.code, "message": exc.message}},
    )


@app.exception_handler(RequestValidationError)
async def validation_error_handler(_request: Request, exc: RequestValidationError) -> JSONResponse:
    return JSONResponse(
        status_code=422,
        content={
            "error": {
                "code": "validation_error",
                "message": "请求参数校验失败",
                "details": json.loads(json.dumps(exc.errors(), default=str)),
            }
        },
    )


@app.get("/healthz", response_model=HealthResponse, tags=["system"])
def healthz(db: Session = Depends(get_db)) -> HealthResponse:
    db.execute(text("SELECT 1"))
    return HealthResponse(status="ok", database="ok", version=__version__)


@app.get("/auth/login", include_in_schema=False)
def login(request: Request, db: Session = Depends(get_db), config: Settings = Depends(get_settings), oidc: OIDCClient = Depends(get_oidc_client)) -> RedirectResponse:
    response = RedirectResponse(url="/fod/", status_code=302)
    url = oidc_login(request, response, db, config, oidc)
    response.headers["Location"] = url
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/auth/callback", include_in_schema=False)
def auth_callback(request: Request, state: str, code: str, db: Session = Depends(get_db), config: Settings = Depends(get_settings), oidc: OIDCClient = Depends(get_oidc_client)) -> RedirectResponse:
    response = RedirectResponse(url="/fod/", status_code=302)
    user = oidc_callback(request, response, db, config, oidc, state=state, code=code)
    create_session(db, response, user)
    response.headers["Cache-Control"] = "no-store"
    return response


@app.post("/auth/logout", status_code=204, include_in_schema=False)
def logout(request: Request, principal: CurrentPrincipal, db: Session = Depends(get_db), config: Settings = Depends(get_settings)) -> Response:
    verify_csrf_request(request, principal, db, config)
    response = Response(status_code=204)
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        session = db.scalar(select(AuthSession).where(AuthSession.token_hash == hashlib.sha256(token.encode("utf-8")).hexdigest(), AuthSession.revoked_at.is_(None)))
        if session:
            session.revoked_at = datetime.now(timezone.utc)
            _audit(db, request, "session_logout", user=session.user)
            db.commit()
    _clear_session_cookies(response)
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/api/v1/auth/me", tags=["auth"])
def auth_me(request: Request, response: Response, principal=Depends(get_principal)) -> dict:
    response.headers["Cache-Control"] = "no-store"
    return {"id": principal.user_id, "email": principal.email, "display_name": principal.display_name, "roles": sorted(principal.roles), "capabilities": sorted(capability for capability in ("aggregate.read", "business.read", "business.write", "security.manage") if principal.can(capability)), "csrf_token": request.cookies.get(CSRF_COOKIE, "")}


@app.get("/api/v1/dashboard/overview", response_model=DashboardOverview, tags=["dashboard"])
def dashboard_overview(
    period: Literal["day", "week", "month"] = "day",
    project_group: str | None = Query(default=None, max_length=16),
    channel: str | None = Query(default=None, max_length=64),
    db: Session = Depends(get_db),
    _principal: AggregateReader = None,
) -> DashboardOverview:
    return get_overview(db, settings, period, project_group, channel)


@app.get("/api/v1/dashboard/trend", response_model=DashboardTrend, tags=["dashboard"])
def dashboard_trend(
    period: Literal["day", "week", "month"] = "day",
    days: int = Query(default=14, ge=7, le=90),
    project_group: str | None = Query(default=None, max_length=16),
    channel: str | None = Query(default=None, max_length=64),
    db: Session = Depends(get_db),
    _principal: AggregateReader = None,
) -> DashboardTrend:
    return get_trend(db, settings, period, days, project_group, channel)


@app.get("/api/v1/rankings", response_model=RankingsResponse, tags=["dashboard"])
def rankings(
    period: Literal["day", "week", "month"] = "day",
    project_group: str | None = Query(default=None, max_length=16),
    channel: str | None = Query(default=None, max_length=64),
    db: Session = Depends(get_db),
    _principal: AggregateReader = None,
) -> RankingsResponse:
    return get_rankings(db, settings, period, project_group, channel)


@app.get("/api/v1/alerts", response_model=AlertListResponse, tags=["alerts"])
def alert_queue(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    status: Literal["open", "claimed", "waiting_feedback", "scheduled_callback", "converted", "closed"]
    | None = None,
    priority: Literal["P0", "P1", "P2"] | None = None,
    alert_type: Literal[
        "payment_failed",
        "registered_no_deposit",
        "trial_no_conversion",
        "high_stay_no_register",
    ]
    | None = None,
    project_group: str | None = Query(default=None, max_length=16),
    source_project_group: str | None = Query(default=None, max_length=16),
    channel: str | None = Query(default=None, max_length=64),
    db: Session = Depends(get_db),
    _principal: BusinessReader = None,
) -> AlertListResponse:
    return list_alerts(
        db, page, page_size, status, priority, alert_type, project_group, source_project_group, channel
    )


@app.get("/api/v1/alerts/{alert_id}", response_model=AlertDetail, tags=["alerts"])
def alert_detail(alert_id: str, db: Session = Depends(get_db), _principal: BusinessReader = None) -> AlertDetail:
    return get_alert(db, alert_id)


@app.post("/api/v1/alerts/{alert_id}/claim", response_model=AlertDetail, tags=["alerts"])
def claim(
    alert_id: str,
    payload: ClaimAlertRequest,
    request: Request,
    db: Session = Depends(get_db),
    principal: BusinessWriter = None,
) -> AlertDetail:
    return claim_alert(db, alert_id, payload, principal, request.state.request_id)


@app.patch("/api/v1/alerts/{alert_id}/result", response_model=AlertDetail, tags=["alerts"])
def followup_result(
    alert_id: str,
    payload: UpdateAlertResultRequest,
    request: Request,
    db: Session = Depends(get_db),
    principal: BusinessWriter = None,
) -> AlertDetail:
    return update_result(db, alert_id, payload, principal, request.state.request_id)


# API routes are registered before the static mount so /api and /healthz always win.
frontend_dir = settings.resolved_frontend_dir
if frontend_dir.is_dir() and (frontend_dir / "index.html").is_file():
    app.mount("/", StaticFiles(directory=frontend_dir, html=True), name="frontend")
else:
    @app.get("/", include_in_schema=False)
    def missing_frontend() -> dict[str, str]:
        return {"service": settings.app_name, "frontend": "not-mounted"}
