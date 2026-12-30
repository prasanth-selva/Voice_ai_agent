"""Authentication endpoints: register, login, logout, me."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.config import settings
from app.core.db import get_db
from app.core.errors import ApiError, bad_request, conflict, unauthorized
from app.core.security import (
    clear_login_attempts,
    create_access_token,
    hash_password,
    rate_limit_login,
    verify_password,
)
from app.models import Customer, CustomerContactPreference, Role, User
from app.schemas.requests import LoginRequest, RegisterRequest
from app.services import audit, bookings

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _user_payload(user: User) -> dict:
    return {
        "id": str(user.id),
        "email": user.email,
        "full_name": user.full_name,
        "phone": user.phone,
        "role": user.role.name,
        "is_active": user.is_active,
    }


def _set_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key="rf_access_token",
        value=token,
        httponly=True,
        samesite="lax",
        secure=settings.app_env == "production",
        max_age=settings.access_token_expire_minutes * 60,
        path="/",
    )


@router.post("/register", status_code=status.HTTP_201_CREATED)
async def register(
    payload: RegisterRequest,
    response: Response,
    session: AsyncSession = Depends(get_db),
) -> dict:
    existing = (
        await session.execute(select(User).where(User.email == payload.email.lower()))
    ).scalar_one_or_none()
    if existing is not None:
        raise conflict("email_taken", "An account with this email already exists.")
    role = (await session.execute(select(Role).where(Role.name == "customer"))).scalar_one_or_none()
    if role is None:
        raise bad_request("role_missing", "Customer role is not configured. Run the seed command.")
    user = User(
        email=payload.email.lower(),
        password_hash=hash_password(payload.password),
        full_name=payload.full_name.strip(),
        phone=payload.phone,
        role_id=role.id,
    )
    session.add(user)
    await session.flush()
    customer = Customer(
        user_id=user.id,
        default_address=payload.address,
        landmark=payload.landmark,
        preferred_language=payload.preferred_language,
    )
    session.add(customer)
    await session.flush()
    session.add(
        CustomerContactPreference(
            customer_id=customer.id,
            do_not_call=False,
            consent_confirmation_contact=True,
            preferred_language=payload.preferred_language,
        )
    )
    audit.record_audit(
        session,
        action="customer_registered",
        entity_type="user",
        entity_id=str(user.id),
        actor_user_id=str(user.id),
        actor_role="customer",
    )
    await session.commit()
    token, expires = create_access_token(str(user.id), "customer")
    _set_cookie(response, token)
    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_at": expires.isoformat(),
        "user": _user_payload(user),
    }


@router.post("/login")
async def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    session: AsyncSession = Depends(get_db),
) -> dict:
    key = f"{request.client.host if request.client else 'unknown'}:{payload.email.lower()}"
    if not rate_limit_login(key):
        raise ApiError(429, "rate_limited", "Too many login attempts. Try again in a minute.")
    user = (
        await session.execute(select(User).where(User.email == payload.email.lower()))
    ).scalar_one_or_none()
    if user is None or not verify_password(payload.password, user.password_hash):
        raise unauthorized("Email or password is incorrect")
    if not user.is_active:
        raise unauthorized("Account is not active")
    clear_login_attempts(key)
    token, expires = create_access_token(str(user.id), user.role.name)
    _set_cookie(response, token)
    audit.record_audit(
        session,
        action="login_success",
        entity_type="user",
        entity_id=str(user.id),
        actor_user_id=str(user.id),
        actor_role=user.role.name,
    )
    await session.commit()
    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_at": expires.isoformat(),
        "user": _user_payload(user),
    }


@router.post("/logout")
async def logout(response: Response) -> dict:
    response.delete_cookie("rf_access_token", path="/")
    return {"ok": True}


@router.get("/me")
async def me(
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db),
) -> dict:
    data = {"user": _user_payload(user)}
    if user.role.name == "customer":
        customer = (
            await session.execute(select(Customer).where(Customer.user_id == user.id))
        ).scalar_one_or_none()
        if customer is not None:
            prefs = await bookings.get_or_create_preferences(session, customer.id)
            await session.commit()
            data["customer"] = {
                "id": str(customer.id),
                "default_address": customer.default_address,
                "landmark": customer.landmark,
                "preferred_language": customer.preferred_language,
                "do_not_call": prefs.do_not_call,
                "consent_confirmation_contact": prefs.consent_confirmation_contact,
            }
    return data
