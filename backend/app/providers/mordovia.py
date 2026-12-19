from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable
from datetime import date as date_type
from datetime import datetime, time as time_type, timedelta
from typing import Any
from urllib.parse import quote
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

_SESSION_URL = "https://aviamordovia.ru/"
_BOARD_URL = "https://aviamordovia.ru/passengers/information/timetable/"
_AJAX_URL = "https://aviamordovia.ru/ajax/ttable.php"
_COOKIE_DOMAIN = "aviamordovia.ru"

_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
_HEADERS = {
    "User-Agent": _USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8",
}
_AJAX_HEADERS = {
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "X-Requested-With": "XMLHttpRequest",
    "Referer": _BOARD_URL,
    "Origin": "https://aviamordovia.ru",
}

_DAY_PARAMS = {-1: "yesterday", 0: "today", 1: "tomorrow"}
_DAY_OFFSETS = (-1, 0, 1)
_CHALLENGE_MARKER = "gorizontal-vertikal"

_FLIGHT_NUMBER_RE = re.compile(
    r"^([A-Za-zА-Яа-я0-9]{2})\s*-?\s*(\d{1,5}[A-Za-zА-Яа-я]?)$"
)
_TIME_DATE_RE = re.compile(
    r"^(\d{1,2}):(\d{2})(?:\s*,?\s*(\d{1,2})\.(\d{1,2})(?:\.(\d{2,4}))?)?"
)
_DELAY_TIME_RE = re.compile(r"до\s+(\d{1,2}:\d{2})", re.IGNORECASE)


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


def _parse_flight_codes(raw: str) -> list[str]:
    codes: list[str] = []
    for part in raw.split("/"):
        normalized = _normalize_flight_number(part)
        if normalized and normalized not in codes:
            codes.append(normalized)
    return codes


def _get_jhash(b: int) -> int:
    x = 123456789
    k = 0
    for i in range(1677696):
        x = ((x + b) ^ (x + (x % 3) + (x % 17) + b) ^ i) % 16776960
        if x % 117 == 0:
            k = (k + 1) % 1111
    return k


def _parse_time_value(
    value: Any,
    reference_date: date_type,
    tz: ZoneInfo,
) -> tuple[datetime | None, bool]:
    text = _clean(value)
    if not text:
        return None, False
    match = _TIME_DATE_RE.match(text)
    if match is None:
        return None, False
    hour, minute = int(match.group(1)), int(match.group(2))
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None, False
    event_date = reference_date
    has_date = False
    if match.group(3) and match.group(4):
        day, month = int(match.group(3)), int(match.group(4))
        candidates: list[date_type] = []
        years = [reference_date.year]
        if match.group(5):
            year_value = int(match.group(5))
            years = [year_value if year_value > 100 else 2000 + year_value]
        else:
            years = [reference_date.year - 1, reference_date.year, reference_date.year + 1]
        for year in years:
            try:
                candidates.append(date_type(year, month, day))
            except ValueError:
                continue
        if candidates:
            event_date = min(
                candidates, key=lambda item: abs((item - reference_date).days)
            )
            has_date = True
    return datetime.combine(event_date, time_type(hour, minute), tzinfo=tz), has_date


def normalize_mordovia_status(
    status_raw: str,
    direction: Direction,
    *,
    planned_at: datetime,
    actual_at: datetime | None = None,
) -> tuple[StatusCode, str, datetime | None]:
    text = _clean(status_raw)
    low = text.lower().replace("ё", "е")

    if not text or low == "по расписанию":
        label = "Ожидается" if direction is Direction.ARRIVAL else "По расписанию"
        if actual_at is not None and actual_at > planned_at:
            return StatusCode.DELAYED, f"Задержан до {actual_at.strftime('%H:%M')}", actual_at
        return StatusCode.SCHEDULED, text or label, actual_at
    if "отмен" in low:
        return StatusCode.CANCELLED, "Отменён", None
    if "задерж" in low:
        match = _DELAY_TIME_RE.search(text)
        if actual_at is not None and actual_at > planned_at:
            return StatusCode.DELAYED, f"Задержан до {actual_at.strftime('%H:%M')}", actual_at
        if match is not None:
            return StatusCode.DELAYED, f"Задержан до {match.group(1)}", actual_at
        return StatusCode.DELAYED, text or "Задерживается", actual_at
    if "расчетное" in low:
        if actual_at is not None and actual_at > planned_at:
            return StatusCode.DELAYED, f"Задержан до {actual_at.strftime('%H:%M')}", actual_at
        return StatusCode.SCHEDULED, "По расписанию", actual_at
    if (
        "посадка окончена" in low
        or "посадка закончена" in low
        or "посадка завершена" in low
    ):
        return StatusCode.CHECK_IN_CLOSED, text, actual_at
    if "регистрац" in low:
        return StatusCode.CHECK_IN, text, actual_at
    if "посадк" in low:
        return StatusCode.CHECK_IN, text, actual_at
    if "вылетел" in low or "отправлен" in low:
        return StatusCode.DEPARTED, text, actual_at
    if (
        "прибыл" in low
        or "произвел посадку" in low
        or "совершил посадку" in low
        or "приземлил" in low
    ):
        return StatusCode.LANDED, text, actual_at
    if "в пути" in low or "летит" in low:
        return StatusCode.SCHEDULED, text, actual_at
    return StatusCode.UNKNOWN, text, actual_at


