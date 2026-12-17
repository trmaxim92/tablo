from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable
from datetime import date as date_type
from datetime import datetime, time as time_type, timedelta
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

_BOARD_URL = "https://arh.aero/tablo-reysov"
_API_URL = "https://arh.aero/api/flights/online"

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json",
    "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8",
    "Referer": _BOARD_URL,
}

# Онлайн-табло Архангельска отдаёт вчера / сегодня / завтра.
_DAY_OFFSETS = (-1, 0, 1)
_PAGE_LIMIT = 1000
_MAX_ITEMS = 5000

_TIME_RE = re.compile(r"^(\d{1,2}):(\d{2})(?::(\d{2}))?$")
_DELAY_TIME_RE = re.compile(r"до\s+(\d{1,2}:\d{2})", re.IGNORECASE)
_EXPECTED_TIME_RE = re.compile(r"ожидается\s+в\s+(\d{1,2}:\d{2})", re.IGNORECASE)
_FLIGHT_TOKEN_RE = re.compile(
    r"^([A-Za-zА-Яа-я0-9]{2})\s*-?\s*(\d{1,5}[A-Za-zА-Яа-я]?)$"
)


def _clean(value: Any) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value).replace("\xa0", " ")).strip()


def _normalize_flight_number(raw: str) -> str:
    text = _clean(raw)
    match = _FLIGHT_TOKEN_RE.match(text)
    if match is None:
        return text
    return f"{match.group(1).upper()} {match.group(2).upper()}"


def _parse_flight_codes(raw: str) -> list[str]:
    codes: list[str] = []
    for part in raw.split("/"):
        normalized = _normalize_flight_number(part)
        if normalized and normalized not in codes:
            codes.append(normalized)
    return codes


def _parse_clock(value: Any) -> time_type | None:
    text = _clean(value)
    if not text:
        return None
    match = _TIME_RE.match(text)
    if match is None:
        return None
    hour, minute = int(match.group(1)), int(match.group(2))
    second = int(match.group(3)) if match.group(3) else 0
    if not (0 <= hour <= 23 and 0 <= minute <= 59 and 0 <= second <= 59):
        return None
    return time_type(hour, minute, second)


def _parse_date(value: Any) -> date_type | None:
    text = _clean(value)
    if not text:
        return None
    try:
        return date_type.fromisoformat(text[:10])
    except ValueError:
        return None


def _clock_on_date(
    clock_text: str,
    planned_at: datetime,
    tz: ZoneInfo,
) -> datetime | None:
    clock = _parse_clock(clock_text)
    if clock is None:
        return None
    result = datetime.combine(planned_at.date(), clock, tzinfo=tz)
    if result < planned_at - timedelta(hours=12):
        result += timedelta(days=1)
    return result


