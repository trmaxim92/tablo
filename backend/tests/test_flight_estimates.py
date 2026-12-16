from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from app.domain.models import StatusCode
from app.estimates import estimate_flight_passengers
from tests.test_api import FakeProvider

MSK = ZoneInfo("Europe/Moscow")
NOON = datetime(2026, 12, 16, 12, 0, tzinfo=MSK)


def _estimate(
    *,
    aircraft: str | None = None,
    aircraft_icao: str | None = None,
    flight_type: str | None = None,
    airline: str = "Аэрофлот",
    status: StatusCode = StatusCode.SCHEDULED,
) -> dict:
    return estimate_flight_passengers(
        aircraft=aircraft,
        aircraft_icao=aircraft_icao,
        flight_type=flight_type,
        airline=airline,
        planned_at=NOON,
        status=status,
    )


def test_estimate_structure_and_bounds():
    value = _estimate(aircraft="Airbus A320", flight_type="Внутренний")
    assert value["scope"] == "per_flight"
    assert value["unit"] == "человек"
    assert value["confidence"] == "low"
    assert value["method"] == "heuristic_v1"
    assert 0 < value["min"] <= value["expected"] <= value["max"]


def test_estimate_depends_on_aircraft_type():
    a320 = _estimate(aircraft="Airbus A320")
    b777 = _estimate(aircraft="Boeing 777-300ER")
    ssj = _estimate(aircraft="Сухой Суперджет 100", aircraft_icao="SU95")
    assert b777["expected"] > a320["expected"] > ssj["expected"]


def test_estimate_uses_flight_type_when_aircraft_unknown():
    domestic = _estimate(flight_type="Внутренний")
    international = _estimate(flight_type="Международный")
    assert international["expected"] > domestic["expected"]


def test_estimate_low_cost_and_cancelled():
    regular = _estimate(aircraft="Airbus A320", airline="Аэрофлот")
    low_cost = _estimate(aircraft="Airbus A320", airline="Победа")
    assert low_cost["expected"] > regular["expected"]

    cancelled = _estimate(aircraft="Airbus A320", status=StatusCode.CANCELLED)
    assert cancelled["min"] == 0
    assert cancelled["max"] == 0
    assert cancelled["expected"] == 0


async def test_schedule_api_contains_hidden_passenger_estimate(app_factory):
    app, client = await app_factory(FakeProvider())
    base = "/api/web/schedule?city=testcity&kind=plane&date=2026-12-16"

    arrival = await client.get(f"{base}&direction=arrival")
    assert arrival.status_code == 200
    items = arrival.json()["items"]
    first = next(item for item in items if item["code"] == "SU 100")
    estimate = first["details"]["passenger_estimate"]
    assert estimate["scope"] == "per_flight"
    assert 0 < estimate["min"] <= estimate["expected"] <= estimate["max"]

    departure = await client.get(f"{base}&direction=departure")
    assert departure.status_code == 200
    cancelled = next(
        item for item in departure.json()["items"] if item["status"] == "cancelled"
    )
    assert cancelled["details"]["passenger_estimate"]["expected"] == 0