class SaranskAirportProvider(ScheduleProvider):
    source_id = "saransk-airport"
    source_name = "Аэропорт Саранск"
    source_url = _BOARD_URL
    city_id = "saransk"
    city_name = "Саранск"
    location_id = "skx"
    location_name = "Саранск"
    location_code = "SKX"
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
        self._session_ready = False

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

    @staticmethod
    def _is_challenge(response: httpx.Response) -> bool:
        content_type = response.headers.get("content-type", "").lower()
        if "json" in content_type:
            return False
        text = response.text
        return _CHALLENGE_MARKER in text and "__js_p_" in text

    def _set_cookie(self, client: httpx.AsyncClient, name: str, value: str) -> None:
        client.cookies.set(name, value, domain=_COOKIE_DOMAIN, path="/")

    def _solve_challenge(
        self,
        client: httpx.AsyncClient,
        response: httpx.Response,
    ) -> None:
        js_p = response.cookies.get("__js_p_")
        if not js_p:
            raise SourceDataError(
                "Мордовия: источник не выдал cookie для прохождения проверки"
            )
        try:
            code = int(js_p.split(",")[0])
        except ValueError as exc:
            raise SourceDataError(
                "Мордовия: некорректная cookie проверки источника"
            ) from exc
        self._set_cookie(client, "__js_p_", js_p)
        self._set_cookie(client, "__jhash_", str(_get_jhash(code)))
        self._set_cookie(client, "__jua_", quote(_USER_AGENT, safe="-._~"))

    async def _request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        **kwargs: Any,
    ) -> httpx.Response:
        client = self._get_client()
        request_headers = {**_HEADERS, **(headers or {})}
        for attempt in range(1, 6):
            response = await client.request(
                method, url, headers=request_headers, **kwargs
            )
            if not self._is_challenge(response):
                return response
            self._solve_challenge(client, response)
            if attempt < 5:
                await asyncio.sleep(self._retry_delay * attempt)
        raise SourceUnavailableError(
            "Не удалось пройти проверку источника аэропорта Саранска"
        )

    async def _ensure_session(self) -> None:
        if self._session_ready:
            return
        response = await self._request("GET", _SESSION_URL)
        if response.status_code != 200:
            raise SourceUnavailableError(
                f"Не удалось открыть сайт аэропорта Саранска: HTTP {response.status_code}"
            )
        self._session_ready = True

    async def fetch(self, feed: ProviderFeed) -> list[ScheduleDraft]:
        if feed.direction is None or feed.key not in ("arrival", "departure"):
            raise SourceDataError(f"Неизвестный поток данных: {feed.key}")

        await self._ensure_session()
        base_date = self._today()
        drafts: list[ScheduleDraft] = []
        seen: set[str] = set()
        for offset in _DAY_OFFSETS:
            day_date = base_date + timedelta(days=offset)
            payload = await self._fetch_day_payload(day_date)
            key = "DEPARTURES" if feed.direction is Direction.DEPARTURE else "ARRIVALS"
            html = payload.get(key)
            if not isinstance(html, str):
                raise SourceDataError(
                    "Мордовия: в ответе источника отсутствует таблица рейсов"
                )
            for item in self._parse_html(html, feed.direction, day_date):
                if item.external_id in seen:
                    continue
                seen.add(item.external_id)
                drafts.append(item)
        return drafts

    async def _fetch_day_payload(self, day_date: date_type) -> dict[str, Any]:
        base_date = self._today()
        day_key = _DAY_PARAMS.get((day_date - base_date).days)
        if day_key is None:
            raise SourceDataError(
                f"Мордовия: неизвестный день для запроса {day_date.isoformat()}"
            )
        data = {"day": day_key, "items_count": "0", "template": "ajax"}
        last_problem = "неизвестная ошибка"

        for attempt in range(1, 4):
            try:
                response = await self._request(
                    "POST", _AJAX_URL, headers=_AJAX_HEADERS, data=data
                )
            except httpx.HTTPError as exc:
                last_problem = f"сервис источника недоступен ({type(exc).__name__})"
            else:
                if response.status_code == 200:
                    try:
                        payload = response.json()
                    except ValueError as exc:
                        raise SourceDataError(
                            "Мордовия: источник вернул некорректный JSON"
                        ) from exc
                    if not isinstance(payload, dict):
                        raise SourceDataError(
                            "Мордовия: источник вернул данные в неожиданном формате"
                        )
                    return payload
                last_problem = f"источник вернул HTTP {response.status_code}"
                if response.status_code < 500 and response.status_code != 429:
                    break
            if attempt < 3:
                await asyncio.sleep(self._retry_delay * attempt)
        raise SourceUnavailableError(
            f"Не удалось получить расписание Саранска: {last_problem}"
        )

    def _parse_html(
        self,
        html: str,
        direction: Direction,
        day_date: date_type,
    ) -> list[ScheduleDraft]:
        if not html.strip():
            return []
        soup = BeautifulSoup(html, "html.parser")
        drafts: list[ScheduleDraft] = []
        for article in soup.select("article.flight-item"):
            drafts.append(self._parse_article(article, direction, day_date))
        return drafts

    def _parse_article(
        self,
        article: Tag,
        direction: Direction,
        day_date: date_type,
    ) -> ScheduleDraft:
        fields: dict[str, str] = {}
        for li in article.select(".fi-info li"):
            name_node = li.select_one(".fi-info__name")
            value_node = li.select_one(".fi-info__value")
            if name_node is None or value_node is None:
                continue
            name = _clean(name_node.get_text(" ", strip=True)).rstrip(":")
            value = _clean(value_node.get_text(" ", strip=True))
            if name and value:
                fields[name] = value

        header = article.select_one(".fi-header")
        body = article.select_one(".fi-body")

        number_raw = fields.get("Номер рейса", "")
        if not number_raw and header is not None:
            number_node = header.select_one(".tth-flight")
            if number_node is not None:
                number_raw = _clean(number_node.get_text(" ", strip=True))
        if not number_raw:
            raise SourceDataError("Мордовия: не указан номер рейса")
        codes = _parse_flight_codes(number_raw)
        if not codes:
            raise SourceDataError("Мордовия: не указан номер рейса")

        planned_value = fields.get("По расписанию", "")
        if not planned_value and header is not None:
            time_node = header.select_one(".tth-time")
            if time_node is not None:
                planned_value = _clean(time_node.get_text(" ", strip=True))
        planned_at, _ = _parse_time_value(planned_value, day_date, self._tz)
        if planned_at is None:
            raise SourceDataError(
                f"Мордовия: некорректное плановое время у рейса {codes[0]}"
            )

        estimated_value = fields.get("Расчетное время", "")
        if not estimated_value and header is not None:
            count_node = header.select_one(".tth-time-count")
            if count_node is not None:
                estimated_value = _clean(count_node.get_text(" ", strip=True))
        actual_at, _ = _parse_time_value(estimated_value, planned_at.date(), self._tz)
        if actual_at is not None:
            if actual_at < planned_at - timedelta(hours=12):
                actual_at += timedelta(days=1)
            elif actual_at > planned_at + timedelta(hours=12):
                actual_at -= timedelta(days=1)

        status_raw = ""
        if header is not None:
            status_node = header.select_one(".tth-status")
            if status_node is not None:
                status_raw = _clean(status_node.get_text(" ", strip=True))
        status_code, status_label, actual_at = normalize_mordovia_status(
            status_raw,
            direction,
            planned_at=planned_at,
            actual_at=actual_at,
        )

        title_text = ""
        if body is not None:
            title_node = body.select_one(".fi-title")
            if title_node is not None:
                title_text = _clean(title_node.get_text(" ", strip=True))
        remote_city = ""
        if header is not None:
            dest_node = header.select_one(".tth-destination")
            if dest_node is not None:
                remote_city = _clean(dest_node.get_text(" ", strip=True))
        if "→" in title_text:
            origin, destination = [
                part.strip() for part in title_text.split("→", 1)
            ]
        elif direction is Direction.ARRIVAL:
            origin, destination = remote_city or None, self.city_name
        else:
            origin, destination = self.city_name, remote_city or None

        terminal = fields.get("Терминал", "")
        if not terminal and header is not None:
            terminal_node = header.select_one(".tth-terminal")
            if terminal_node is not None:
                terminal = _clean(terminal_node.get_text(" ", strip=True))
        terminal = terminal or None

        airline = fields.get("Авиакомпания", "") or "Авиакомпания не указана"
        aircraft = fields.get("Тип ВС", "") or None
        desk = fields.get("Стойка регистрации", "") or None
        belt = fields.get("Лента выдачи багажа", "") or None
        sector = fields.get("Сектор выхода на посадку", "") or None
        gate = sector if direction is Direction.DEPARTURE else None
        check_in_starts_at = fields.get("Начало регистрации", "") or None
        boarding_starts_at = fields.get("Посадка на борт", "") or None

        slug = re.sub(r"[^0-9A-Za-zА-Яа-я]+", "", codes[0]).lower()
        external_id = f"{slug}-{planned_at.strftime('%Y%m%d-%H%M')}"

        details: dict[str, Any] = {
            "airline_en": None,
            "airport_en": None,
            "airport_code": None,
            "flight_number_original": number_raw,
            "flight_number_icao": None,
            "flight_type": None,
            "aircraft_icao": None,
            "aircraft_type_id": None,
            "registration": None,
            "codeshare_flights": codes[1:],
            "codeshare_airlines": [],
            "main_flight_id": None,
            "check_in_starts_at": check_in_starts_at,
            "check_in_ends_at": None,
            "boarding_starts_at": boarding_starts_at,
            "boarding_ends_at": None,
            "baggage_belt": belt if direction is Direction.ARRIVAL else None,
            "terminal_gate": None,
            "gate": gate,
            "zone": None,
            "source": "mordovia-board",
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
