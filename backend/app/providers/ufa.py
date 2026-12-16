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
from bs4 import BeautifulSoup, Tag

from app.domain.models import Direction, ScheduleDraft, StatusCode, TransportKind
from app.providers.base import (
    ProviderFeed,
    ScheduleProvider,
    SourceDataError,
    SourceUnavailableError,
)

logger = logging.getLogger(__name__)

_BOARD_URL = "https://airportufa.ru/scoreboard/"
_ARRIVAL_URL = "https://airportufa.ru/scoreboard/arrival/"
_DETAIL_BASE = "https://airportufa.ru"

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8",
}

# Онлайн-табло Уфы отдаёт вчера / сегодня / завтра.
_DAY_OFFSETS = (-1, 0, 1)

_TIME_RE = re.compile(r"^(\d{1,2}):(\d{2})$")
_SLUG_RE = re.compile(r"/scoreboard/flight/([A-Za-z0-9_-]+)/")
_FLIGHT_NUMBER_RE = re.compile(r"^\s*([A-Z0-9]{2,3})\s*-\s*(\d{1,4}[A-Z]?)\s*$", re.IGNORECASE)
_DELAY_RE = re.compile(r"до\s+(\d{1,2}:\d{2})", re.IGNORECASE)
_DESK_PREFIX_RE = re.compile(r"^стойк[аи]\s*", re.IGNORECASE)


def _clean(value: Any) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value).replace("\xa0", " ")).strip()


def _normalize_flight_number(raw: str) -> str:
    text = _clean(raw)
    match = _FLIGHT_NUMBER_RE.match(text)
    if match is None:
        return text
    return f"{match.group(1).upper()} {match.group(2).upper()}"


def _normalize_desk(raw: str) -> str | None:
    value = _clean(raw)
    if not value:
        return None
    value = _DESK_PREFIX_RE.sub("", value)
    value = ", ".join(part.strip() for part in value.split(",") if part.strip())
    return value or None


def _parse_clock(text: str) -> time_type | None:
    match = _TIME_RE.match(text.strip())
    if match is None:
        return None
    hour, minute = int(match.group(1)), int(match.group(2))
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return time_type(hour, minute)


