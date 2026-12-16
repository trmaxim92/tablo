from __future__ import annotations

import asyncio
from datetime import date, datetime
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.domain.models import Direction, StatusCode
from app.providers.base import ProviderFeed, SourceDataError, SourceUnavailableError
from app.providers.svo import SheremetyevoProvider

MSK = ZoneInfo("Europe/Moscow")


def _airport(iata: str, city: str, region: str = "DOMESTIC") -> dict[str, str]:
    return {
        "id": iata,
        "iata": iata,
        "icao": "",
        "rus": iata,
        "description": city,
        "description_r": city,
        "description_chn": city,
        "airport": city,
        "airport_rus": city,
        "region": region,
        "country": "Россия",
        "city": city,
        "city_eng": city,
        "lat": "0",
        "long": "0",
        "timezone": "Europe/Moscow",
    }


def _item(
    i_id: str,
    ad: str,
    *,
    airline_code: str = "SU",
    airline_name: str = "Аэрофлот",
    flt: str = "100",
    t_st: str,
    t_et: str | None = None,
    t_at: str | None = None,
    t_otpr: str | None = None,
    status: str = "",
    status_en: str | None = None,
    term: str = "B",
    gate_id: str = "",
    chin_id: str = "",
    main_flight: str = "",
    aircraft: str = "Boeing 777",
    remote: dict[str, str] | None = None,
    origin: dict[str, str] | None = None,
    destination: dict[str, str] | None = None,
) -> dict:
    svo = _airport("SVO", "Шереметьево")
    if ad == "A":
        mar1 = origin or remote or _airport("LED", "Санкт-Петербург")
        mar2 = destination or svo
    else:
        mar1 = origin or svo
        mar2 = destination or remote or _airport("LED", "Санкт-Петербург")
    return {
        "i_id": i_id,
        "id": "I",
        "ad": ad,
        "co": {"name": airline_name, "code": airline_code},
        "flt": flt,
        "dat": t_st[:10] + "T00:00:00+03:00",
        "t_st": t_st,
        "t_et": t_et,
        "t_at": t_at,
        "t_otpr": t_otpr,
        "t_chin_start": None,
        "t_chin_finish": None,
        "t_boarding_start": None,
        "t_bording_finish": None,
        "term": term,
        "gate_id": gate_id,
        "chin_id": chin_id,
        "aircraft_type_id": "25",
        "aircraft_type_name": aircraft,
        "status_code": "0",
        "status_id": "100",
        "main_flight": main_flight,
        "bbel_id": "5",
        "mar1": mar1,
        "mar2": mar2,
        "mar3": None,
        "mar4": None,
        "mar5": None,
        "vip_status_rus": status,
        "vip_status_eng": status_en if status_en is not None else None,
        "vip_status": status,
        "way_time": "120",
    }


def _make_provider(handler, *, today_value: date = date(2026, 12, 16), cache_ttl: float = 0.0):
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return SheremetyevoProvider(
        client=client,
        retry_delay=0.0,
        cache_ttl=cache_ttl,
        today=lambda: today_value,
    )


def _make_handler(items_by_date: dict[str, list[dict]]):
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        params = request.url.params
        day = (params.get("dateStart") or "")[:10]
        page = int(params.get("page") or "1")
        per_page = int(params.get("perPage") or "1000")
        items = items_by_date.get(day, [])
        start = (page - 1) * per_page
        chunk = items[start : start + per_page]
        return httpx.Response(
            200,
            json={
                "items": chunk,
                "pagination": {
                    "pageCount": max(1, page),
                    "curPage": page,
                    "totalItems": len(items),
                },
            },
        )

    return handler, requests


