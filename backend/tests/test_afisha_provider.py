from __future__ import annotations

import asyncio
import json
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.domain.models import StatusCode
from app.providers.afisha import (
    AfishaKazanProvider,
    AfishaMoscowProvider,
    AfishaSaranskProvider,
    AfishaUfaProvider,
    estimate_attendance,
)
from app.providers.base import ProviderFeed, SourceDataError, SourceUnavailableError

MSK = ZoneInfo("Europe/Moscow")
YEKT = ZoneInfo("Asia/Yekaterinburg")


def _item(
    url: str,
    name: str,
    *,
    type_raw: str = "Performance",
    display_type: str = "спектакль",
    min_date: str | None = "2027-02-11T19:00:00",
    max_date: str | None = "2027-02-11T19:00:00",
    price: float | None = 2400,
    has_tickets: bool | None = True,
    sessions: int = 1,
    venue: str = "Культурно-спортивный комплекс «Уникс»",
    address: str = "Профессора Нужина, 2",
    venue_url: str = "/kazan/sportbuilding/kultursportivniy-kompleks-uniks-9947/",
    rating: float | None = 8.8,
    reviews: int | None = 38,
    afisha_choice: bool = False,
    genres: list[str] | None = None,
    description: str = "Описание мероприятия",
) -> dict:
    return {
        "Name": name,
        "Url": url,
        "Type": type_raw,
        "DisplayType": display_type,
        "Rating": rating,
        "ReviewsCount": reviews,
        "AfishaChoice": afisha_choice,
        "Description": description,
        "ScheduleInfo": {
            "MinScheduleDate": min_date,
            "MaxScheduleDate": max_date,
            "MinPrice": price,
            "HasTickets": has_tickets,
            "SessionsCount": sessions,
        },
        "Notice": {
            "Dates": "11 февраля в 19:00",
            "Place": {"Name": venue, "Address": address, "Url": venue_url},
        },
        "Genres": {"Links": [{"Name": genre} for genre in (genres or ["Мюзикл"])]},
        "Image16x9": {"Url": "https://s4.afisha.ru/mediastorage/example.jpg"},
    }


def _page_html(items: list[dict], pages_count: int = 1) -> str:
    model = {
        "ScheduleWidget": {
            "Items": items,
            "Pager": {"CurrentPage": 1, "PagesCount": pages_count, "ItemsCount": len(items)},
        }
    }
    state = json.dumps({"model": model}, ensure_ascii=False)
    return (
        "<html><body><script>"
        f"(window.__nrp = window.__nrp || {{}})['root'] = {state};"
        "</script></body></html>"
    )


def _make_provider(handler, *, now: datetime | None = None, cache_ttl: float = 0.0):
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    fixed_now = now or datetime(2026, 12, 16, 12, 0, tzinfo=MSK)
    return AfishaKazanProvider(
        client=client,
        retry_delay=0.0,
        cache_ttl=cache_ttl,
        concurrency=4,
        now=lambda: fixed_now,
    )


