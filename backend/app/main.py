from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api import admin, private, public, telegram
from app.api.common import build_cities_response
from app.config import Settings
from app.providers.base import ScheduleProvider
from app.providers.registry import build_providers
from app.store import ScheduleRepository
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

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        await repo.init_schema()
        await service.start()
        try:
            yield
        finally:
            await service.stop()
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

    app.include_router(public.router)
    app.include_router(private.router)
    app.include_router(admin.router)
    app.include_router(telegram.router)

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
