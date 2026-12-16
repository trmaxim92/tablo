from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Callable
from datetime import date as date_type
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from app.domain.models import Direction, ScheduleDraft, StatusCode, TransportKind
from app.providers.base import (
    ProviderFeed,
    ScheduleProvider,
    SourceDataError,
    SourceUnavailableError,
)

logger = logging.getLogger(__name__)

_TIMETABLE_URL = "https://svo.su/timetable/"
_DETAIL_BASE = "https://svo.su/ru/timetable"
_PAGE_URL = "https://svo.su/ru/timetable/arrival/"

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/142.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8",
    "Referer": "https://svo.su/ru/timetable/arrival/",
}

# Онлайн-табло Шереметьево отдаёт данные за вчера / сегодня / завтра.
_DAY_OFFSETS = (-1, 0, 1)
_PER_PAGE = 1000
_MAX_PAGES_PER_DAY = 20

_DELAY_TIME_RE = re.compile(r"до\s+(\d{1,2}:\d{2})", re.IGNORECASE)


def _clean_text(value: Any) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value).replace("\xa0", " ")).strip()


def _airport_name(airport: dict[str, Any]) -> str:
    for key in ("description_r", "description", "city", "airport_rus", "airport"):
        value = _clean_text(airport.get(key))
        if value:
            return value
    return "—"


def _remote_airport(item: dict[str, Any]) -> dict[str, Any] | None:
    fallback: dict[str, Any] | None = None
    for index in range(1, 6):
        airport = item.get(f"mar{index}")
        if not isinstance(airport, dict):
            continue
        if fallback is None:
            fallback = airport
        iata = _clean_text(airport.get("iata")).upper()
        if iata and iata != "SVO":
            return airport
    return fallback


def _normalize_delay_label(text: str) -> str:
    match = _DELAY_TIME_RE.search(text)
    if match is not None:
        return f"Задержан до {match.group(1)}"
    return "Задерживается"


def normalize_svo_status(
    status_raw: str,
    direction: Direction,
    *,
    actual_at: datetime | None = None,
    planned_at: datetime | None = None,
) -> tuple[StatusCode, str]:
    text = status_raw.strip()
    low = text.lower().replace("ё", "е")

    if not text:
        return StatusCode.SCHEDULED, (
            "Ожидается" if direction is Direction.ARRIVAL else "По расписанию"
        )
    if "отмен" in low:
        return StatusCode.CANCELLED, "Отменён"
    if "задерж" in low:
        return StatusCode.DELAYED, _normalize_delay_label(text)
    if "ожидается" in low:
        if actual_at is not None and planned_at is not None and actual_at > planned_at:
            return StatusCode.DELAYED, text
        return StatusCode.SCHEDULED, text

    if direction is Direction.ARRIVAL:
        if "совершил посадку" in low or "приземлился" in low or "прибыл" in low:
            return StatusCode.LANDED, text
        if "выдача багажа" in low:
            return StatusCode.LANDED, "Выдача багажа"
        if "в пути" in low or "в полете" in low or "летит" in low:
            return StatusCode.SCHEDULED, text
        return StatusCode.UNKNOWN, text

    if "вылетел" in low or "отправлен" in low:
        return StatusCode.DEPARTED, text
    if "в полете" in low or "летит" in low:
        return StatusCode.DEPARTED, text or "В полете"
    if "прибыл в" in low or "направлен" in low:
        return StatusCode.DEPARTED, text
    if "регистрация идет" in low or "идет регистрация" in low:
        return StatusCode.CHECK_IN, "Регистрация идёт"
    if "регистрация в" in low:
        return StatusCode.CHECK_IN, text
    if "ожидание посадки" in low:
        return StatusCode.CHECK_IN, "Ожидание посадки"
    if "посадка закончена" in low or "посадка завершена" in low:
        return StatusCode.CHECK_IN_CLOSED, "Посадка закончена"
    if "посадка" in low:
        return StatusCode.CHECK_IN, text
    return StatusCode.UNKNOWN, text


