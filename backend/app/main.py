import asyncio
import hmac
import logging
import threading
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.api.routes import router
from app.api.routes_extra import router as extra_router
from app.config import Settings, get_settings
from app.db import session_factory
from app.llm.providers import get_provider
from app.security import session_token, verify_token
from app.services import demo, embeddings, metrics, telemetry
from app.services.engine import engine
from app.services.ratelimit import RateLimiter, make_limiter

DEV_SECRET = Settings.model_fields["secret_key"].default
logging.basicConfig(level=logging.INFO, format='{"t":"%(asctime)s","lvl":"%(levelname)s","log":"%(name)s","msg":"%(message)s"}')


@asynccontextmanager
async def lifespan(app: FastAPI):
    telemetry.setup()
    metrics.install_usage_sink()
    session_factory()  # lazy: creates the engine+tables once unless already initialised
    engine.recover_interrupted()
    embeddings.warm_up()
    if get_settings().demo:
        threading.Thread(target=demo.seed, name="seed-demo", daemon=True).start()
    yield
    engine.wait_idle(5)
    telemetry.flush()


def _metrics_allowed(request: Request) -> bool:
    cfg = get_settings()
    if cfg.metrics_token:
        return hmac.compare_digest(request.headers.get("authorization", "").encode(), f"Bearer {cfg.metrics_token}".encode())
    return cfg.secret_key == DEV_SECRET  # no token: open on a developer's machine only


def create_app() -> FastAPI:
    s = get_settings()
    # Newer FastAPI versions trace by themselves and put raw paths and query strings (search text, file names) into spans.
    # The middleware below records route templates instead.
    app = FastAPI(title="JARVIS API", version="0.1.0", lifespan=lifespan, telemetry={"tracing": False})
    app.state.limiter = make_limiter(s.redis_url)
    app.add_middleware(
        CORSMiddleware, allow_origins=s.cors_origins, allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"], allow_headers=["Authorization", "Content-Type"],
    )

    @app.middleware("http")
    async def limit_and_headers(request: Request, call_next):
        path, cfg = request.url.path, get_settings()
        ip = request.client.host if request.client else "unknown"
        if cfg.client_ip_header and (forwarded := request.headers.get(cfg.client_ip_header)):
            ip = forwarded.split(",")[0].strip()
        if path.startswith("/api/") and request.method != "OPTIONS":  # CORS preflights are not API usage
            if path in ("/api/v1/auth/login", "/api/v1/auth/register"):  # brute-force protection: strict, per client IP
                key, limit = f"auth:{ip}", cfg.auth_rate_limit_per_minute
            else:  # general usage: per signed-in user, else per IP. Invalid tokens count as "not signed in".
                token, _ = session_token(request)
                user_id = verify_token(token) if token else None
                key = f"user:{user_id}" if user_id else f"ip:{ip}"
                limit = cfg.rate_limit_per_minute
            limiter = app.state.limiter
            allowed = limiter.allow(key, limit) if isinstance(limiter, RateLimiter) else await asyncio.to_thread(limiter.allow, key, limit)
            if not allowed:
                return JSONResponse({"detail": "Rate limit exceeded"}, status_code=429, headers={"Retry-After": "60"})
        started = time.perf_counter()
        if path.startswith("/api/") and not path.endswith("/events"):
            with telemetry.span(request.method, **{"http.request.method": request.method}) as span:
                response = await call_next(request)
                route_path = getattr(request.scope.get("route"), "path", "unmatched")
                span.update_name(f"{request.method} {route_path}")  # the template, so ids never reach the trace
                span.set_attributes({"http.route": route_path, "http.response.status_code": response.status_code})
        else:
            response = await call_next(request)
            route_path = getattr(request.scope.get("route"), "path", "unmatched")
        metrics.observe_request(request.method, route_path, response.status_code, time.perf_counter() - started)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @app.exception_handler(Exception)
    async def unhandled(_: Request, exc: Exception):
        logging.getLogger("jarvis").exception("unhandled error", exc_info=exc)
        return JSONResponse({"detail": "Internal server error"}, status_code=500)  # no internals leaked

    @app.get("/healthz")
    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/metrics", include_in_schema=False)
    def prometheus(request: Request):
        if not _metrics_allowed(request):
            return JSONResponse({"detail": "Set JARVIS_METRICS_TOKEN and send it as a bearer token"}, status_code=401)
        return Response(metrics.render(), media_type="text/plain; version=0.0.4")

    @app.get("/health/ready")
    def ready():
        try:
            with session_factory()() as db:
                db.execute(text("SELECT 1"))
            db_ok = True
        except Exception:
            db_ok = False
        p = get_provider()
        return JSONResponse(
            {"database": db_ok, "llm_provider": p.name, "llm_is_real": p.is_real,
             "vision": bool(p.supports_vision), "speech": bool(p.supports_speech), "workspace": str(s.workspace_root),
             "search_models_loaded": embeddings.ready()},
            status_code=200 if db_ok else 503,
        )

    app.include_router(router)
    app.include_router(extra_router)
    return app


app = create_app()
