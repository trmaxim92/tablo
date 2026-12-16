from __future__ import annotations

import asyncio
import json
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.domain.models import Direction, StatusCode
from app.providers.base import ProviderFeed, SourceDataError, SourceUnavailableError
from app.providers.kazan_airport import KazanAirportProvider, normalize_status

MSK = ZoneInfo("Europe/Moscow")
CHALLENGE_HTML = (
    "<html><head><script>function set_cookie(){document.cookie="
    "'realauth=TestToken123'+'; path=/;'}set_cookie();location.reload();</script>"
    "</head><body></body></html>"
)

ARRIVAL_PAYLOAD = [
    {
        "flight_id": "18610958",
        "date": "16.12.2026",
        "aviacompany_ru": "Флайдубай",
        "aviacompany_en": "Flydubai",
        "air_dep_ru": "Дубай",
        "air_dep_en": "Dubai",
        "flight_number": "ФЗ 973",
        "flight_number_iata": "FZ 973",
        "flight_number_icao": "FDB 973",
        "flight_type": "Международный",
        "plan_departure": "15.12.2026 19:00",
        "plan_arrival": "16.12.2026 00:10",
        "fact_arrival": "16.12.2026 00:17",
        "terminal": "A",
        "status": "Прибыл",
        "status_en": "Landed",
        "aircraft_icao": "B738",
        "bort_number": "A6-FKE",
        "sharing_flight_number": ["EK 1234"],
        "sharing_av_ru": ["Эмирейтс"],
        "extra_information": None,
    }
]

DEPARTURE_PAYLOAD = [
    {
        "flight_id": "18605888",
        "date": "16.12.2026",
        "aviacompany_ru": "Ред Вингс",
        "aviacompany_en": "Red Wings",
        "air_arr_ru": "Москва Шереметьево",
        "air_arr_en": "Moscow Sheremetyevo",
        "flight_number": "ИН 1507",
        "flight_number_iata": "WZ 1507",
        "flight_number_icao": "RWZ 1507",
        "flight_type": "Внутренний",
        "plan_departure": "16.12.2026 07:05",
        "fact_departure": None,
        "terminal": "B",
        "status": "Регистрация в 07:50",
        "status_en": "Check-in at 07:50",
        "desks": "30,  31",
        "gates": "9",
        "reg_begin_time_plan": "15.12.2026 23:05",
        "reg_begin_time": "15.12.2026 23:00",
        "reg_end_time_plan": "16.12.2026 06:25",
        "reg_end_time": "16.12.2026 06:25",
        "pos_begin_time_plan": "16.12.2026 06:35",
        "pos_begin_time": "16.12.2026 06:35",
        "sharing_flight_number": [],
        "sharing_av_ru": [],
    }
]


def _make_provider(handler, retry_delay: float = 0.0) -> KazanAirportProvider:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return KazanAirportProvider(client=client, retry_delay=retry_delay)


def test_provider_passes_realauth_challenge_and_normalizes_arrival():
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.headers.get("cookie") != "realauth=TestToken123":
            return httpx.Response(200, text=CHALLENGE_HTML, headers={"content-type": "text/html"})
        return httpx.Response(200, json=ARRIVAL_PAYLOAD)

    provider = _make_provider(handler)
    feed = ProviderFeed("arrival", Direction.ARRIVAL)
    drafts = asyncio.run(provider.fetch(feed))
    asyncio.run(provider.aclose())

    assert len(requests) == 2
    assert drafts and len(drafts) == 1
    draft = drafts[0]
    assert draft.external_id == "18610958"
    assert draft.code == "FZ 973"
    assert draft.title == "Флайдубай"
    assert draft.origin == "Дубай"
    assert draft.destination == "Казань"
    assert draft.place == "A"
    assert draft.planned_at == datetime(2026, 12, 16, 0, 10, tzinfo=MSK)
    assert draft.actual_at == datetime(2026, 12, 16, 0, 17, tzinfo=MSK)
    assert draft.status is StatusCode.LANDED
    assert draft.status_label == "Прибыл"
    assert draft.status_raw == "Прибыл"
    assert draft.aircraft == "B738"
    assert draft.details["codeshare_flights"] == ["EK 1234"]
    assert draft.details["registration"] == "A6-FKE"


