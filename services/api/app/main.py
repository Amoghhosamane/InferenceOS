from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response
from app.config import settings
from app.routers.api import api_router
from app.routers.openai_v1 import openai_v1_router
from app.services.db import init_db
from app.services.http_client import http_client_manager
from app.services.local_agent import local_node_agent
from app.services.redis_manager import redis_service
from app.services.yaml_config import load_yaml_config


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        response: Response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-XSS-Protection"] = "1; mode=block"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
        return response


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Initialize SQLite WAL (default) / optional PostgreSQL schema
    await init_db()
    # Configure and start Local Node Agent telemetry loop
    cfg = load_yaml_config()
    local_node_agent.configure(
        base_url=cfg.local.base_url,
        sample_interval_ms=cfg.local.sample_interval_ms,
        stale_after_ms=cfg.local.stale_after_ms,
    )
    if cfg.local.enabled:
        local_node_agent.start()
    # Redis is strictly optional — only connect when REDIS_URL is explicitly set
    if settings.REDIS_URL.strip():
        await redis_service.initialize()
    yield
    await local_node_agent.stop()
    if settings.REDIS_URL.strip():
        await redis_service.close()
    await http_client_manager.close()


app = FastAPI(
    title=settings.PROJECT_NAME,
    description="InferenceOS v0.1.0: Hardware-aware local + cloud inference routing for AI agents",
    version=settings.VERSION,
    lifespan=lifespan,
)

app.add_middleware(SecurityHeadersMiddleware)

allowed_origins = list(settings.CORS_ORIGINS)
if settings.FRONTEND_URL and settings.FRONTEND_URL not in allowed_origins:
    allowed_origins.append(settings.FRONTEND_URL)

is_wildcard_cors = "*" in allowed_origins
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"] if is_wildcard_cors else allowed_origins,
    allow_origin_regex=None if is_wildcard_cors else r"https://.*\.vercel\.app",
    # Never pair allow_credentials=True with wildcard origins.
    allow_credentials=not is_wildcard_cors,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=[
        "X-InferenceOS-Trace-Id",
        "X-InferenceOS-Selected",
        "X-InferenceOS-Reason",
        "X-InferenceOS-VRAM-Free-MB",
    ],
)

app.include_router(openai_v1_router)
app.include_router(api_router, prefix=settings.API_V1_STR)


@app.get("/")
async def root():
    return {
        "platform": "InferenceOS",
        "version": settings.VERSION,
        "status": "online",
        "mock_mode": settings.MOCK_MODE,
        "free_mode_only": settings.FREE_MODE_ONLY,
        "openai_base_url": "/v1",
        "docs_url": "/docs",
    }
