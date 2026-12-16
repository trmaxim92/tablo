from __future__ import annotations

import asyncio
import base64
import json
from datetime import date, datetime
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.domain.models import Direction, StatusCode
from app.providers.base import ProviderFeed, SourceDataError, SourceUnavailableError
from app.providers.vko import VnukovoProvider, _DECRYPT_KEY

MSK = ZoneInfo("Europe/Moscow")


def _encode(payload: dict) -> str:
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    key = _DECRYPT_KEY.encode("utf-8")
    xored = bytes(byte ^ key[index % len(key)] for index, byte in enumerate(raw))
    return base64.b64encode(xored).decode("ascii")


def _api_payload(flights: list[dict], *, success: bool = True) -> dict:
    return {
        "success": success,
        "message": len(flights),
        "object": _encode({"results": {"datetime": "2026-12-16 08:45:00", "flights": flights}, "total": len(flights)}),
    }


def _flight(
    flt_id: int,
    bound: int,
    *,
    flt_number: str = "DP 996",
    airline_name: str = "Победа",
    city: str = "Стамбул",
    iata: str = "IST",
    st: str,
    et: str | None = None,
    at: str | None = None,
    status: str | None = "",
    terminal: str = "А",
    gates: list[str] | None = None,
    checkins: list[str] | None = None,
    belt: str | None = None,
    delayed: bool = False,
    cancelled: bool = False,
    codeshare: list[str] | None = None,
    combine: list[dict] | None = None,
    category: str = "МЖД",
    aircraft: dict | None = None,
    country: dict | None = None,
    checkins_sst: str | None = None,
    checkins_set: str | None = None,
    gates_st: str | None = None,
    gates_et: str | None = None,
) -> dict:
    return {
        "bound": bound,
        "flt_id": flt_id,
        "flt_number": flt_number,
        "fls_iata": iata,
        "fls_city_name": city,
        "fls_name": f"Аэропорт {city}",
        "st": st,
        "et": et if et is not None else st,
        "at": at,
        "terminal": terminal,
        "category_with_sng": category,
        "checkins_sst": checkins_sst,
        "checkins_set": checkins_set,
        "gates_st": gates_st,
        "gates_et": gates_et,
        "gates": gates,
        "checkins": checkins,
        "belt": belt,
        "belt_start": None,
        "belt_end": None,
        "updatedon": "2026-12-16 08:43:00",
        "delayed": delayed,
        "early_departure": False,
        "cancelled": cancelled,
        "flt_status_remark": None,
        "codeshare": codeshare or [],
        "combine": combine or [],
        "icon": None,
        "status": status,
        "airline_name": airline_name,
        "aircraft": aircraft or {"icao": "B738", "name": "Boeing 737-800"},
        "country": country or {"iso": "TR", "name": "Турция"},
    }


def _make_provider(handler, *, today_value: date = date(2026, 12, 16)):
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return VnukovoProvider(client=client, retry_delay=0.0, today=lambda: today_value)


def _make_handler(flights_by_bound: dict[str, list[dict]]):
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        bound = request.url.params.get("bound", "")
        return httpx.Response(200, json=_api_payload(flights_by_bound.get(bound, [])))

    return handler, requests


