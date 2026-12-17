from __future__ import annotations

import asyncio
from datetime import date, datetime
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.domain.models import Direction, StatusCode
from app.providers.arh import ArkhangelskProvider
from app.providers.base import ProviderFeed, SourceDataError, SourceUnavailableError

MSK = ZoneInfo("Europe/Moscow")


def _item(
    item_id: int,
    *,
    departure: str = "С.ПЕТЕРБУРГ",
    arrival: str = "АРХАНГЕЛЬСК",
    flight: str = "FV6303 / SU6303  ",
    company: str = "Россия",
    remark: str | None = None,
    craft: str | None = "RRJ95",
    ad1: str | None = None,
    ad2: str | None = None,
    at1: str | None = None,
    at2: str | None = None,
    sd1: str = "2026-12-17",
    sd2: str = "2026-12-17",
    st1: str = "09:25:00",
    st2: str = "07:45:00",
) -> dict:
    return {
        "id": item_id,
        "airport_departure": departure,
        "airport_arrival": arrival,
        "flight": flight,
        "company": company,
        "remark": remark,
        "craft": craft,
        "ad1": ad1,
        "ad2": ad2,
        "at1": at1,
        "at2": at2,
        "sd1": sd1,
        "sd2": sd2,
        "st1": st1,
        "st2": st2,
    }


def _payload(items: list[dict], *, offset: int = 0, total: int | None = None) -> dict:
    return {
        "offset": offset,
        "limit": 1000,
        "total": len(items) if total is None else total,
        "size": len(items),
        "_embedded": {"items": items},
    }


def _make_provider(handler, *, today_value: date = date(2026, 12, 17)):
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return ArkhangelskProvider(client=client, retry_delay=0.0, today=lambda: today_value)


def _make_handler(pages: dict[tuple[str, str], dict]):
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        direction = request.url.params.get("type", "")
        day = request.url.params.get("date", "")
        payload = pages.get((direction, day), _payload([]))
        return httpx.Response(200, json=payload)

    return handler, requests


