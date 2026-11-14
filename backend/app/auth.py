"""
Clerk JWT verification middleware and FastAPI dependencies.

Flow:
  1. Client sends `Authorization: Bearer <clerk_session_token>`
  2. We fetch Clerk's JWKS (RS256 public keys) and cache them in-process.
  3. python-jose verifies the token signature and expiry.
  4. `get_current_user` resolves (or creates) the local User row from clerk_id.

JWKS are cached for JWKS_CACHE_TTL seconds; cache is invalidated on key-miss
so rolling Clerk key rotations are handled transparently.
"""
import logging
import os
import time
from typing import Optional

import httpx
from dotenv import load_dotenv
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError, jwt
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models import User, UserRole

load_dotenv()

logger = logging.getLogger(__name__)

CLERK_JWKS_URL: str = os.getenv(
    "CLERK_JWKS_URL",
    "https://REPLACE_ME.clerk.accounts.dev/.well-known/jwks.json",
)
JWKS_CACHE_TTL: int = int(os.getenv("JWKS_CACHE_TTL", "3600"))  # 1 hour

security = HTTPBearer(auto_error=False)

# ─── In-process JWKS cache ────────────────────────────────────────────────────

_jwks_cache: Optional[dict] = None
_jwks_fetched_at: float = 0.0


async def _fetch_jwks(force: bool = False) -> dict:
    """Return cached JWKS or fetch fresh ones from Clerk."""
    global _jwks_cache, _jwks_fetched_at
    now = time.monotonic()
    if not force and _jwks_cache and (now - _jwks_fetched_at) < JWKS_CACHE_TTL:
        return _jwks_cache
    async with httpx.AsyncClient(timeout=10) as client:
        resp = await client.get(CLERK_JWKS_URL)
        resp.raise_for_status()
    _jwks_cache = resp.json()
    _jwks_fetched_at = now
    return _jwks_cache


def _find_key(jwks: dict, kid: str) -> Optional[dict]:
    for key in jwks.get("keys", []):
        if key.get("kid") == kid:
            return key
    return None


# ─── Token verification ───────────────────────────────────────────────────────

async def verify_token(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security),
) -> dict:
    """
    Dependency: verify a Clerk JWT and return its decoded payload.
    Raises 401 on any failure.
    """
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing Authorization header",
            headers={"WWW-Authenticate": "Bearer"},
        )

    token = credentials.credentials

    try:
        header = jwt.get_unverified_header(token)
    except JWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail=f"Invalid token header: {exc}"
        )

    kid = header.get("kid", "")
    jwks = await _fetch_jwks()
    key = _find_key(jwks, kid)

    # Key not in cache — could be a newly rotated key; try once more.
    if key is None:
        jwks = await _fetch_jwks(force=True)
        key = _find_key(jwks, kid)

    if key is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Public key not found for token kid",
        )

    try:
        payload: dict = jwt.decode(
            token,
            key,
            algorithms=["RS256"],
            options={"verify_aud": False},  # Clerk tokens don't always set aud
        )
    except JWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Token validation failed: {exc}",
        )

    return payload


# ─── User resolution ──────────────────────────────────────────────────────────

async def get_current_user(
    payload: dict = Depends(verify_token),
    db: AsyncSession = Depends(get_db),
) -> User:
    """
    Dependency: resolve the JWT payload to a local User row.
    Creates the User on first login (upsert by clerk_id).
    """
    clerk_id: Optional[str] = payload.get("sub")
    if not clerk_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token missing 'sub' claim",
        )

    result = await db.execute(select(User).where(User.clerk_id == clerk_id))
    user = result.scalar_one_or_none()

    if user is None:
        # Auto-provision on first login. Clerk's default session token has no
        # email claim, so the profile comes from the Clerk Backend API.
        profile = await _fetch_clerk_profile(clerk_id) or {}
        email = profile.get("email") or payload.get("email") or f"{clerk_id}@noemail.local"
        user = User(
            clerk_id=clerk_id,
            email=email,
            display_name=profile.get("name"),
            role=profile.get("role") or UserRole.user,
        )
        try:
            async with db.begin_nested():
                db.add(user)
        except IntegrityError:
            # Two first requests raced (or the email already exists) — use the winner
            result = await db.execute(select(User).where(User.clerk_id == clerk_id))
            user = result.scalar_one_or_none()
            if user is None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="An account with this email already exists",
                )
        _profile_synced_at[clerk_id] = time.monotonic()
    elif time.monotonic() - _profile_synced_at.get(clerk_id, 0) > _PROFILE_SYNC_SECONDS:
        await _sync_profile(user, db)

    return user


# ─── Clerk profile sync (email, name, role from public metadata) ─────────────

_PROFILE_SYNC_SECONDS = 600
_profile_synced_at: dict[str, float] = {}


async def _fetch_clerk_profile(clerk_id: str) -> Optional[dict]:
    """
    {email, name, role} from the Clerk Backend API, or None when Clerk is
    unreachable or CLERK_SECRET_KEY isn't set. role is set only when the
    user's Clerk public_metadata contains {"role": "admin"|"user"}.
    """
    secret = os.getenv("CLERK_SECRET_KEY", "")
    if not secret:
        return None
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            resp = await client.get(
                f"https://api.clerk.com/v1/users/{clerk_id}",
                headers={"Authorization": f"Bearer {secret}"},
            )
        resp.raise_for_status()
        data = resp.json()
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("Clerk profile fetch failed for %s: %s", clerk_id, exc)
        return None

    primary_id = data.get("primary_email_address_id")
    emails = data.get("email_addresses") or []
    email = next((e.get("email_address") for e in emails if e.get("id") == primary_id), None)
    email = email or (emails[0].get("email_address") if emails else None)
    name = " ".join(p for p in (data.get("first_name"), data.get("last_name")) if p) or data.get("username")
    role_raw = str((data.get("public_metadata") or {}).get("role", "")).lower()
    role = UserRole(role_raw) if role_raw in UserRole.__members__ else None
    return {"email": email, "name": name, "role": role}


async def _sync_profile(user: User, db: AsyncSession) -> None:
    """Refresh placeholder emails, names and Clerk-assigned roles every few minutes."""
    _profile_synced_at[user.clerk_id] = time.monotonic()
    profile = await _fetch_clerk_profile(user.clerk_id)
    if not profile:
        return
    try:
        async with db.begin_nested():
            if profile["email"] and user.email.endswith("@noemail.local"):
                user.email = profile["email"]
            if profile["name"] and not user.display_name:
                user.display_name = profile["name"]
            if profile["role"] and user.role != profile["role"]:
                logger.info("Role for %s synced from Clerk: %s", user.email, profile["role"].value)
                user.role = profile["role"]
    except IntegrityError:
        logger.warning("Could not sync Clerk email for user %d (already used by another account)", user.id)


async def require_admin(current_user: User = Depends(get_current_user)) -> User:
    """Dependency: ensure the authenticated user has the admin role."""
    if current_user.role != UserRole.admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin privileges required",
        )
    return current_user


def assert_can_view_recipe(recipe, user: User) -> None:
    """
    404 unless the user owns the recipe (or is an admin). Used by every route
    that takes a recipe id, so other users' recipes can't be read indirectly
    (shopping list, meal plan, collections).
    """
    if recipe is None or (recipe.owner_id != user.id and user.role != UserRole.admin):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Recipe not found")