def normalize_arh_status(
    status_raw: str,
    direction: Direction,
    *,
    planned_at: datetime,
    tz: ZoneInfo,
    actual_at: datetime | None = None,
) -> tuple[StatusCode, str, datetime | None]:
    text = _clean(status_raw)
    low = text.lower().replace("ё", "е")

    if not text:
        label = "Ожидается" if direction is Direction.ARRIVAL else "По расписанию"
        return StatusCode.SCHEDULED, label, actual_at
    if "отмен" in low:
        return StatusCode.CANCELLED, "Отменён", None
    if "задерж" in low:
        if direction is Direction.DEPARTURE:
            match = _DELAY_TIME_RE.search(text)
            if match is not None:
                delayed_at = _clock_on_date(match.group(1), planned_at, tz)
                if delayed_at is not None:
                    return (
                        StatusCode.DELAYED,
                        f"Задержан до {delayed_at.strftime('%H:%M')}",
                        delayed_at,
                    )
        return StatusCode.DELAYED, text, actual_at
    if "ожидается в" in low:
        match = _EXPECTED_TIME_RE.search(text)
        if match is not None:
            expected_at = _clock_on_date(match.group(1), planned_at, tz)
            if expected_at is not None:
                if expected_at > planned_at:
                    return StatusCode.DELAYED, text, expected_at
                return StatusCode.SCHEDULED, text, expected_at
        return StatusCode.SCHEDULED, text, actual_at
    if "посадка закончена" in low or "посадка завершена" in low:
        return StatusCode.CHECK_IN_CLOSED, "Посадка закончена", actual_at
    if "идет регистрация" in low or "регистрация идет" in low:
        return StatusCode.CHECK_IN, "Идёт регистрация", actual_at
    if direction is Direction.ARRIVAL and (
        "произвел посадку" in low
        or "совершил посадку" in low
        or "приземлил" in low
        or "прибыл" in low
    ):
        return StatusCode.LANDED, text, actual_at

    if "регистрац" in low:
        return StatusCode.CHECK_IN, text, actual_at
    if direction is Direction.ARRIVAL:
        if "в пути" in low or "летит" in low or "в полете" in low:
            return StatusCode.SCHEDULED, text, actual_at
        return StatusCode.UNKNOWN, text, actual_at

    if (
        "отправлен" in low
        or "вылетел" in low
        or "в пути" in low
        or "летит" in low
        or "направлен" in low
    ):
        return StatusCode.DEPARTED, text, actual_at
    if "посадк" in low:
        return StatusCode.CHECK_IN, text, actual_at
    return StatusCode.UNKNOWN, text, actual_at


