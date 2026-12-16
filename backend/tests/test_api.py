from __future__ import annotations

import asyncio
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.store import ScheduleRepository
from app.domain.models import (
    Direction,
    ScheduleDraft,
    StatusCode,
    TransportKind,
)
from app.providers.base import ProviderFeed, ScheduleProvider, SourceUnavailableError

MSK = ZoneInfo("Europe/Moscow")


def _draft(
    external_id: str,
    code: str,
    title: str,
    origin: str,
    destination: str,
    planned_at: datetime,
    *,
    status: StatusCode,
    status_label: str,
    actual_at: datetime | None = None,
    place: str | None = "A",
    gate: str | None = None,
    desk: str | None = None,
    details: dict | None = None,
) -> ScheduleDraft:
    return ScheduleDraft(
        external_id=external_id,
        code=code,
        title=title,
        origin=origin,
        destination=destination,
        place=place,
        planned_at=planned_at,
        actual_at=actual_at,
        status=status,
        status_label=status_label,
        status_raw=status_label,
        gate=gate,
        desk=desk,
        details=details or {},
    )


def _arrival_drafts() -> list[ScheduleDraft]:
    return [
        _draft(
            "arr-1",
            "SU 100",
            "Аэрофлот",
            "Москва",
            "Тестовый город",
            datetime(2026, 12, 16, 10, 0, tzinfo=MSK),
            status=StatusCode.SCHEDULED,
            status_label="Ожидается",
            place="A",
            details={"codeshare_flights": ["KL 9999"], "flight_type": "Внутренний"},
        ),
        _draft(
            "arr-2",
            "DP 200",
            "Победа",
            "Сочи",
            "Тестовый город",
            datetime(2026, 12, 16, 11, 30, tzinfo=MSK),
            status=StatusCode.DELAYED,
            status_label="Задерживается",
            actual_at=datetime(2026, 12, 16, 12, 15, tzinfo=MSK),
            place="B",
            details={"flight_type": "Внутренний"},
        ),
        _draft(
            "arr-3",
            "WZ 300",
            "Ред Вингс",
            "Екатеринбург",
            "Тестовый город",
            datetime(2026, 12, 17, 0, 30, tzinfo=MSK),
            status=StatusCode.LANDED,
            status_label="Прибыл",
            actual_at=datetime(2026, 12, 17, 0, 40, tzinfo=MSK),
            place="A",
        ),
    ]


def _departure_drafts() -> list[ScheduleDraft]:
    return [
        _draft(
            "dep-1",
            "SU 101",
            "Аэрофлот",
            "Тестовый город",
            "Санкт-Петербург",
            datetime(2026, 12, 16, 9, 0, tzinfo=MSK),
            status=StatusCode.CHECK_IN,
            status_label="Идёт регистрация",
            place="A",
            gate="3",
            desk="10, 11",
        ),
        _draft(
            "dep-2",
            "N4 202",
            "Северный Ветер",
            "Тестовый город",
            "Казань",
            datetime(2026, 12, 16, 14, 0, tzinfo=MSK),
            status=StatusCode.CANCELLED,
            status_label="Отменён",
            place="B",
        ),
    ]


class FakeProvider(ScheduleProvider):
    source_id = "fake-airport"
    source_name = "Тестовый аэропорт"
    source_url = "https://example.test/tst"
    city_id = "testcity"
    city_name = "Тестовый город"
    location_id = "tst"
    location_name = "Тестовый аэропорт"
    location_code = "TST"
    timezone = "Europe/Moscow"
    kind = TransportKind.PLANE
    feeds = (
        ProviderFeed("arrival", Direction.ARRIVAL),
        ProviderFeed("departure", Direction.DEPARTURE),
    )

    def __init__(self) -> None:
        self.data: dict[str, list[ScheduleDraft]] = {
            "arrival": _arrival_drafts(),
            "departure": _departure_drafts(),
        }
        self.fail: dict[str, Exception] = {}

    async def fetch(self, feed: ProviderFeed) -> list[ScheduleDraft]:
        if feed.key in self.fail:
            raise self.fail[feed.key]
        return list(self.data[feed.key])


