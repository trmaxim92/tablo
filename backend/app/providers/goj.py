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

_BOARD_URL = "https://ar-goj.ru/board/"
_DETAIL_BASE = "https://ar-goj.ru"

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8",
    "X-Requested-With": "XMLHttpRequest",
}

# Онлайн-табло аэропорта Нижнего Новгорода отдаёт вчера / сегодня / завтра.
_DAY_OFFSETS = (-1, 0, 1)
_DATE_PARAMS = {0: None, -1: "yesterday", 1: "tomorrow"}

_TIME_RE = re.compile(r"^(\d{1,2}):(\d{2})$")
_DAY_MONTH_RE = re.compile(r"^(\d{1,2})\.(\d{1,2})$")
_SLUG_RE = re.compile(r"/board/([A-Za-z0-9_-]+)/")
_FLIGHT_NUMBER_RE = re.compile(r"^\s*([A-Z0-9]{2,3})\s*-\s*(\d{1,4}[A-Z]?)\s*$", re.IGNORECASE)
_CODESHARE_NUMBER_RE = re.compile(r"\b([A-Z0-9]{2,3}-\d{1,4}[A-Z]?)\b", re.IGNORECASE)
_DELAY_RE = re.compile(r"до\s+(\d{1,2}:\d{2})", re.IGNORECASE)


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


def _parse_clock(text: str) -> time_type | None:
    match = _TIME_RE.match(text.strip())
    if match is None:
        return None
    hour, minute = int(match.group(1)), int(match.group(2))
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return time_type(hour, minute)


