from __future__ import annotations

from dataclasses import dataclass
from datetime import date as date_type
from datetime import datetime
from typing import Any

from fastapi import HTTPException, Query

from app.config import Settings
from app.domain.models import (
    KIND_LABELS,
    CitiesResponse,
    CityInfo,
    Direction,
    KindInfo,
    LocationInfo,
    ScheduleMeta,
    ScheduleResponse,
    SourceHealth,
    SourceInfo,
    StatusCode,
    TransportKind,
)
from app.providers.base import ProviderFeed, ScheduleProvider
from app.store import ScheduleRepository, SourceState
from app.sync import ScheduleService
from app.timeutil import utc_now


@dataclass(frozen=True, slots=True)
class ScheduleFilters:
    city: str
    location: str | None
    kind: TransportKind
    direction: Direction | None
    date: date_type | None
    q: str | None
    terminal: str | None
    statuses: tuple[StatusCode, ...]
    limit: int
    offset: int


def schedule_query(
    city: str = Query(
        ...,
        min_length=1,
        max_length=64,
        description="Идентификатор города из /api/v1/cities, например kazan или moscow",
    ),
    location: str | None = Query(
        None,
        max_length=64,
        description=(
            "Идентификатор аэропорта/локации внутри города: kzn, dme, svo, vko, goj, ufa, arh, skx и т.д. "
            "Если не указан — возвращаются все локации города"
        ),
    ),
    kind: TransportKind = Query(
        ...,
        description="Тип расписания: plane — самолёты, train — поезда, event — афиша",
    ),
    direction: Direction | None = Query(
        None,
        description="Направление для транспорта: arrival / departure. Для афиши не указывается",
    ),
    date: date_type | None = Query(
        None,
        description="Локальная дата события в формате YYYY-MM-DD (таймзона города)",
    ),
    q: str | None = Query(
        None,
        max_length=100,
        description="Поиск по номеру, названию, направлению, авиакомпании или коду совместного рейса",
    ),
    terminal: str | None = Query(
        None,
        max_length=32,
        description="Терминал, зона, платформа или площадка проведения",
    ),
    status: list[StatusCode] | None = Query(
        None,
        description="Фильтр по статусу; можно повторять: status=delayed&status=cancelled",
    ),
    limit: int = Query(200, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> ScheduleFilters:
    location_value = location.strip().lower() if location and location.strip() else None
    return ScheduleFilters(
        city=city.strip().lower(),
        location=location_value,
        kind=kind,
        direction=direction,
        date=date,
        q=q,
        terminal=terminal,
        statuses=tuple(status or ()),
        limit=limit,
        offset=offset,
    )


def ensure_supported(service: ScheduleService, filters: ScheduleFilters) -> None:
    if not service.supports(filters.city, filters.kind):
        raise HTTPException(
            status_code=404,
            detail=(
                f"Расписание для города '{filters.city}' и типа "
                f"'{filters.kind.value}' не найдено"
            ),
        )
    if filters.location and not service.feeds_for(
        filters.city, filters.kind, None, filters.location
    ):
        raise HTTPException(
            status_code=404,
            detail=(
                f"Аэропорт/локация '{filters.location}' не найдены для города "
                f"'{filters.city}'"
            ),
        )
    if not service.feeds_for(
        filters.city, filters.kind, filters.direction, filters.location
    ):
        direction_text = (
            filters.direction.value if filters.direction is not None else "любое"
        )
        raise HTTPException(
            status_code=404,
            detail=(
                f"Направление '{direction_text}' не поддерживается для города "
                f"'{filters.city}' и типа '{filters.kind.value}'"
            ),
        )


def make_source_health(
    provider: ScheduleProvider,
    feed: ProviderFeed,
    state: SourceState | None,
    settings: Settings,
    now: datetime,
) -> SourceHealth:
    last_success = state.last_success_at if state is not None else None
    stale = (
        last_success is None
        or (now - last_success).total_seconds() > settings.stale_after_seconds
    )
    return SourceHealth(
        source_id=provider.source_id,
        feed=feed.key,
        direction=feed.direction,
        last_attempt_at=state.last_attempt_at if state is not None else None,
        last_success_at=last_success,
        stale=stale,
        error=state.last_error if state is not None else None,
    )


async def build_schedule_response(
    service: ScheduleService,
    repo: ScheduleRepository,
    settings: Settings,
    filters: ScheduleFilters,
) -> ScheduleResponse:
    ensure_supported(service, filters)
    now = utc_now()

    items, total = await repo.query(
        city_id=filters.city,
        location_id=filters.location,
        kind=filters.kind,
        direction=filters.direction,
        date=filters.date,
        q=filters.q,
        terminal=filters.terminal,
        statuses=filters.statuses,
        limit=filters.limit,
        offset=filters.offset,
    )
    available_dates = await repo.date_counts(
        city_id=filters.city,
        location_id=filters.location,
        kind=filters.kind,
        direction=filters.direction,
    )
    terminals = await repo.list_terminals(
        city_id=filters.city,
        location_id=filters.location,
        kind=filters.kind,
        direction=filters.direction,
    )

    states = {
        (state.source_id, state.feed_key): state for state in await repo.list_states()
    }
    sources: list[SourceHealth] = []
    for provider, feed in service.feeds_for(
        filters.city, filters.kind, filters.direction, filters.location
    ):
        sources.append(
            make_source_health(
                provider,
                feed,
                states.get((provider.source_id, feed.key)),
                settings,
                now,
            )
        )

    success_times = [source.last_success_at for source in sources if source.last_success_at]
    updated_at = max(success_times) if success_times else None
    stale = not sources or any(source.stale for source in sources)

    meta = ScheduleMeta(
        generated_at=now,
        city_id=filters.city,
        location=filters.location,
        kind=filters.kind,
        direction=filters.direction,
        date=filters.date.isoformat() if filters.date is not None else None,
        total=total,
        limit=filters.limit,
        offset=filters.offset,
        available_dates=available_dates,
        terminals=terminals,
        updated_at=updated_at,
        stale=stale,
        sources=sources,
    )
    return ScheduleResponse(meta=meta, items=items)


async def build_cities_response(
    service: ScheduleService,
    repo: ScheduleRepository,
    settings: Settings,
) -> CitiesResponse:
    states = {
        (state.source_id, state.feed_key): state for state in await repo.list_states()
    }
    now = utc_now()

    cities_by_id: dict[str, dict[str, Any]] = {}
    for provider in service.providers:
        city = cities_by_id.setdefault(
            provider.city_id,
            {
                "id": provider.city_id,
                "name": provider.city_name,
                "timezone": provider.timezone,
                "kinds": {},
            },
        )
        kind_entry = city["kinds"].setdefault(
            provider.kind,
            {
                "kind": provider.kind,
                "label": KIND_LABELS[provider.kind],
                "locations": {},
            },
        )
        location_entry = kind_entry["locations"].setdefault(
            provider.location_id,
            {
                "id": provider.location_id,
                "name": provider.location_name,
                "code": provider.location_code,
                "sources": {},
            },
        )
        source_entry = location_entry["sources"].setdefault(
            provider.source_id,
            {
                "id": provider.source_id,
                "name": provider.source_name,
                "url": provider.source_url,
                "health": [],
            },
        )
        for feed in provider.feeds:
            source_entry["health"].append(
                make_source_health(
                    provider,
                    feed,
                    states.get((provider.source_id, feed.key)),
                    settings,
                    now,
                )
            )

    cities: list[CityInfo] = []
    for city_entry in cities_by_id.values():
        kinds: list[KindInfo] = []
        for kind_entry in city_entry["kinds"].values():
            locations: list[LocationInfo] = []
            for location_entry in kind_entry["locations"].values():
                sources = [
                    SourceInfo(
                        id=item["id"],
                        name=item["name"],
                        url=item["url"],
                        health=item["health"],
                    )
                    for item in location_entry["sources"].values()
                ]
                locations.append(
                    LocationInfo(
                        id=location_entry["id"],
                        name=location_entry["name"],
                        code=location_entry["code"],
                        sources=sources,
                    )
                )
            kinds.append(
                KindInfo(
                    kind=kind_entry["kind"],
                    label=kind_entry["label"],
                    locations=locations,
                )
            )
        cities.append(
            CityInfo(
                id=city_entry["id"],
                name=city_entry["name"],
                timezone=city_entry["timezone"],
                kinds=kinds,
            )
        )
    return CitiesResponse(cities=cities)