class FakeSecondAirportProvider(FakeProvider):
    """Второй аэропорт в том же городе — для проверки разделения по локациям."""

    source_id = "fake-second-airport"
    source_name = "Второй аэропорт"
    source_url = "https://example.test/tst2"
    location_id = "tst2"
    location_name = "Второй аэропорт"
    location_code = "TST2"

    def __init__(self) -> None:
        self.data = {
            "arrival": [
                _draft(
                    "arr-s1",
                    "S7 777",
                    "S7",
                    "Казань",
                    "Тестовый город",
                    datetime(2026, 12, 16, 13, 0, tzinfo=MSK),
                    status=StatusCode.SCHEDULED,
                    status_label="Ожидается",
                    place="C",
                )
            ],
            "departure": [],
        }
        self.fail = {}


def _schedule_url(**params) -> str:
    defaults = {
        "city": "testcity",
        "kind": "plane",
        "direction": "arrival",
        "date": "2026-12-16",
    }
    defaults.update(params)
    return "/api/web/schedule?" + "&".join(f"{k}={v}" for k, v in defaults.items())


async def test_public_schedule_filters_and_meta(app_factory):
    app, client = await app_factory(FakeProvider())

    response = await client.get(_schedule_url())
    assert response.status_code == 200
    body = response.json()
    meta = body["meta"]
    items = body["items"]

    assert meta["total"] == 2
    assert meta["location"] is None
    assert meta["stale"] is False
    assert meta["updated_at"] is not None
    assert meta["sources"][0]["feed"] == "arrival"
    assert meta["sources"][0]["error"] is None
    assert meta["available_dates"] == [
        {"date": "2026-12-16", "count": 2},
        {"date": "2026-12-17", "count": 1},
    ]
    assert meta["terminals"] == ["A", "B"]
    assert [item["code"] for item in items] == ["SU 100", "DP 200"]
    assert items[0]["planned_date"] == "2026-12-16"
    # PostgreSQL timestamptz возвращает время в UTC; момент времени сохраняется.
    assert datetime.fromisoformat(items[1]["planned_at"]) == datetime(
        2026, 12, 16, 11, 30, tzinfo=MSK
    )
    assert datetime.fromisoformat(items[1]["actual_at"]) == datetime(
        2026, 12, 16, 12, 15, tzinfo=MSK
    )
    assert items[0]["origin"] == "Москва"
    assert items[0]["destination"] == "Тестовый город"
    assert items[0]["location_id"] == "tst"
    assert items[0]["location_name"] == "Тестовый аэропорт"
    assert items[0]["location_code"] == "TST"

    by_location = (await client.get(_schedule_url(location="tst"))).json()
    assert by_location["meta"]["location"] == "tst"
    assert [item["code"] for item in by_location["items"]] == ["SU 100", "DP 200"]

    # Кириллический поиск без учёта регистра
    found = (await client.get(_schedule_url(q="сочи"))).json()
    assert [item["code"] for item in found["items"]] == ["DP 200"]

    # Поиск по коду совместного рейса из JSONB details
    codeshare = (await client.get(_schedule_url(q="KL 9999"))).json()
    assert [item["code"] for item in codeshare["items"]] == ["SU 100"]

    by_terminal = (await client.get(_schedule_url(terminal="B"))).json()
    assert [item["code"] for item in by_terminal["items"]] == ["DP 200"]

    by_status = (await client.get(_schedule_url(status="delayed"))).json()
    assert [item["code"] for item in by_status["items"]] == ["DP 200"]

    paginated = (await client.get(_schedule_url(limit=1, offset=1))).json()
    assert paginated["meta"]["total"] == 2
    assert [item["code"] for item in paginated["items"]] == ["DP 200"]

    next_day = (await client.get(_schedule_url(date="2026-12-17"))).json()
    assert [item["code"] for item in next_day["items"]] == ["WZ 300"]

    departure = (await client.get(_schedule_url(direction="departure"))).json()
    assert [item["code"] for item in departure["items"]] == ["SU 101", "N4 202"]
    assert departure["items"][0]["desk"] == "10, 11"
    assert departure["items"][0]["gate"] == "3"
    assert departure["meta"]["terminals"] == ["A", "B"]


