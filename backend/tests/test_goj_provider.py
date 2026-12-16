from __future__ import annotations

import asyncio
from datetime import date, datetime
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.domain.models import Direction, StatusCode
from app.providers.base import ProviderFeed, SourceDataError, SourceUnavailableError
from app.providers.goj import NizhnyNovgorodProvider

MSK = ZoneInfo("Europe/Moscow")


def _row(
    slug: str,
    *,
    planned: str,
    actual: str | None = None,
    date_text: str = "16.12",
    actual_date: str | None = None,
    flight: str = "FV-6226",
    airline: str | None = "Россия",
    airline_title: str = "",
    city: str = "Москва",
    code: str = "SVO",
    status: str = "Ожидается",
    note: str = "",
) -> str:
    airline_parts: list[str] = []
    if airline is not None:
        airline_parts.append(
            f'<div class="table-aircompany-logo-alt">{airline}</div>'
        )
    if airline_title:
        airline_parts.append(
            f'<div class="table-aircompany-logo" title="{airline_title}"></div>'
        )
    actual_cell = ""
    if actual is not None:
        actual_cell = (
            f'<span class="board__text">{actual}</span>'
            f'<span class="board__text-extra">{actual_date or date_text}</span>'
        )
    return (
        f'<a href="/board/{slug}/" class="table-flex__row table-flex__row--link align-center">'
        '<div class="table-flex__td table-flex__td--type1">'
        f'<span class="board__text">{planned}</span>'
        f'<span class="board__text-extra">{date_text}</span>'
        "</div>"
        f'<div class="table-flex__td table-flex__td--type2"><span>{flight}</span></div>'
        f'<div class="table-flex__td table-flex__td--type3">{"".join(airline_parts)}</div>'
        '<div class="table-flex__td table-flex__td--type4">'
        '<span class="table-flex__no-wrap">'
        f'<span class="board__text">{city}</span>'
        f'<span class="board__text-extra">{code}</span>'
        "</span>"
        "</div>"
        '<div class="table-flex__td table-flex__td--type5">'
        f'<span class="color-green">{status}</span>'
        "</div>"
        f'<div class="table-flex__td table-flex__td--type6">{actual_cell}</div>'
        f'<div class="table-flex__td table-flex__td--type7">{note}</div>'
        "</a>"
    )


def _page(rows: list[str], *, extra: str = "") -> str:
    return (
        '<div class="table-flex-wrap"><div class="table-flex">'
        '<div class="table-flex__body">'
        + "".join(rows)
        + extra
        + "</div></div></div>"
    )


def _make_provider(handler, *, today_value: date = date(2026, 12, 16)):
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return NizhnyNovgorodProvider(client=client, retry_delay=0.0, today=lambda: today_value)


def _make_handler(pages: dict[tuple[str, str], str]):
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        params = request.url.params
        page_type = "arr" if params.get("type") == "arr" else "dep"
        day = params.get("date", "today")
        return httpx.Response(200, json={"html": pages.get((page_type, day), _page([]))})

    return handler, requests


