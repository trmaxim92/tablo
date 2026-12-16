from __future__ import annotations

import os
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import create_async_engine

from app.config import Settings, normalize_database_url
from app.main import create_app
from app.providers.base import ScheduleProvider
from app.store import Base

TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL", "").strip()


@pytest.fixture
async def database_url() -> AsyncIterator[str]:
    if not TEST_DATABASE_URL:
        pytest.skip(
            "Задайте TEST_DATABASE_URL, например "
            "postgresql+asyncpg://postgres@127.0.0.1:55432/avio_test"
        )
    url = normalize_database_url(TEST_DATABASE_URL)
    engine = create_async_engine(url)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.drop_all)
        await connection.run_sync(Base.metadata.create_all)
    await engine.dispose()
    yield url


AppFactory = Callable[..., Awaitable[tuple[FastAPI, httpx.AsyncClient]]]


@pytest.fixture
async def app_factory(database_url: str) -> AsyncIterator[AppFactory]:
    resources: list[tuple[FastAPI, httpx.AsyncClient]] = []

    async def make(
        provider: ScheduleProvider | Sequence[ScheduleProvider],
        **settings_overrides,
    ) -> tuple[FastAPI, httpx.AsyncClient]:
        options = {
            "database_url": database_url,
            "poll_interval_seconds": 3600.0,
            "http_timeout_seconds": 5.0,
            "stale_after_seconds": 120.0,
            "private_api_keys": ("secret-key", "second-key"),
        }
        options.update(settings_overrides)
        settings = Settings(**options)
        providers = list(provider) if isinstance(provider, Sequence) else [provider]
        app = create_app(settings=settings, providers=providers)
        await app.state.repo.init_schema()
        await app.state.service.start()

        transport = httpx.ASGITransport(app=app)
        client = httpx.AsyncClient(transport=transport, base_url="http://test")
        resources.append((app, client))
        return app, client

    yield make

    for app, client in reversed(resources):
        await client.aclose()
        await app.state.service.stop()
        await app.state.repo.dispose()