async def test_public_errors_and_health(app_factory):
    app, client = await app_factory(FakeProvider())

    root = await client.get("/")
    assert root.status_code == 200
    assert root.json()["service"] == "Avio Schedule API"

    assert (await client.get(_schedule_url(city="unknown"))).status_code == 404
    assert (await client.get(_schedule_url(location="unknown"))).status_code == 404
    assert (await client.get(_schedule_url(kind="train"))).status_code == 404
    assert (await client.get(_schedule_url(kind="event", direction="arrival"))).status_code == 404
    assert (await client.get(_schedule_url(date="16.12.2026"))).status_code == 422

    health = await client.get("/healthz")
    assert health.status_code == 200
    health_body = health.json()
    assert health_body["status"] == "ok"
    assert len(health_body["sources"]) == 2


async def test_private_api_requires_key(app_factory):
    app, client = await app_factory(FakeProvider())
    url = "/api/v1/schedule?city=testcity&kind=plane&direction=arrival&date=2026-12-16"

    assert (await client.get(url)).status_code == 401
    assert (await client.get(url, headers={"X-API-Key": "wrong"})).status_code == 401
    assert (
        await client.get(url, headers={"Authorization": "Bearer wrong"})
    ).status_code == 401

    by_header = await client.get(url, headers={"X-API-Key": "secret-key"})
    assert by_header.status_code == 200
    assert by_header.json()["meta"]["total"] == 2

    by_bearer = await client.get(url, headers={"Authorization": "Bearer second-key"})
    assert by_bearer.status_code == 200

    cities = await client.get("/api/v1/cities", headers={"X-API-Key": "secret-key"})
    assert cities.status_code == 200
    city = cities.json()["cities"][0]
    assert city["id"] == "testcity"
    assert city["name"] == "Тестовый город"
    assert city["timezone"] == "Europe/Moscow"
    assert city["kinds"][0]["kind"] == "plane"
    assert city["kinds"][0]["label"] == "Самолёты"
    locations = city["kinds"][0]["locations"]
    assert len(locations) == 1
    assert locations[0]["id"] == "tst"
    assert locations[0]["name"] == "Тестовый аэропорт"
    assert locations[0]["code"] == "TST"
    assert locations[0]["sources"][0]["url"] == "https://example.test/tst"
    health = locations[0]["sources"][0]["health"]
    assert {entry["feed"] for entry in health} == {"arrival", "departure"}

    uid = "fake-airport:plane:arrival:arr-1"
    item = await client.get(
        f"/api/v1/schedule/{uid}", headers={"X-API-Key": "secret-key"}
    )
    assert item.status_code == 200
    assert item.json()["code"] == "SU 100"

    missing_item = await client.get(
        "/api/v1/schedule/fake-airport:plane:arrival:missing",
        headers={"X-API-Key": "secret-key"},
    )
    assert missing_item.status_code == 404


async def test_private_api_disabled_without_configured_keys(app_factory):
    app, client = await app_factory(FakeProvider(), private_api_keys=())
    response = await client.get("/api/v1/cities", headers={"X-API-Key": "any"})
    assert response.status_code == 503
    assert "PRIVATE_API_KEYS" in response.json()["detail"]


