from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import time
from collections.abc import Callable
from datetime import datetime, time as time_type, timedelta
from typing import Any
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

import httpx

from app.domain.models import ScheduleDraft, StatusCode, TransportKind
from app.providers.base import (
    ProviderFeed,
    ScheduleProvider,
    SourceDataError,
    SourceUnavailableError,
)

logger = logging.getLogger(__name__)

_BASE_URL = "https://www.afisha.ru"
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8",
    # Обход Sber ID-интерстишела «Один момент...».
    "Cookie": "SberIdFailed=1",
}

_STATE_MARKER = "['root']"
_MAX_PAGES = 2000

_ID_RE = re.compile(r"-(\d+)$")
_DEFAULT_TYPE_LABELS = {
    "Performance": "Спектакль",
    "Concert": "Концерт",
    "Movie": "Фильм",
    "Sport": "Спортивное мероприятие",
    "Exhibition": "Выставка",
    "Excursion": "Экскурсия",
    "SimpleCreation": "Событие",
}
_CITY_ATTENDANCE_FACTOR = {
    "moscow": 1.5,
    "kazan": 1.05,
    "nizhny-novgorod": 0.95,
    "ufa": 0.9,
    "saransk": 0.8,
}


def _clean(value: Any) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value).replace("\xa0", " ")).strip()


def _capitalize(text: str) -> str:
    if not text:
        return text
    return text[0].upper() + text[1:]


def _as_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _as_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _parse_local(value: Any, tz: ZoneInfo) -> datetime | None:
    text = _clean(value)
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=tz)
    return parsed.astimezone(tz)


def _is_sber_interstitial(text: str) -> bool:
    return len(text) < 20000 and (
        "<title>Один момент" in text
        or "autologin_html_correlation_id" in text
        or "machineClick=aggressivelogin" in text
    )


def _extract_model(html: str) -> dict[str, Any]:
    idx = html.find(_STATE_MARKER)
    if idx == -1:
        raise SourceDataError("Афиша: источник вернул страницу без данных")
    eq = html.find("=", idx)
    if eq == -1:
        raise SourceDataError("Афиша: источник вернул неожиданный формат данных")
    start = eq + 1
    while start < len(html) and html[start].isspace():
        start += 1
    try:
        data, _ = json.JSONDecoder().raw_decode(html, start)
    except ValueError as exc:
        raise SourceDataError("Афиша: не удалось разобрать данные страницы") from exc
    model = data.get("model") if isinstance(data, dict) else None
    if not isinstance(model, dict):
        raise SourceDataError("Афиша: источник вернул неожиданный формат данных")
    return model


def _schedule_widget(model: dict[str, Any]) -> dict[str, Any]:
    widget = model.get("ScheduleWidget")
    if not isinstance(widget, dict):
        raise SourceDataError("Афиша: в ответе отсутствует список мероприятий")
    return widget


def _extract_items(widget: dict[str, Any]) -> list[dict[str, Any]]:
    items = widget.get("Items")
    if not isinstance(items, list):
        raise SourceDataError("Афиша: в ответе отсутствует список мероприятий")
    return [item for item in items if isinstance(item, dict)]


def _pages_count(widget: dict[str, Any]) -> int:
    pager = widget.get("Pager")
    if not isinstance(pager, dict):
        return 1
    count = _as_int(pager.get("PagesCount"))
    if count is None or count < 1:
        return 1
    return count


def _event_external_id(url: str) -> str | None:
    path = url.split("?", 1)[0].strip("/")
    parts = [part for part in path.split("/") if part]
    if not parts:
        return None
    section = parts[0]
    last = parts[-1]
    match = _ID_RE.search(last)
    if match is not None:
        return f"{section}-{match.group(1)}"
    return "-".join(parts)


def _display_type_label(display_type: str, type_raw: str) -> str:
    if display_type:
        return _capitalize(display_type)
    return _DEFAULT_TYPE_LABELS.get(type_raw, "Событие")


def _estimate_duration_minutes(display_type: str, type_raw: str) -> int:
    low = display_type.lower()
    if "мульт" in low:
        return 85
    if "фильм" in low or "кино" in low or type_raw == "Movie":
        return 100
    if "спектакл" in low or "мюзикл" in low or type_raw == "Performance":
        return 150
    if "концерт" in low or type_raw == "Concert":
        return 150
    if "спорт" in low or type_raw == "Sport":
        return 120
    if "выстав" in low or type_raw == "Exhibition":
        return 480
    if "экскурс" in low or type_raw == "Excursion":
        return 90
    return 120