def test_parses_events_with_end_time_and_attendance():
    items = [
        _item(
            "/performance/myuzikl-shou-notr-dam-de-pari-298434/",
            "Мюзикл-шоу «Нотр Дам де Пари»",
        ),
        _item(
            "/movie/mazerati-1002679/",
            "Мазерати",
            type_raw="Movie",
            display_type="фильм",
            min_date="2026-12-16T00:00:00",
            max_date="2026-12-29T00:00:00",
            price=240,
            sessions=54,
            venue="Кинотеатр «Мир»",
            venue_url="/kazan/cinema/mir-123/",
            rating=7.2,
            reviews=0,
            genres=["Драма"],
        ),
        _item(
            "/exhibition/svet-ten-1013773/",
            "Свет/тень",
            type_raw="Exhibition",
            display_type="выставка",
            min_date="2026-08-27T00:00:00",
            max_date="2027-03-02T00:00:00",
            price=None,
            has_tickets=False,
            sessions=76,
            venue="Центр современного искусства",
            venue_url="/kazan/museum/csi-100/",
            rating=None,
            reviews=None,
            genres=["Выставки"],
        ),
        _item(
            "/concert/shoumen-sergey-lazarev-6003723/",
            "Шоумен: Сергей Лазарев",
            type_raw="Concert",
            display_type="концерт",
            min_date="2026-12-20T19:00:00",
            max_date="2026-12-20T19:00:00",
            price=3500,
            venue="Татнефть Арена",
            venue_url="/kazan/sportbuilding/tatneft-arena-1/",
            rating=9.1,
            reviews=2,
            afisha_choice=True,
            genres=["Концерты"],
        ),
        _item(
            "/performance/ongoing-show-123456/",
            "Постоянное шоу",
            min_date="2026-12-10T19:00:00",
            max_date="2027-01-10T19:00:00",
            sessions=8,
        ),
        # Завершившееся мероприятие не попадает в выдачу.
        _item(
            "/concert/finished-999999/",
            "Завершившийся концерт",
            type_raw="Concert",
            display_type="концерт",
            min_date="2026-12-15T19:00:00",
            max_date="2026-12-15T21:00:00",
        ),
        # Некорректная запись пропускается.
        {"Name": "", "Url": ""},
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/kazan/events/"
        assert "SberIdFailed=1" in request.headers.get("cookie", "")
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text=_page_html(items),
        )

    provider = _make_provider(handler)
    drafts = asyncio.run(provider.fetch(ProviderFeed("events", None)))
    asyncio.run(provider.aclose())

    by_id = {draft.external_id: draft for draft in drafts}
    assert set(by_id) == {
        "performance-298434",
        "movie-1002679",
        "exhibition-1013773",
        "concert-6003723",
        "performance-123456",
    }

    performance = by_id["performance-298434"]
    assert performance.code == "Спектакль"
    assert performance.title == "Мюзикл-шоу «Нотр Дам де Пари»"
    assert performance.origin is None
    assert performance.destination is None
    assert performance.place == "Культурно-спортивный комплекс «Уникс»"
    assert performance.planned_at == datetime(2027, 2, 11, 19, 0, tzinfo=MSK)
    assert performance.actual_at is None
    assert performance.status is StatusCode.SCHEDULED
    assert performance.status_label == "Запланировано"
    details = performance.details
    assert details["event_type"] == "Performance"
    assert details["event_format"] == "спектакль"
    assert details["genres"] == ["Мюзикл"]
    assert details["venue"] == "Культурно-спортивный комплекс «Уникс»"
    assert details["venue_address"] == "Профессора Нужина, 2"
    assert details["venue_url"] == (
        "https://www.afisha.ru/kazan/sportbuilding/kultursportivniy-kompleks-uniks-9947/"
    )
    assert details["detail_url"] == (
        "https://www.afisha.ru/performance/myuzikl-shou-notr-dam-de-pari-298434/"
    )
    assert details["start_precision"] == "datetime"
    assert details["ends_at"] == datetime(2027, 2, 11, 21, 30, tzinfo=MSK).isoformat()
    assert details["end_precision"] == "estimated"
    assert details["duration_minutes"] == 150
    assert details["price_min"] == 2400
    assert details["has_tickets"] is True
    assert details["rating"] == 8.8
    assert details["reviews_count"] == 38
    assert details["sessions_count"] == 1
    assert details["image_url"] == "https://s4.afisha.ru/mediastorage/example.jpg"
    assert details["source"] == "afisha"
    estimate = details["attendance_estimate"]
    assert estimate["min"] <= estimate["expected"] <= estimate["max"]
    assert estimate["unit"] == "человек"
    assert estimate["scope"] == "per_event"
    assert estimate["confidence"] == "low"
    assert estimate["method"] == "heuristic_v1"

    movie = by_id["movie-1002679"]
    assert movie.code == "Фильм"
    assert movie.planned_at == datetime(2026, 12, 16, 0, 0, tzinfo=MSK)
    assert movie.details["start_precision"] == "date"
    assert movie.details["ends_at"] == datetime(2026, 12, 29, 23, 59, tzinfo=MSK).isoformat()
    assert movie.details["end_precision"] == "date_only"
    assert movie.details["attendance_estimate"]["scope"] == "per_session"
    assert movie.details["duration_minutes"] == 100

    exhibition = by_id["exhibition-1013773"]
    assert exhibition.code == "Выставка"
    assert exhibition.planned_at == datetime(2026, 12, 16, 0, 0, tzinfo=MSK)
    assert exhibition.details["start_precision"] == "date"
    assert exhibition.details["ends_at"] == datetime(2027, 3, 2, 23, 59, tzinfo=MSK).isoformat()
    assert exhibition.details["end_precision"] == "date_only"
    assert exhibition.details["attendance_estimate"]["scope"] == "per_day"
    assert exhibition.details["price_min"] is None

    concert = by_id["concert-6003723"]
    assert concert.code == "Концерт"
    assert concert.planned_at == datetime(2026, 12, 20, 19, 0, tzinfo=MSK)
    assert concert.details["ends_at"] == datetime(2026, 12, 20, 21, 30, tzinfo=MSK).isoformat()
    assert concert.details["end_precision"] == "estimated"
    assert concert.details["afisha_choice"] is True
    assert concert.details["attendance_estimate"]["expected"] >= 300

    ongoing = by_id["performance-123456"]
    assert ongoing.planned_at == datetime(2026, 12, 16, 19, 0, tzinfo=MSK)
    assert ongoing.details["start_precision"] == "estimated"
    assert ongoing.details["ends_at"] == datetime(2026, 12, 16, 21, 30, tzinfo=MSK).isoformat()


