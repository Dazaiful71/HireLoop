from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import User
from ..schemas import Token, UserCreate, UserOut
from ..security import create_token, get_current_user, hash_password, require_role, verify_password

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
    if db.scalar(select(func.count(User.id))):
        raise HTTPException(status_code=403, detail="Sign-up is closed. Ask your admin to invite you.")
    return _create_user(db, data, role="admin")


@router.post("/auth/login", response_model=Token)
def login(form: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.email == form.username.lower()))
    if not user or not verify_password(form.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Wrong email or password")
    return Token(access_token=create_token(user))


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