def test_fetches_and_parses_arrivals():
    flights = [
        _flight(
            101,
            1,
            flt_number="DP 996",
            airline_name="Победа",
            city="Стамбул",
            iata="IST",
            st="2026-12-16 00:25:00",
            et="2026-12-16 00:06:00",
            at="2026-12-15 23:59:00",
            status="Прилетел в 23:59",
            belt="А12",
            codeshare=["СУ 6005"],
        ),
        _flight(
            102,
            1,
            flt_number="ФВ 6005",
            airline_name="Россия",
            city="Санкт-Петербург",
            iata="LED",
            st="2026-12-16 10:40:00",
            status=None,
            belt="А04",
            category="РОС",
        ),
        _flight(
            103,
            1,
            flt_number="ДР 1192",
            city="Махачкала",
            iata="MCX",
            st="2026-12-16 09:00:00",
            et="2026-12-16 10:20:00",
            status="Задержан до 10:20",
            delayed=True,
            category="РОС",
        ),
        _flight(
            104,
            1,
            st="2026-12-16 12:15:00",
            et="2026-12-16 12:14:00",
            status="Ожидается в 12:14",
            category="РОС",
        ),
        _flight(
            105,
            1,
            st="2026-12-16 13:00:00",
            et="2026-12-16 13:30:00",
            status="Ожидается в 13:30",
            delayed=True,
            category="РОС",
        ),
        _flight(
            106,
            1,
            flt_number="B2 981",
            airline_name="Белавиа",
            city="Минск",
            iata="MSQ",
            st="2026-12-16 08:15:00",
            at="2026-12-16 02:33:00",
            status="Отменён. Прилетел в 02:33",
            cancelled=True,
        ),
        _flight(
            107,
            1,
            flt_number="A4 7008 B",
            airline_name="Азимут",
            city="Тбилиси",
            iata="TBS",
            st="2026-12-16 03:05:00",
            et="2026-12-16 02:38:00",
            at="2026-12-16 02:33:00",
            status="Прилетел в 02:33",
            combine=[
                {"flt_number": "A4 7008", "flt_id": 108, "st": "2026-12-16 01:30:00"}
            ],
        ),
        _flight(
            108,
            1,
            flt_number="A4 7008",
            airline_name="Азимут",
            city="Тбилиси",
            iata="TBS",
            st="2026-12-16 01:30:00",
            at="2026-12-16 02:33:00",
            status="Отменён. Прилетел в 02:33",
            cancelled=True,
            delayed=True,
            combine=[],
        ),
        _flight(
            109,
            1,
            st="2026-12-16 14:00:00",
            status="",
            category="РОС",
        ),
        # Рейс вылета не должен попасть в прилёты.
        _flight(110, 0, st="2026-12-16 15:00:00", status=""),
    ]
    handler, requests = _make_handler({"arrival": flights})
    provider = _make_provider(handler)

    drafts = asyncio.run(provider.fetch(ProviderFeed("arrival", Direction.ARRIVAL)))
    asyncio.run(provider.aclose())

    by_id = {draft.external_id: draft for draft in drafts}
    assert set(by_id) == {"101", "102", "103", "104", "105", "106", "107", "109"}

    landed = by_id["101"]
    assert landed.code == "DP 996"
    assert landed.title == "Победа"
    assert landed.origin == "Стамбул"
    assert landed.destination == "Москва"
    assert landed.place == "А"
    assert landed.aircraft == "Boeing 737-800"
    assert landed.planned_at == datetime(2026, 12, 16, 0, 25, tzinfo=MSK)
    assert landed.actual_at == datetime(2026, 12, 15, 23, 59, tzinfo=MSK)
    assert landed.status is StatusCode.LANDED
    assert landed.status_label == "Прилетел в 23:59"
    assert landed.status_raw == "Прилетел в 23:59"
    assert landed.details["baggage_belt"] == "А12"
    assert landed.details["airport_code"] == "IST"
    assert landed.details["flight_type"] == "Международный"
    assert landed.details["codeshare_flights"] == ["СУ 6005"]
    assert landed.details["detail_url"].endswith("flight.html?id=101")

    scheduled = by_id["102"]
    assert scheduled.status is StatusCode.SCHEDULED
    assert scheduled.status_label == "Ожидается"
    assert scheduled.origin == "Санкт-Петербург"
    assert scheduled.details["flight_type"] == "Внутренний"
    assert scheduled.actual_at == datetime(2026, 12, 16, 10, 40, tzinfo=MSK)

    delayed = by_id["103"]
    assert delayed.status is StatusCode.DELAYED
    assert delayed.status_label == "Задержан до 10:20"
    assert delayed.actual_at == datetime(2026, 12, 16, 10, 20, tzinfo=MSK)
    assert delayed.details["delayed"] is True

    expected_early = by_id["104"]
    assert expected_early.status is StatusCode.SCHEDULED
    assert expected_early.status_label == "Ожидается в 12:14"
    assert expected_early.actual_at == datetime(2026, 12, 16, 12, 14, tzinfo=MSK)

    expected_delayed = by_id["105"]
    assert expected_delayed.status is StatusCode.DELAYED
    assert expected_delayed.status_label == "Ожидается в 13:30"

    cancelled = by_id["106"]
    assert cancelled.status is StatusCode.CANCELLED
    assert cancelled.status_label == "Отменён"
    assert cancelled.actual_at is None

    combined_parent = by_id["107"]
    assert combined_parent.code == "A4 7008 B"
    assert combined_parent.details["codeshare_flights"] == ["A4 7008"]
    assert "108" not in by_id

    empty_status = by_id["109"]
    assert empty_status.status is StatusCode.SCHEDULED
    assert empty_status.status_label == "Ожидается"

    assert len(requests) == 1
    params = requests[0].url.params
    assert params["lang"] == "ru"
    assert params["bound"] == "arrival"
    assert params["limit"] == "0"
    assert params["from"] == "2026-12-15 00:00:00"
    assert params["to"] == "2026-12-17 23:59:59"
    assert requests[0].url.path == "/rest/flights/online"


