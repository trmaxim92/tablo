from __future__ import annotations

import asyncio
import urllib.parse
from datetime import date, datetime
from zoneinfo import ZoneInfo

import httpx
import pytest

import app.providers.mordovia as mordovia_module
from app.domain.models import Direction, StatusCode
from app.providers.base import ProviderFeed, SourceDataError, SourceUnavailableError
from app.providers.mordovia import SaranskAirportProvider

MSK = ZoneInfo("Europe/Moscow")


def _fields_html(fields: dict[str, str]) -> str:
    items = "".join(
        '<li><span class="fi-info__name">'
        f"{name}:"
        '</span><span class="fi-info__value">'
        f"{value}"
        "</span></li>"
        for name, value in fields.items()
    )
    return f'<ul class="fi-info">{items}</ul>'


def _article(
    number: str,
    *,
    destination: str = "Москва / Шереметьево",
    planned: str = "22:00",
    estimated: str = "22:00",
    status: str = "По расписанию",
    route: str | None = None,
    terminal: str = "А",
    fields: dict[str, str] | None = None,
) -> str:
    title = route or f"Саранск → {destination}"
    all_fields = {
        "Номер рейса": number,
        "По расписанию": planned,
        "Расчетное время": estimated,
        "Терминал": terminal,
        "Авиакомпания": "Аэрофлот",
        "Тип ВС": "Superjet",
    }
    if fields:
        all_fields.update(fields)
    return (
        '<article class="flight-item">'
        '<div class="fi-header cf">'
        '<span class="tth-flight">'
        f'<span class="m-hide"></span> {number} </span>'
        f'<span class="tth-destination">{destination}</span>'
        f'<span class="tth-time">{planned.split(",")[0]}</span>'
        f'<span class="tth-time-count">{estimated.split(",")[0]}</span>'
        f'<span class="tth-terminal">{terminal}</span>'
        f'<span class="tth-status ih-status-boarded">{status}</span>'
        "</div>"
        '<div class="fi-body cf">'
        f'<div class="fi-title">{title}</div>'
        f"{_fields_html(all_fields)}"
        "</div>"
        "</article>"
    )


def _payload(departures: list[str] | None = None, arrivals: list[str] | None = None) -> dict:
    return {
        "DEPARTURES": "".join(departures or []),
        "ARRIVALS": "".join(arrivals or []),
    }


def _make_provider(handler, *, today_value: date = date(2026, 12, 19)):
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return SaranskAirportProvider(client=client, retry_delay=0.0, today=lambda: today_value)


def _make_handler(pages: dict[str, dict]):
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.method == "GET" and request.url.path == "/":
            return httpx.Response(200, text="<html><body>ok</body></html>")
        if request.method == "POST" and request.url.path == "/ajax/ttable.php":
            form = urllib.parse.parse_qs(request.content.decode("utf-8"))
            day = form.get("day", [""])[0]
            return httpx.Response(200, json=pages.get(day, _payload()))
        return httpx.Response(404)

    return handler, requests


