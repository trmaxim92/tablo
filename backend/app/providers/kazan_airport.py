from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime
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

_REALAUTH_RE = re.compile(r"realauth=([A-Za-z0-9_-]+)")
_RANGE_RE = re.compile(r"^(\S+)\s*-\s*(?:-\s*)*(\S+)$")
_DATETIME_FORMATS = ("%d.%m.%Y %H:%M", "%d.%m.%Y %H:%M:%S")

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/142.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8",
}


def _clean_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _normalize_list_field(value: Any) -> str | None:
    text = _clean_str(value)
    if text is None:
        return None
    parts: list[str] = []
    for part in text.split(","):
        cleaned = re.sub(r"\s+", " ", part).strip()
        if not cleaned:
            continue
        # Источник иногда отдаёт диапазоны вида «4 -  7» или «41 - -  45».
        match = _RANGE_RE.match(cleaned)
        if match and match.group(1) != match.group(2):
            cleaned = f"{match.group(1)}–{match.group(2)}"
        parts.append(cleaned)
    return ", ".join(parts) or None


def _as_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


class KazanAirportProvider(ScheduleProvider):
    source_id = "kazan-airport"
    source_name = "Аэропорт Казань"
    source_url = "https://kazan.aero/on-line-schedule/"
    city_id = "kazan"
    city_name = "Казань"
    location_id = "kzn"
    location_name = "Казань"
    location_code = "KZN"
    timezone = "Europe/Moscow"
    kind = TransportKind.PLANE
    feeds = (
        ProviderFeed("arrival", Direction.ARRIVAL),
        ProviderFeed("departure", Direction.DEPARTURE),
    )

    ENDPOINTS = {
        "arrival": "https://kazan.aero/json/dla.json",
        "departure": "https://kazan.aero/json/dld.json",
    }
    REFERERS = {
        "arrival": "https://kazan.aero/on-line-schedule/arrival/",
        "departure": "https://kazan.aero/on-line-schedule/",
    }

    def __init__(
        self,
        *,
        timeout: float = 15.0,
        retry_delay: float = 0.4,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._tz = ZoneInfo(self.timezone)
        self._timeout = timeout
        self._retry_delay = retry_delay
        self._client = client
        self._owns_client = client is None
        self._realauth: str | None = None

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
        if feed.key not in self.ENDPOINTS:
            raise SourceDataError(f"Неизвестный поток данных: {feed.key}")
        if feed.direction is None:
            raise SourceDataError(f"Для потока {feed.key} не задано направление")

        payload = await self._request_json(
            self.ENDPOINTS[feed.key],
            self.REFERERS[feed.key],
        )
        if not isinstance(payload, list):
            raise SourceDataError("Источник вернул JSON не в виде списка рейсов")

        drafts: list[ScheduleDraft] = []
        skipped = 0
        for raw in payload:
            if not isinstance(raw, dict):
                skipped += 1
                continue
            try:
                drafts.append(self._parse_flight(raw, feed.direction))
            except (KeyError, TypeError, ValueError) as exc:
                skipped += 1
                logger.warning("Пропущена некорректная запись рейса: %s", exc)

        if payload and not drafts:
            raise SourceDataError("Не удалось разобрать ни одну запись расписания")
        if skipped:
            logger.warning(
                "Казань (%s): пропущено записей — %d из %d",
                feed.key,
                skipped,
                len(payload),
            )
        return drafts

    async def _request_json(self, url: str, referer: str) -> Any:
        client = self._get_client()
        last_problem = "неизвестная ошибка"

        for attempt in range(1, 4):
            headers = {**_HEADERS, "Referer": referer}
            try:
                response = await client.get(url, headers=headers)
            except httpx.HTTPError as exc:
                raise SourceUnavailableError(
                    f"Сервис источника недоступен: {type(exc).__name__}"
                ) from exc

            content_type = response.headers.get("content-type", "").lower()

            if response.status_code == 200 and "json" in content_type:
                try:
                    return response.json()
                except ValueError as exc:
                    raise SourceDataError("Источник вернул некорректный JSON") from exc

            # WAF отдаёт 395-байтную HTML-заглушку, которая через JS ставит cookie realauth.
            match = _REALAUTH_RE.search(response.text)
            if match:
                self._realauth = match.group(1)
                client.cookies.set("realauth", self._realauth)
                if attempt < 3:
                    await asyncio.sleep(self._retry_delay * attempt)
                    continue
                last_problem = "не удалось пройти проверку realauth"
                break

            if response.status_code == 200:
                body = response.text.lstrip()
                if body.startswith("[") or body.startswith("{"):
                    try:
                        return response.json()
                    except ValueError:
                        pass
                last_problem = (
                    f"неожиданный ответ источника (HTTP 200, Content-Type: "
                    f"{content_type or 'не указан'})"
                )
            else:
                last_problem = f"источник вернул HTTP {response.status_code}"

            if attempt < 3:
                await asyncio.sleep(self._retry_delay * attempt)

        raise SourceUnavailableError(f"Не удалось получить расписание: {last_problem}")

    def _parse_flight(self, raw: dict[str, Any], direction: Direction) -> ScheduleDraft:
        if direction is Direction.ARRIVAL:
            plan_field, fact_field = "plan_arrival", "fact_arrival"
            airport_ru_field, airport_en_field = "air_dep_ru", "air_dep_en"
            origin, destination = self._airport_name(raw, airport_ru_field, airport_en_field), self.city_name
        else:
            plan_field, fact_field = "plan_departure", "fact_departure"
            airport_ru_field, airport_en_field = "air_arr_ru", "air_arr_en"
            origin, destination = self.city_name, self._airport_name(raw, airport_ru_field, airport_en_field)

        external_id = _clean_str(raw.get("flight_id"))
        if external_id is None:
            raise ValueError("отсутствует flight_id")

        planned_at = self._parse_datetime(raw.get(plan_field))
        if planned_at is None:
            raise ValueError(f"некорректное время вылета/прилёта в поле {plan_field}")

        actual_at = self._parse_datetime(raw.get(fact_field))
        status_raw = _clean_str(raw.get("status"))
        status_code, status_label = normalize_status(
            status_raw,
            _clean_str(raw.get("status_en")),
            direction,
        )

        code = (
            _clean_str(raw.get("flight_number_iata"))
            or _clean_str(raw.get("flight_number"))
            or external_id
        )
        title = (
            _clean_str(raw.get("aviacompany_ru"))
            or _clean_str(raw.get("aviacompany_en"))
            or "Авиакомпания не указана"
        )

        details = {
            "airline_en": _clean_str(raw.get("aviacompany_en")),
            "airport_en": _clean_str(raw.get(airport_en_field)),
            "flight_number_original": _clean_str(raw.get("flight_number")),
            "flight_number_icao": _clean_str(raw.get("flight_number_icao")),
            "flight_type": _clean_str(raw.get("flight_type")),
            "aircraft_icao": _clean_str(raw.get("aircraft_icao")),
            "registration": _clean_str(raw.get("bort_number")),
            "codeshare_flights": _as_list(raw.get("sharing_flight_number")),
            "codeshare_airlines": _as_list(raw.get("sharing_av_ru")),
            "check_in_starts_at": self._iso_or_none(
                self._parse_datetime(raw.get("reg_begin_time") or raw.get("reg_begin_time_plan"))
            ),
            "check_in_ends_at": self._iso_or_none(
                self._parse_datetime(raw.get("reg_end_time") or raw.get("reg_end_time_plan"))
            ),
            "boarding_starts_at": self._iso_or_none(
                self._parse_datetime(raw.get("pos_begin_time") or raw.get("pos_begin_time_plan"))
            ),
            "boarding_ends_at": self._iso_or_none(
                self._parse_datetime(raw.get("pos_end_time") or raw.get("pos_end_time_plan"))
            ),
            "source_date": _clean_str(raw.get("date")),
            "source_status_en": _clean_str(raw.get("status_en")),
            "remark": _clean_str(raw.get("remark")),
            "extra_information": _clean_str(raw.get("extra_information")),
        }

        return ScheduleDraft(
            external_id=external_id,
            code=code,
            title=title,
            origin=origin,
            destination=destination,
            place=_clean_str(raw.get("terminal")),
            planned_at=planned_at,
            actual_at=actual_at,
            status=status_code,
            status_label=status_label,
            status_raw=status_raw,
            gate=_normalize_list_field(raw.get("gates")),
            desk=_normalize_list_field(raw.get("desks")),
            aircraft=_clean_str(raw.get("aircraft_icao")),
            details=details,
        )

    def _airport_name(
        self, raw: dict[str, Any], ru_field: str, en_field: str
    ) -> str | None:
        return _clean_str(raw.get(ru_field)) or _clean_str(raw.get(en_field))

    def _parse_datetime(self, value: Any) -> datetime | None:
        text = _clean_str(value)
        if text is None:
            return None
        for fmt in _DATETIME_FORMATS:
            try:
                return datetime.strptime(text, fmt).replace(tzinfo=self._tz)
            except ValueError:
                continue
        return None

    @staticmethod
    def _iso_or_none(value: datetime | None) -> str | None:
        return value.isoformat() if value is not None else None


def normalize_status(
    status_raw: str | None,
    status_en: str | None,
    direction: Direction,
) -> tuple[StatusCode, str]:
    text = (status_raw or "").strip()
    low = text.lower().replace("ё", "е")
    en = (status_en or "").strip().lower()

    if not text and not en:
        return StatusCode.SCHEDULED, (
            "Ожидается" if direction is Direction.ARRIVAL else "По расписанию"
        )

    if "отмен" in low or en.startswith("cancel"):
        return StatusCode.CANCELLED, "Отменён"
    if "задерж" in low or en.startswith("delay"):
        return StatusCode.DELAYED, (
            "Задерживается" if direction is Direction.ARRIVAL else "Задержан"
        )
    if low.startswith("вылетел") or en.startswith("depart"):
        return StatusCode.DEPARTED, "Вылетел"
    if low.startswith("прибыл") or en.startswith("land"):
        label = text if " в " in low else "Прибыл"
        return StatusCode.LANDED, label
    if "регистрация закрыта" in low:
        return StatusCode.CHECK_IN_CLOSED, "Регистрация закрыта"
    if "регистрация в" in low:
        return StatusCode.CHECK_IN, text
    if "идет регистрация" in low:
        return StatusCode.CHECK_IN, "Идёт регистрация"
    if "планируется" in low or "ожидается" in low or en.startswith("expect"):
        return StatusCode.SCHEDULED, (
            "Ожидается" if direction is Direction.ARRIVAL else "По расписанию"
        )
    return StatusCode.UNKNOWN, text or "Статус уточняется"
