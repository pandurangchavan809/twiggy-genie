"""Passwords, bearer tokens, and the Caller every request runs as."""
import base64
import hashlib
import hmac
import secrets
import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from sqlalchemy import delete, select

from .config import get_settings
from .db import SessionLocal, utcnow
from .errors import TwiggyError
from .guardrails import Constraints
from .models import AuthSession, User


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"scrypt${base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"


# Compared against when the email is unknown, so timing does not reveal who has an account.
_DUMMY_HASH = hash_password(secrets.token_hex(8))


def verify_password(password: str, stored: str | None) -> bool:
    _, salt, digest = (stored or _DUMMY_HASH).split("$")
    actual = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=2**14, r=8, p=1)
    return hmac.compare_digest(actual, base64.b64decode(digest)) and stored is not None


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@dataclass(frozen=True)
class Caller:
    """The authenticated user plus the rules in force. Every commerce function takes one."""
    user_id: str
    kind: str
    name: str
    email: str | None
    rules: Constraints
    unverifiable_allergens: tuple[str, ...]
    allergens: tuple[str, ...]
    diet: str
    budget: int
    city: str
    area: str
    address: str
    lat: float
    lng: float

    def with_rules(self, extra: Constraints) -> "Caller":
        return replace(self, rules=self.rules.tighten(extra))

    @property
    def delivery_address(self) -> str:
        return ", ".join(p for p in (self.address, self.area, self.city) if p)


def caller_from_user(user: User) -> Caller:
    from .guardrails import normalise_allergens
    known, unknown = normalise_allergens(user.allergens)
    return Caller(user.id, user.kind, user.name, user.email, Constraints(user.diet, frozenset(known)), tuple(unknown),
                  tuple(known), user.diet, user.budget, user.city, user.area, user.address, user.lat, user.lng)


# token hash -> (caller, token expiry, cached until). Saves a database trip on every call.
_cache: dict[str, tuple[Caller, datetime, float]] = {}
_CACHE_SECONDS = 120


def issue_token(db, user_id: str, kind: str) -> str:
    """Adds the session to the transaction; the caller commits."""
    token = f"tw_{kind}_{secrets.token_urlsafe(32)}"
    db.add(AuthSession(token_hash=_digest(token), user_id=user_id, kind=kind,
                       expires_at=utcnow() + timedelta(days=get_settings().session_ttl_days)))
    return token


def authenticate(token: str | None) -> Caller:
    denied = TwiggyError("UNAUTHORIZED", "A valid bearer token is required.", 401)
    if not token:
        raise denied
    key = _digest(token)
    hit = _cache.get(key)
    if hit and hit[2] > time.monotonic() and hit[1] > utcnow():
        return hit[0]
    with SessionLocal() as db:
        row = db.execute(select(AuthSession.expires_at, User).join(User, User.id == AuthSession.user_id)
                         .where(AuthSession.token_hash == key)).first()
    if not row or row[0] <= utcnow():
        _cache.pop(key, None)
        raise denied
    caller = caller_from_user(row[1])
    if len(_cache) > 5000:
        _cache.clear()
    _cache[key] = (caller, row[0], time.monotonic() + _CACHE_SECONDS)
    return caller


def forget_user(user_id: str) -> None:
    """Call after a profile change so new rules apply on the very next request."""
    for key in [k for k, v in list(_cache.items()) if v[0].user_id == user_id]:
        _cache.pop(key, None)


def revoke_token(token: str) -> None:
    with SessionLocal() as db:
        db.execute(delete(AuthSession).where(AuthSession.token_hash == _digest(token)))
        db.commit()
    _cache.pop(_digest(token), None)


class RateLimiter:
    """Sliding window per key, in memory. Enough for one instance."""

    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, key: str, limit: int, seconds: int = 60) -> None:
        now = time.monotonic()
        with self._lock:
            if len(self._hits) > 20_000:
                self._hits.clear()
            hits = self._hits[key]
            while hits and hits[0] < now - seconds:
                hits.popleft()
            if len(hits) >= limit:
                raise TwiggyError("RATE_LIMITED", "Too many requests. Please wait a moment.", 429)
            hits.append(now)


limiter = RateLimiter()