def test_paginates_events():
    pages = {
        1: [
            _item(
                "/performance/first-100001/",
                "Первое событие",
                min_date="2026-12-20T19:00:00",
                max_date="2026-12-20T19:00:00",
            )
        ],
        2: [
            _item(
                "/concert/second-100002/",
                "Второе событие",
                type_raw="Concert",
                display_type="концерт",
                min_date="2026-12-21T19:00:00",
                max_date="2026-12-21T19:00:00",
            )
        ],
        3: [
            _item(
                "/exhibition/third-100003/",
                "Третье событие",
                type_raw="Exhibition",
                display_type="выставка",
                min_date="2026-12-16T00:00:00",
                max_date="2026-12-25T00:00:00",
            )
        ],
    }
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        path = request.url.path
        page = 1
        if "/page" in path:
            page = int(path.rstrip("/").split("/page")[-1])
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text=_page_html(pages[page], pages_count=3),
        )

    provider = _make_provider(handler)
    drafts = asyncio.run(provider.fetch(ProviderFeed("events", None)))
    asyncio.run(provider.aclose())

    assert {draft.external_id for draft in drafts} == {
        "performance-100001",
        "concert-100002",
        "exhibition-100003",
    }
    assert sorted(request.url.path for request in requests) == [
        "/kazan/events/",
        "/kazan/events/page2/",
        "/kazan/events/page3/",
    ]


def test_retries_after_sber_interstitial():
    calls: list[httpx.Request] = []
    valid = _page_html(
        [
            _item(
                "/performance/one-100001/",
                "Событие",
                min_date="2026-12-20T19:00:00",
                max_date="2026-12-20T19:00:00",
            )
        ]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text='<html><script>autologin_html_correlation_id</script></html>',
            )
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text=valid,
        )

    provider = _make_provider(handler)
    drafts = asyncio.run(provider.fetch(ProviderFeed("events", None)))
    asyncio.run(provider.aclose())
    assert [draft.external_id for draft in drafts] == ["performance-100001"]
    assert len(calls) == 2


def test_caches_result():
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text=_page_html(
                [
                    _item(
                        "/performance/one-100001/",
                        "Событие",
                        min_date="2026-12-20T19:00:00",
                        max_date="2026-12-20T19:00:00",
                    )
                ]
            ),
        )

    provider = _make_provider(handler, cache_ttl=10.0)

    async def run():
        try:
            first = await provider.fetch(ProviderFeed("events", None))
            second = await provider.fetch(ProviderFeed("events", None))
            return first, second
        finally:
            await provider.aclose()

    first, second = asyncio.run(run())
    assert len(first) == len(second) == 1
    assert len(requests) == 1


def test_background_mode_returns_cached_after_refresh():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text=_page_html(
                [
                    _item(
                        "/performance/one-100001/",
                        "Событие",
                        min_date="2026-12-20T19:00:00",
                        max_date="2026-12-20T19:00:00",
                    )
                ]
            ),
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = AfishaKazanProvider(
        client=client,
        retry_delay=0.0,
        cache_ttl=60.0,
        background=True,
        now=lambda: datetime(2026, 12, 16, 12, 0, tzinfo=MSK),
    )

    async def run():
        try:
            with pytest.raises(SourceUnavailableError):
                await provider.fetch(ProviderFeed("events", None))
            for _ in range(100):
                if provider._task is None or provider._task.done():
                    break
                await asyncio.sleep(0.01)
            return await provider.fetch(ProviderFeed("events", None))
        finally:
            await provider.aclose()

    drafts = asyncio.run(run())
    assert [draft.external_id for draft in drafts] == ["performance-100001"]