class ArkhangelskProvider(ScheduleProvider):
    source_id = "arh-airport"
    source_name = "Аэропорт Архангельск (Талаги)"
    source_url = _BOARD_URL
    city_id = "arkhangelsk"
    city_name = "Архангельск"
    location_id = "arh"
    location_name = "Талаги"
    location_code = "ARH"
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
        client: httpx.AsyncClient | None = None,
        today: Callable[[], date_type] | None = None,
    ) -> None:
        self._tz = ZoneInfo(self.timezone)
        self._timeout = timeout
        self._retry_delay = retry_delay
        self._client = client
        self._owns_client = client is None
        self._today = today or (lambda: datetime.now(self._tz).date())

    async def aclose(self) -> None:
        if self._client is not None and self._owns_client:
            await self._client.aclose()
        self._client = None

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
            items = await self._fetch_day(feed.direction, day_date)
            for item in items:
                drafts.append(self._parse_item(item, feed.direction, day_date))
        return drafts

    async def _fetch_day(
        self,
        direction: Direction,
        day_date: date_type,
    ) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        offset = 0
        while len(items) < _MAX_ITEMS:
            payload = await self._fetch_page(direction, day_date, offset)
            embedded = payload.get("_embedded")
            page_items = embedded.get("items") if isinstance(embedded, dict) else None
            if not isinstance(page_items, list):
                raise SourceDataError(
                    "Архангельск: в ответе источника отсутствует список рейсов"
                )
            total = payload.get("total")
            if not page_items:
                break
            for raw_item in page_items:
                if not isinstance(raw_item, dict):
                    raise SourceDataError(
                        "Архангельск: некорректная запись рейса в ответе источника"
                    )
                items.append(raw_item)
                if len(items) >= _MAX_ITEMS:
                    break
            offset += len(page_items)
            if not isinstance(total, int) or offset >= total:
                break
        return items

    async def _fetch_page(
        self,
        direction: Direction,
        day_date: date_type,
        offset: int,
    ) -> dict[str, Any]:
        client = self._get_client()
        params = {
            "type": direction.value,
            "date": day_date.isoformat(),
            "offset": offset,
            "limit": _PAGE_LIMIT,
        }
        last_problem = "неизвестная ошибка"

        for attempt in range(1, 4):
            try:
                response = await client.get(_API_URL, params=params, headers=_HEADERS)
            except httpx.HTTPError as exc:
                last_problem = f"сервис источника недоступен ({type(exc).__name__})"
            else:
                if response.status_code == 200:
                    try:
                        payload = response.json()
                    except ValueError as exc:
                        raise SourceDataError(
                            "Архангельск: источник вернул некорректный JSON"
                        ) from exc
                    if not isinstance(payload, dict):
                        raise SourceDataError(
                            "Архангельск: источник вернул данные в неожиданном формате"
                        )
                    return payload
                last_problem = f"источник вернул HTTP {response.status_code}"
                if response.status_code < 500 and response.status_code != 429:
                    break
            if attempt < 3:
                await asyncio.sleep(self._retry_delay * attempt)

        raise SourceUnavailableError(
            f"Не удалось получить расписание Архангельска: {last_problem}"
        )

    def _parse_item(
        self,
        item: dict[str, Any],
        direction: Direction,
        day_date: date_type,
    ) -> ScheduleDraft:
        raw_id = item.get("id")
        if raw_id is None or not str(raw_id).strip():
            raise SourceDataError("Архангельск: у рейса отсутствует идентификатор")
        external_id = str(raw_id).strip()

        raw_flight = _clean(item.get("flight"))
        if not raw_flight:
            raise SourceDataError(
                f"Архангельск: не указан номер рейса {external_id}"
            )
        codes = _parse_flight_codes(raw_flight)
        if not codes:
            raise SourceDataError(
                f"Архангельск: не указан номер рейса {external_id}"
            )

        planned_date = _parse_date(item.get("sd1")) or day_date
        planned_clock = _parse_clock(item.get("st1"))
        if planned_clock is None:
            raise SourceDataError(
                f"Архангельск: некорректное плановое время у рейса {external_id}"
            )
        planned_at = datetime.combine(planned_date, planned_clock, tzinfo=self._tz)

        actual_clock = _parse_clock(item.get("at1"))
        actual_from_at: datetime | None = None
        if actual_clock is not None:
            actual_date = _parse_date(item.get("ad1")) or planned_date
            actual_from_at = datetime.combine(
                actual_date, actual_clock, tzinfo=self._tz
            )
            if actual_from_at < planned_at - timedelta(hours=12):
                actual_from_at += timedelta(days=1)
            elif actual_from_at > planned_at + timedelta(hours=12):
                actual_from_at -= timedelta(days=1)

        status_raw = _clean(item.get("remark"))
        status_code, status_label, actual_at = normalize_arh_status(
            status_raw,
            direction,
            planned_at=planned_at,
            tz=self._tz,
            actual_at=actual_from_at,
        )

        if direction is Direction.ARRIVAL:
            origin = _clean(item.get("airport_departure")) or None
            destination: str | None = self.city_name
        else:
            origin = self.city_name
            destination = _clean(item.get("airport_arrival")) or None

        airline = _clean(item.get("company")) or "Авиакомпания не указана"
        aircraft = _clean(item.get("craft")) or None

        details: dict[str, Any] = {
            "airline_en": None,
            "airport_en": None,
            "airport_code": None,
            "flight_number_original": raw_flight,
            "flight_number_icao": None,
            "flight_type": None,
            "aircraft_icao": None,
            "aircraft_type_id": None,
            "registration": None,
            "codeshare_flights": codes[1:],
            "codeshare_airlines": [],
            "main_flight_id": None,
            "check_in_starts_at": None,
            "check_in_ends_at": None,
            "boarding_starts_at": None,
            "boarding_ends_at": None,
            "baggage_belt": None,
            "terminal_gate": None,
            "gate": None,
            "zone": None,
            "source": "arh-tablo",
            "source_date": day_date.isoformat(),
            "source_status_en": None,
            "remark": status_raw or None,
            "extra_information": None,
            "detail_url": _BOARD_URL,
        }

        return ScheduleDraft(
            external_id=external_id,
            code=codes[0],
            title=airline,
            origin=origin,
            destination=destination,
            place=None,
            planned_at=planned_at,
            actual_at=actual_at,
            status=status_code,
            status_label=status_label,
            status_raw=status_raw or None,
            gate=None,
            desk=None,
            aircraft=aircraft,
            details=details,
        )
