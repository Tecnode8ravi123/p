# shared/auth_routes.py
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select, insert
from sqlalchemy.ext.asyncio import AsyncSession

from .auth import AuthService, get_current_user
from .database import get_db, User, settings

router = APIRouter()

# ---------- Schemas ----------

class SignUpIn(BaseModel):
    username: str = Field(min_length=3, max_length=50)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)

class LoginIn(BaseModel):
    email: EmailStr
    password: str

class TokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int  # seconds left for access token

class MeOut(BaseModel):
    id: str
    username: str
    email: EmailStr
    is_active: bool

class RefreshIn(BaseModel):
    refresh_token: str

class LogoutIn(BaseModel):
    access_token: Optional[str] = None
    refresh_token: Optional[str] = None

# ---------- Helpers ----------

def _exp_seconds_from_minutes(minutes: int) -> int:
    return minutes * 60

def _get_access_expires_delta() -> timedelta:
    # settings.access_token_expire_minutes is Optional[int] per your model; we require it at runtime
    minutes = settings.access_token_expire_minutes
    if minutes is None:
        raise RuntimeError("settings.access_token_expire_minutes is not set")
    return timedelta(minutes=minutes)

def _now_utc() -> datetime:
    return datetime.now(timezone.utc)

# ---------- Routes ----------

@router.post("/signup", response_model=MeOut, status_code=status.HTTP_201_CREATED)
async def signup(payload: SignUpIn, db: AsyncSession = Depends(get_db)):
    # Uniqueness checks
    existing = await db.execute(
        select(User).where((User.email == payload.email) | (User.username == payload.username))
    )
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=400, detail="Username or email already exists")

    # Hash password
    hashed = AuthService.get_password_hash(payload.password)

    # Create user
    res = await db.execute(
        insert(User).values(
            username=payload.username,
            email=payload.email,
            hashed_password=hashed,
            is_active=True,
            created_at=_now_utc().replace(tzinfo=None)  # your columns are naive UTC
        ).returning(User.id, User.username, User.email, User.is_active)
    )
    row = res.first()
    return MeOut(id=str(row.id), username=row.username, email=row.email, is_active=row.is_active)


@router.post("/login", response_model=TokenPair)
async def login(payload: LoginIn, db: AsyncSession = Depends(get_db)):
    # Lookup user by email
    result = await db.execute(select(User).where(User.email == payload.email))
    user: Optional[User] = result.scalar_one_or_none()
    if not user or not user.is_active:
        raise HTTPException(status_code=401, detail="Invalid credentials")

    # Verify password
    if not AuthService.verify_password(payload.password, user.hashed_password):
        raise HTTPException(status_code=401, detail="Invalid credentials")

    # Build claims: "sub" is required for get_current_user
    claims = {"sub": str(user.id), "username": user.username, "email": user.email}

    access_expires_delta = _get_access_expires_delta()
    access_token = AuthService.create_access_token(claims, expires_delta=access_expires_delta)
    refresh_token = AuthService.create_refresh_token(claims)

    return TokenPair(
        access_token=access_token,
        refresh_token=refresh_token,
        token_type="bearer",
        expires_in=_exp_seconds_from_minutes(settings.access_token_expire_minutes or 15),
    )


@router.post("/refresh", response_model=TokenPair)
async def refresh(payload: RefreshIn):
    # Verify refresh token and its type
    decoded = AuthService.verify_token(payload.refresh_token, token_type="refresh")

    # Re-issue a fresh access (and rotate refresh for safety)
    claims = {
        "sub": decoded.get("sub"),
        "username": decoded.get("username"),
        "email": decoded.get("email"),
    }
    access_expires_delta = _get_access_expires_delta()
    new_access = AuthService.create_access_token(claims, expires_delta=access_expires_delta)
    new_refresh = AuthService.create_refresh_token(claims)

    return TokenPair(
        access_token=new_access,
        refresh_token=new_refresh,
        token_type="bearer",
        expires_in=_exp_seconds_from_minutes(settings.access_token_expire_minutes or 15),
    )


@router.post("/logout", status_code=status.HTTP_200_OK)
async def logout(payload: LogoutIn):
    """
    Blacklist provided tokens (access and/or refresh).
    Client should send the tokens it wants to invalidate.
    """
    # If nothing provided, it's a no-op (idempotent)
    atok = payload.access_token
    rtok = payload.refresh_token

    # Helper to decode exp and add to blacklist with TTL
    def _blacklist(token: str):
        try:
            # This verifies signature/exp first; we accept either token type here
            decoded = AuthService.verify_token(token, token_type=decoded_type(decoded_claims=None))
        except HTTPException:
            # token may already be invalid/expired; we ignore for idempotency
            return
        # Extract exp to compute TTL
        exp_ts = decoded.get("exp")
        if not exp_ts:
            return
        exp_dt = datetime.fromtimestamp(exp_ts, tz=timezone.utc)
        AuthService.blacklist_token(token, exp_dt.replace(tzinfo=None))  # your helper expects naive UTC

    # tiny trick: we don’t know token_type here; try access then refresh verification
    def decoded_type(decoded_claims):
        # Dummy – we will attempt both types by calling verify_token twice below
        return "access"

    if atok:
        try:
            decoded = AuthService.verify_token(atok, token_type="access")
            exp_dt = datetime.fromtimestamp(decoded["exp"], tz=timezone.utc)
            AuthService.blacklist_token(atok, exp_dt.replace(tzinfo=None))
        except HTTPException:
            # ignore
            pass

    if rtok:
        try:
            decoded = AuthService.verify_token(rtok, token_type="refresh")
            exp_dt = datetime.fromtimestamp(decoded["exp"], tz=timezone.utc)
            AuthService.blacklist_token(rtok, exp_dt.replace(tzinfo=None))
        except HTTPException:
            # ignore
            pass

    return {"status": "ok"}


@router.get("/me", response_model=MeOut)
async def me(current_user: User = Depends(get_current_user)):
    return MeOut(
        id=str(current_user.id),
        username=current_user.username,
        email=current_user.email,
        is_active=bool(current_user.is_active),
    )
