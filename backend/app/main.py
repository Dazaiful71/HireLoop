import logging

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.exceptions import HTTPException

from .config import settings
from .db import Base, SessionLocal, engine, upgrade_schema
from .models import Job
from .realtime import hub
from .routers import analytics, auth, candidates, jobs
from .security import user_from_token

logging.basicConfig(level=logging.INFO)

app = FastAPI(title="HireLoop", version="1.0.0", description="Recruitment pipeline with AI resume parsing")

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


@app.get("/api/health")
def health():
    return {"status": "ok", "llm_parsing": bool(settings.gemini_api_key)}


@app.websocket("/api/ws/jobs/{job_id}")
async def board_socket(ws: WebSocket, job_id: int, token: str = ""):
    # Browsers can't set headers on WebSocket requests, so the JWT comes as a query parameter.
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
