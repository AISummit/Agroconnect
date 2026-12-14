"""AGROCONNECT AI - FastAPI application factory.

Mount points:
  /api/v1/*      versioned REST API (OpenAPI documented)
  /api/v1/ws     authenticated WebSocket fan-out
  /health        liveness + database probe
  /uploads/*     locally stored images (S3 is used when configured)
"""
from __future__ import annotations

import asyncio
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app.core.config import settings
from app.core.db import healthcheck, init_db
from app.core.errors import register_error_handlers
from app.core.logging import RequestContextMiddleware, configure_logging
from app.core.ratelimit import RateLimitMiddleware
from app.core.security import decode_token
from app.services.realtime import manager

VERSION = "1.0.0"
STARTED_AT = time.time()


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging()
    manager.bind_loop(asyncio.get_running_loop())
    init_db()
    if settings.demo_mode:
        try:
            from app.seed import ensure_seed_data

            ensure_seed_data()
        except Exception:  # pragma: no cover - seeding is best effort at boot
            import logging

            logging.getLogger("agroconnect").exception("seed on startup failed")
    Path(settings.upload_dir).mkdir(parents=True, exist_ok=True)
    yield


def create_app() -> FastAPI:
    app = FastAPI(
        title=settings.app_name,
        version=VERSION,
        description=(
            "AI-powered agricultural supply-chain coordination platform for Kwara State, Nigeria. "
            "Coordinates supply, demand, market intelligence, logistics and transactions through a "
            "LangGraph multi-agent system with human approval checkpoints."
        ),
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        lifespan=lifespan,
        contact={"name": "AGROCONNECT AI", "url": settings.frontend_base_url},
        license_info={"name": "Proprietary"},
    )

    app.add_middleware(GZipMiddleware, minimum_size=800)
    app.add_middleware(RequestContextMiddleware)
    app.add_middleware(RateLimitMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=[settings.request_id_header],
    )

    register_error_handlers(app)

    from app.api.v1.router import api_router

    app.include_router(api_router, prefix=settings.api_v1_prefix)

    upload_dir = Path(settings.upload_dir)
    upload_dir.mkdir(parents=True, exist_ok=True)
    app.mount("/uploads", StaticFiles(directory=str(upload_dir)), name="uploads")

    @app.get("/health", tags=["system"], summary="Liveness and database probe")
    def health():
        db_ok = healthcheck()
        return JSONResponse(
            status_code=200 if db_ok else 503,
            content={
                "status": "ok" if db_ok else "degraded",
                "database": "ok" if db_ok else "unreachable",
                "version": VERSION,
                "environment": settings.environment,
                "uptime_seconds": round(time.time() - STARTED_AT, 1),
            },
        )

    @app.get("/ready", tags=["system"])
    def ready():
        return {"ready": healthcheck()}

    @app.get(f"{settings.api_v1_prefix}/meta", tags=["system"], summary="Runtime capabilities and provider modes")
    def meta():
        return {
            "name": settings.app_name,
            "version": VERSION,
            "environment": settings.environment,
            "demo_mode": settings.demo_mode,
            "currency": "NGN",
            "modes": settings.runtime_mode,
            "frontend_base_url": settings.frontend_base_url,
            "docs": "/docs",
        }

    @app.get(f"{settings.api_v1_prefix}/metrics", tags=["system"], summary="Minimal Prometheus text metrics")
    def metrics():
        from sqlalchemy import func, select

        from app.core.db import SessionLocal
        from app.models import AgentExecution, Order, ProduceListing, User

        with SessionLocal() as db:
            counts = {
                "agroconnect_users": db.execute(select(func.count()).select_from(User)).scalar() or 0,
                "agroconnect_listings": db.execute(select(func.count()).select_from(ProduceListing)).scalar() or 0,
                "agroconnect_orders": db.execute(select(func.count()).select_from(Order)).scalar() or 0,
                "agroconnect_agent_executions": db.execute(select(func.count()).select_from(AgentExecution)).scalar() or 0,
            }
        lines = ["# HELP agroconnect_uptime_seconds Process uptime", "# TYPE agroconnect_uptime_seconds gauge",
                 f"agroconnect_uptime_seconds {time.time() - STARTED_AT:.0f}"]
        for name, value in counts.items():
            lines.append(f"# TYPE {name} gauge")
            lines.append(f"{name} {value}")
        from fastapi.responses import PlainTextResponse

        return PlainTextResponse("\n".join(lines) + "\n")

    @app.websocket(f"{settings.api_v1_prefix}/ws")
    async def websocket_endpoint(websocket: WebSocket):
        token = websocket.query_params.get("token")
        topics = [t for t in (websocket.query_params.get("topics") or "agents,orders,deliveries,alerts").split(",") if t]
        user_id = None
        if token:
            try:
                user_id = decode_token(token).get("sub")
            except Exception:
                await websocket.close(code=4401)
                return
        await manager.connect(websocket, topics=topics, user_id=user_id)
        try:
            await websocket.send_json({"type": "connected", "topics": topics})
            while True:
                message = await websocket.receive_text()
                if message == "ping":
                    await websocket.send_text("pong")
        except WebSocketDisconnect:
            await manager.disconnect(websocket, topics=topics, user_id=user_id)
        except Exception:  # pragma: no cover
            await manager.disconnect(websocket, topics=topics, user_id=user_id)

    @app.get("/", include_in_schema=False)
    def root(request: Request):
        return {
            "service": settings.app_name,
            "version": VERSION,
            "tagline": "Reducing food waste. Connecting farmers. Feeding communities.",
            "docs": str(request.base_url).rstrip("/") + "/docs",
            "api": settings.api_v1_prefix,
        }

    return app


app = create_app()
