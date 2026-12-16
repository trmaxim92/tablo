from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.domain.models import Direction, StatusCode
from app.providers.base import ProviderFeed, SourceDataError, SourceUnavailableError
from app.providers.ufa import UfaAirportProvider

YEKT = ZoneInfo("Asia/Yekaterinburg")


def _card(
    slug: str,
    *,
    current: str,
    old: str | None = None,
    city: str = "ДУБАЙ",
    code: str = "DXB",
    number: str = "FV 5975",
    company: str = "Россия",
    terminal: str = "Терминал 2",
    landing: str = "-",
    status: str = "Ожидается",
    aircraft: str = "B-737-800",
    duration: str = "5:41",
    registration: str | None = None,
    codeshare: list[str] | None = None,
) -> str:
    old_html = (
        f'<time class="b-scoreboard-card__date-old">{old}</time>' if old else ""
    )
    registration_html = (
        f'<div class="b-scoreboard-card__registration">{registration}</div>'
        if registration
        else ""
    )
    footer_html = ""
    if codeshare:
        items = "".join(
            f'<span class="b-scoreboard-card__footer-item">{item}</span>'
            for item in codeshare
        )
        footer_html = (
            '<div class="b-scoreboard-card__footer">'
            '<span class="b-scoreboard-card__footer-title">Рейс совмещен :</span>'
            f"{items}</div>"
        )
    return (
        f'<a class="b-scoreboard-card" href="/scoreboard/flight/{slug}/" target="_blank">'
        '<div class="b-scoreboard-card__inner">'
        '<div class="b-scoreboard-card__main row align-items-center">'
        '<div class="b-scoreboard-card__td b-scoreboard-card__date">'
        f'<time class="b-scoreboard-card__date-current">{current}</time>'
        f"{old_html}"
        "</div>"
        '<div class="b-scoreboard-card__td b-scoreboard-card__td_city">'
        f'<div class="b-scoreboard-card__title">{city}</div>'
        f'<span class="b-scoreboard-card__label">{code}</span>'
        "</div>"
        '<div class="b-scoreboard-card__td b-scoreboard-card__td_number">'
        '<span class="b-scoreboard-card__name d-xl-none">Номер рейса</span>'
        f'<span class="b-scoreboard-card__info"><strong>{number}</strong></span>'
        "</div>"
        '<div class="b-scoreboard-card__td b-scoreboard-card__td_company">'
        '<span class="b-scoreboard-card__name d-xl-none">Авиакомпания</span>'
        f'<span class="b-scoreboard-card__info"><strong>{company}</strong></span>'
        "</div>"
        '<div class="b-scoreboard-card__td b-scoreboard-card__td_terminal">'
        '<span class="b-scoreboard-card__name d-xl-none">Терминал</span>'
        f'<span class="b-scoreboard-card__info"><strong>{terminal}</strong></span>'
        "</div>"
        '<div class="b-scoreboard-card__td b-scoreboard-card__td_landing">'
        '<span class="b-scoreboard-card__name d-xl-none">Выход</span>'
        f'<span class="b-scoreboard-card__info"><strong>{landing}</strong></span>'
        "</div>"
        '<div class="b-scoreboard-card__td b-scoreboard-card__td_status">'
        '<span class="b-scoreboard-card__name d-xl-none">Статус</span>'
        '<span class="b-scoreboard-card__info">'
        f"<strong>{status}</strong>{registration_html}"
        "</span>"
        "</div>"
        '<div class="b-scoreboard-card__td b-scoreboard-card__td_flight">'
        '<span class="b-scoreboard-card__name d-xl-none">Тип судна</span>'
        f'<span class="b-scoreboard-card__info">{aircraft}</span>'
        "</div>"
        '<div class="b-scoreboard-card__td b-scoreboard-card__td_duration">'
        '<span class="b-scoreboard-card__name d-xl-none">Время в пути</span>'
        f'<span class="b-scoreboard-card__info">{duration}</span>'
        "</div>"
        "</div>"
        f"{footer_html}"
        "</div>"
        "</a>"
    )


