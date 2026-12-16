from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel, Field, field_validator

from app.api.deps import RepoDep, SettingsDep, require_admin
from app.security import (
    api_key_prefix,
    create_admin_token,
    generate_api_key,
    hash_api_key,
    verify_password,
)
from app.store import ApiKeyInfo

router = APIRouter(prefix="/api/admin", tags=["admin"])


class AdminLoginRequest(BaseModel):
    password: str = Field(min_length=1, max_length=256)


class AdminLoginResponse(BaseModel):
    token: str
    expires_at: datetime


class ApiKeyView(BaseModel):
    id: int
    name: str
    key_prefix: str
    created_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None
    active: bool


class ApiKeysResponse(BaseModel):
    keys: list[ApiKeyView]


class CreateApiKeyRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Название ключа не должно быть пустым")
        return stripped


class CreateApiKeyResponse(BaseModel):
    key: str
    api_key: ApiKeyView


def _to_view(info: ApiKeyInfo) -> ApiKeyView:
    return ApiKeyView(
        id=info.id,
        name=info.name,
        key_prefix=info.key_prefix,
        created_at=info.created_at,
        last_used_at=info.last_used_at,
        revoked_at=info.revoked_at,
        active=info.revoked_at is None,
    )


@router.post("/login", response_model=AdminLoginResponse, summary="Вход в админку")
async def admin_login(
    payload: AdminLoginRequest,
    settings: SettingsDep,
) -> AdminLoginResponse:
    if not settings.admin_password:
        raise HTTPException(
            status_code=503,
            detail="Админка отключена: задайте переменную окружения ADMIN_PASSWORD",
        )
    if not verify_password(payload.password, settings.admin_password):
        raise HTTPException(status_code=401, detail="Неверный пароль")
    token, expires_at = create_admin_token(settings.admin_password)
    return AdminLoginResponse(token=token, expires_at=expires_at)


@router.get(
    "/keys",
    response_model=ApiKeysResponse,
    dependencies=[Depends(require_admin)],
    summary="Список ключей API",
)
async def list_keys(repo: RepoDep) -> ApiKeysResponse:
    keys = await repo.list_api_keys()
    return ApiKeysResponse(keys=[_to_view(key) for key in keys])


@router.post(
    "/keys",
    response_model=CreateApiKeyResponse,
    status_code=201,
    dependencies=[Depends(require_admin)],
    summary="Создать ключ API",
)
async def create_key(
    payload: CreateApiKeyRequest,
    repo: RepoDep,
) -> CreateApiKeyResponse:
    raw_key = generate_api_key()
    info = await repo.create_api_key(
        name=payload.name,
        key_prefix=api_key_prefix(raw_key),
        key_hash=hash_api_key(raw_key),
    )
    return CreateApiKeyResponse(key=raw_key, api_key=_to_view(info))


@router.delete(
    "/keys/{key_id}",
    status_code=204,
    dependencies=[Depends(require_admin)],
    summary="Отозвать ключ API",
)
async def revoke_key(key_id: Annotated[int, Path(ge=1)], repo: RepoDep) -> None:
    if not await repo.revoke_api_key(key_id):
        raise HTTPException(status_code=404, detail="Активный ключ не найден")
