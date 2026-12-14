from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import demo
from ..config import settings
from ..db import get_db
from ..models import Job, User
from .. import events
from ..schemas import DemoLogin, Token, UserBrief, UserCreate, UserOut, UserUpdate
from ..ratelimit import client_ip, enforce
from ..security import (
    clear_session_cookie,
    create_token,
    get_current_user,
    hash_password,
    require_role,
    set_session_cookie,
    verify_password,
)

router = APIRouter(prefix="/api", tags=["auth"])


def _create_user(db: Session, data: UserCreate, role: str) -> User:
    if db.scalar(select(User).where(User.email == data.email.lower())):
        raise HTTPException(status_code=409, detail="An account with this email already exists")
    user = User(email=data.email.lower(), name=data.name, password_hash=hash_password(data.password), role=role)
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@router.post("/auth/register", response_model=UserOut, status_code=201)
def register_first_admin(data: UserCreate, db: Session = Depends(get_db)):
    """Open sign-up only works once: the first account becomes the workspace admin."""
    if settings.demo_mode:
        raise HTTPException(status_code=403, detail="This is a demo workspace. Use the demo buttons to sign in.")
    if db.scalar(select(func.count(User.id))):
        raise HTTPException(status_code=403, detail="Sign-up is closed. Ask your admin to invite you.")
    return _create_user(db, data, role="admin")


@router.post("/auth/login", response_model=Token)
def login(
    request: Request, response: Response, form: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)
):
    # Brute-force protection: per address (one attacker, many accounts) and per account (many
    # addresses, one account). Successful logins count too, which keeps the logic simple.
    message = "Too many sign-in attempts. Please wait a few minutes and try again."
    enforce(f"login-ip:{client_ip(request)}", limit=30, window=300, message=message)
    enforce(f"login-account:{form.username.lower()}", limit=10, window=900, message=message)

    user = db.scalar(select(User).where(User.email == form.username.lower()))
    if not user or not verify_password(form.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Wrong email or password")
    if not user.active:
        raise HTTPException(status_code=403, detail="This account has been deactivated. Ask your admin.")
    token = create_token(user)
    set_session_cookie(response, token)
    # The token is also returned for API clients; the browser app ignores it and relies on the cookie.
    return Token(access_token=token)


@router.get("/demo")
def demo_info(db: Session = Depends(get_db)):
    """What the login page needs to show the demo buttons and the candidate link."""
    if not settings.demo_mode:
        return {"enabled": False}
    job = db.scalar(select(Job).where(Job.accepting_applications.is_(True), Job.status == "open").order_by(Job.id))
    return {
        "enabled": True,
        "roles": {role: name for role, (name, _email) in demo.ACCOUNTS.items()},
        "apply_job_id": job.id if job else None,
        "sample_status_token": demo.SAMPLE_STATUS_TOKEN,
    }


@router.post("/auth/demo", response_model=Token)
def demo_login(data: DemoLogin, request: Request, response: Response, db: Session = Depends(get_db)):
    """One-click sign-in to a demo account. Only exists in demo mode."""
    if not settings.demo_mode:
        raise HTTPException(status_code=404, detail="Not found")
    enforce(f"demo-login:{client_ip(request)}", limit=40, window=600, message="Too many demo sign-ins. Try again in a few minutes.")
    if data.role not in demo.ACCOUNTS:
        raise HTTPException(status_code=422, detail="Pick admin, recruiter or interviewer")
    user = db.scalar(select(User).where(User.email == demo.ACCOUNTS[data.role][1]))
    if user is None:
        raise HTTPException(status_code=503, detail="The demo is being reset. Try again in a minute.")
    token = create_token(user)
    set_session_cookie(response, token)
    return Token(access_token=token)


@router.post("/auth/logout", status_code=204)
def logout(response: Response):
    clear_session_cookie(response)


@router.get("/auth/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)):
    return user


@router.get("/auth/setup")
def setup_status(db: Session = Depends(get_db)):
    """Lets the frontend show 'create the first admin' instead of the login form on a fresh install."""
    return {"needs_setup": not db.scalar(select(func.count(User.id)))}


@router.post("/users", response_model=UserOut, status_code=201)
def invite_user(data: UserCreate, db: Session = Depends(get_db), _: User = Depends(require_role("admin"))):
    return _create_user(db, data, role=data.role)


@router.get("/users", response_model=list[UserOut])
def list_users(db: Session = Depends(get_db), _: User = Depends(require_role("admin"))):
    return db.scalars(select(User).order_by(User.created_at)).all()


@router.get("/team", response_model=list[UserBrief])
def active_teammates(db: Session = Depends(get_db), _: User = Depends(require_role("admin", "recruiter"))):
    """Names only, for picking interviewers. The full list with emails stays admin-only."""
    return db.scalars(select(User).where(User.active.is_(True)).order_by(User.name)).all()


@router.patch("/users/{user_id}", response_model=UserOut)
async def update_user(
    user_id: int, data: UserUpdate, db: Session = Depends(get_db), admin: User = Depends(require_role("admin"))
):
    """Change someone's role, or deactivate them when they leave (their access ends immediately)."""
    target = db.get(User, user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    if settings.demo_mode and demo.is_demo_account(target):
        raise HTTPException(status_code=403, detail="The demo accounts can't be changed. Invite a new teammate to try this.")
    changes = data.model_dump(exclude_unset=True, exclude_none=True)
    if target.id == admin.id and changes:
        # Also guarantees the workspace always keeps at least one active admin (the one making the change).
        raise HTTPException(status_code=400, detail="You can't change your own role or deactivate yourself")

    for field, value in changes.items():
        setattr(target, field, value)
    db.commit()
    db.refresh(target)
    if not target.active:
        await events.disconnect_user(target.id)
    return target
