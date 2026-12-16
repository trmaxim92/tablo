from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query

from app.api.common import (
    ScheduleFilters,
    build_cities_response,
    build_schedule_response,
    schedule_query,
)
from app.api.deps import RepoDep, ServiceDep, SettingsDep, require_api_key
from app.domain.models import (
    ChangesMeta,
    ChangesResponse,
    CitiesResponse,
    Direction,
    ScheduleItem,
    ScheduleResponse,
    TransportKind,
)

router = APIRouter(
    prefix="/api/v1",
    tags=["private"],
    dependencies=[Depends(require_api_key)],
)


@router.get(
    "/cities",
    response_model=CitiesResponse,
    summary="Города, типы расписаний и состояние источников",
)
async def get_cities(
    service: ServiceDep,
    repo: RepoDep,
    settings: SettingsDep,
) -> CitiesResponse:
    return await build_cities_response(service, repo, settings)


@router.get(
    "/schedule",
    response_model=ScheduleResponse,
    summary="Актуальное расписание",
)
async def get_schedule(
    filters: Annotated[ScheduleFilters, Depends(schedule_query)],
    service: ServiceDep,
    repo: RepoDep,
    settings: SettingsDep,
) -> ScheduleResponse:
    return await build_schedule_response(service, repo, settings, filters)


@router.get(
    "/schedule/changes",
    response_model=ChangesResponse,
    summary="Изменения расписания с момента since (курсор для бота)",
)
async def get_schedule_changes(
    repo: RepoDep,
    service: ServiceDep,
    since: datetime = Query(
        ...,
        description=(
            "Курсор server_time из предыдущего ответа. Обязательно с часовым поясом, "
            "например 2026-12-16T10:00:00Z или 2026-12-16T13:00:00+03:00"
        ),
    ),
    city: str | None = Query(None, max_length=64),
    location: str | None = Query(None, max_length=64),
    kind: TransportKind | None = Query(None),
    direction: Direction | None = Query(None),
) -> ChangesResponse:
    if since.tzinfo is None:
        raise HTTPException(
            status_code=422,
            detail=(
                "Параметр since должен содержать часовой пояс, например "
                "2026-12-16T10:00:00Z"
            ),
        )

    city_id = city.strip().lower() if city and city.strip() else None
    location_id = location.strip().lower() if location and location.strip() else None
    if city_id is not None and not any(
        provider.city_id == city_id for provider in service.providers
    ):
        raise HTTPException(
            status_code=404,
            detail=f"Город '{city_id}' не найден в расписании",
        )
    if city_id is not None and kind is not None:
        if not service.supports(city_id, kind):
            raise HTTPException(
                status_code=404,
                detail=(
                    f"Расписание для города '{city_id}' и типа '{kind.value}' не найдено"
                ),
            )
        if location_id is not None and not service.feeds_for(
            city_id, kind, None, location_id
        ):
            raise HTTPException(
                status_code=404,
                detail=(
                    f"Аэропорт/локация '{location_id}' не найдены для города "
                    f"'{city_id}'"
                ),
            )
        if not service.feeds_for(city_id, kind, direction, location_id):
            raise HTTPException(
                status_code=404,
                detail="Указанное направление не поддерживается для этого расписания",
            )

    result = await repo.changes(
        since=since,
        city_id=city_id,
        location_id=location_id,
        kind=kind,
        direction=direction,
    )
    return ChangesResponse(
        meta=ChangesMeta(since=since, server_time=result.cursor),
        items=result.items,
        removed=result.removed,
    )


@router.get(
    "/schedule/{uid}",
    response_model=ScheduleItem,
    summary="Одна запись расписания по uid",
)
async def get_schedule_item(
    repo: RepoDep,
    uid: str = Path(..., min_length=1, max_length=200),
) -> ScheduleItem:
    item = await repo.get_active(uid)
    if item is None:
        raise HTTPException(status_code=404, detail="Запись расписания не найдена")
    return item
