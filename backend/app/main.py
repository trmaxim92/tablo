from __future__ import annotations

import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api import admin, private, public, surge
from app.api.common import build_cities_response
from app.config import Settings
from app.providers.base import ScheduleProvider
from app.providers.registry import build_providers
from app.store import ScheduleRepository
from app.surge import CITY_CONFIG, SurgeError, SurgeService
from app.sync import EventBroker, ScheduleService
from app.timeutil import to_utc_iso, utc_now

logger = logging.getLogger(__name__)


def create_app(
    settings: Settings | None = None,
    providers: list[ScheduleProvider] | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()

    repo = ScheduleRepository(settings.database_url, pool_size=settings.db_pool_size)
    provider_list = (
        list(providers) if providers is not None else build_providers(settings)
    )
    broker = EventBroker()
    service = ScheduleService(provider_list, repo, broker, settings)
    surge_service = SurgeService(
        session_path=settings.fleet_session_path,
        park_id=settings.fleet_park_id,
    )

    async def _surge_collector() -> None:
        while True:
            try:
                if surge_service.available:
                    for city_id in CITY_CONFIG:
                        try:
                            summary = await surge_service.city_summary(city_id)
                        except SurgeError as exc:
                            logger.debug("Спрос %s: %s", city_id, exc)
                            continue
                        await repo.add_surge_sample(
                            point_key=f"city:{city_id}",
                            city_id=city_id,
                            value=float(summary["here"]),
                            avg_value=float(summary["avg"]),
                            max_value=float(summary["max"]),
                        )
                    await repo.prune_surge_samples()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Ошибка сбора истории спроса")
            await asyncio.sleep(settings.surge_collect_interval_seconds)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        await repo.init_schema()
        await service.start()
        collector = asyncio.create_task(_surge_collector(), name="avio-surge-collector")
        try:
            yield
        finally:
            collector.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await collector
            await service.stop()
            await surge_service.aclose()
            await repo.dispose()

    app = FastAPI(
        title="Avio Schedule API",
        version="1.0.0",
        description=(
            "Приватный API расписаний: самолёты, поезда и афиша. "
            "Доступ к /api/v1/* — по заголовку X-API-Key или Bearer-токену."
        ),
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.repo = repo
    app.state.service = service
    app.state.broker = broker
    app.state.surge = surge_service

    app.include_router(public.router)
    app.include_router(private.router)
    app.include_router(admin.router)
    app.include_router(surge.router)

    @app.get("/", include_in_schema=False)
    async def index() -> dict[str, str]:
        return {
            "service": "Avio Schedule API",
            "docs": "/api/docs",
            "health": "/healthz",
        }

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> dict[str, object]:
        cities = await build_cities_response(service, repo, settings)
        health = [
            entry
            for city in cities.cities
            for kind in city.kinds
            for location in kind.locations
            for source in location.sources
            for entry in source.health
        ]
        status = (
            "ok"
            if health and all(not entry.stale and not entry.error for entry in health)
            else "degraded"
        )
        return {
            "status": status,
            "time": to_utc_iso(utc_now()),
            "sources": [entry.model_dump(mode="json") for entry in health],
        }

    return app


app = create_app()