def test_fetches_and_parses_arrivals():
    pages = {
        "yesterday": _payload(
            arrivals=[
                _article(
                    "RT 649",
                    destination="Казань",
                    planned="19:55, 18.12",
                    estimated="20:20, 18.12",
                    status="Рейс прибыл",
                    route="Казань → Саранск",
                    fields={
                        "Авиакомпания": "АО ЮВТ Аэро",
                        "Тип ВС": "Bombardier",
                        "Лента выдачи багажа": "1",
                    },
                )
            ]
        ),
        "today": _payload(
            arrivals=[
                _article(
                    "SU 6827",
                    destination="Москва / Шереметьево",
                    planned="21:10",
                    estimated="21:41, 19.12",
                    status="Расчетное",
                    route="Москва / Шереметьево → Саранск",
                    fields={
                        "Авиакомпания": "Аэрофлот",
                        "Тип ВС": "Superjet",
                        "Лента выдачи багажа": "1",
                    },
                ),
                _article(
                    "RT 649",
                    destination="Казань",
                    planned="22:50",
                    estimated="22:50",
                    status="По расписанию",
                    route="Казань → Саранск",
                    fields={
                        "Авиакомпания": "АО ЮВТ Аэро",
                        "Тип ВС": "Bombardier",
                    },
                ),
                _article(
                    "EO 999",
                    destination="Москва / Шереметьево",
                    planned="23:30",
                    estimated="23:30",
                    status="Отменён",
                    route="Москва / Шереметьево → Саранск",
                ),
            ]
        ),
        "tomorrow": _payload(
            arrivals=[
                _article(
                    "SU 6827",
                    planned="00:30, 21.12",
                    estimated="00:45, 21.12",
                    status="По расписанию",
                    route="Москва / Шереметьево → Саранск",
                )
            ]
        ),
    }
    handler, requests = _make_handler(pages)
    provider = _make_provider(handler)

    drafts = asyncio.run(provider.fetch(ProviderFeed("arrival", Direction.ARRIVAL)))
    asyncio.run(provider.aclose())

    by_id = {draft.external_id: draft for draft in drafts}
    assert len(by_id) == 5

    delayed = by_id["su6827-20261219-2110"]
    assert delayed.code == "SU 6827"
    assert delayed.title == "Аэрофлот"
    assert delayed.origin == "Москва / Шереметьево"
    assert delayed.destination == "Саранск"
    assert delayed.place == "А"
    assert delayed.aircraft == "Superjet"
    assert delayed.planned_at == datetime(2026, 12, 19, 21, 10, tzinfo=MSK)
    assert delayed.actual_at == datetime(2026, 12, 19, 21, 41, tzinfo=MSK)
    assert delayed.status is StatusCode.DELAYED
    assert delayed.status_label == "Задержан до 21:41"
    assert delayed.status_raw == "Расчетное"
    assert delayed.details["baggage_belt"] == "1"
    assert delayed.details["source"] == "mordovia-board"
    assert delayed.details["detail_url"] == (
        "https://aviamordovia.ru/passengers/information/timetable/"
    )

    scheduled = by_id["rt649-20261219-2250"]
    assert scheduled.title == "АО ЮВТ Аэро"
    assert scheduled.status is StatusCode.SCHEDULED
    assert scheduled.status_label == "По расписанию"
    assert scheduled.planned_at == datetime(2026, 12, 19, 22, 50, tzinfo=MSK)
    assert scheduled.actual_at == datetime(2026, 12, 19, 22, 50, tzinfo=MSK)
    assert scheduled.details["baggage_belt"] is None

    cancelled = by_id["eo999-20261219-2330"]
    assert cancelled.status is StatusCode.CANCELLED
    assert cancelled.status_label == "Отменён"
    assert cancelled.actual_at is None

    landed = by_id["rt649-20261218-1955"]
    assert landed.status is StatusCode.LANDED
    assert landed.status_label == "Рейс прибыл"
    assert landed.planned_at == datetime(2026, 12, 18, 19, 55, tzinfo=MSK)
    assert landed.actual_at == datetime(2026, 12, 18, 20, 20, tzinfo=MSK)
    assert landed.aircraft == "Bombardier"

    overnight = by_id["su6827-20261221-0030"]
    assert overnight.planned_at == datetime(2026, 12, 21, 0, 30, tzinfo=MSK)
    assert overnight.actual_at == datetime(2026, 12, 21, 0, 45, tzinfo=MSK)

    assert requests[0].method == "GET"
    posts = [r for r in requests if r.method == "POST"]
    assert len(posts) == 3
    assert all(r.url.path == "/ajax/ttable.php" for r in posts)
    days = []
    for post in posts:
        form = urllib.parse.parse_qs(post.content.decode("utf-8"))
        assert form["template"] == ["ajax"]
        assert form["items_count"] == ["0"]
        days.append(form["day"][0])
    assert days == ["yesterday", "today", "tomorrow"]