def test_fetches_and_parses_arrivals():
    day = "2026-12-16"
    raw_items = [
        _item(
            "1",
            "A",
            airline_code="FV",
            airline_name="Россия",
            flt="6704",
            t_st="2026-12-16T00:05:00+03:00",
            t_et="2026-12-16T00:35:00+03:00",
            t_at="2026-12-16T00:31:21+03:00",
            status="Совершил посадку в 00:31",
            term="B",
            aircraft="Boeing 777",
        ),
        _item(
            "2",
            "A",
            airline_code="SU",
            airline_name="Аэрофлот",
            flt="6704",
            t_st="2026-12-16T00:05:00+03:00",
            t_et="2026-12-16T00:35:00+03:00",
            t_at="2026-12-16T00:31:21+03:00",
            status="Совершил посадку в 00:31",
            main_flight="1",
        ),
        _item(
            "3",
            "A",
            t_st="2026-12-16T08:30:00+03:00",
            t_et="2026-12-16T08:58:00+03:00",
            status="Ожидается в 08:58",
            term="C",
        ),
        _item(
            "4",
            "A",
            t_st="2026-12-16T09:30:00+03:00",
            t_et="2026-12-16T10:30:00+03:00",
            status="Задержан в IJK до 10:30",
            remote=_airport("IJK", "Ижевск", "EUROPE"),
        ),
        _item(
            "5",
            "A",
            t_st="2026-12-16T23:50:00+03:00",
            t_et="2026-12-16T23:55:00+03:00",
            status="",
        ),
        _item(
            "6",
            "A",
            t_st="2026-12-16T12:00:00+03:00",
            t_at="2026-12-16T12:10:00+03:00",
            status="Рейс отменен",
        ),
        _item(
            "7",
            "A",
            t_st="2026-12-16T13:00:00+03:00",
            t_at="2026-12-16T13:05:00+03:00",
            status="Выдача багажа",
        ),
        _item(
            "8",
            "A",
            t_st="2026-12-16T14:00:00+03:00",
            t_at="2026-12-16T14:05:00+03:00",
            status="Совершил посадку в 14:05~Рейс за 15.12.26",
            term="D",
        ),
        _item(
            "10",
            "A",
            t_st="2026-12-16T16:00:00+03:00",
            status="Летит",
        ),
        # Рейс вылета не должен попасть в прилёты.
        _item(
            "9",
            "D",
            t_st="2026-12-16T15:00:00+03:00",
            status="Регистрация идет",
        ),
    ]
    handler, requests = _make_handler({day: raw_items})
    provider = _make_provider(handler)

    drafts = asyncio.run(provider.fetch(ProviderFeed("arrival", Direction.ARRIVAL)))
    asyncio.run(provider.aclose())

    by_id = {draft.external_id: draft for draft in drafts}
    assert set(by_id) == {"1", "2", "3", "4", "5", "6", "7", "8", "10"}

    landed = by_id["1"]
    assert landed.code == "FV 6704"
    assert landed.title == "Россия"
    assert landed.origin == "Санкт-Петербург"
    assert landed.destination == "Москва"
    assert landed.place == "B"
    assert landed.aircraft == "Boeing 777"
    assert landed.planned_at == datetime(2026, 12, 16, 0, 5, tzinfo=MSK)
    assert landed.actual_at == datetime(2026, 12, 16, 0, 31, 21, tzinfo=MSK)
    assert landed.status is StatusCode.LANDED
    assert landed.status_label == "Совершил посадку в 00:31"
    assert landed.details["flight_type"] == "Внутренний"
    assert landed.details["baggage_belt"] == "5"
    assert landed.details["detail_url"].endswith("/ru/timetable/arrival/flight/1/")
    assert landed.details["codeshare_flights"] == ["SU 6704"]
    assert landed.details["codeshare_airlines"] == ["Аэрофлот"]

    child = by_id["2"]
    assert child.code == "SU 6704"
    assert child.details["main_flight_id"] == "1"

    delayed = by_id["3"]
    assert delayed.status is StatusCode.DELAYED
    assert delayed.status_label == "Ожидается в 08:58"
    assert delayed.actual_at == datetime(2026, 12, 16, 8, 58, tzinfo=MSK)
    assert delayed.place == "C"

    delayed_origin = by_id["4"]
    assert delayed_origin.status is StatusCode.DELAYED
    assert delayed_origin.status_label == "Задержан до 10:30"
    assert delayed_origin.details["flight_type"] == "Международный"

    estimated = by_id["5"]
    assert estimated.status is StatusCode.SCHEDULED
    assert estimated.status_label == "Ожидается"
    assert estimated.actual_at == datetime(2026, 12, 16, 23, 55, tzinfo=MSK)

    cancelled = by_id["6"]
    assert cancelled.status is StatusCode.CANCELLED
    assert cancelled.status_label == "Отменён"
    assert cancelled.actual_at is None

    baggage = by_id["7"]
    assert baggage.status is StatusCode.LANDED
    assert baggage.status_label == "Выдача багажа"
    assert baggage.actual_at == datetime(2026, 12, 16, 13, 5, tzinfo=MSK)

    with_remark = by_id["8"]
    assert with_remark.status_label == "Совершил посадку в 14:05"
    assert with_remark.details["remark"] == "Рейс за 15.12.26"
    assert with_remark.place == "D"

    in_flight = by_id["10"]
    assert in_flight.status is StatusCode.SCHEDULED
    assert in_flight.status_label == "Летит"

    assert len(requests) == 3
    for request in requests:
        params = request.url.params
        assert params["perPage"] == "1000"
        assert params["page"] == "1"
    dates = {request.url.params["dateStart"] for request in requests}
    assert dates == {
        "2026-12-15T00:00:00+03:00",
        "2026-12-16T00:00:00+03:00",
        "2026-12-17T00:00:00+03:00",
    }