async def test_changes_cursor_returns_only_changes_and_removals(app_factory):
    provider = FakeProvider()
    app, client = await app_factory(provider)
    headers = {"X-API-Key": "secret-key"}
    base = "/api/v1/schedule/changes"

    naive = await client.get(f"{base}?since=2026-12-16T10:00:00", headers=headers)
    assert naive.status_code == 422

    initial = await client.get(f"{base}?since=2020-01-01T00:00:00Z", headers=headers)
    assert initial.status_code == 200
    initial_body = initial.json()
    assert len(initial_body["items"]) == 5
    assert initial_body["removed"] == []
    cursor = initial_body["meta"]["server_time"]
    assert cursor.endswith(("Z", "+00:00"))

    assert (
        await client.get(
            f"{base}?since=2026-12-16T10:00:00Z&city=unknown", headers=headers
        )
    ).status_code == 404
    assert (
        await client.get(
            f"{base}?since=2026-12-16T10:00:00Z&city=testcity&kind=train",
            headers=headers,
        )
    ).status_code == 404

    # Без изменений курсор просто сдвигается вперёд
    empty = await client.get(
        f"{base}?since={cursor}&city=testcity&kind=plane", headers=headers
    )
    assert empty.status_code == 200
    assert empty.json()["items"] == []
    assert empty.json()["removed"] == []
    cursor = empty.json()["meta"]["server_time"]

    # Меняем рейс, удаляем один и добавляем новый
    await asyncio.sleep(0.002)
    provider.data["arrival"] = [
        _draft(
            "arr-1",
            "SU 100",
            "Аэрофлот",
            "Москва",
            "Тестовый город",
            datetime(2026, 12, 16, 10, 0, tzinfo=MSK),
            status=StatusCode.DELAYED,
            status_label="Задерживается",
            actual_at=datetime(2026, 12, 16, 11, 20, tzinfo=MSK),
            place="A",
            details={"codeshare_flights": ["KL 9999"], "flight_type": "Внутренний"},
        ),
        _arrival_drafts()[1],
        _draft(
            "arr-4",
            "FV 400",
            "Россия",
            "Казань",
            "Тестовый город",
            datetime(2026, 12, 16, 15, 0, tzinfo=MSK),
            status=StatusCode.SCHEDULED,
            status_label="Ожидается",
            place="B",
        ),
    ]
    await app.state.service.refresh_all()

    changes = await client.get(
        f"{base}?since={cursor}&city=testcity&kind=plane&direction=arrival",
        headers=headers,
    )
    assert changes.status_code == 200
    body = changes.json()
    assert {item["code"] for item in body["items"]} == {"SU 100", "FV 400"}
    changed = {item["code"]: item for item in body["items"]}
    assert changed["SU 100"]["status"] == "delayed"
    assert [entry["uid"] for entry in body["removed"]] == [
        "fake-airport:plane:arrival:arr-3"
    ]
    assert body["meta"]["server_time"] > cursor

    # Повторный запрос с новым курсором пуст
    after = await client.get(
        f"{base}?since={body['meta']['server_time']}", headers=headers
    )
    assert after.json()["items"] == []
    assert after.json()["removed"] == []


async def test_failed_refresh_keeps_snapshot_and_reports_error(app_factory):
    provider = FakeProvider()
    app, client = await app_factory(provider)

    provider.fail["arrival"] = SourceUnavailableError("Источник недоступен: тест")
    await app.state.service.refresh_all()

    response = await client.get(_schedule_url())
    assert response.status_code == 200
    body = response.json()
    assert [item["code"] for item in body["items"]] == ["SU 100", "DP 200"]
    source = body["meta"]["sources"][0]
    assert source["feed"] == "arrival"
    assert source["error"] == "Источник недоступен: тест"

    # Вылеты при этом обновились штатно
    departure = (await client.get(_schedule_url(direction="departure"))).json()
    assert len(departure["items"]) == 2
    assert departure["meta"]["stale"] is False
    assert departure["meta"]["sources"][0]["error"] is None

    health = (await client.get("/healthz")).json()
    assert health["status"] == "degraded"


async def test_multiple_airports_in_city_are_separated(app_factory):
    app, client = await app_factory([FakeProvider(), FakeSecondAirportProvider()])
    headers = {"X-API-Key": "secret-key"}

    catalog = await client.get("/api/web/catalog")
    assert catalog.status_code == 200
    city = catalog.json()["cities"][0]
    locations = city["kinds"][0]["locations"]
    assert [location["id"] for location in locations] == ["tst", "tst2"]
    assert [location["code"] for location in locations] == ["TST", "TST2"]
    assert locations[1]["sources"][0]["id"] == "fake-second-airport"

    first = (await client.get(_schedule_url(location="tst"))).json()
    assert [item["code"] for item in first["items"]] == ["SU 100", "DP 200"]
    assert first["meta"]["total"] == 2
    assert first["meta"]["sources"][0]["source_id"] == "fake-airport"

    second = (await client.get(_schedule_url(location="tst2"))).json()
    assert [item["code"] for item in second["items"]] == ["S7 777"]
    assert second["meta"]["total"] == 1
    assert second["meta"]["location"] == "tst2"
    assert second["meta"]["sources"][0]["source_id"] == "fake-second-airport"
    assert second["items"][0]["location_code"] == "TST2"
    assert second["meta"]["available_dates"] == [{"date": "2026-12-16", "count": 1}]
    assert second["meta"]["terminals"] == ["C"]

    # Без фильтра по локации город агрегирует все аэропорты.
    combined = (await client.get(_schedule_url())).json()
    assert combined["meta"]["total"] == 3
    assert [item["code"] for item in combined["items"]] == ["SU 100", "DP 200", "S7 777"]
    assert len(combined["meta"]["sources"]) == 2

    private_second = await client.get(
        "/api/v1/schedule?city=testcity&location=tst2&kind=plane&direction=arrival&date=2026-12-16",
        headers=headers,
    )
    assert private_second.status_code == 200
    assert [item["code"] for item in private_second.json()["items"]] == ["S7 777"]

    changes = await client.get(
        "/api/v1/schedule/changes?since=2020-01-01T00:00:00Z&city=testcity&location=tst2&kind=plane",
        headers=headers,
    )
    assert changes.status_code == 200
    assert [item["code"] for item in changes.json()["items"]] == ["S7 777"]

    unknown = await client.get(
        "/api/v1/schedule/changes?since=2020-01-01T00:00:00Z&city=testcity&location=unknown&kind=plane",
        headers=headers,
    )
    assert unknown.status_code == 404