def normalize_ufa_status(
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
        if (
            actual_at is not None
            and planned_at is not None
            and actual_at > planned_at
        ):
            return StatusCode.DELAYED, f"Задержан до {actual_at.strftime('%H:%M')}"
        match = _DELAY_RE.search(text)
        if match is not None:
            return StatusCode.DELAYED, f"Задержан до {match.group(1)}"
        return StatusCode.DELAYED, text or "Задерживается"
    if low.startswith("ожидается") or low.startswith("по расписанию"):
        if (
            actual_at is not None
            and planned_at is not None
            and actual_at > planned_at
        ):
            return StatusCode.DELAYED, text
        return StatusCode.SCHEDULED, text

    if direction is Direction.ARRIVAL:
        if (
            "прилетел" in low
            or "прибыл" in low
            or "приземлился" in low
            or "совершил посадку" in low
        ):
            return StatusCode.LANDED, text
        if "выдача багажа" in low:
            return StatusCode.LANDED, "Выдача багажа"
        if "в пути" in low or "в полете" in low or "летит" in low:
            return StatusCode.SCHEDULED, text
        return StatusCode.UNKNOWN, text

    if "вылетел" in low or "отправлен" in low:
        return StatusCode.DEPARTED, text
    if "в полете" in low or "летит" in low or "направлен" in low:
        return StatusCode.DEPARTED, text
    if "посадка закончена" in low or "посадка завершена" in low:
        return StatusCode.CHECK_IN_CLOSED, "Посадка закончена"
    if "идет регистрация" in low or "регистрация идет" in low:
        return StatusCode.CHECK_IN, "Идёт регистрация"
    if "регистрация" in low:
        return StatusCode.CHECK_IN, text
    if "ожидание посадки" in low:
        return StatusCode.CHECK_IN, "Ожидание посадки"
    if "посадка" in low:
        return StatusCode.CHECK_IN, text
    return StatusCode.UNKNOWN, text


class UfaAirportProvider(ScheduleProvider):
    source_id = "ufa-airport"
    source_name = "Аэропорт Уфа"
    source_url = _BOARD_URL
    city_id = "ufa"
    city_name = "Уфа"
    location_id = "ufa"
    location_name = "Уфа"
    location_code = "UFA"
    timezone = "Asia/Yekaterinburg"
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
            html = await self._fetch_html(feed.direction, day_date)
            drafts.extend(self._parse_html(html, feed.direction, day_date))
        return drafts

    async def _fetch_html(
        self,
        direction: Direction,
        day_date: date_type,
    ) -> str:
        client = self._get_client()
        url = _ARRIVAL_URL if direction is Direction.ARRIVAL else _BOARD_URL
        params = {"filter_date": day_date.strftime("%d.%m.%Y")}
        last_problem = "неизвестная ошибка"

        for attempt in range(1, 4):
            try:
                response = await client.get(url, params=params, headers=_HEADERS)
            except httpx.HTTPError as exc:
                last_problem = f"сервис источника недоступен ({type(exc).__name__})"
            else:
                if response.status_code == 200:
                    return response.text
                last_problem = f"источник вернул HTTP {response.status_code}"
                if response.status_code < 500 and response.status_code != 429:
                    break
            if attempt < 3:
                await asyncio.sleep(self._retry_delay * attempt)

        raise SourceUnavailableError(
            f"Не удалось получить расписание Уфы: {last_problem}"
        )

    def _parse_html(
        self,
        html: str,
        direction: Direction,
        day_date: date_type,
    ) -> list[ScheduleDraft]:
        soup = BeautifulSoup(html, "html.parser")
        if (
            soup.select_one(".b-scoreboard") is None
            and soup.select_one(".js-flights-container") is None
        ):
            raise SourceDataError("Уфа: источник вернул страницу без табло")

        drafts: list[ScheduleDraft] = []
        for card in soup.select("a.b-scoreboard-card"):
            drafts.append(self._parse_card(card, direction, day_date))
        return drafts

    def _parse_card(
        self,
        card: Tag,
        direction: Direction,
        day_date: date_type,
    ) -> ScheduleDraft:
        href = str(card.get("href") or "")
        slug_match = _SLUG_RE.search(href)
        if slug_match is None:
            raise SourceDataError("Уфа: у рейса отсутствует идентификатор")
        external_id = slug_match.group(1)

        current_node = card.select_one(".b-scoreboard-card__date-current")
        old_node = card.select_one(".b-scoreboard-card__date-old")
        current_text = (
            _clean(current_node.get_text(" ", strip=True)) if current_node else ""
        )
        old_text = _clean(old_node.get_text(" ", strip=True)) if old_node else ""

        actual_clock = _parse_clock(current_text)
        planned_clock = _parse_clock(old_text) if old_text else actual_clock
        if actual_clock is None or planned_clock is None:
            raise SourceDataError(
                f"Уфа: некорректное время у рейса {external_id}"
            )

        planned_at = datetime.combine(day_date, planned_clock, tzinfo=self._tz)
        actual_at = datetime.combine(day_date, actual_clock, tzinfo=self._tz)
        # Ночные рейсы: фактическое время может относиться к соседним суткам.
        if actual_at < planned_at - timedelta(hours=12):
            actual_at += timedelta(days=1)
        elif actual_at > planned_at + timedelta(hours=12):
            actual_at -= timedelta(days=1)

        city_cell = card.select_one(".b-scoreboard-card__td_city")
        title_node = city_cell.select_one(".b-scoreboard-card__title") if city_cell else None
        label_node = city_cell.select_one(".b-scoreboard-card__label") if city_cell else None
        remote_city = _clean(title_node.get_text(" ", strip=True)) if title_node else ""
        remote_code = _clean(label_node.get_text(" ", strip=True)) if label_node else ""
        if not remote_city and city_cell is not None:
            remote_city = _clean(city_cell.get_text(" ", strip=True))
        if not remote_city:
            raise SourceDataError(f"Уфа: не указано направление у рейса {external_id}")
        if direction is Direction.ARRIVAL:
            origin, destination = remote_city, self.city_name
        else:
            origin, destination = self.city_name, remote_city

        number_raw = _td_info(card, "number")
        if not number_raw:
            raise SourceDataError(f"Уфа: не указан номер рейса {external_id}")
        code = _normalize_flight_number(number_raw)

        airline = _td_info(card, "company") or "Авиакомпания не указана"
        terminal = _td_info(card, "terminal") or None
        landing = _td_info(card, "landing")
        gate = (
            landing
            if direction is Direction.DEPARTURE and landing not in ("", "-")
            else None
        )

        status_raw, desk = self._parse_status_cell(card)
        aircraft = _td_info(card, "flight") or None
        duration = _td_info(card, "duration") or None

        status_code, status_label = normalize_ufa_status(
            status_raw,
            direction,
            actual_at=actual_at,
            planned_at=planned_at,
        )
        if status_code is StatusCode.CANCELLED:
            actual_at = None

        codeshare_flights: list[str] = []
        for item in card.select(".b-scoreboard-card__footer-item"):
            value = _clean(item.get_text(" ", strip=True))
            if value and value not in codeshare_flights:
                codeshare_flights.append(value)

        details: dict[str, Any] = {
            "airline_en": None,
            "airport_en": None,
            "airport_code": remote_code or None,
            "flight_number_original": number_raw,
            "flight_number_icao": None,
            "flight_type": None,
            "aircraft_icao": None,
            "aircraft_type_id": None,
            "registration": None,
            "codeshare_flights": codeshare_flights,
            "codeshare_airlines": [],
            "main_flight_id": None,
            "check_in_starts_at": None,
            "check_in_ends_at": None,
            "boarding_starts_at": None,
            "boarding_ends_at": None,
            "baggage_belt": None,
            "terminal_gate": None,
            "gate": gate,
            "zone": None,
            "source": "ufa-scoreboard",
            "source_date": day_date.isoformat(),
            "source_status_en": None,
            "remark": None,
            "extra_information": None,
            "way_time": duration,
            "detail_url": f"{_DETAIL_BASE}/scoreboard/flight/{external_id}/",
        }

        return ScheduleDraft(
            external_id=external_id,
            code=code,
            title=airline,
            origin=origin,
            destination=destination,
            place=terminal,
            planned_at=planned_at,
            actual_at=actual_at,
            status=status_code,
            status_label=status_label,
            status_raw=status_raw or None,
            gate=gate,
            desk=desk,
            aircraft=aircraft,
            details=details,
        )

    @staticmethod
    def _parse_status_cell(card: Tag) -> tuple[str, str | None]:
        cell = card.select_one(".b-scoreboard-card__td_status")
        if cell is None:
            return "", None
        registration = cell.select_one(".b-scoreboard-card__registration")
        registration_text = (
            _clean(registration.get_text(" ", strip=True))
            if registration is not None
            else ""
        )
        strong = cell.select_one("strong")
        if strong is not None:
            status = _clean(strong.get_text(" ", strip=True))
        else:
            info = cell.select_one(".b-scoreboard-card__info")
            node = info if info is not None else cell
            status = _clean(node.get_text(" ", strip=True))
            if registration_text:
                status = _clean(status.replace(registration_text, ""))
        return status, _normalize_desk(registration_text)


def _td_info(card: Tag, suffix: str) -> str:
    cell = card.select_one(f".b-scoreboard-card__td_{suffix}")
    if cell is None:
        return ""
    info = cell.select_one(".b-scoreboard-card__info")
    node = info if info is not None else cell
    return _clean(node.get_text(" ", strip=True))