def test_fetches_and_parses_arrivals():
    yesterday = _page(
        [
            _row(
                "arr-fv-6115050",
                planned="11:00",
                actual="10:48",
                date_text="15.12",
                flight="FV-6105",
                city="Санкт-Петербург",
                code="LED",
                status="Прибыл",
                note="Совмещен c SU-6105",
            )
        ]
    )
    today = _page(
        [
            _row(
                "arr-fv-6115390",
                planned="10:50",
                actual="10:50",
                flight="FV-6229",
                status="Ожидается",
                note="Совмещен c SU-6229",
            ),
            _row(
                "arr-su-6115510",
                planned="18:30",
                actual="18:30",
                flight="SU-1224",
                airline="Аэрофлот",
                status="",
            ),
            _row(
                "arr-x-1",
                planned="12:00",
                actual="12:40",
                flight="S7-8214",
                city="Новосибирск",
                code="OVB",
                status="Задерживается",
            ),
            _row(
                "arr-x-2",
                planned="13:00",
                actual="14:20",
                status="Задержан до 14:20",
            ),
            _row(
                "arr-x-3",
                planned="15:00",
                actual="15:00",
                status="Отменён",
            ),
            _row(
                "arr-x-4",
                planned="16:00",
                actual="16:30",
                status="Ожидается",
            ),
            _row(
                "arr-x-5",
                planned="17:00",
                actual="17:00",
                flight="HY-9671",
                airline=None,
                airline_title="Uzbekistan Airways",
                city="Ташкент",
                code="TAS",
                status="Ожидается",
            ),
            _row(
                "arr-x-6",
                planned="23:50",
                actual="00:30",
                actual_date="17.12",
                status="Прибыл",
            ),
        ],
        # Свёрнутый дочерний рейс не должен попадать в выборку.
        extra=(
            '<div class="collapse">'
            '<a href="/board/arr-child-999/" class="table-flex__row">'
            "</a></div>"
        ),
    )
    tomorrow = _page(
        [
            _row(
                "arr-rt-6115950",
                planned="15:05",
                actual="15:05",
                date_text="17.12",
                flight="RT-581",
                airline="UVT AERO",
                city="Казань",
                code="KZN",
                status="Ожидается",
            )
        ]
    )
    handler, requests = _make_handler(
        {
            ("arr", "yesterday"): yesterday,
            ("arr", "today"): today,
            ("arr", "tomorrow"): tomorrow,
        }
    )
    provider = _make_provider(handler)

    drafts = asyncio.run(provider.fetch(ProviderFeed("arrival", Direction.ARRIVAL)))
    asyncio.run(provider.aclose())

    by_id = {draft.external_id: draft for draft in drafts}
    assert set(by_id) == {
        "arr-fv-6115050",
        "arr-fv-6115390",
        "arr-su-6115510",
        "arr-x-1",
        "arr-x-2",
        "arr-x-3",
        "arr-x-4",
        "arr-x-5",
        "arr-x-6",
        "arr-rt-6115950",
    }

    landed = by_id["arr-fv-6115050"]
    assert landed.code == "FV 6105"
    assert landed.title == "Россия"
    assert landed.origin == "Санкт-Петербург"
    assert landed.destination == "Нижний Новгород"
    assert landed.place is None
    assert landed.planned_at == datetime(2026, 12, 15, 11, 0, tzinfo=MSK)
    assert landed.actual_at == datetime(2026, 12, 15, 10, 48, tzinfo=MSK)
    assert landed.status is StatusCode.LANDED
    assert landed.status_label == "Прибыл"
    assert landed.status_raw == "Прибыл"
    assert landed.details["airport_code"] == "LED"
    assert landed.details["codeshare_flights"] == ["SU 6105"]
    assert landed.details["flight_number_original"] == "FV-6105"
    assert landed.details["remark"] == "Совмещен c SU-6105"
    assert landed.details["source"] == "goj-board"
    assert landed.details["detail_url"] == "https://ar-goj.ru/board/arr-fv-6115050/"

    expected = by_id["arr-fv-6115390"]
    assert expected.status is StatusCode.SCHEDULED
    assert expected.status_label == "Ожидается"
    assert expected.details["codeshare_flights"] == ["SU 6229"]

    empty_status = by_id["arr-su-6115510"]
    assert empty_status.status is StatusCode.SCHEDULED
    assert empty_status.status_label == "Ожидается"
    assert empty_status.actual_at == datetime(2026, 12, 16, 18, 30, tzinfo=MSK)

    delayed_unknown = by_id["arr-x-1"]
    assert delayed_unknown.status is StatusCode.DELAYED
    assert delayed_unknown.status_label == "Задерживается"
    assert delayed_unknown.actual_at == datetime(2026, 12, 16, 12, 40, tzinfo=MSK)

    delayed_label = by_id["arr-x-2"]
    assert delayed_label.status is StatusCode.DELAYED
    assert delayed_label.status_label == "Задержан до 14:20"

    cancelled = by_id["arr-x-3"]
    assert cancelled.status is StatusCode.CANCELLED
    assert cancelled.status_label == "Отменён"
    assert cancelled.actual_at is None

    expected_late = by_id["arr-x-4"]
    assert expected_late.status is StatusCode.DELAYED
    assert expected_late.status_label == "Ожидается"

    title_fallback = by_id["arr-x-5"]
    assert title_fallback.title == "Uzbekistan Airways"

    next_day = by_id["arr-x-6"]
    assert next_day.status is StatusCode.LANDED
    assert next_day.planned_at == datetime(2026, 12, 16, 23, 50, tzinfo=MSK)
    assert next_day.actual_at == datetime(2026, 12, 17, 0, 30, tzinfo=MSK)

    tomorrow_row = by_id["arr-rt-6115950"]
    assert tomorrow_row.code == "RT 581"
    assert tomorrow_row.planned_at == datetime(2026, 12, 17, 15, 5, tzinfo=MSK)

    assert len(requests) == 3
    assert requests[0].url.path == "/board/"
    assert requests[0].headers.get("x-requested-with") == "XMLHttpRequest"
    assert [(r.url.params.get("type"), r.url.params.get("date")) for r in requests] == [
        ("arr", "yesterday"),
        ("arr", None),
        ("arr", "tomorrow"),
    ]