def normalize_goj_status(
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
        match = _DELAY_RE.search(text)
        if match is not None:
            return StatusCode.DELAYED, f"Задержан до {match.group(1)}"
        return StatusCode.DELAYED, text or "Задерживается"
    if low.startswith("ожидается"):
        if actual_at is not None and planned_at is not None and actual_at > planned_at:
            return StatusCode.DELAYED, text
        return StatusCode.SCHEDULED, text

    if direction is Direction.ARRIVAL:
        if (
            "прибыл" in low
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


class NizhnyNovgorodProvider(ScheduleProvider):
    source_id = "nnov-goj"
    source_name = "Аэропорт Нижний Новгород (Стригино)"
    source_url = _BOARD_URL
    city_id = "nizhny-novgorod"
    city_name = "Нижний Новгород"
    location_id = "goj"
    location_name = "Стригино"
    location_code = "GOJ"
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
            params: dict[str, str] = {}
            if feed.direction is Direction.ARRIVAL:
                params["type"] = "arr"
            date_param = _DATE_PARAMS[offset]
            if date_param is not None:
                params["date"] = date_param
            html = await self._fetch_html(params)
            drafts.extend(self._parse_html(html, feed.direction, day_date))
        return drafts

    async def _fetch_html(self, params: dict[str, str]) -> str:
        client = self._get_client()
        last_problem = "неизвестная ошибка"

        for attempt in range(1, 4):
            try:
                response = await client.get(_BOARD_URL, params=params, headers=_HEADERS)
            except httpx.HTTPError as exc:
                last_problem = f"сервис источника недоступен ({type(exc).__name__})"
            else:
                if response.status_code == 200:
                    return self._extract_html(response)
                last_problem = f"источник вернул HTTP {response.status_code}"
                if response.status_code < 500 and response.status_code != 429:
                    break
            if attempt < 3:
                await asyncio.sleep(self._retry_delay * attempt)

        raise SourceUnavailableError(
            f"Не удалось получить расписание Нижнего Новгорода: {last_problem}"
        )

    @staticmethod
    def _extract_html(response: httpx.Response) -> str:
        content_type = response.headers.get("content-type", "").lower()
        text = response.text
        if "json" in content_type or text.lstrip().startswith("{"):
            try:
                payload = response.json()
            except ValueError as exc:
                raise SourceDataError(
                    "Нижний Новгород: источник вернул некорректный JSON"
                ) from exc
            html = payload.get("html") if isinstance(payload, dict) else None
            if not isinstance(html, str):
                raise SourceDataError(
                    "Нижний Новгород: в ответе источника отсутствует разметка табло"
                )
            return html
        return text

    def _parse_html(
        self,
        html: str,
        direction: Direction,
        day_date: date_type,
    ) -> list[ScheduleDraft]:
        soup = BeautifulSoup(html, "html.parser")
        body = soup.select_one(".table-flex__body")
        if body is None:
            raise SourceDataError(
                "Нижний Новгород: источник вернул страницу без табло"
            )

        drafts: list[ScheduleDraft] = []
        for row in body.find_all("a", class_="table-flex__row", recursive=False):
            drafts.append(self._parse_row(row, direction, day_date))
        return drafts

    def _parse_row(
        self,
        row: Tag,
        direction: Direction,
        day_date: date_type,
    ) -> ScheduleDraft:
        href = str(row.get("href") or "")
        slug_match = _SLUG_RE.search(href)
        if slug_match is None:
            raise SourceDataError(
                "Нижний Новгород: у рейса отсутствует идентификатор"
            )
        external_id = slug_match.group(1)

        cells = row.find_all("div", class_="table-flex__td", recursive=False)
        if len(cells) < 6:
            raise SourceDataError(
                f"Нижний Новгород: некорректная строка рейса {external_id}"
            )

        planned_at = self._parse_time_cell(cells[0], day_date)
        if planned_at is None:
            raise SourceDataError(
                f"Нижний Новгород: некорректное плановое время у рейса {external_id}"
            )

        number_raw = _clean(cells[1].get_text(" ", strip=True))
        if not number_raw:
            raise SourceDataError(
                f"Нижний Новгород: не указан номер рейса {external_id}"
            )
        code = _normalize_flight_number(number_raw)

        airline = self._parse_airline(cells[2])
        remote_city, remote_code = self._parse_direction_cell(cells[3])
        if not remote_city:
            raise SourceDataError(
                f"Нижний Новгород: не указано направление у рейса {external_id}"
            )
        if direction is Direction.ARRIVAL:
            origin, destination = remote_city, self.city_name
        else:
            origin, destination = self.city_name, remote_city

        status_raw = _clean(cells[4].get_text(" ", strip=True))
        actual_at = self._parse_time_cell(cells[5], day_date)
        note = _clean(cells[6].get_text(" ", strip=True)) if len(cells) > 6 else ""

        codeshare_flights: list[str] = []
        if "совмещ" in note.lower():
            for match in _CODESHARE_NUMBER_RE.finditer(note):
                normalized = _normalize_flight_number(match.group(1))
                if normalized and normalized not in codeshare_flights:
                    codeshare_flights.append(normalized)

        status_code, status_label = normalize_goj_status(
            status_raw,
            direction,
            actual_at=actual_at,
            planned_at=planned_at,
        )
        if status_code is StatusCode.CANCELLED:
            actual_at = None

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
            "gate": None,
            "zone": None,
            "source": "goj-board",
            "source_date": day_date.isoformat(),
            "source_status_en": None,
            "remark": note or None,
            "extra_information": None,
            "detail_url": f"{_DETAIL_BASE}/board/{external_id}/",
        }

        return ScheduleDraft(
            external_id=external_id,
            code=code,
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
            aircraft=None,
            details=details,
        )

    @staticmethod
    def _parse_airline(cell: Tag) -> str:
        alt = cell.find(class_="table-aircompany-logo-alt")
        airline = _clean(alt.get_text(" ", strip=True)) if alt is not None else ""
        if not airline:
            logo = cell.find(class_="table-aircompany-logo")
            if logo is not None:
                airline = _clean(logo.get("title"))
        return airline or "Авиакомпания не указана"

    @staticmethod
    def _parse_direction_cell(cell: Tag) -> tuple[str, str]:
        city_span = cell.find("span", class_="board__text")
        code_span = cell.find("span", class_="board__text-extra")
        city = _clean(city_span.get_text(" ", strip=True)) if city_span is not None else ""
        code = _clean(code_span.get_text(" ", strip=True)) if code_span is not None else ""
        if not city:
            city = _clean(cell.get_text(" ", strip=True))
        return city, code

    def _parse_time_cell(self, cell: Tag, day_date: date_type) -> datetime | None:
        time_span = cell.find("span", class_="board__text")
        if time_span is None:
            return None
        clock = _parse_clock(_clean(time_span.get_text(" ", strip=True)))
        if clock is None:
            return None

        date_span = cell.find("span", class_="board__text-extra")
        date_text = (
            _clean(date_span.get_text(" ", strip=True)) if date_span is not None else ""
        )
        event_date = self._parse_day_month(date_text, day_date) or day_date
        return datetime.combine(event_date, clock, tzinfo=self._tz)

    @staticmethod
    def _parse_day_month(text: str, reference: date_type) -> date_type | None:
        match = _DAY_MONTH_RE.match(text)
        if match is None:
            return None
        day, month = int(match.group(1)), int(match.group(2))
        candidates: list[date_type] = []
        for year in (reference.year - 1, reference.year, reference.year + 1):
            try:
                candidates.append(date_type(year, month, day))
            except ValueError:
                continue
        if not candidates:
            return None
        return min(candidates, key=lambda value: abs((value - reference).days))