async def test_init_schema_migrates_old_database_without_locations(database_url):
    engine = create_async_engine(database_url)
    async with engine.begin() as connection:
        await connection.execute(text("DROP TABLE IF EXISTS schedule_items CASCADE"))
        await connection.execute(text("DROP TABLE IF EXISTS source_state CASCADE"))
        await connection.execute(
            text(
                """
                CREATE TABLE schedule_items (
                    uid TEXT PRIMARY KEY,
                    source_id TEXT NOT NULL,
                    feed_key TEXT NOT NULL,
                    city_id TEXT NOT NULL,
                    city_name TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    direction TEXT,
                    external_id TEXT NOT NULL,
                    code TEXT NOT NULL,
                    title TEXT NOT NULL,
                    origin TEXT,
                    destination TEXT,
                    place TEXT,
                    planned_at TIMESTAMPTZ NOT NULL,
                    planned_date DATE NOT NULL,
                    actual_at TIMESTAMPTZ,
                    status TEXT NOT NULL,
                    status_label TEXT NOT NULL,
                    status_raw TEXT,
                    gate TEXT,
                    desk TEXT,
                    aircraft TEXT,
                    details JSONB NOT NULL,
                    search_text TEXT NOT NULL,
                    updated_at TIMESTAMPTZ NOT NULL,
                    active BOOLEAN NOT NULL DEFAULT TRUE,
                    content_hash TEXT NOT NULL
                )
                """
            )
        )
        await connection.execute(
            text(
                """
                INSERT INTO schedule_items (
                    uid, source_id, feed_key, city_id, city_name, kind, direction,
                    external_id, code, title, origin, destination, place,
                    planned_at, planned_date, actual_at, status, status_label,
                    status_raw, gate, desk, aircraft, details, search_text,
                    updated_at, active, content_hash
                ) VALUES (
                    'kazan-airport:plane:arrival:legacy-1', 'kazan-airport', 'arrival',
                    'kazan', 'Казань', 'plane', 'arrival',
                    'legacy-1', 'SU 1', 'Аэрофлот', 'Москва', 'Казань', 'A',
                    '2026-12-16T10:00:00+03:00', '2026-12-16', NULL,
                    'scheduled', 'Ожидается', 'Планируется', NULL, NULL, NULL,
                    '{}'::jsonb, 'su 1 аэрофлот москва казань', NOW(), TRUE, 'legacy-hash'
                )
                """
            )
        )
    await engine.dispose()

    repo = ScheduleRepository(database_url)
    await repo.init_schema()
    migrated = await repo.get_active("kazan-airport:plane:arrival:legacy-1")
    assert migrated is not None
    assert migrated.location_id == "kzn"
    assert migrated.location_name == "Казань"
    assert migrated.location_code == "KZN"
    assert migrated.code == "SU 1"
    await repo.dispose()


async def test_snapshot_older_than_threshold_is_marked_stale(app_factory):
    app, client = await app_factory(FakeProvider(), stale_after_seconds=0.02)
    await asyncio.sleep(0.03)

    body = (await client.get(_schedule_url())).json()
    assert body["meta"]["stale"] is True
    assert body["meta"]["sources"][0]["stale"] is True
    assert len(body["items"]) == 2
    assert (await client.get("/healthz")).json()["status"] == "degraded"