def test_parses_departure_statuses():
    day = "2026-12-16"
    raw_items = [
        _item(
            "101",
            "D",
            airline_code="DP",
            airline_name="Победа",
            flt="6941",
            t_st="2026-12-16T06:55:00+03:00",
            t_et="2026-12-16T09:00:00+03:00",
            status="Регистрация идет",
            term="D",
            gate_id="3",
            chin_id="312,314-316",
        ),
        _item(
            "102",
            "D",
            airline_code="EY",
            airline_name="Etihad Airways",
            flt="842",
            t_st="2026-12-16T11:25:00+03:00",
            status="Регистрация в 08:25",
            term="C",
            gate_id="125",
            remote=_airport("AUH", "Абу-Даби", "MIDDLE EAST"),
        ),
        _item(
            "103",
            "D",
            t_st="2026-12-16T07:30:00+03:00",
            status="Ожидание посадки",
        ),
        _item(
            "104",
            "D",
            t_st="2026-12-16T08:00:00+03:00",
            status="Посадка",
        ),
        _item(
            "105",
            "D",
            t_st="2026-12-16T08:10:00+03:00",
            status="Посадка закончена",
        ),
        _item(
            "106",
            "D",
            flt="1152",
            t_st="2026-12-16T06:20:00+03:00",
            t_et="2026-12-16T07:20:00+03:00",
            t_otpr="2026-12-16T07:37:46+03:00",
            status="Отправлен в 07:37",
            term="B",
            gate_id="115",
        ),
        _item(
            "107",
            "D",
            flt="1894",
            t_st="2026-12-16T01:00:00+03:00",
            t_et="2026-12-16T06:10:00+03:00",
            t_otpr="2026-12-16T06:14:19+03:00",
            status="В полете",
        ),
        _item(
            "108",
            "D",
            flt="536",
            t_st="2026-12-16T00:05:00+03:00",
            t_at="2026-12-16T00:58:18+03:00",
            t_otpr="2026-12-16T00:10:37+03:00",
            status="Прибыл в Дубай 07:00",
            term="C",
            gate_id="130",
            chin_id="16-41",
            destination=_airport("DWC", "Дубай", "MIDDLE EAST"),
        ),
        _item(
            "109",
            "D",
            airline_code="FV",
            airline_name="Россия",
            flt="6537",
            t_st="2026-12-16T14:20:00+03:00",
            t_et="2026-12-16T16:10:00+03:00",
            status="Задержан до 16:10",
        ),
        _item(
            "110",
            "D",
            t_st="2026-12-16T12:20:00+03:00",
            status="Рейс отменен",
        ),
        _item(
            "111",
            "D",
            t_st="2026-12-16T15:00:00+03:00",
            status="",
        ),
        _item(
            "112",
            "D",
            flt="524",
            t_st="2026-12-16T01:45:00+03:00",
            t_otpr="2026-12-16T01:45:00+03:00",
            status="Направлен в  Махачкала",
        ),
    ]
    handler, _ = _make_handler({day: raw_items})
    provider = _make_provider(handler)

    drafts = asyncio.run(provider.fetch(ProviderFeed("departure", Direction.DEPARTURE)))
    asyncio.run(provider.aclose())

    by_id = {draft.external_id: draft for draft in drafts}
    assert set(by_id) == {str(number) for number in range(101, 113)}

    check_in = by_id["101"]
    assert check_in.code == "DP 6941"
    assert check_in.title == "Победа"
    assert check_in.origin == "Москва"
    assert check_in.destination == "Санкт-Петербург"
    assert check_in.status is StatusCode.CHECK_IN
    assert check_in.status_label == "Регистрация идёт"
    assert check_in.actual_at == datetime(2026, 12, 16, 9, 0, tzinfo=MSK)
    assert check_in.place == "D"
    assert check_in.gate == "3"
    assert check_in.desk == "312,314-316"

    registration_time = by_id["102"]
    assert registration_time.status is StatusCode.CHECK_IN
    assert registration_time.status_label == "Регистрация в 08:25"
    assert registration_time.actual_at is None
    assert registration_time.destination == "Абу-Даби"
    assert registration_time.details["flight_type"] == "Международный"
    assert registration_time.details["detail_url"].endswith(
        "/ru/timetable/departure/flight/102/"
    )

    assert by_id["103"].status is StatusCode.CHECK_IN
    assert by_id["103"].status_label == "Ожидание посадки"
    assert by_id["104"].status is StatusCode.CHECK_IN
    assert by_id["104"].status_label == "Посадка"
    assert by_id["105"].status is StatusCode.CHECK_IN_CLOSED
    assert by_id["105"].status_label == "Посадка закончена"

    departed = by_id["106"]
    assert departed.status is StatusCode.DEPARTED
    assert departed.status_label == "Отправлен в 07:37"
    assert departed.actual_at == datetime(2026, 12, 16, 7, 37, 46, tzinfo=MSK)

    in_flight = by_id["107"]
    assert in_flight.status is StatusCode.DEPARTED
    assert in_flight.status_label == "В полете"
    assert in_flight.actual_at == datetime(2026, 12, 16, 6, 14, 19, tzinfo=MSK)

    arrived_destination = by_id["108"]
    assert arrived_destination.status is StatusCode.DEPARTED
    assert arrived_destination.status_label == "Прибыл в Дубай 07:00"
    assert arrived_destination.destination == "Дубай"
    assert arrived_destination.actual_at == datetime(2026, 12, 16, 0, 10, 37, tzinfo=MSK)
    assert arrived_destination.gate == "130"
    assert arrived_destination.desk == "16-41"

    delayed = by_id["109"]
    assert delayed.status is StatusCode.DELAYED
    assert delayed.status_label == "Задержан до 16:10"
    assert delayed.actual_at == datetime(2026, 12, 16, 16, 10, tzinfo=MSK)

    cancelled = by_id["110"]
    assert cancelled.status is StatusCode.CANCELLED
    assert cancelled.actual_at is None

    assert by_id["111"].status is StatusCode.SCHEDULED
    assert by_id["111"].status_label == "По расписанию"
    assert by_id["111"].actual_at is None

    rerouted = by_id["112"]
    assert rerouted.status is StatusCode.DEPARTED
    assert rerouted.status_label == "Направлен в Махачкала"