def test_parses_departure_statuses():
    yesterday = _page(
        [
            _row(
                "dep-fv-6115200",
                planned="09:00",
                actual="09:22",
                date_text="15.12",
                flight="FV-6226",
                status="Вылетел",
                note="Совмещен c SU-6226",
            )
        ]
    )
    today = _page(
        [
            _row(
                "dep-fv-6115590",
                planned="09:00",
                actual="09:00",
                flight="FV-6226",
                status="Посадка закончена",
                note="Совмещен c SU-6226",
            ),
            _row(
                "dep-fv-6115580",
                planned="11:40",
                actual="11:40",
                flight="FV-6230",
                status="Регистрация",
            ),
            _row(
                "dep-x-1",
                planned="12:00",
                actual="12:00",
                status="",
            ),
            _row(
                "dep-x-2",
                planned="12:00",
                actual="12:30",
                status="Задержан до 12:30",
            ),
            _row(
                "dep-x-3",
                planned="13:00",
                actual="13:00",
                status="Отменён",
            ),
            _row(
                "dep-x-4",
                planned="14:00",
                actual="14:00",
                status="Идёт регистрация",
            ),
            _row(
                "dep-x-5",
                planned="15:00",
                actual="15:00",
                status="Посадка",
            ),
            _row(
                "dep-x-6",
                planned="16:00",
                actual="16:00",
                status="Идёт посадка",
            ),
        ]
    )
    tomorrow = _page(
        [
            _row(
                "dep-fv-6115560",
                planned="02:50",
                actual="02:50",
                date_text="17.12",
                flight="FV-5965",
                city="Шарм Эль Шейх",
                code="SSH",
                status="",
            )
        ]
    )
    handler, requests = _make_handler(
        {
            ("dep", "yesterday"): yesterday,
            ("dep", "today"): today,
            ("dep", "tomorrow"): tomorrow,
        }
    )
    provider = _make_provider(handler)

    drafts = asyncio.run(provider.fetch(ProviderFeed("departure", Direction.DEPARTURE)))
    asyncio.run(provider.aclose())

    by_id = {draft.external_id: draft for draft in drafts}
    assert len(by_id) == 10

    departed = by_id["dep-fv-6115200"]
    assert departed.code == "FV 6226"
    assert departed.origin == "Нижний Новгород"
    assert departed.destination == "Москва"
    assert departed.status is StatusCode.DEPARTED
    assert departed.status_label == "Вылетел"
    assert departed.planned_at == datetime(2026, 12, 15, 9, 0, tzinfo=MSK)
    assert departed.actual_at == datetime(2026, 12, 15, 9, 22, tzinfo=MSK)
    assert departed.details["codeshare_flights"] == ["SU 6226"]
    assert departed.details["airport_code"] == "SVO"

    boarding_closed = by_id["dep-fv-6115590"]
    assert boarding_closed.status is StatusCode.CHECK_IN_CLOSED
    assert boarding_closed.status_label == "Посадка закончена"
    assert boarding_closed.details["codeshare_flights"] == ["SU 6226"]

    registration = by_id["dep-fv-6115580"]
    assert registration.status is StatusCode.CHECK_IN
    assert registration.status_label == "Регистрация"

    assert by_id["dep-x-1"].status is StatusCode.SCHEDULED
    assert by_id["dep-x-1"].status_label == "По расписанию"

    delayed = by_id["dep-x-2"]
    assert delayed.status is StatusCode.DELAYED
    assert delayed.status_label == "Задержан до 12:30"
    assert delayed.actual_at == datetime(2026, 12, 16, 12, 30, tzinfo=MSK)

    cancelled = by_id["dep-x-3"]
    assert cancelled.status is StatusCode.CANCELLED
    assert cancelled.actual_at is None

    assert by_id["dep-x-4"].status is StatusCode.CHECK_IN
    assert by_id["dep-x-4"].status_label == "Идёт регистрация"
    assert by_id["dep-x-5"].status is StatusCode.CHECK_IN
    assert by_id["dep-x-5"].status_label == "Посадка"
    assert by_id["dep-x-6"].status is StatusCode.CHECK_IN
    assert by_id["dep-x-6"].status_label == "Идёт посадка"

    tomorrow_row = by_id["dep-fv-6115560"]
    assert tomorrow_row.status is StatusCode.SCHEDULED
    assert tomorrow_row.status_label == "По расписанию"
    assert tomorrow_row.planned_at == datetime(2026, 12, 17, 2, 50, tzinfo=MSK)
    assert tomorrow_row.destination == "Шарм Эль Шейх"

    assert len(requests) == 3
    assert [(r.url.params.get("type"), r.url.params.get("date")) for r in requests] == [
        (None, "yesterday"),
        (None, None),
        (None, "tomorrow"),
    ]