def test_provider_parses_departure_fields():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=DEPARTURE_PAYLOAD)

    provider = _make_provider(handler)
    feed = ProviderFeed("departure", Direction.DEPARTURE)
    drafts = asyncio.run(provider.fetch(feed))
    asyncio.run(provider.aclose())

    assert len(drafts) == 1
    draft = drafts[0]
    assert draft.origin == "Казань"
    assert draft.destination == "Москва Шереметьево"
    assert draft.place == "B"
    assert draft.planned_at == datetime(2026, 12, 16, 7, 5, tzinfo=MSK)
    assert draft.actual_at is None
    assert draft.status is StatusCode.CHECK_IN
    assert draft.status_label == "Регистрация в 07:50"
    assert draft.desk == "30, 31"
    assert draft.gate == "9"
    assert draft.details["flight_type"] == "Внутренний"
    assert draft.details["check_in_starts_at"] == "2026-12-15T23:00:00+03:00"
    assert draft.details["boarding_starts_at"] == "2026-12-16T06:35:00+03:00"


def test_provider_normalizes_desk_ranges():
    payload = [{**DEPARTURE_PAYLOAD[0], "desks": "4 -  7, 41 - -  45"}]

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    provider = _make_provider(handler)
    drafts = asyncio.run(provider.fetch(ProviderFeed("departure", Direction.DEPARTURE)))
    asyncio.run(provider.aclose())

    assert drafts[0].desk == "4–7, 41–45"


def test_provider_fails_after_repeated_challenge():
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, text=CHALLENGE_HTML, headers={"content-type": "text/html"})

    provider = _make_provider(handler)
    with pytest.raises(SourceUnavailableError):
        asyncio.run(provider.fetch(ProviderFeed("arrival", Direction.ARRIVAL)))
    asyncio.run(provider.aclose())
    assert len(calls) == 3


def test_provider_rejects_unparseable_payload():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[{"unexpected": "shape"}])

    provider = _make_provider(handler)
    with pytest.raises(SourceDataError):
        asyncio.run(provider.fetch(ProviderFeed("arrival", Direction.ARRIVAL)))
    asyncio.run(provider.aclose())


@pytest.mark.parametrize(
    ("raw", "raw_en", "direction", "expected_code", "expected_label"),
    [
        ("Планируется", "Planned", Direction.DEPARTURE, StatusCode.SCHEDULED, "По расписанию"),
        (None, None, Direction.ARRIVAL, StatusCode.SCHEDULED, "Ожидается"),
        ("Ожидается прибытие", "Expected", Direction.ARRIVAL, StatusCode.SCHEDULED, "Ожидается"),
        ("Задерживается", "Delayed", Direction.ARRIVAL, StatusCode.DELAYED, "Задерживается"),
        ("Задержан", "Delayed", Direction.DEPARTURE, StatusCode.DELAYED, "Задержан"),
        ("Отменен", "Cancelled", Direction.ARRIVAL, StatusCode.CANCELLED, "Отменён"),
        ("Регистрация в 07:50", "Check-in at 07:50", Direction.DEPARTURE, StatusCode.CHECK_IN, "Регистрация в 07:50"),
        ("Идёт регистрация", "Check-in", Direction.DEPARTURE, StatusCode.CHECK_IN, "Идёт регистрация"),
        ("Регистрация закрыта", "Check-in closed", Direction.DEPARTURE, StatusCode.CHECK_IN_CLOSED, "Регистрация закрыта"),
        (
            "Вылетел. Информация по прибытию не предоставлена",
            "Departed. Arrival information not provided",
            Direction.DEPARTURE,
            StatusCode.DEPARTED,
            "Вылетел",
        ),
        ("Прибыл в 13:46", "Landed at 13:46", Direction.DEPARTURE, StatusCode.LANDED, "Прибыл в 13:46"),
        ("Прибыл", "Landed", Direction.ARRIVAL, StatusCode.LANDED, "Прибыл"),
        ("Нестандартный статус", None, Direction.DEPARTURE, StatusCode.UNKNOWN, "Нестандартный статус"),
    ],
)
def test_normalize_status(raw, raw_en, direction, expected_code, expected_label):
    code, label = normalize_status(raw, raw_en, direction)
    assert code is expected_code
    assert label == expected_label


def test_provider_skips_broken_rows_but_returns_valid_ones(caplog):
    payload = [*ARRIVAL_PAYLOAD, {"flight_id": "broken", "plan_arrival": "not-a-date"}]

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                              headers={"content-type": "application/json"})

    provider = _make_provider(handler)
    with caplog.at_level("WARNING"):
        drafts = asyncio.run(provider.fetch(ProviderFeed("arrival", Direction.ARRIVAL)))
    asyncio.run(provider.aclose())

    assert len(drafts) == 1
    assert any("Пропущена некорректная запись" in record.message for record in caplog.records)