def test_parses_departure_statuses():
    flights = [
        _flight(
            201,
            0,
            flt_number="РГ 193",
            airline_name="РусЛайн",
            city="Тамбов",
            iata="TBW",
            st="2026-12-16 08:05:00",
            et="2026-12-16 10:05:00",
            status="Идёт регистрация",
            delayed=True,
            category="РОС",
            gates=["10A"],
            checkins=["103"],
            checkins_sst="2026-12-16 05:05:00",
            checkins_set="2026-12-16 07:35:00",
            gates_st="2026-12-16 07:50:00",
            gates_et="2026-12-16 09:50:00",
        ),
        _flight(
            202,
            0,
            st="2026-12-16 19:00:00",
            status="Регистрация с 16:00",
            category="РОС",
        ),
        _flight(
            203,
            0,
            st="2026-12-16 12:00:00",
            status="Посадка с 08:46",
            gates=["14A"],
            category="РОС",
        ),
        _flight(
            204,
            0,
            flt_number="FZ 970",
            airline_name="Flydubai",
            city="Дубай",
            iata="DXB",
            st="2026-12-16 07:50:00",
            status="Посадка закончена",
            gates=["30"],
            codeshare=["EK 2145"],
        ),
        _flight(
            205,
            0,
            st="2026-12-16 08:30:00",
            status="Идёт посадка",
            gates=["12"],
            category="РОС",
        ),
        _flight(
            206,
            0,
            st="2026-12-16 08:00:00",
            et="2026-12-16 08:50:00",
            status="Задержан до 08:50. Посадка закончена",
            delayed=True,
            gates=["08"],
            category="РОС",
        ),
        _flight(
            207,
            0,
            flt_number="ГЗП 293",
            airline_name="Газпром авиа",
            city="Талакан",
            iata="TLK",
            st="2026-12-16 01:55:00",
            et="2026-12-16 02:15:00",
            at="2026-12-16 02:26:00",
            status="Вылетел в 02:26",
            delayed=True,
            category="РОС",
        ),
        _flight(
            208,
            0,
            flt_number="ДР 1435",
            city="Уфа",
            iata="UFA",
            st="2026-12-16 00:15:00",
            et="2026-12-16 01:15:00",
            at="2026-12-16 01:28:00",
            status="Совершил посадку",
            delayed=True,
            gates=["08"],
            category="РОС",
        ),
        _flight(
            209,
            0,
            flt_number="ЮТ 559",
            airline_name="Utair",
            city="Махачкала",
            iata="MCX",
            st="2026-12-16 02:00:00",
            et="2026-12-16 06:00:00",
            status="Отменён",
            delayed=True,
            cancelled=True,
            category="РОС",
        ),
        _flight(
            210,
            0,
            st="2026-12-16 15:00:00",
            status="",
            category="РОС",
        ),
        # Рейс прилёта не должен попасть в вылеты.
        _flight(211, 1, st="2026-12-16 16:00:00", status=""),
    ]
    handler, requests = _make_handler({"departure": flights})
    provider = _make_provider(handler)

    drafts = asyncio.run(provider.fetch(ProviderFeed("departure", Direction.DEPARTURE)))
    asyncio.run(provider.aclose())

    by_id = {draft.external_id: draft for draft in drafts}
    assert set(by_id) == {str(number) for number in range(201, 211)}

    check_in = by_id["201"]
    assert check_in.code == "РГ 193"
    assert check_in.title == "РусЛайн"
    assert check_in.origin == "Москва"
    assert check_in.destination == "Тамбов"
    assert check_in.place == "А"
    assert check_in.status is StatusCode.CHECK_IN
    assert check_in.status_label == "Идёт регистрация"
    assert check_in.actual_at == datetime(2026, 12, 16, 10, 5, tzinfo=MSK)
    assert check_in.gate == "10A"
    assert check_in.desk == "103"
    assert check_in.details["flight_type"] == "Внутренний"
    assert check_in.details["check_in_starts_at"] == "2026-12-16 05:05:00"
    assert check_in.details["check_in_ends_at"] == "2026-12-16 07:35:00"
    assert check_in.details["boarding_starts_at"] == "2026-12-16 07:50:00"
    assert check_in.details["boarding_ends_at"] == "2026-12-16 09:50:00"
    assert check_in.details["detail_url"].endswith("flight.html?id=201")

    registration = by_id["202"]
    assert registration.status is StatusCode.CHECK_IN
    assert registration.status_label == "Регистрация с 16:00"

    assert by_id["203"].status is StatusCode.CHECK_IN
    assert by_id["203"].status_label == "Посадка с 08:46"
    assert by_id["203"].gate == "14A"

    boarding_closed = by_id["204"]
    assert boarding_closed.status is StatusCode.CHECK_IN_CLOSED
    assert boarding_closed.status_label == "Посадка закончена"
    assert boarding_closed.details["codeshare_flights"] == ["EK 2145"]
    assert boarding_closed.details["flight_type"] == "Международный"

    assert by_id["205"].status is StatusCode.CHECK_IN
    assert by_id["205"].status_label == "Идёт посадка"

    delayed = by_id["206"]
    assert delayed.status is StatusCode.DELAYED
    assert delayed.status_label == "Задержан до 08:50"
    assert delayed.actual_at == datetime(2026, 12, 16, 8, 50, tzinfo=MSK)

    departed = by_id["207"]
    assert departed.status is StatusCode.DEPARTED
    assert departed.status_label == "Вылетел в 02:26"
    assert departed.actual_at == datetime(2026, 12, 16, 2, 26, tzinfo=MSK)

    landed = by_id["208"]
    assert landed.status is StatusCode.DEPARTED
    assert landed.status_label == "Совершил посадку"
    assert landed.actual_at == datetime(2026, 12, 16, 1, 28, tzinfo=MSK)
    assert landed.gate == "08"

    cancelled = by_id["209"]
    assert cancelled.status is StatusCode.CANCELLED
    assert cancelled.status_label == "Отменён"
    assert cancelled.actual_at is None

    assert by_id["210"].status is StatusCode.SCHEDULED
    assert by_id["210"].status_label == "По расписанию"

    assert len(requests) == 1
    params = requests[0].url.params
    assert params["bound"] == "departure"
    assert params["from"] == "2026-12-15 00:00:00"
    assert params["to"] == "2026-12-17 23:59:59"