def test_parses_plain_html_response():
    html = (
        "<html><body>"
        + _page(
            [
                _row(
                    "arr-fv-6115100",
                    planned="10:50",
                    actual="10:50",
                    date_text="16.12",
                    flight="FV-6229",
                    status="Ожидается",
                )
            ]
        )
        + "</body></html>"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text=html,
        )

    provider = _make_provider(handler)
    drafts = asyncio.run(provider.fetch(ProviderFeed("arrival", Direction.ARRIVAL)))
    asyncio.run(provider.aclose())
    assert len(drafts) == 3
    assert all(draft.code == "FV 6229" for draft in drafts)


def test_infers_year_across_new_year():
    def handler(request: httpx.Request) -> httpx.Response:
        day = request.url.params.get("date", "today")
        date_text = {"yesterday": "30.12", "today": "31.12", "tomorrow": "01.01"}[day]
        page = _page(
            [
                _row(
                    "arr-new-year",
                    planned="00:30",
                    actual="00:30",
                    date_text=date_text,
                    status="Ожидается",
                )
            ]
        )
        return httpx.Response(200, json={"html": page})

    provider = _make_provider(handler, today_value=date(2026, 12, 31))
    drafts = asyncio.run(provider.fetch(ProviderFeed("arrival", Direction.ARRIVAL)))
    asyncio.run(provider.aclose())

    dates = sorted(draft.planned_at for draft in drafts)
    assert dates == [
        datetime(2026, 12, 30, 0, 30, tzinfo=MSK),
        datetime(2026, 12, 31, 0, 30, tzinfo=MSK),
        datetime(2027, 1, 1, 0, 30, tzinfo=MSK),
    ]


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


def test_missing_table_raises_data_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"html": "<div>no board</div>"})

    provider = _make_provider(handler)
    with pytest.raises(SourceDataError):
        asyncio.run(provider.fetch(ProviderFeed("arrival", Direction.ARRIVAL)))
    asyncio.run(provider.aclose())


def test_json_without_html_raises_data_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"results": []})

    provider = _make_provider(handler)
    with pytest.raises(SourceDataError):
        asyncio.run(provider.fetch(ProviderFeed("departure", Direction.DEPARTURE)))
    asyncio.run(provider.aclose())