class SheremetyevoProvider(ScheduleProvider):
    source_id = "moscow-svo"
    source_name = "Аэропорт Шереметьево"
    source_url = _PAGE_URL
    city_id = "moscow"
    city_name = "Москва"
    location_id = "svo"
    location_name = "Шереметьево"
    location_code = "SVO"
    timezone = "Europe/Moscow"
    kind = TransportKind.PLANE
    feeds = (
        ProviderFeed("arrival", Direction.ARRIVAL),
        ProviderFeed("departure", Direction.DEPARTURE),
    )

    def __init__(
        self,
        *,
        timeout: float = 15.0,
        retry_delay: float = 0.4,
        cache_ttl: float = 2.0,
        client: httpx.AsyncClient | None = None,
        today: Callable[[], date_type] | None = None,
    ) -> None:
        self._tz = ZoneInfo(self.timezone)
        self._timeout = timeout
        self._retry_delay = retry_delay
        self._cache_ttl = cache_ttl
        self._client = client
        self._owns_client = client is None
        self._today = today or (lambda: datetime.now(self._tz).date())
        self._day_cache: dict[date_type, tuple[float, list[dict[str, Any]]]] = {}
        self._day_locks: dict[date_type, asyncio.Lock] = {}

    async def aclose(self) -> None:
        if self._client is not None and self._owns_client:
            await self._client.aclose()
        self._client = None
        self._day_cache.clear()
        self._day_locks.clear()

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(self._timeout),
                follow_redirects=True,
            )
            self._owns_client = True
        return self._client

    async def fetch(self, feed: ProviderFeed) -> list[ScheduleDraft]:
        if feed.direction is None or feed.key not in ("arrival", "departure"):
            raise SourceDataError(f"Неизвестный поток данных: {feed.key}")

        base_date = self._today()
        drafts: list[ScheduleDraft] = []
        for offset in _DAY_OFFSETS:
            day_date = base_date + timedelta(days=offset)
            raw_items = await self._fetch_day_all(day_date)
            drafts.extend(self._parse_day_items(raw_items, feed.direction, day_date))
        return drafts

    async def _fetch_day_all(self, day_date: date_type) -> list[dict[str, Any]]:
        ttl = self._cache_ttl
        if ttl > 0:
            cached = self._day_cache.get(day_date)
            if cached is not None and time.monotonic() - cached[0] < ttl:
                return cached[1]

        lock = self._day_locks.setdefault(day_date, asyncio.Lock())
        async with lock:
            if ttl > 0:
                cached = self._day_cache.get(day_date)
                if cached is not None and time.monotonic() - cached[0] < ttl:
                    return cached[1]

            items = await self._download_day(day_date)
            if ttl > 0:
                self._day_cache[day_date] = (time.monotonic(), items)
                for cached_date in list(self._day_cache):
                    if abs((cached_date - day_date).days) > 10:
                        self._day_cache.pop(cached_date, None)
            return items

    async def _download_day(self, day_date: date_type) -> list[dict[str, Any]]:
        all_items: list[dict[str, Any]] = []
        for page in range(1, _MAX_PAGES_PER_DAY + 1):
            payload = await self._get_page(day_date, page)
            items = payload.get("items")
            if not isinstance(items, list):
                raise SourceDataError(
                    "Шереметьево: источник вернул неожиданный формат расписания"
                )
            page_items = [item for item in items if isinstance(item, dict)]
            if len(page_items) != len(items):
                raise SourceDataError(
                    "Шереметьево: в списке рейсов обнаружена некорректная запись"
                )
            all_items.extend(page_items)

            pagination = payload.get("pagination")
            total_raw = pagination.get("totalItems") if isinstance(pagination, dict) else None
            try:
                total = int(total_raw)
            except (TypeError, ValueError):
                total = len(all_items)

            if not page_items or len(all_items) >= total:
                return all_items
        raise SourceDataError(
            "Шереметьево: превышен лимит страниц расписания за "
            f"{day_date.isoformat()} — данные могли быть обрезаны"
        )

    async def _get_page(self, day_date: date_type, page: int) -> dict[str, Any]:
        client = self._get_client()
        params = {
            "dateStart": f"{day_date.isoformat()}T00:00:00+03:00",
            "dateEnd": f"{day_date.isoformat()}T23:59:59+03:00",
            "perPage": str(_PER_PAGE),
            "page": str(page),
        }
        last_problem = "неизвестная ошибка"

        for attempt in range(1, 4):
            try:
                response = await client.get(_TIMETABLE_URL, params=params, headers=_HEADERS)
            except httpx.HTTPError as exc:
                last_problem = f"сервис источника недоступен ({type(exc).__name__})"
            else:
                if response.status_code == 200:
                    try:
                        payload = response.json()
                    except ValueError:
                        last_problem = "источник вернул не JSON"
                    else:
                        if isinstance(payload, dict):
                            return payload
                        last_problem = "источник вернул неожиданный JSON"
                else:
                    last_problem = f"источник вернул HTTP {response.status_code}"
                    if response.status_code < 500 and response.status_code != 429:
                        break
            if attempt < 3:
                await asyncio.sleep(self._retry_delay * attempt)

        raise SourceUnavailableError(
            f"Не удалось получить расписание Шереметьево: {last_problem}"
        )

    def _parse_day_items(
        self,
        raw_items: list[dict[str, Any]],
        direction: Direction,
        day_date: date_type,
    ) -> list[ScheduleDraft]:
        expected_ad = "A" if direction is Direction.ARRIVAL else "D"
        drafts: dict[str, ScheduleDraft] = {}
        parent_links: list[tuple[ScheduleDraft, str]] = []

        for item in raw_items:
            ad = _clean_text(item.get("ad")).upper()
            if ad != expected_ad:
                continue
            draft = self._parse_item(item, direction, day_date)
            drafts[draft.external_id] = draft
            main_flight = _clean_text(item.get("main_flight"))
            if main_flight:
                parent_links.append((draft, main_flight))

        if parent_links:
            for child, parent_id in parent_links:
                parent = drafts.get(parent_id)
                if parent is None:
                    continue
                flights = parent.details.setdefault("codeshare_flights", [])
                if isinstance(flights, list) and child.code not in flights:
                    flights.append(child.code)
                airlines = parent.details.setdefault("codeshare_airlines", [])
                if isinstance(airlines, list) and child.title not in airlines:
                    airlines.append(child.title)

        return list(drafts.values())

    def _parse_item(
        self,
        item: dict[str, Any],
        direction: Direction,
        day_date: date_type,
    ) -> ScheduleDraft:
        external_id = _clean_text(item.get("i_id"))
        if not external_id:
            raise SourceDataError("Шереметьево: у рейса отсутствует идентификатор")

        planned_at = self._parse_iso(item.get("t_st"))
        if planned_at is None:
            raise SourceDataError(
                f"Шереметьево: некорректное плановое время у рейса {external_id}"
            )

        co = item.get("co") if isinstance(item.get("co"), dict) else {}
        airline_code = _clean_text(co.get("code")).upper()
        airline_name = _clean_text(co.get("name")) or "Авиакомпания не указана"
        flight_number = _clean_text(item.get("flt"))
        if not flight_number:
            raise SourceDataError(
                f"Шереметьево: не указан номер рейса {external_id}"
            )
        code = f"{airline_code} {flight_number}".strip()

        remote = _remote_airport(item)
        if remote is None:
            raise SourceDataError(
                f"Шереметьево: не указано направление у рейса {external_id}"
            )
        remote_city = _airport_name(remote)

        if direction is Direction.ARRIVAL:
            origin, destination = remote_city, self.city_name
            time_keys = ("t_at", "t_et")
        else:
            origin, destination = self.city_name, remote_city
            time_keys = ("t_otpr", "t_et")

        status_full = _clean_text(item.get("vip_status_rus") or item.get("vip_status"))
        status_main, _, status_remark = status_full.partition("~")
        status_main = _clean_text(status_main)
        status_remark = _clean_text(status_remark) or None
        low_status = status_main.lower().replace("ё", "е")
        cancelled = "отмен" in low_status

        actual_at: datetime | None = None
        if not cancelled:
            for key in time_keys:
                parsed = self._parse_iso(item.get(key))
                if parsed is not None:
                    actual_at = parsed
                    break

        status_code, status_label = normalize_svo_status(
            status_main,
            direction,
            actual_at=actual_at,
            planned_at=planned_at,
        )

        airline_code_clean = _clean_text(co.get("code")).upper()
        place = _clean_text(item.get("term")) or None
        gate = _clean_text(item.get("gate_id")) or None
        desk = _clean_text(item.get("chin_id")) or None
        aircraft = _clean_text(item.get("aircraft_type_name")) or None
        region = _clean_text(remote.get("region"))
        if region == "DOMESTIC":
            flight_type: str | None = "Внутренний"
        elif region:
            flight_type = "Международный"
        else:
            flight_type = None

        segment = "arrival" if direction is Direction.ARRIVAL else "departure"
        status_en, _, en_remark = _clean_text(
            item.get("vip_status_eng") or item.get("vip_status_chn")
        ).partition("~")

        details: dict[str, Any] = {
            "airline_en": None,
            "airport_en": _clean_text(remote.get("city_eng")) or None,
            "airport_code": _clean_text(remote.get("iata")) or None,
            "region": region or None,
            "flight_number_original": f"{airline_code_clean} {flight_number}".strip(),
            "flight_number_icao": None,
            "flight_type": flight_type,
            "aircraft_icao": None,
            "aircraft_type_id": _clean_text(item.get("aircraft_type_id")) or None,
            "registration": None,
            "codeshare_flights": [],
            "codeshare_airlines": [],
            "main_flight_id": _clean_text(item.get("main_flight")) or None,
            "check_in_starts_at": _clean_text(item.get("t_chin_start")) or None,
            "check_in_ends_at": _clean_text(item.get("t_chin_finish")) or None,
            "boarding_starts_at": _clean_text(item.get("t_boarding_start")) or None,
            "boarding_ends_at": _clean_text(item.get("t_bording_finish")) or None,
            "baggage_belt": _clean_text(item.get("bbel_id")) or None,
            "terminal_gate": _clean_text(item.get("term_gate")) or None,
            "gate": gate,
            "zone": None,
            "source": "sheremetyevo-vip",
            "source_date": day_date.isoformat(),
            "source_status_en": _clean_text(status_en) or None,
            "status_code": _clean_text(item.get("status_code")) or None,
            "status_id": _clean_text(item.get("status_id")) or None,
            "remark": status_remark or _clean_text(en_remark) or None,
            "extra_information": None,
            "way_time": _clean_text(item.get("way_time")) or None,
            "detail_url": f"{_DETAIL_BASE}/{segment}/flight/{external_id}/",
        }

        return ScheduleDraft(
            external_id=external_id,
            code=code,
            title=airline_name,
            origin=origin,
            destination=destination,
            place=place,
            planned_at=planned_at,
            actual_at=actual_at,
            status=status_code,
            status_label=status_label,
            status_raw=status_full or None,
            gate=gate,
            desk=desk,
            aircraft=aircraft,
            details=details,
        )

    def _parse_iso(self, value: Any) -> datetime | None:
        if not isinstance(value, str) or not value.strip():
            return None
        try:
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=self._tz)
        return parsed.astimezone(self._tz)
