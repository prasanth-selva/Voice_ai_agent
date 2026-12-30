"""Shared API dependencies: authentication, RBAC, idempotency, correlation IDs."""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import Depends, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_db
from app.core.errors import conflict, forbidden, unauthorized
from app.core.security import decode_token
from app.models import (
    Customer,
    IdempotencyRecord,
    Technician,
    User,
)

bearer = HTTPBearer(auto_error=False)


def get_correlation_id(request: Request) -> str:
    return request.headers.get("X-Correlation-ID") or f"cor-{uuid.uuid4().hex[:16]}"


async def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
    session: AsyncSession = Depends(get_db),
) -> User:
    token = credentials.credentials if credentials else request.cookies.get("rf_access_token")
    if not token:
        raise unauthorized()
    try:
        payload = decode_token(token)
    except Exception as exc:  # noqa: BLE001
        raise unauthorized("Invalid or expired session") from exc
    user_id = payload.get("sub")
    if not user_id:
        raise unauthorized()
    user = await session.get(User, uuid.UUID(str(user_id)))
    if user is None or not user.is_active:
        raise unauthorized("Account is not active")
    return user


def require_roles(*roles: str):
    async def dependency(user: User = Depends(get_current_user)) -> User:
        if user.role.name not in roles:
            raise forbidden(f"This action requires role: {', '.join(roles)}")
        return user

    return dependency


require_customer = require_roles("customer")
require_technician = require_roles("technician")


async def get_current_customer(
    user: User = Depends(require_customer),
    session: AsyncSession = Depends(get_db),
) -> Customer:
    customer = (
        await session.execute(select(Customer).where(Customer.user_id == user.id))
    ).scalar_one_or_none()
    if customer is None:
        raise forbidden("Customer profile not found")
    return customer


async def get_current_technician(
    user: User = Depends(require_technician),
    session: AsyncSession = Depends(get_db),
) -> Technician:
    tech = (
        await session.execute(select(Technician).where(Technician.user_id == user.id))
    ).scalar_one_or_none()
    if tech is None:
        raise forbidden("Technician profile not found")
    return tech


def pagination(page: int = 1, page_size: int = 20) -> dict[str, int]:
    page = max(1, page)
    page_size = min(100, max(1, page_size))
    return {"page": page, "page_size": page_size, "offset": (page - 1) * page_size}


async def execute_idempotent(
    session: AsyncSession,
    request: Request,
    *,
    user_id: str | None,
    endpoint: str,
    action: Callable[[], Awaitable[tuple[int, Any]]],
) -> Any:
    """Run a critical mutation with optional Idempotency-Key support.

    The action completes its own transaction and returns (status_code, body).
    A repeated key with the same request body returns the stored response.
    """
    key = request.headers.get("Idempotency-Key")
    if not key:
        status_code, body = await action()
        return JSONResponse(status_code=status_code, content=jsonable_encoder(body))

    raw_body = await request.body()
    request_hash = hashlib.sha256(raw_body).hexdigest()
    existing = (
        await session.execute(select(IdempotencyRecord).where(IdempotencyRecord.key == key))
    ).scalar_one_or_none()
    if existing is not None:
        if (str(existing.user_id) != str(user_id) or existing.endpoint != endpoint
                or existing.request_hash != request_hash):
            raise conflict(
                "idempotency_conflict",
                "This Idempotency-Key was already used with a different request.",
            )
        return JSONResponse(
            status_code=existing.response_status, content=existing.response_body or {}
        )

    status_code, body = await action()
    encoded = jsonable_encoder(body)
    session.add(
        IdempotencyRecord(
            key=key,
            user_id=uuid.UUID(user_id) if user_id else None,
            endpoint=endpoint,
            request_hash=request_hash,
            response_status=status_code,
            response_body=encoded if isinstance(encoded, dict) else {"data": encoded},
        )
    )
    await session.commit()
    return JSONResponse(status_code=status_code, content=encoded)
