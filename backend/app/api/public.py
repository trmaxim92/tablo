from __future__ import annotations

import asyncio
import json
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from app.api.common import (
    ScheduleFilters,
    build_cities_response,
    build_schedule_response,
    schedule_query,
)
from app.api.deps import RepoDep, ServiceDep, SettingsDep
from app.domain.models import CitiesResponse, ScheduleResponse, TransportKind
from app.timeutil import to_utc_iso, utc_now

router = APIRouter(prefix="/api/web", include_in_schema=False)

_SSE_HEADERS = {
    "Cache-Control": "no-cache, no-transform",
    "X-Accel-Buffering": "no",
}


@router.get("/catalog", response_model=CitiesResponse)
async def web_catalog(
    service: ServiceDep,
    repo: RepoDep,
    settings: SettingsDep,
) -> CitiesResponse:
    return await build_cities_response(service, repo, settings)


@router.get("/schedule", response_model=ScheduleResponse)
async def web_schedule(
    filters: Annotated[ScheduleFilters, Depends(schedule_query)],
    service: ServiceDep,
    repo: RepoDep,
    settings: SettingsDep,
) -> ScheduleResponse:
    return await build_schedule_response(service, repo, settings, filters)


@router.get("/stream")
async def web_stream(
    request: Request,
    service: ServiceDep,
    city: str = Query(..., min_length=1, max_length=64),
    kind: TransportKind = Query(...),
) -> StreamingResponse:
    city_id = city.strip().lower()
    if not service.supports(city_id, kind):
        raise HTTPException(
            status_code=404,
            detail=f"Расписание для города '{city_id}' и типа '{kind.value}' не найдено",
        )

    broker = service.broker

    async def event_generator():
        queue = broker.subscribe()
        try:
            yield "retry: 3000\n\n"
            connected_event: dict[str, Any] = {
                "type": "connected",
                "at": to_utc_iso(utc_now()),
            }
            yield f"event: connected\ndata: {json.dumps(connected_event, ensure_ascii=False)}\n\n"

            while True:
                if await request.is_disconnected():
                    break
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15.0)
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
                    continue
                if event.get("city_id") != city_id or event.get("kind") != kind.value:
                    continue
                payload = json.dumps(event, ensure_ascii=False, separators=(",", ":"))
                yield f"event: schedule.updated\ndata: {payload}\n\n"
        finally:
            broker.unsubscribe(queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers=_SSE_HEADERS,
    )
