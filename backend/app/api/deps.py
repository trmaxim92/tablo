from __future__ import annotations

import hmac
from typing import Annotated

from fastapi import Depends, HTTPException, Request, Security
from fastapi.security import APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer

from app.config import Settings
from app.security import hash_api_key, verify_admin_token
from app.store import ScheduleRepository
from app.sync import ScheduleService

api_key_scheme = APIKeyHeader(
    name="X-API-Key",
    auto_error=False,
    description="Приватный ключ интеграции. Передаётся в заголовке X-API-Key.",
)
bearer_scheme = HTTPBearer(
    auto_error=False,
    description="Альтернатива: Authorization: Bearer <ключ>.",
)


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_repo(request: Request) -> ScheduleRepository:
    return request.app.state.repo


def get_service(request: Request) -> ScheduleService:
    return request.app.state.service


SettingsDep = Annotated[Settings, Depends(get_settings)]
RepoDep = Annotated[ScheduleRepository, Depends(get_repo)]
ServiceDep = Annotated[ScheduleService, Depends(get_service)]


async def require_api_key(
    request: Request,
    api_key: Annotated[str | None, Security(api_key_scheme)] = None,
    bearer: Annotated[HTTPAuthorizationCredentials | None, Security(bearer_scheme)] = None,
) -> str:
    settings = get_settings(request)
    candidate = (api_key or "").strip()
    if not candidate and bearer is not None:
        candidate = bearer.credentials.strip()

    if candidate and any(
        hmac.compare_digest(candidate.encode("utf-8"), key.encode("utf-8"))
        for key in settings.private_api_keys
    ):
        return candidate

    if candidate:
        repo = get_repo(request)
        if await repo.find_active_api_key(hash_api_key(candidate)) is not None:
            return candidate

    if not settings.private_api_keys:
        repo = get_repo(request)
        if not await repo.has_active_api_keys():
            raise HTTPException(
                status_code=503,
                detail=(
                    "Приватный API отключён: задайте переменную окружения PRIVATE_API_KEYS "
                    "или создайте ключ в админке (/admin)"
                ),
            )

    raise HTTPException(
        status_code=401,
        detail="Неверный или отсутствующий API-ключ",
        headers={"WWW-Authenticate": "Bearer"},
    )


async def require_admin(
    request: Request,
    bearer: Annotated[HTTPAuthorizationCredentials | None, Security(bearer_scheme)] = None,
) -> None:
    settings = get_settings(request)
    if not settings.admin_password:
        raise HTTPException(
            status_code=503,
            detail="Админка отключена: задайте переменную окружения ADMIN_PASSWORD",
        )
    token = bearer.credentials.strip() if bearer is not None else ""
    if not token or not verify_admin_token(token, settings.admin_password):
        raise HTTPException(
            status_code=401,
            detail="Требуется авторизация администратора",
            headers={"WWW-Authenticate": "Bearer"},
        )
