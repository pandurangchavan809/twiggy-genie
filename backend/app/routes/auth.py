"""Sign up, log in, profile, and tokens for MCP clients and the automated tests."""
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Header, Request
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from ..config import get_settings
from ..db import SessionLocal
from ..errors import TwiggyError
from ..geo import AREAS, locate, normalise_city
from ..guardrails import TRACKED_ALLERGENS
from ..models import User as UserRow
from ..security import (Caller, caller_from_user, forget_user, hash_password, issue_token, limiter, revoke_token,
                        verify_password)
from .deps import User, bearer, client_ip

router = APIRouter(prefix="/api", tags=["auth"])
Allergen = Annotated[str, Field(max_length=40)]


class Profile(BaseModel):
    diet: Literal["veg", "jain", "eggetarian", "nonveg"] = "veg"
    allergens: list[Allergen] = Field(default=[], max_length=20)
    city: str = Field("Bengaluru", max_length=40)
    area: str = Field("", max_length=60)
    address: str = Field("", max_length=200)
    budget: int = Field(500, ge=0, le=100_000)


class SignUp(Profile):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    name: str = Field("", max_length=60)


class LogIn(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=128)


def profile_fields(p: Profile) -> dict:
    city = normalise_city(p.city)
    if not city:
        raise TwiggyError("UNKNOWN_CITY", f"Twiggy delivers in {', '.join(AREAS)}.", 422)
    area, lat, lng = locate(city, p.area)
    return dict(diet=p.diet, allergens=[a.strip() for a in p.allergens if a.strip()], budget=p.budget, city=city, area=area,
                address=p.address.strip(), lat=lat, lng=lng)


def me_out(c: Caller) -> dict:
    return {"id": c.user_id, "email": c.email, "name": c.name, "diet": c.diet, "allergens": list(c.allergens),
            "unverifiable_allergens": list(c.unverifiable_allergens), "city": c.city, "area": c.area, "address": c.address,
            "budget": c.budget}


DEMO_EMAIL, DEMO_PASSWORD = "demo@example.com", "twiggy-demo-2026"  # public on purpose: listed in the README


def seed_demo_user() -> None:
    with SessionLocal() as db:
        if not db.scalar(select(UserRow.id).where(UserRow.email == DEMO_EMAIL)):
            profile = Profile(diet="veg", allergens=["peanut"], city="Bengaluru", area="Koramangala", address="Demo House", budget=500)
            db.add(UserRow(id=str(uuid.uuid4()), email=DEMO_EMAIL, password_hash=hash_password(DEMO_PASSWORD), name="Demo",
                           **profile_fields(profile)))
            db.commit()


@router.get("/meta")
def meta() -> dict:
    """Choices for the sign-up form."""
    return {"cities": {c: list(a) for c, a in AREAS.items()}, "allergens": TRACKED_ALLERGENS,
            "mcp_url": get_settings().public_api_url.rstrip("/") + "/mcp"}


@router.post("/eval/token")
def eval_token(profile: Profile, request: Request) -> dict:
    """Contract for the automated tests: a fresh user with this profile, and a token for /mcp."""
    limiter.check(f"eval:{client_ip(request)}", 200)
    with SessionLocal() as db:
        user = UserRow(id=str(uuid.uuid4()), kind="eval", name="", **profile_fields(profile))
        db.add(user)
        db.flush()
        token = issue_token(db, user.id, "eval")
        db.commit()
    return {"token": token}


@router.post("/auth/signup", status_code=201)
def signup(data: SignUp, request: Request) -> dict:
    limiter.check(f"auth:{client_ip(request)}", 20)
    user = UserRow(id=str(uuid.uuid4()), email=data.email.lower(), password_hash=hash_password(data.password),
                   name=data.name.strip(), **profile_fields(data))
    try:
        with SessionLocal() as db:
            db.add(user)
            db.flush()
            token = issue_token(db, user.id, "web")
            db.commit()
            return {"token": token, "user": me_out(caller_from_user(user))}
    except IntegrityError:
        raise TwiggyError("EMAIL_TAKEN", "This email already has an account. Log in instead.", 409) from None


@router.post("/auth/login")
def login(data: LogIn, request: Request) -> dict:
    limiter.check(f"auth:{client_ip(request)}", 20)
    limiter.check(f"login:{data.email.lower()}", 8, 300)
    with SessionLocal() as db:
        user = db.scalar(select(UserRow).where(UserRow.email == data.email.lower()))
        if not verify_password(data.password, user.password_hash if user else None):
            raise TwiggyError("BAD_LOGIN", "Wrong email or password.", 401)
        token = issue_token(db, user.id, "web")
        db.commit()
        return {"token": token, "user": me_out(caller_from_user(user))}


@router.post("/auth/logout")
def logout(_: User, authorization: Annotated[str | None, Header()] = None) -> dict:
    revoke_token(bearer(authorization))
    return {"ok": True}


@router.get("/me")
def me(caller: User) -> dict:
    return me_out(caller)


@router.put("/me")
def update_me(data: Profile, caller: User) -> dict:
    with SessionLocal() as db:
        user = db.get(UserRow, caller.user_id)
        for key, value in profile_fields(data).items():
            setattr(user, key, value)
        db.commit()
        updated = caller_from_user(user)
    forget_user(caller.user_id)
    return me_out(updated)


@router.post("/mcp-token")
def mcp_token(caller: User) -> dict:
    """A separate token for Claude, Cursor and others, so logging out of the web app does not break them."""
    limiter.check(f"mcp-token:{caller.user_id}", 10)
    with SessionLocal() as db:
        token = issue_token(db, caller.user_id, "mcp")
        db.commit()
    return {"token": token, "url": get_settings().public_api_url.rstrip("/") + "/mcp"}