def _round_people(value: float) -> int:
    if value >= 20:
        return max(10, int(round(value / 10.0) * 10))
    return max(1, int(round(value / 5.0) * 5))


def estimate_attendance(
    *,
    city_id: str,
    display_type: str,
    type_raw: str,
    planned_at: datetime,
    rating: float | None,
    reviews_count: int | None,
    price_min: float | None,
    has_tickets: bool | None,
    afisha_choice: bool,
    date_only: bool,
) -> dict[str, Any]:
    """Грубая эвристическая оценка посещаемости без данных о продажах.

    afisha.ru не публикует фактическую посещаемость, поэтому используется
    диапазон по типу события и поправочные коэффициенты.
    """
    low = display_type.lower()
    if "мульт" in low or "фильм" in low or type_raw == "Movie":
        base_min, base_max = 20, 120
        scope = "per_session"
    elif "спектакл" in low or "мюзикл" in low or type_raw == "Performance":
        base_min, base_max = 150, 800
        scope = "per_event"
    elif "концерт" in low or type_raw == "Concert":
        base_min, base_max = 300, 3000
        scope = "per_event"
    elif "выстав" in low or type_raw == "Exhibition":
        base_min, base_max = 30, 300
        scope = "per_day"
    elif "спорт" in low or type_raw == "Sport":
        base_min, base_max = 150, 1500
        scope = "per_event"
    elif "экскурс" in low or type_raw == "Excursion":
        base_min, base_max = 8, 30
        scope = "per_event"
    else:
        base_min, base_max = 30, 300
        scope = "per_event"

    factor = float(_CITY_ATTENDANCE_FACTOR.get(city_id, 1.0))
    if rating is not None:
        if rating >= 8.5:
            factor *= 1.2
        elif rating >= 7.5:
            factor *= 1.1
        elif rating < 6.0:
            factor *= 0.85
    if reviews_count is not None:
        if reviews_count >= 20:
            factor *= 1.2
        elif reviews_count >= 5:
            factor *= 1.1
    if afisha_choice:
        factor *= 1.15
    if price_min is not None:
        if price_min <= 0:
            factor *= 1.15
        elif price_min >= 3000:
            factor *= 0.85
        elif price_min <= 500:
            factor *= 1.1
    elif has_tickets is False:
        factor *= 1.05
    if not date_only and scope == "per_event":
        if planned_at.weekday() >= 5 and planned_at.hour >= 17:
            factor *= 1.2
        elif planned_at.weekday() < 5 and planned_at.hour < 17:
            factor *= 0.9

    min_est = _round_people(base_min * factor)
    max_est = _round_people(base_max * factor)
    expected = _round_people(((base_min + base_max) / 2.0) * factor)
    expected = max(min_est, min(max_est, expected))
    return {
        "min": min_est,
        "max": max_est,
        "expected": expected,
        "unit": "человек",
        "scope": scope,
        "confidence": "low",
        "method": "heuristic_v1",
    }