def test_fetches_and_parses_arrivals():
    pages = {
        ("arrival", "2026-12-17"): _payload(
            [
                _item(
                    19461084,
                    remark="Произвёл посадку  ",
                    ad1="2026-12-17",
                    ad2="2026-12-17",
                    at1="09:19:00",
                    at2="08:12:00",
                    st1="09:25:00",
                    st2="07:45:00",
                ),
                _item(
                    19461092,
                    flight="EO6503  ",
                    company="Икар",
                    craft="Емб190",
                    st1="19:05:00",
                    st2="17:35:00",
                ),
                _item(
                    19461095,
                    flight="5Н148  ",
                    company="Смартавиа",
                    remark="Отменён ",
                    craft="Б737",
                    st1="20:00:00",
                    st2="18:50:00",
                ),
                _item(
                    19461088,
                    departure="НАРЬЯН-МАР",
                    flight="5Н3308  ",
                    company="Смартавиа",
                    remark="Задержан позд.приб. самолёта до 14:55  ",
                    st1="15:15:00",
                    st2="13:45:00",
                ),
                _item(
                    19461087,
                    departure="ВАРАНДЕЙ",
                    flight="А29712  ",
                    company="А247",
                    remark="Ожидается в 14:20  ",
                    craft="Ан24",
                    ad2="2026-12-17",
                    at2="11:39:00",
                    st1="13:50:00",
                    st2="11:30:00",
                ),
                _item(
                    19461099,
                    sd1="2026-12-18",
                    sd2="2026-12-17",
                    st1="00:15:00",
                    st2="22:30:00",
                    flight="SU1334  ",
                ),
            ]
        )
    }
    handler, requests = _make_handler(pages)
    provider = _make_provider(handler)

    drafts = asyncio.run(provider.fetch(ProviderFeed("arrival", Direction.ARRIVAL)))
    asyncio.run(provider.aclose())

    by_id = {draft.external_id: draft for draft in drafts}
    assert set(by_id) == {
        "19461084",
        "19461092",
        "19461095",
        "19461088",
        "19461087",
        "19461099",
    }

    landed = by_id["19461084"]
    assert landed.code == "FV 6303"
    assert landed.title == "Россия"
    assert landed.origin == "С.ПЕТЕРБУРГ"
    assert landed.destination == "Архангельск"
    assert landed.aircraft == "RRJ95"
    assert landed.planned_at == datetime(2026, 12, 17, 9, 25, tzinfo=MSK)
    assert landed.actual_at == datetime(2026, 12, 17, 9, 19, tzinfo=MSK)
    assert landed.status is StatusCode.LANDED
    assert landed.status_label == "Произвёл посадку"
    assert landed.status_raw == "Произвёл посадку"
    assert landed.details["codeshare_flights"] == ["SU 6303"]
    assert landed.details["source"] == "arh-tablo"
    assert landed.details["detail_url"] == "https://arh.aero/tablo-reysov"

    scheduled = by_id["19461092"]
    assert scheduled.code == "EO 6503"
    assert scheduled.status is StatusCode.SCHEDULED
    assert scheduled.status_label == "Ожидается"
    assert scheduled.actual_at is None
    assert scheduled.aircraft == "Емб190"

    cancelled = by_id["19461095"]
    assert cancelled.status is StatusCode.CANCELLED
    assert cancelled.status_label == "Отменён"
    assert cancelled.actual_at is None

    delayed_aircraft = by_id["19461088"]
    assert delayed_aircraft.code == "5Н 3308"
    assert delayed_aircraft.status is StatusCode.DELAYED
    assert delayed_aircraft.status_label == "Задержан позд.приб. самолёта до 14:55"
    assert delayed_aircraft.actual_at is None

    expected = by_id["19461087"]
    assert expected.code == "А2 9712"
    assert expected.title == "А247"
    assert expected.status is StatusCode.DELAYED
    assert expected.status_label == "Ожидается в 14:20"
    assert expected.actual_at == datetime(2026, 12, 17, 14, 20, tzinfo=MSK)

    overnight = by_id["19461099"]
    assert overnight.planned_at == datetime(2026, 12, 18, 0, 15, tzinfo=MSK)

    assert len(requests) == 3
    assert all(r.url.path == "/api/flights/online" for r in requests)
    assert [r.url.params.get("type") for r in requests] == ["arrival"] * 3
    assert [r.url.params.get("date") for r in requests] == [
        "2026-12-16",
        "2026-12-17",
        "2026-12-18",
    ]