def test_rejects_unknown_feed():
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("запрос не должен выполняться")

    provider = _make_provider(handler)
    with pytest.raises(SourceDataError):
        asyncio.run(provider.fetch(ProviderFeed("arrival", None)))
    asyncio.run(provider.aclose())


def test_missing_state_raises_data_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text="<html><body>no state</body></html>",
        )

    provider = _make_provider(handler)
    with pytest.raises(SourceDataError):
        asyncio.run(provider.fetch(ProviderFeed("events", None)))
    asyncio.run(provider.aclose())


def test_http_errors_are_retried_then_raise():
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(503, text="unavailable")

    provider = _make_provider(handler)
    with pytest.raises(SourceUnavailableError):
        asyncio.run(provider.fetch(ProviderFeed("events", None)))
    asyncio.run(provider.aclose())
    assert len(calls) == 3


def test_attendance_heuristic_factors():
    base_kwargs = {
        "display_type": "концерт",
        "type_raw": "Concert",
        "planned_at": datetime(2026, 12, 19, 19, 0, tzinfo=MSK),
        "rating": None,
        "reviews_count": None,
        "price_min": None,
        "has_tickets": True,
        "afisha_choice": False,
        "date_only": False,
    }
    moscow = estimate_attendance(city_id="moscow", **base_kwargs)
    ufa = estimate_attendance(city_id="ufa", **base_kwargs)
    assert moscow["expected"] > ufa["expected"]

    popular = estimate_attendance(
        city_id="moscow",
        **{
            **base_kwargs,
            "rating": 9.5,
            "reviews_count": 50,
            "afisha_choice": True,
            "price_min": 500,
        },
    )
    assert popular["expected"] > moscow["expected"]
    assert popular["min"] <= popular["expected"] <= popular["max"]


def test_ufa_provider_uses_yekaterinburg_timezone():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text=_page_html(
                [
                    _item(
                        "/concert/ufa-show-100001/",
                        "Концерт в Уфе",
                        type_raw="Concert",
                        display_type="концерт",
                        min_date="2026-12-20T19:00:00",
                        max_date="2026-12-20T19:00:00",
                    )
                ]
            ),
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = AfishaUfaProvider(
        client=client,
        retry_delay=0.0,
        cache_ttl=0.0,
        now=lambda: datetime(2026, 12, 16, 12, 0, tzinfo=YEKT),
    )
    drafts = asyncio.run(provider.fetch(ProviderFeed("events", None)))
    asyncio.run(provider.aclose())
    assert len(drafts) == 1
    assert drafts[0].planned_at == datetime(2026, 12, 20, 19, 0, tzinfo=YEKT)


def test_moscow_provider_metadata():
    assert AfishaMoscowProvider.city_id == "moscow"
    assert AfishaMoscowProvider.location_code == "MSK"
    assert AfishaMoscowProvider.source_url == "https://www.afisha.ru/msk/events/"
    assert AfishaMoscowProvider.feeds[0].key == "events"
    assert AfishaMoscowProvider.feeds[0].direction is None


def test_saransk_provider_fetches_city_events():
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text=_page_html(
                [
                    _item(
                        "/performance/karnavalnaya-noch-260681/",
                        "Карнавальная ночь",
                        min_date="2026-12-26T18:00:00",
                        max_date="2026-12-26T18:00:00",
                        venue="Дворец культуры и искусств МГУ им. Огарева",
                    )
                ]
            ),
        )

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    provider = AfishaSaranskProvider(
        client=client,
        retry_delay=0.0,
        cache_ttl=0.0,
        now=lambda: datetime(2026, 12, 16, 12, 0, tzinfo=MSK),
    )
    drafts = asyncio.run(provider.fetch(ProviderFeed("events", None)))
    asyncio.run(provider.aclose())

    assert len(drafts) == 1
    event = drafts[0]
    assert event.external_id == "performance-260681"
    assert event.title == "Карнавальная ночь"
    assert event.planned_at == datetime(2026, 12, 26, 18, 0, tzinfo=MSK)
    assert event.details["venue"] == "Дворец культуры и искусств МГУ им. Огарева"
    assert requests[0].url.path == "/saransk/events/"
    assert "SberIdFailed=1" in requests[0].headers.get("cookie", "")
    assert AfishaSaranskProvider.city_id == "saransk"
    assert AfishaSaranskProvider.location_code == "SKX"
    assert AfishaSaranskProvider.source_url == "https://www.afisha.ru/saransk/events/"
    assert AfishaSaranskProvider.timezone == "Europe/Moscow"