class AfishaProvider(ScheduleProvider):
    kind = TransportKind.EVENT
    feeds = (ProviderFeed("events", None),)

    city_slug: str
    timezone: str
    location_id = "events"
    location_name = "Все площадки"
    location_code: str

    def __init__(
        self,
        *,
        timeout: float = 15.0,
        retry_delay: float = 0.4,
        cache_ttl: float = 3600.0,
        concurrency: int = 3,
        background: bool = False,
        client: httpx.AsyncClient | None = None,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self._tz = ZoneInfo(self.timezone)
        self._timeout = timeout
        self._retry_delay = retry_delay
        self._cache_ttl = cache_ttl
        self._concurrency = max(1, concurrency)
        self._background = background
        self._client = client
        self._owns_client = client is None
        self._now = now or (lambda: datetime.now(self._tz))
        self._cache: tuple[float, list[ScheduleDraft]] | None = None
        self._task: asyncio.Task[None] | None = None
        self._last_error: BaseException | None = None

    async def aclose(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        if self._client is not None and self._owns_client:
            await self._client.aclose()
        self._client = None
        self._cache = None

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(self._timeout),
                follow_redirects=True,
            )
            self._owns_client = True
        return self._client

    def _page_url(self, page: int) -> str:
        if page <= 1:
            return f"{_BASE_URL}/{self.city_slug}/events/"
        return f"{_BASE_URL}/{self.city_slug}/events/page{page}/"

    async def fetch(self, feed: ProviderFeed) -> list[ScheduleDraft]:
        if feed.key != "events" or feed.direction is not None:
            raise SourceDataError(f"Неизвестный поток данных: {feed.key}")
        if (
            self._cache is not None
            and self._cache_ttl > 0
            and time.monotonic() - self._cache[0] < self._cache_ttl
        ):
            return list(self._cache[1])

        if not self._background:
            drafts = await self._load_all()
            self._cache = (time.monotonic(), drafts)
            return list(drafts)

        if self._task is not None and self._task.done():
            self._task = None
            if self._last_error is not None:
                error = self._last_error
                self._last_error = None
                raise error
        if self._task is None:
            self._task = asyncio.create_task(
                self._background_refresh(),
                name=f"afisha-refresh-{self.source_id}",
            )
        if self._cache is not None:
            return list(self._cache[1])
        raise SourceUnavailableError(f"Афиша {self.city_name} ещё загружается")

    async def _background_refresh(self) -> None:
        try:
            drafts = await self._load_all()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._last_error = exc
            logger.warning(
                "Не удалось обновить афишу %s в фоне: %s", self.city_name, exc
            )
            return
        self._cache = (time.monotonic(), drafts)

    async def _load_all(self) -> list[ScheduleDraft]:
        client = self._get_client()
        first_html = await self._get_page(client, 1)
        widget = _schedule_widget(_extract_model(first_html))
        pages_count = _pages_count(widget)
        if pages_count > _MAX_PAGES:
            raise SourceDataError(
                f"Афиша {self.city_name}: слишком много страниц ({pages_count})"
            )

        pages: dict[int, list[dict[str, Any]]] = {1: _extract_items(widget)}
        if pages_count > 1:
            semaphore = asyncio.Semaphore(self._concurrency)

            async def fetch_page(page: int) -> tuple[int, list[dict[str, Any]]]:
                async with semaphore:
                    html = await self._get_page(client, page)
                    page_widget = _schedule_widget(_extract_model(html))
                    return page, _extract_items(page_widget)

            results = await asyncio.gather(
                *(fetch_page(page) for page in range(2, pages_count + 1)),
                return_exceptions=True,
            )
            first_error: BaseException | None = None
            for result in results:
                if isinstance(result, BaseException):
                    if first_error is None:
                        first_error = result
                    continue
                page, items = result
                pages[page] = items
            if first_error is not None:
                raise first_error

        now = self._now().astimezone(self._tz)
        drafts: dict[str, ScheduleDraft] = {}
        for page in sorted(pages):
            for raw in pages[page]:
                draft = self._parse_item(raw, now)
                if draft is None:
                    continue
                drafts[draft.external_id] = draft
        logger.info(
            "Афиша %s: страниц %d, мероприятий %d",
            self.city_name,
            pages_count,
            len(drafts),
        )
        return list(drafts.values())

    async def _get_page(self, client: httpx.AsyncClient, page: int) -> str:
        url = self._page_url(page)
        last_problem = "неизвестная ошибка"
        error_attempts_left = 3
        rate_limit_left = 6

        while True:
            try:
                response = await client.get(url, headers=_HEADERS)
            except httpx.HTTPError as exc:
                last_problem = f"сервис источника недоступен ({type(exc).__name__})"
                error_attempts_left -= 1
                if error_attempts_left <= 0:
                    break
                await asyncio.sleep(self._retry_delay * (3 - error_attempts_left))
                continue

            status = response.status_code
            if status == 200:
                text = response.text
                if not _is_sber_interstitial(text):
                    return text
                last_problem = "требуется прохождение проверки Sber ID"
                error_attempts_left -= 1
                if error_attempts_left <= 0:
                    break
                await asyncio.sleep(self._retry_delay * (3 - error_attempts_left))
                continue

            last_problem = f"источник вернул HTTP {status}"
            if status == 429:
                rate_limit_left -= 1
                if rate_limit_left <= 0:
                    break
                retry_after = response.headers.get("retry-after", "").strip()
                try:
                    delay = float(retry_after)
                except ValueError:
                    delay = self._retry_delay * (7 - rate_limit_left) + 0.5
                await asyncio.sleep(delay)
                continue

            if status < 500:
                break
            error_attempts_left -= 1
            if error_attempts_left <= 0:
                break
            await asyncio.sleep(self._retry_delay * (3 - error_attempts_left))

        raise SourceUnavailableError(
            f"Не удалось получить афишу ({self.city_name}): {last_problem}"
        )

    def _parse_item(
        self,
        item: dict[str, Any],
        now: datetime,
    ) -> ScheduleDraft | None:
        name = _clean(item.get("Name"))
        url_path = _clean(item.get("Url"))
        if not name or not url_path:
            return None
        external_id = _event_external_id(url_path)
        if not external_id:
            return None

        type_raw = _clean(item.get("Type"))
        display_type = _clean(item.get("DisplayType"))
        if not display_type:
            display_type = _DEFAULT_TYPE_LABELS.get(type_raw, "")

        schedule_info = item.get("ScheduleInfo")
        if not isinstance(schedule_info, dict):
            schedule_info = {}

        min_dt = _parse_local(schedule_info.get("MinScheduleDate"), self._tz)
        max_dt = _parse_local(schedule_info.get("MaxScheduleDate"), self._tz)
        if min_dt is None:
            min_dt = max_dt
        if min_dt is None:
            return None

        today = now.date()
        if max_dt is not None and max_dt.date() < today:
            return None

        is_exhibition = type_raw == "Exhibition"
        is_movie = type_raw == "Movie"
        zero_time = min_dt.time() == time_type(0, 0)
        date_only = is_movie or is_exhibition or zero_time

        if min_dt.date() >= today:
            planned_at = min_dt
            start_precision = "date" if (zero_time and date_only) else "datetime"
        else:
            if max_dt is not None and max_dt.date() < today:
                return None
            if zero_time:
                planned_at = datetime.combine(today, time_type(0, 0), tzinfo=self._tz)
                start_precision = "date"
            else:
                planned_at = datetime.combine(today, min_dt.time(), tzinfo=self._tz)
                start_precision = "estimated"

        duration_minutes = _estimate_duration_minutes(display_type, type_raw)
        ends_at, end_precision = self._resolve_end(
            type_raw=type_raw,
            display_type=display_type,
            planned_at=planned_at,
            min_dt=min_dt,
            max_dt=max_dt,
            date_only=date_only,
            duration_minutes=duration_minutes,
        )

        notice = item.get("Notice") if isinstance(item.get("Notice"), dict) else {}
        place_obj = notice.get("Place") if isinstance(notice.get("Place"), dict) else {}
        venue = _clean(place_obj.get("Name")) or None
        venue_address = _clean(place_obj.get("Address")) or None
        venue_url_raw = _clean(place_obj.get("Url"))
        venue_url = urljoin(_BASE_URL, venue_url_raw) if venue_url_raw else None

        genres_obj = item.get("Genres") if isinstance(item.get("Genres"), dict) else {}
        genre_links = genres_obj.get("Links") if isinstance(genres_obj.get("Links"), list) else []
        genres: list[str] = []
        for link in genre_links:
            if isinstance(link, dict):
                genre_name = _clean(link.get("Name"))
                if genre_name and genre_name not in genres:
                    genres.append(genre_name)

        image_url: str | None = None
        for key in ("Image16x9", "Image1x1"):
            image = item.get(key)
            if isinstance(image, dict) and _clean(image.get("Url")):
                image_url = _clean(image.get("Url"))
                break

        rating = _as_float(item.get("Rating"))
        reviews_count = _as_int(item.get("ReviewsCount"))
        price_min = _as_float(schedule_info.get("MinPrice"))
        has_tickets = schedule_info.get("HasTickets")
        has_tickets = has_tickets if isinstance(has_tickets, bool) else None
        sessions_count = _as_int(schedule_info.get("SessionsCount")) or 0
        afisha_choice = bool(item.get("AfishaChoice"))
        description = _clean(item.get("Description"))
        if len(description) > 1000:
            description = description[:997].rstrip() + "…"

        attendance = estimate_attendance(
            city_id=self.city_id,
            display_type=display_type,
            type_raw=type_raw,
            planned_at=planned_at,
            rating=rating,
            reviews_count=reviews_count,
            price_min=price_min,
            has_tickets=has_tickets,
            afisha_choice=afisha_choice,
            date_only=date_only,
        )

        code = _display_type_label(display_type, type_raw)
        detail_url = urljoin(_BASE_URL, url_path)
        details: dict[str, Any] = {
            "event_type": type_raw or None,
            "event_format": display_type or None,
            "genres": genres,
            "venue": venue,
            "venue_address": venue_address,
            "venue_url": venue_url,
            "image_url": image_url,
            "description": description or None,
            "starts_at": planned_at.isoformat(),
            "start_precision": start_precision,
            "ends_at": ends_at.isoformat() if ends_at else None,
            "end_precision": end_precision,
            "duration_minutes": duration_minutes,
            "attendance_estimate": attendance,
            "price_min": int(price_min) if price_min is not None and price_min.is_integer() else price_min,
            "has_tickets": has_tickets,
            "rating": rating,
            "reviews_count": reviews_count,
            "afisha_choice": afisha_choice,
            "sessions_count": sessions_count,
            "schedule_start": _clean(schedule_info.get("MinScheduleDate")) or None,
            "schedule_end": _clean(schedule_info.get("MaxScheduleDate")) or None,
            "source": "afisha",
            "detail_url": detail_url,
        }

        return ScheduleDraft(
            external_id=external_id,
            code=code,
            title=name,
            origin=None,
            destination=None,
            place=venue,
            planned_at=planned_at,
            actual_at=None,
            status=StatusCode.SCHEDULED,
            status_label="Запланировано",
            status_raw=None,
            gate=None,
            desk=None,
            aircraft=None,
            details=details,
        )

    def _resolve_end(
        self,
        *,
        type_raw: str,
        display_type: str,
        planned_at: datetime,
        min_dt: datetime,
        max_dt: datetime | None,
        date_only: bool,
        duration_minutes: int,
    ) -> tuple[datetime | None, str]:
        if type_raw == "Exhibition":
            if max_dt is not None and max_dt.date() >= planned_at.date():
                end_time = max_dt.time()
                if end_time == time_type(0, 0):
                    return (
                        datetime.combine(max_dt.date(), time_type(23, 59), tzinfo=self._tz),
                        "date_only",
                    )
                return (
                    datetime.combine(max_dt.date(), end_time, tzinfo=self._tz),
                    "estimated",
                )
            return None, "unknown"

        if type_raw == "Movie":
            if max_dt is not None and max_dt.date() >= planned_at.date():
                return (
                    datetime.combine(max_dt.date(), time_type(23, 59), tzinfo=self._tz),
                    "date_only",
                )
            return planned_at + timedelta(minutes=duration_minutes), "estimated"

        if date_only and max_dt is not None and max_dt.date() > planned_at.date():
            return (
                datetime.combine(max_dt.date(), time_type(23, 59), tzinfo=self._tz),
                "date_only",
            )

        return planned_at + timedelta(minutes=duration_minutes), "estimated"


class AfishaMoscowProvider(AfishaProvider):
    source_id = "afisha-msk"
    source_name = "Афиша. Москва"
    source_url = "https://www.afisha.ru/msk/events/"
    city_slug = "msk"
    city_id = "moscow"
    city_name = "Москва"
    location_code = "MSK"
    timezone = "Europe/Moscow"


class AfishaKazanProvider(AfishaProvider):
    source_id = "afisha-kazan"
    source_name = "Афиша. Казань"
    source_url = "https://www.afisha.ru/kazan/events/"
    city_slug = "kazan"
    city_id = "kazan"
    city_name = "Казань"
    location_code = "KZN"
    timezone = "Europe/Moscow"


class AfishaNizhnyNovgorodProvider(AfishaProvider):
    source_id = "afisha-nnovgorod"
    source_name = "Афиша. Нижний Новгород"
    source_url = "https://www.afisha.ru/nnovgorod/events/"
    city_slug = "nnovgorod"
    city_id = "nizhny-novgorod"
    city_name = "Нижний Новгород"
    location_code = "GOJ"
    timezone = "Europe/Moscow"


class AfishaUfaProvider(AfishaProvider):
    source_id = "afisha-ufa"
    source_name = "Афиша. Уфа"
    source_url = "https://www.afisha.ru/ufa/events/"
    city_slug = "ufa"
    city_id = "ufa"
    city_name = "Уфа"
    location_code = "UFA"
    timezone = "Asia/Yekaterinburg"


class AfishaSaranskProvider(AfishaProvider):
    source_id = "afisha-saransk"
    source_name = "Афиша. Саранск"
    source_url = "https://www.afisha.ru/saransk/events/"
    city_slug = "saransk"
    city_id = "saransk"
    city_name = "Саранск"
    location_code = "SKX"
    timezone = "Europe/Moscow"