def _page(cards: list[str]) -> str:
    caption = (
        '<div class="b-scoreboard-card b-scoreboard-card--caption">'
        '<div class="b-scoreboard-card__inner">'
        '<div class="b-scoreboard-card__td b-scoreboard-card__date">'
        '<time class="b-scoreboard-card__date-current">Вылет</time>'
        "</div></div></div>"
    )
    return (
        '<div class="b-scoreboard"><div class="js-flights-container">'
        + caption
        + "".join(cards)
        + "</div></div>"
    )


def _make_provider(handler, *, today_value: date = date(2026, 12, 16)):
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return UfaAirportProvider(client=client, retry_delay=0.0, today=lambda: today_value)


def _make_handler(pages: dict[tuple[str, str], str]):
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        path = request.url.path
        direction = "arr" if path.startswith("/scoreboard/arrival") else "dep"
        day = request.url.params.get("filter_date", "")
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text=pages.get((direction, day), _page([])),
        )

    return handler, requests


def test_fetches_and_parses_arrivals():
    pages = {
        ("arr", "15.12.2026"): _page(
            [
                _card(
                    "arr1",
                    current="00:00",
                    old="00:05",
                    number="FZ 985",
                    company="Fly Dubai",
                    city="ДУБАЙ",
                    code="DXB",
                    terminal="Терминал 2",
                    status="Прилетел",
                    duration="5:42",
                ),
                _card(
                    "arr2",
                    current="11:30",
                    old="11:45",
                    number="SU 1236",
                    company="Аэрофлот",
                    city="МОСКВА",
                    code="SVO",
                    terminal="Терминал 1",
                    status="В пути",
                    aircraft="A-320",
                    duration="1:44",
                ),
            ]
        ),
        ("arr", "16.12.2026"): _page(
            [
                _card(
                    "arr3",
                    current="15:00",
                    old="13:20",
                    number="A4 6021",
                    company="Азимут",
                    city="МИНЕРАЛЬНЫЕ ВОДЫ",
                    code="MRV",
                    terminal="Терминал 1",
                    status="Задержка",
                    duration="2:21",
                ),
                _card(
                    "arr4",
                    current="18:30",
                    number="SU 1260",
                    company="Аэрофлот",
                    city="МОСКВА",
                    code="SVO",
                    terminal="Терминал 1",
                    status="Ожидается",
                    aircraft="A-320",
                    duration="1:46",
                ),
                _card(
                    "arr5",
                    current="19:00",
                    number="B2 981",
                    company="Белавиа",
                    city="МИНСК",
                    code="MSQ",
                    terminal="Терминал 2",
                    status="Отменен",
                ),
                _card(
                    "arr6",
                    current="20:00",
                    old="20:30",
                    number="FV 6225",
                    company="Россия",
                    city="САНКТ-ПЕТЕРБУРГ",
                    code="LED",
                    terminal="Терминал 1",
                    status="Прилетел",
                    aircraft="Сухой Суперджет",
                    duration="2:05",
                    codeshare=["SU 6225", "В2 2126"],
                ),
                _card(
                    "arr7",
                    current="23:55",
                    old="00:05",
                    number="UT 103",
                    company="Utair",
                    city="СУРГУТ",
                    code="SGC",
                    terminal="Терминал 1",
                    status="Прилетел",
                ),
            ]
        ),
        ("arr", "17.12.2026"): _page(
            [
                _card(
                    "arr8",
                    current="00:25",
                    number="UT 422",
                    company="Utair",
                    city="ТАЛАКАН",
                    code="TLK",
                    terminal="Терминал 1",
                    status="Ожидается",
                    aircraft="B-737-800",
                    duration="4:30",
                )
            ]
        ),
    }
    handler, requests = _make_handler(pages)
    provider = _make_provider(handler)

    drafts = asyncio.run(provider.fetch(ProviderFeed("arrival", Direction.ARRIVAL)))
    asyncio.run(provider.aclose())

    by_id = {draft.external_id: draft for draft in drafts}
    assert set(by_id) == {f"arr{number}" for number in range(1, 9)}

    landed = by_id["arr1"]
    assert landed.code == "FZ 985"
    assert landed.title == "Fly Dubai"
    assert landed.origin == "ДУБАЙ"
    assert landed.destination == "Уфа"
    assert landed.place == "Терминал 2"
    assert landed.aircraft == "B-737-800"
    assert landed.gate is None
    assert landed.planned_at == datetime(2026, 12, 15, 0, 5, tzinfo=YEKT)
    assert landed.actual_at == datetime(2026, 12, 15, 0, 0, tzinfo=YEKT)
    assert landed.planned_at.utcoffset() == timedelta(hours=5)
    assert landed.status is StatusCode.LANDED
    assert landed.status_label == "Прилетел"
    assert landed.status_raw == "Прилетел"
    assert landed.details["airport_code"] == "DXB"
    assert landed.details["way_time"] == "5:42"
    assert landed.details["source"] == "ufa-scoreboard"
    assert landed.details["detail_url"] == "https://airportufa.ru/scoreboard/flight/arr1/"

    in_flight = by_id["arr2"]
    assert in_flight.status is StatusCode.SCHEDULED
    assert in_flight.status_label == "В пути"
    assert in_flight.actual_at == datetime(2026, 12, 15, 11, 30, tzinfo=YEKT)

    delayed = by_id["arr3"]
    assert delayed.status is StatusCode.DELAYED
    assert delayed.status_label == "Задержан до 15:00"
    assert delayed.planned_at == datetime(2026, 12, 16, 13, 20, tzinfo=YEKT)
    assert delayed.actual_at == datetime(2026, 12, 16, 15, 0, tzinfo=YEKT)

    expected = by_id["arr4"]
    assert expected.status is StatusCode.SCHEDULED
    assert expected.status_label == "Ожидается"
    assert expected.planned_at == datetime(2026, 12, 16, 18, 30, tzinfo=YEKT)
    assert expected.actual_at == datetime(2026, 12, 16, 18, 30, tzinfo=YEKT)

    cancelled = by_id["arr5"]
    assert cancelled.status is StatusCode.CANCELLED
    assert cancelled.status_label == "Отменён"
    assert cancelled.actual_at is None

    with_codeshare = by_id["arr6"]
    assert with_codeshare.status is StatusCode.LANDED
    assert with_codeshare.aircraft == "Сухой Суперджет"
    assert with_codeshare.details["codeshare_flights"] == ["SU 6225", "В2 2126"]

    early_previous_day = by_id["arr7"]
    assert early_previous_day.planned_at == datetime(2026, 12, 16, 0, 5, tzinfo=YEKT)
    assert early_previous_day.actual_at == datetime(2026, 12, 15, 23, 55, tzinfo=YEKT)

    tomorrow_row = by_id["arr8"]
    assert tomorrow_row.planned_at == datetime(2026, 12, 17, 0, 25, tzinfo=YEKT)
    assert tomorrow_row.destination == "Уфа"
    assert tomorrow_row.origin == "ТАЛАКАН"

    assert len(requests) == 3
    assert all(r.url.path == "/scoreboard/arrival/" for r in requests)
    assert [r.url.params.get("filter_date") for r in requests] == [
        "15.12.2026",
        "16.12.2026",
        "17.12.2026",
    ]


