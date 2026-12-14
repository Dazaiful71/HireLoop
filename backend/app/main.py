import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from . import demo, events
from .config import settings
from .ratelimit import client_ip
from .db import Base, SessionLocal, engine, upgrade_schema
from .models import Job
from .realtime import hub
from .routers import analytics, auth, candidates, imports, jobs, public, webhooks
from .security import SESSION_COOKIE, user_from_token

logging.basicConfig(level=logging.INFO)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # With Redis, board events come through pub/sub (from other API instances and the parsing
    # worker), so each instance listens and forwards them to its own WebSocket viewers.
    listener = asyncio.create_task(events.listen_forever()) if settings.redis_url else None
    if settings.demo_mode:
        demo.start_background_resets()
    yield
    if listener:
        listener.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await listener


app = FastAPI(
    title="HireLoop", version="2.0.0", description="Recruitment pipeline with AI resume parsing", lifespan=lifespan
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.cors_origins.split(",") if o.strip()],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

Base.metadata.create_all(bind=engine)
upgrade_schema()

app.include_router(auth.router)
app.include_router(jobs.router)
app.include_router(candidates.router)
app.include_router(analytics.router)
app.include_router(webhooks.router)
app.include_router(public.router)
app.include_router(imports.router)


def _queue_status() -> dict:
    """How many parsing workers are alive and how many resumes are waiting. If Redis is up but no
    worker runs, uploads wait forever; this makes that visible."""
    try:
        from redis import Redis
        from rq import Queue, Worker

        conn = Redis.from_url(settings.redis_url, socket_connect_timeout=2, socket_timeout=2)
        return {"workers": Worker.count(connection=conn), "waiting": Queue("parsing", connection=conn).count}
    except Exception as exc:
        return {"error": f"Redis unavailable: {exc.__class__.__name__}"}


@app.get("/api/health")
def health(request: Request):
    info = {
        "status": "ok",
        # The caller's own address as the rate limiter sees it. After deploying behind a new proxy,
        # check this shows your real public IP, not an internal 10.x/172.x one.
        "your_address": client_ip(request),
        "forwarded_for": request.headers.get("x-forwarded-for", ""),
        "llm_parsing": bool(settings.gemini_api_key),
        "background_parsing": bool(settings.redis_url),
        "email_intake": bool(settings.mailgun_signing_key),
        "worker_stuck_minutes": settings.worker_stuck_minutes,
    }
    if settings.redis_url:
        info["queue"] = _queue_status()
    return info


def _origin_allowed(ws: WebSocket) -> bool:
    """Browsers send cookies with WebSocket handshakes even from other sites, so a page elsewhere
    could open a board as the signed-in user ("cross-site WebSocket hijacking"). Only accept
    handshakes from our own origin (or the configured dev origins). Non-browser clients send no Origin."""
    origin = ws.headers.get("origin")
    if not origin:
        return True
    allowed = {o.strip().rstrip("/") for o in settings.cors_origins.split(",") if o.strip()}
    if origin.rstrip("/") in allowed:
        return True
    host = ws.headers.get("host", "")
    return urlparse(origin).netloc == host


@app.websocket("/api/ws/jobs/{job_id}")
async def board_socket(ws: WebSocket, job_id: int, token: str = ""):
    # The browser authenticates with its httpOnly session cookie, so no token appears in the URL
    # (URLs end up in logs). A ?token= query parameter is still accepted for non-browser clients.
    if not _origin_allowed(ws):
        await ws.close(code=status.WS_1008_POLICY_VIOLATION)
        return
    token = token or ws.cookies.get(SESSION_COOKIE, "")
    db = SessionLocal()
    try:
        user = user_from_token(token, db)
        job_exists = db.get(Job, job_id) is not None
    except HTTPException:
        await ws.close(code=status.WS_1008_POLICY_VIOLATION)
        return
    finally:
        db.close()
    if not job_exists:
        await ws.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    # Presence ("2 viewing") is counted per server: viewers connected to another instance aren't
    # included. Fine for a small team on one or two instances; documented as a known limitation.
    await hub.join(job_id, ws, user.id)
    await hub.broadcast(job_id, {"type": "presence", "viewers": hub.viewers(job_id), "joined": user.name})
    try:
        while True:
            await ws.receive_text()  # keep-alive pings from the client; nothing else is expected
    except WebSocketDisconnect:
        pass
    finally:
        await hub.leave(job_id, ws)
        await hub.broadcast(job_id, {"type": "presence", "viewers": hub.viewers(job_id)})


# Single-image deploy: the same service also serves the built React app (STATIC_DIR), so there's
# one URL, no CORS and no separate web server. Locally, Vite or the Nginx container does this instead.
if settings.static_dir and Path(settings.static_dir).is_dir():
    static_root = Path(settings.static_dir).resolve()

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa(full_path: str):
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not found")
        candidate = (static_root / full_path).resolve()
        # Real files (JS, CSS, icons) are served as-is; anything else is a React Router page.
        if full_path and candidate.is_file() and candidate.is_relative_to(static_root):
            return FileResponse(candidate)
        return FileResponse(static_root / "index.html")