def test_single_flight_cache_shares_day_requests_between_feeds():
    day = "2026-12-16"
    raw_items = [
        _item("1", "A", t_st="2026-12-16T10:00:00+03:00", status=""),
        _item("2", "D", t_st="2026-12-16T11:00:00+03:00", status=""),
    ]
    handler, requests = _make_handler({day: raw_items})
    provider = _make_provider(handler, cache_ttl=10.0)

    async def run():
        try:
            return await asyncio.gather(
                provider.fetch(ProviderFeed("arrival", Direction.ARRIVAL)),
                provider.fetch(ProviderFeed("departure", Direction.DEPARTURE)),
            )
        finally:
            await provider.aclose()

    arrival, departure = asyncio.run(run())
    assert [draft.external_id for draft in arrival] == ["1"]
    assert [draft.external_id for draft in departure] == ["2"]
    # Три дня, по одному запросу на день: оба направления используют общий кэш.
    assert len(requests) == 3


def test_pagination_collects_all_pages(monkeypatch):
    monkeypatch.setattr("app.providers.svo._PER_PAGE", 2)
    day = "2026-12-16"
    raw_items = [
        _item("1", "A", t_st="2026-12-16T01:00:00+03:00"),
        _item("2", "A", t_st="2026-12-16T02:00:00+03:00"),
        _item("3", "A", t_st="2026-12-16T03:00:00+03:00"),
    ]
    handler, requests = _make_handler({day: raw_items})
    provider = _make_provider(handler)

    drafts = asyncio.run(provider.fetch(ProviderFeed("arrival", Direction.ARRIVAL)))
    asyncio.run(provider.aclose())

    assert [draft.external_id for draft in drafts] == ["1", "2", "3"]
    day_pages = [
        request.url.params["page"]
        for request in requests
        if request.url.params["dateStart"].startswith(day)
    ]
    assert day_pages == ["1", "2"]


def test_http_errors_are_retried_then_raise():
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(503, text="unavailable")

    provider = _make_provider(handler)
    with pytest.raises(SourceUnavailableError):
        asyncio.run(provider.fetch(ProviderFeed("arrival", Direction.ARRIVAL)))
    asyncio.run(provider.aclose())
    assert len(calls) == 3


def test_invalid_payload_raises_data_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"items": "broken", "pagination": {}})

    provider = _make_provider(handler)
    with pytest.raises(SourceDataError):
        asyncio.run(provider.fetch(ProviderFeed("arrival", Direction.ARRIVAL)))
    asyncio.run(provider.aclose())


def test_page_limit_prevents_silent_truncation(monkeypatch):
    monkeypatch.setattr("app.providers.svo._PER_PAGE", 1)
    monkeypatch.setattr("app.providers.svo._MAX_PAGES_PER_DAY", 1)
    day = "2026-12-16"
    raw_items = [
        _item("1", "A", t_st="2026-12-16T01:00:00+03:00"),
        _item("2", "A", t_st="2026-12-16T02:00:00+03:00"),
    ]
    handler, _ = _make_handler({day: raw_items})
    provider = _make_provider(handler)

    with pytest.raises(SourceDataError, match="превышен лимит страниц"):
        asyncio.run(provider.fetch(ProviderFeed("arrival", Direction.ARRIVAL)))
    asyncio.run(provider.aclose())