def test_parses_departure_statuses():
    pages = {
        "today": _payload(
            departures=[
                _article(
                    "SU 6828",
                    destination="Москва / Шереметьево",
                    planned="22:00, 19.12",
                    estimated="22:00, 19.12",
                    status="Регистрация",
                    route="Саранск → Москва / Шереметьево",
                    fields={
                        "Номер рейса": "SU 6828",
                        "По расписанию": "22:00, 19.12",
                        "Расчетное время": "22:00, 19.12",
                        "Терминал": "А",
                        "Авиакомпания": "Аэрофлот",
                        "Тип ВС": "Superjet",
                        "Стойка регистрации": "2, 1",
                        "Начало регистрации": "20:00, 19.12",
                        "Посадка на борт": "21:20, 19.12",
                        "Сектор выхода на посадку": "1",
                    },
                ),
                _article(
                    "RT 650",
                    destination="Казань",
                    planned="20:45, 18.12",
                    estimated="21:07, 18.12",
                    status="Вылетел",
                    route="Саранск → Казань",
                    fields={
                        "Авиакомпания": "АО ЮВТ Аэро",
                        "Тип ВС": "Bombardier",
                        "Стойка регистрации": "5",
                        "Сектор выхода на посадку": "2",
                    },
                ),
                _article(
                    "FV 6900",
                    planned="23:00",
                    estimated="23:00",
                    status="Посадка окончена",
                    route="Саранск → Москва / Шереметьево",
                ),
                _article(
                    "FV 6901",
                    planned="23:10",
                    estimated="23:10",
                    status="Посадка",
                    route="Саранск → Москва / Шереметьево",
                ),
                _article(
                    "FV 6902",
                    planned="23:20",
                    estimated="23:20",
                    status="Отменён",
                    route="Саранск → Москва / Шереметьево",
                ),
            ]
        )
    }
    handler, requests = _make_handler(pages)
    provider = _make_provider(handler)

    drafts = asyncio.run(provider.fetch(ProviderFeed("departure", Direction.DEPARTURE)))
    asyncio.run(provider.aclose())

    by_id = {draft.external_id: draft for draft in drafts}

    check_in = by_id["su6828-20261219-2200"]
    assert check_in.origin == "Саранск"
    assert check_in.destination == "Москва / Шереметьево"
    assert check_in.place == "А"
    assert check_in.desk == "2, 1"
    assert check_in.gate == "1"
    assert check_in.status is StatusCode.CHECK_IN
    assert check_in.status_label == "Регистрация"
    assert check_in.details["check_in_starts_at"] == "20:00, 19.12"
    assert check_in.details["boarding_starts_at"] == "21:20, 19.12"
    assert check_in.details["gate"] == "1"
    assert check_in.details["baggage_belt"] is None

    departed = by_id["rt650-20261218-2045"]
    assert departed.title == "АО ЮВТ Аэро"
    assert departed.status is StatusCode.DEPARTED
    assert departed.status_label == "Вылетел"
    assert departed.planned_at == datetime(2026, 12, 18, 20, 45, tzinfo=MSK)
    assert departed.actual_at == datetime(2026, 12, 18, 21, 7, tzinfo=MSK)
    assert departed.desk == "5"
    assert departed.gate == "2"

    closed = by_id["fv6900-20261219-2300"]
    assert closed.status is StatusCode.CHECK_IN_CLOSED
    assert closed.status_label == "Посадка окончена"

    boarding = by_id["fv6901-20261219-2310"]
    assert boarding.status is StatusCode.CHECK_IN
    assert boarding.status_label == "Посадка"

    cancelled = by_id["fv6902-20261219-2320"]
    assert cancelled.status is StatusCode.CANCELLED
    assert cancelled.actual_at is None

    posts = [r for r in requests if r.method == "POST"]
    assert [urllib.parse.parse_qs(r.content.decode())["day"][0] for r in posts] == [
        "yesterday",
        "today",
        "tomorrow",
    ]


def test_empty_board_returns_no_flights():
    handler, requests = _make_handler({})
    provider = _make_provider(handler)
    drafts = asyncio.run(provider.fetch(ProviderFeed("arrival", Direction.ARRIVAL)))
    asyncio.run(provider.aclose())
    assert drafts == []
    assert len(requests) == 4


def test_invalid_json_raises_data_error():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, text="<html><body>ok</body></html>")
        return httpx.Response(200, text="not json")

    provider = _make_provider(handler)
    with pytest.raises(SourceDataError):
        asyncio.run(provider.fetch(ProviderFeed("arrival", Direction.ARRIVAL)))
    asyncio.run(provider.aclose())


def test_http_errors_are_retried_then_raise():
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.method == "GET":
            return httpx.Response(200, text="<html><body>ok</body></html>")
        return httpx.Response(503, text="unavailable")

    provider = _make_provider(handler)
    with pytest.raises(SourceUnavailableError):
        asyncio.run(provider.fetch(ProviderFeed("departure", Direction.DEPARTURE)))
    asyncio.run(provider.aclose())
    posts = [call for call in calls if call.method == "POST"]
    assert len(posts) == 3


def test_solves_js_challenge_on_session(monkeypatch):
    monkeypatch.setattr(mordovia_module, "_get_jhash", lambda code: 123)
    challenge_html = (
        '<html><head><style>.gorizontal-vertikal{}</style></head>'
        "<body><script>var x='__js_p_';</script></body></html>"
    )
    solved_headers: list[str] = []
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/":
            cookie = request.headers.get("cookie", "")
            if "__jhash_" not in cookie:
                return httpx.Response(
                    200,
                    text=challenge_html,
                    headers={"set-cookie": "__js_p_=402,1800,0,0,0; Path=/"},
                )
            solved_headers.append(cookie)
            return httpx.Response(200, text="<html><body>ok</body></html>")
        if request.url.path == "/ajax/ttable.php":
            return httpx.Response(200, json=_payload())
        return httpx.Response(404)

    provider = _make_provider(handler)
    drafts = asyncio.run(provider.fetch(ProviderFeed("arrival", Direction.ARRIVAL)))
    asyncio.run(provider.aclose())
    assert drafts == []
    assert len(solved_headers) == 1
    cookie = solved_headers[0]
    assert "__js_p_=402,1800,0,0,0" in cookie
    assert "__jhash_=123" in cookie
    assert "__jua_=" in cookie
    assert [r.method for r in requests[:3]] == ["GET", "GET", "POST"]


def test_jhash_matches_site_algorithm():
    assert mordovia_module._get_jhash(402) == 1109