def test_parses_departure_statuses():
    pages = {
        ("dep", "15.12.2026"): _page(
            [
                _card(
                    "dep1",
                    current="11:44",
                    old="11:30",
                    number="HY 9658",
                    company="Uzbekistan Airways",
                    city="ТАШКЕНТ",
                    code="TAS",
                    terminal="Терминал 2",
                    landing="15",
                    status="Вылетел",
                    duration="2:32",
                ),
                _card(
                    "dep2",
                    current="00:30",
                    old="23:50",
                    number="FV 5975",
                    company="Россия",
                    city="ШАРМ-ЭЛЬ-ШЕЙХ",
                    code="SSH",
                    terminal="Терминал 2",
                    landing="-",
                    status="Задержка",
                ),
            ]
        ),
        ("dep", "16.12.2026"): _page(
            [
                _card(
                    "dep3",
                    current="11:50",
                    old="07:15",
                    number="5N 592",
                    company="Smartavia",
                    city="САНКТ-ПЕТЕРБУРГ",
                    code="LED",
                    terminal="Терминал 1",
                    landing="1",
                    status="Идет регистрация",
                    registration="Стойка 5",
                    duration="2:22",
                ),
                _card(
                    "dep4",
                    current="12:45",
                    number="FV 6229",
                    company="Россия",
                    city="МОСКВА",
                    code="SVO",
                    terminal="Терминал 1",
                    landing="-",
                    status="Идет регистрация",
                    registration="Стойки 6,7",
                ),
                _card(
                    "dep5",
                    current="16:00",
                    old="14:15",
                    number="WZ 5030",
                    company="RED WINGS",
                    city="ЕКАТЕРИНБУРГ",
                    code="SVX",
                    terminal="Терминал 1",
                    landing="2",
                    status="Задержка",
                ),
                _card(
                    "dep6",
                    current="18:00",
                    number="SU 1225",
                    company="Аэрофлот",
                    city="МОСКВА",
                    code="SVO",
                    terminal="Терминал 1",
                    landing="-",
                    status="Ожидается",
                ),
                _card(
                    "dep7",
                    current="19:00",
                    number="S7 7054",
                    company="S7 Airlines",
                    city="НОВОСИБИРСК",
                    code="OVB",
                    terminal="Терминал 1",
                    landing="-",
                    status="Отменен",
                ),
                _card(
                    "dep8",
                    current="20:00",
                    number="DP 344",
                    company="Победа",
                    city="СОЧИ",
                    code="AER",
                    terminal="Терминал 1",
                    landing="5",
                    status="Посадка закончена",
                ),
                _card(
                    "dep9",
                    current="20:30",
                    number="DP 436",
                    company="Победа",
                    city="МОСКВА",
                    code="VKO",
                    terminal="Терминал 1",
                    landing="1",
                    status="Посадка",
                ),
                _card(
                    "dep10",
                    current="21:00",
                    number="FV 6412",
                    company="Россия",
                    city="САНКТ-ПЕТЕРБУРГ",
                    code="LED",
                    terminal="Терминал 1",
                    landing="8",
                    status="Ожидается",
                    codeshare=["SU 6412"],
                ),
                _card(
                    "dep11",
                    current="22:00",
                    number="FV-5976",
                    company="Россия",
                    city="МОСКВА",
                    code="SVO",
                    terminal="Терминал 1",
                    landing="-",
                    status="Ожидается",
                ),
            ]
        ),
        ("dep", "17.12.2026"): _page(
            [
                _card(
                    "dep12",
                    current="00:25",
                    number="UT 422",
                    company="Utair",
                    city="ТАЛАКАН",
                    code="TLK",
                    terminal="Терминал 1",
                    landing="-",
                    status="Ожидается",
                )
            ]
        ),
    }
    handler, requests = _make_handler(pages)
    provider = _make_provider(handler)

    drafts = asyncio.run(provider.fetch(ProviderFeed("departure", Direction.DEPARTURE)))
    asyncio.run(provider.aclose())

    by_id = {draft.external_id: draft for draft in drafts}
    assert set(by_id) == {f"dep{number}" for number in range(1, 13)}

    departed = by_id["dep1"]
    assert departed.code == "HY 9658"
    assert departed.title == "Uzbekistan Airways"
    assert departed.origin == "Уфа"
    assert departed.destination == "ТАШКЕНТ"
    assert departed.place == "Терминал 2"
    assert departed.gate == "15"
    assert departed.status is StatusCode.DEPARTED
    assert departed.status_label == "Вылетел"
    assert departed.planned_at == datetime(2026, 12, 15, 11, 30, tzinfo=YEKT)
    assert departed.actual_at == datetime(2026, 12, 15, 11, 44, tzinfo=YEKT)
    assert departed.details["airport_code"] == "TAS"
    assert departed.details["gate"] == "15"
    assert departed.details["way_time"] == "2:32"

    overnight = by_id["dep2"]
    assert overnight.planned_at == datetime(2026, 12, 15, 23, 50, tzinfo=YEKT)
    assert overnight.actual_at == datetime(2026, 12, 16, 0, 30, tzinfo=YEKT)
    assert overnight.status is StatusCode.DELAYED
    assert overnight.status_label == "Задержан до 00:30"
    assert overnight.gate is None

    check_in = by_id["dep3"]
    assert check_in.status is StatusCode.CHECK_IN
    assert check_in.status_label == "Идёт регистрация"
    assert check_in.desk == "5"
    assert check_in.gate == "1"
    assert check_in.planned_at == datetime(2026, 12, 16, 7, 15, tzinfo=YEKT)
    assert check_in.actual_at == datetime(2026, 12, 16, 11, 50, tzinfo=YEKT)
    assert check_in.details["detail_url"] == "https://airportufa.ru/scoreboard/flight/dep3/"

    check_in_desks = by_id["dep4"]
    assert check_in_desks.status is StatusCode.CHECK_IN
    assert check_in_desks.desk == "6, 7"
    assert check_in_desks.gate is None

    delayed = by_id["dep5"]
    assert delayed.status is StatusCode.DELAYED
    assert delayed.status_label == "Задержан до 16:00"
    assert delayed.planned_at == datetime(2026, 12, 16, 14, 15, tzinfo=YEKT)
    assert delayed.actual_at == datetime(2026, 12, 16, 16, 0, tzinfo=YEKT)

    assert by_id["dep6"].status is StatusCode.SCHEDULED
    assert by_id["dep6"].status_label == "Ожидается"

    cancelled = by_id["dep7"]
    assert cancelled.status is StatusCode.CANCELLED
    assert cancelled.actual_at is None

    boarding_closed = by_id["dep8"]
    assert boarding_closed.status is StatusCode.CHECK_IN_CLOSED
    assert boarding_closed.status_label == "Посадка закончена"

    boarding = by_id["dep9"]
    assert boarding.status is StatusCode.CHECK_IN
    assert boarding.status_label == "Посадка"

    with_codeshare = by_id["dep10"]
    assert with_codeshare.details["codeshare_flights"] == ["SU 6412"]

    hyphen_number = by_id["dep11"]
    assert hyphen_number.code == "FV 5976"
    assert hyphen_number.details["flight_number_original"] == "FV-5976"

    tomorrow_row = by_id["dep12"]
    assert tomorrow_row.planned_at == datetime(2026, 12, 17, 0, 25, tzinfo=YEKT)

    assert len(requests) == 3
    assert all(r.url.path == "/scoreboard/" for r in requests)
    assert [r.url.params.get("filter_date") for r in requests] == [
        "15.12.2026",
        "16.12.2026",
        "17.12.2026",
    ]


def test_empty_board_returns_no_flights():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text=_page([]),
        )

    provider = _make_provider(handler)
    drafts = asyncio.run(provider.fetch(ProviderFeed("arrival", Direction.ARRIVAL)))
    asyncio.run(provider.aclose())
    assert drafts == []


def test_missing_board_raises_data_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text="<html><body>no board</body></html>",
        )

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