def test_parses_departure_statuses():
    pages = {
        ("departure", "2026-12-17"): _payload(
            [
                _item(
                    19461049,
                    departure="АРХАНГЕЛЬСК",
                    arrival="ВАРАНДЕЙ",
                    flight="А29711  ",
                    company="А247",
                    remark="Отправлен  ",
                    craft="Ан24",
                    ad1="2026-12-17",
                    ad2="2026-12-17",
                    at1="08:35:00",
                    at2="10:38:00",
                    st1="08:00:00",
                    st2="10:20:00",
                ),
                _item(
                    19461051,
                    departure="АРХАНГЕЛЬСК",
                    arrival="НАРЬЯН-МАР",
                    flight="5Н3307  ",
                    company="Смартавиа",
                    remark="Посадка закончена  ",
                    craft="Б737",
                    st1="11:15:00",
                    st2="12:45:00",
                ),
                _item(
                    19461054,
                    departure="АРХАНГЕЛЬСК",
                    arrival="С.ПЕТЕРБУРГ",
                    flight="5Н145  ",
                    company="Смартавиа",
                    remark="Задержан позд.приб. самолёта до 16:55  ",
                    st1="15:55:00",
                    st2="17:40:00",
                ),
                _item(
                    19461059,
                    departure="АРХАНГЕЛЬСК",
                    arrival="С.ПЕТЕРБУРГ",
                    flight="FV6308 / SU6308  ",
                    company="Россия",
                    st1="21:00:00",
                    st2="22:45:00",
                ),
                _item(
                    19461058,
                    departure="АРХАНГЕЛЬСК",
                    arrival="С.ПЕТЕРБУРГ",
                    flight="5Н149  ",
                    company="Смартавиа",
                    remark="Отменён ",
                    st1="20:40:00",
                    st2="22:25:00",
                ),
                _item(
                    19461198,
                    departure="АРХАНГЕЛЬСК",
                    arrival="МОСКВА(ШРМ)",
                    flight="SU1334  ",
                    company="Аэрофлот-РА",
                    remark="Задержан до 00:30  ",
                    st1="23:50:00",
                    st2="01:55:00",
                ),
            ]
        )
    }
    handler, requests = _make_handler(pages)
    provider = _make_provider(handler)

    drafts = asyncio.run(provider.fetch(ProviderFeed("departure", Direction.DEPARTURE)))
    asyncio.run(provider.aclose())

    by_id = {draft.external_id: draft for draft in drafts}

    departed = by_id["19461049"]
    assert departed.code == "А2 9711"
    assert departed.title == "А247"
    assert departed.origin == "Архангельск"
    assert departed.destination == "ВАРАНДЕЙ"
    assert departed.aircraft == "Ан24"
    assert departed.status is StatusCode.DEPARTED
    assert departed.status_label == "Отправлен"
    assert departed.planned_at == datetime(2026, 12, 17, 8, 0, tzinfo=MSK)
    assert departed.actual_at == datetime(2026, 12, 17, 8, 35, tzinfo=MSK)

    boarding_closed = by_id["19461051"]
    assert boarding_closed.status is StatusCode.CHECK_IN_CLOSED
    assert boarding_closed.status_label == "Посадка закончена"

    delayed = by_id["19461054"]
    assert delayed.status is StatusCode.DELAYED
    assert delayed.status_label == "Задержан до 16:55"
    assert delayed.actual_at == datetime(2026, 12, 17, 16, 55, tzinfo=MSK)

    codeshare = by_id["19461059"]
    assert codeshare.code == "FV 6308"
    assert codeshare.details["codeshare_flights"] == ["SU 6308"]

    cancelled = by_id["19461058"]
    assert cancelled.status is StatusCode.CANCELLED
    assert cancelled.actual_at is None

    overnight_delay = by_id["19461198"]
    assert overnight_delay.status is StatusCode.DELAYED
    assert overnight_delay.status_label == "Задержан до 00:30"
    assert overnight_delay.actual_at == datetime(2026, 12, 18, 0, 30, tzinfo=MSK)

    assert len(requests) == 3
    assert all(r.url.params.get("type") == "departure" for r in requests)


def test_empty_board_returns_no_flights():
    handler, requests = _make_handler({})
    provider = _make_provider(handler)
    drafts = asyncio.run(provider.fetch(ProviderFeed("arrival", Direction.ARRIVAL)))
    asyncio.run(provider.aclose())
    assert drafts == []
    assert len(requests) == 3


def test_paginates_when_total_exceeds_page():
    first = [_item(1, flight="SU1332  "), _item(2, flight="SU1334  ")]
    second = [_item(3, flight="SU1340  ")]

    def handler(request: httpx.Request) -> httpx.Response:
        offset = int(request.url.params.get("offset", "0"))
        day = request.url.params.get("date", "")
        if day != "2026-12-17":
            return httpx.Response(200, json=_payload([]))
        if offset == 0:
            return httpx.Response(200, json=_payload(first, offset=0, total=3))
        return httpx.Response(200, json=_payload(second, offset=2, total=3))

    provider = _make_provider(handler)
    drafts = asyncio.run(provider.fetch(ProviderFeed("arrival", Direction.ARRIVAL)))
    asyncio.run(provider.aclose())
    assert [draft.external_id for draft in drafts] == ["1", "2", "3"]


def test_missing_embedded_raises_data_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"total": 0})

    provider = _make_provider(handler)
    with pytest.raises(SourceDataError):
        asyncio.run(provider.fetch(ProviderFeed("arrival", Direction.ARRIVAL)))
    asyncio.run(provider.aclose())


def test_invalid_json_raises_data_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="not json")

    provider = _make_provider(handler)
    with pytest.raises(SourceDataError):
        asyncio.run(provider.fetch(ProviderFeed("arrival", Direction.ARRIVAL)))
    asyncio.run(provider.aclose())


def test_http_errors_are_retried_then_raise():
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(503, text="unavailable")

    provider = _make_provider(handler)
    with pytest.raises(SourceUnavailableError):
        asyncio.run(provider.fetch(ProviderFeed("departure", Direction.DEPARTURE)))
    asyncio.run(provider.aclose())
    assert len(calls) == 3