def test_solves_js_challenge_and_retries():
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if len(requests) == 1:
            return httpx.Response(
                200,
                headers={
                    "content-type": "text/html; charset=utf-8",
                    "set-cookie": "__js_p_=345,1800,0,0,0; Path=/",
                },
                text=(
                    "<html><body><div class='gorizontal-vertikal'></div>"
                    "<script>function get_jhash(b) { return 0; }</script></body></html>"
                ),
            )
        return httpx.Response(
            200,
            json=_api_payload(
                [_flight(1, 1, st="2026-12-16 10:00:00", status=None, category="РОС")]
            ),
        )

    provider = _make_provider(handler)
    drafts = asyncio.run(provider.fetch(ProviderFeed("arrival", Direction.ARRIVAL)))
    asyncio.run(provider.aclose())

    assert [draft.external_id for draft in drafts] == ["1"]
    assert len(requests) == 2
    cookie = requests[1].headers.get("cookie", "")
    assert "__js_p_=345" in cookie
    assert "__jhash_=89" in cookie
    assert "__jua_=Mozilla%2F5.0" in cookie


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


def test_invalid_encrypted_payload_raises_data_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"success": True, "message": 1, "object": "%%%"})

    provider = _make_provider(handler)
    with pytest.raises(SourceDataError):
        asyncio.run(provider.fetch(ProviderFeed("arrival", Direction.ARRIVAL)))
    asyncio.run(provider.aclose())


def test_failed_api_response_raises_data_error():
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json={"success": False, "message": "error"})

    provider = _make_provider(handler)
    with pytest.raises(SourceDataError):
        asyncio.run(provider.fetch(ProviderFeed("arrival", Direction.ARRIVAL)))
    asyncio.run(provider.aclose())
    assert len(calls) == 1


def test_invalid_flight_record_raises_data_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=_api_payload([_flight(1, 1, st="", status="")]),
        )

    provider = _make_provider(handler)
    with pytest.raises(SourceDataError):
        asyncio.run(provider.fetch(ProviderFeed("arrival", Direction.ARRIVAL)))
    asyncio.run(provider.aclose())
