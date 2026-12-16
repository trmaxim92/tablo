from __future__ import annotations

import asyncio
import base64
import binascii
import json
import logging
import re
import urllib.parse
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

_PAGE_URL = "https://www.vnukovo.ru/ru/for-passengers/reysi/online-tablo/"
_TABLE_URL = "https://www.vnukovo.ru/rest/flights/online"
_DETAIL_BASE = "https://www.vnukovo.ru/ru/for-passengers/reysi/online-tablo/flight.html"

# Ключ расшифровки поля object: appConfig.yandexMapApiKey из конфигурации страницы.
_DECRYPT_KEY = "d87ea039-6704-4aec-84c3-c7b40b997f08"

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8",
    "Referer": _PAGE_URL,
}

# Онлайн-табло Внуково отдаёт вчера / сегодня / завтра.
_DAY_OFFSETS = (-1, 0, 1)
_MAX_CHALLENGE_ATTEMPTS = 8
_JHASH_ITERATIONS = 1677696
_JHASH_MODULO = 16776960

_DELAY_RE = re.compile(r"задерж[а-яё]*\s+до\s+(\d{1,2}:\d{2})", re.IGNORECASE)


def _clean(value: Any) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value).replace("\xa0", " ")).strip()


def _as_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [text for text in (_clean(entry) for entry in value) if text]


def _unique(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        if value and value not in seen:
            seen.add(value)
            result.append(value)
    return result


def _fixed_encode_uri_component(value: str) -> str:
    encoded = urllib.parse.quote(value, safe="-_.!~*'()")
    for char, replacement in {
        "!": "%21",
        "'": "%27",
        "(": "%28",
        ")": "%29",
        "*": "%2a",
    }.items():
        encoded = encoded.replace(char, replacement)
    return encoded


def _jhash(code: int) -> int:
    """Повторяет get_jhash() из JS-челленджа vnukovo.ru."""
    x = 123456789
    k = 0
    for i in range(_JHASH_ITERATIONS):
        x = ((x + code) ^ (x + (x % 3) + (x % 17) + code) ^ i) % _JHASH_MODULO
        if x % 117 == 0:
            k = (k + 1) % 1111
    return k


def _parse_cookies(response: httpx.Response) -> dict[str, str]:
    cookies: dict[str, str] = {}
    for header in response.headers.get_list("set-cookie"):
        name, sep, rest = header.partition("=")
        if not sep:
            continue
        cookies[name.strip()] = rest.split(";", 1)[0].strip()
    return cookies


def _is_challenge(response: httpx.Response) -> bool:
    content_type = response.headers.get("content-type", "").lower()
    if "json" in content_type:
        return False
    head = response.text[:20000]
    return "get_jhash" in head and "gorizontal-vertikal" in head


def _js_p_code(value: str) -> int | None:
    first = value.split(",", 1)[0].strip()
    try:
        return int(first)
    except ValueError:
        return None


def _decrypt_payload(token: str) -> dict[str, Any]:
    try:
        raw = base64.b64decode(token)
    except (binascii.Error, ValueError) as exc:
        raise SourceDataError(
            "Внуково: источник вернул некорректные зашифрованные данные"
        ) from exc
    if not raw:
        raise SourceDataError("Внуково: источник вернул пустые данные расписания")

    key = _DECRYPT_KEY.encode("utf-8")
    plain = bytes(byte ^ key[index % len(key)] for index, byte in enumerate(raw))
    try:
        payload = json.loads(plain.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise SourceDataError(
            "Внуково: не удалось расшифровать данные расписания"
        ) from exc
    if not isinstance(payload, dict):
        raise SourceDataError("Внуково: источник вернул неожиданный формат расписания")
    return payload


def normalize_vko_status(
    status_raw: str,
    direction: Direction,
    *,
    cancelled: bool = False,
    actual_at: datetime | None = None,
    planned_at: datetime | None = None,
) -> tuple[StatusCode, str]:
    text = status_raw.strip()
    low = text.lower().replace("ё", "е")

    if cancelled or "отмен" in low:
        return StatusCode.CANCELLED, "Отменён"
    if not text:
        return StatusCode.SCHEDULED, (
            "Ожидается" if direction is Direction.ARRIVAL else "По расписанию"
        )
    if "задерж" in low:
        match = _DELAY_RE.search(text)
        if match is not None:
            return StatusCode.DELAYED, f"Задержан до {match.group(1)}"
        return StatusCode.DELAYED, "Задерживается"
    if low.startswith("ожидается"):
        if actual_at is not None and planned_at is not None and actual_at > planned_at:
            return StatusCode.DELAYED, text
        return StatusCode.SCHEDULED, text

    if direction is Direction.ARRIVAL:
        if (
            "прилетел" in low
            or "совершил посадку" in low
            or "приземлился" in low
            or "прибыл" in low
        ):
            return StatusCode.LANDED, text
        if "выдача багажа" in low:
            return StatusCode.LANDED, "Выдача багажа"
        if "в пути" in low or "в полете" in low or "летит" in low:
            return StatusCode.SCHEDULED, text
        return StatusCode.UNKNOWN, text

    if (
        "вылетел" in low
        or "отправлен" in low
        or "в полете" in low
        or "летит" in low
        or "совершил посадку" in low
        or "приземлился" in low
        or "прибыл" in low
    ):
        return StatusCode.DEPARTED, text
    if "идет регистрация" in low or "регистрация идет" in low:
        return StatusCode.CHECK_IN, "Идёт регистрация"
    if "регистрация" in low:
        return StatusCode.CHECK_IN, text
    if "посадка закончена" in low or "посадка завершена" in low:
        return StatusCode.CHECK_IN_CLOSED, "Посадка закончена"
    if "ожидание посадки" in low:
        return StatusCode.CHECK_IN, "Ожидание посадки"
    if "посадка" in low:
        return StatusCode.CHECK_IN, text
    return StatusCode.UNKNOWN, text


class VnukovoProvider(ScheduleProvider):
    source_id = "moscow-vko"
    source_name = "Аэропорт Внуково"
    source_url = _PAGE_URL
    city_id = "moscow"
    city_name = "Москва"
    location_id = "vko"
    location_name = "Внуково"
    location_code = "VKO"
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
        self._cookies: dict[str, str] = {}

    async def aclose(self) -> None:
        if self._client is not None and self._owns_client:
            await self._client.aclose()
        self._client = None
        self._cookies.clear()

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
        first_day = base_date + timedelta(days=_DAY_OFFSETS[0])
        last_day = base_date + timedelta(days=_DAY_OFFSETS[-1])
        bound = "arrival" if feed.direction is Direction.ARRIVAL else "departure"
        params = {
            "lang": "ru",
            "bound": bound,
            "limit": 0,
            "from": f"{first_day.isoformat()} 00:00:00",
            "to": f"{last_day.isoformat()} 23:59:59",
        }

        payload = await self._request_payload(params)
        decoded = self._decode_response(payload)
        results = decoded.get("results")
        if not isinstance(results, dict):
            raise SourceDataError("Внуково: источник вернул неожиданный формат расписания")
        raw_flights = results.get("flights")
        if not isinstance(raw_flights, list):
            raise SourceDataError("Внуково: в ответе отсутствует список рейсов")

        return self._parse_flights(raw_flights, feed.direction)

    async def _request_payload(self, params: dict[str, Any]) -> dict[str, Any]:
        client = self._get_client()
        last_problem = "неизвестная ошибка"

        for attempt in range(1, 4):
            try:
                response = await self._request_with_challenge(client, params)
            except httpx.HTTPError as exc:
                last_problem = f"сервис источника недоступен ({type(exc).__name__})"
            else:
                if response.status_code == 200:
                    try:
                        payload = response.json()
                    except ValueError:
                        last_problem = "источник вернул некорректный JSON"
                    else:
                        if isinstance(payload, dict):
                            if payload.get("success") is not True:
                                message = _clean(payload.get("message"))
                                suffix = f": {message}" if message else ""
                                raise SourceDataError(
                                    f"Внуково: источник сообщил об ошибке{suffix}"
                                )
                            return payload
                        last_problem = "источник вернул неожиданный JSON"
                else:
                    last_problem = f"источник вернул HTTP {response.status_code}"
                    if response.status_code < 500 and response.status_code != 429:
                        break
            if attempt < 3:
                await asyncio.sleep(self._retry_delay * attempt)

        raise SourceUnavailableError(
            f"Не удалось получить расписание Внуково: {last_problem}"
        )

    async def _request_with_challenge(
        self,
        client: httpx.AsyncClient,
        params: dict[str, Any],
    ) -> httpx.Response:
        for attempt in range(1, _MAX_CHALLENGE_ATTEMPTS + 1):
            headers = dict(_HEADERS)
            if self._cookies:
                headers["Cookie"] = "; ".join(
                    f"{name}={value}" for name, value in self._cookies.items()
                )
            response = await client.get(_TABLE_URL, params=params, headers=headers)
            self._cookies.update(_parse_cookies(response))
            if not _is_challenge(response):
                return response

            js_p = self._cookies.get("__js_p_")
            if js_p:
                code = _js_p_code(js_p)
                if code is not None:
                    self._cookies["__jhash_"] = str(_jhash(code))
                    self._cookies["__jua_"] = _fixed_encode_uri_component(
                        _HEADERS["User-Agent"]
                    )
            if attempt < _MAX_CHALLENGE_ATTEMPTS:
                await asyncio.sleep(self._retry_delay)

        raise SourceUnavailableError("Внуково: не удалось пройти проверку источника")

    def _decode_response(self, payload: dict[str, Any]) -> dict[str, Any]:
        token = payload.get("object")
        if not isinstance(token, str) or not token:
            raise SourceDataError("Внуково: источник не вернул данные расписания")
        return _decrypt_payload(token)

    def _parse_flights(
        self,
        raw_flights: list[Any],
        direction: Direction,
    ) -> list[ScheduleDraft]:
        expected_bound = 1 if direction is Direction.ARRIVAL else 0
        relevant: list[dict[str, Any]] = []
        for raw in raw_flights:
            if not isinstance(raw, dict):
                raise SourceDataError("Внуково: в списке рейсов обнаружена некорректная запись")
            bound = raw.get("bound")
            if isinstance(bound, int) and bound != expected_bound:
                continue
            relevant.append(raw)

        combined_ids: set[str] = set()
        for item in relevant:
            combine = item.get("combine")
            if not isinstance(combine, list):
                continue
            for entry in combine:
                if not isinstance(entry, dict):
                    continue
                child_id = _clean(entry.get("flt_id"))
                if child_id:
                    combined_ids.add(child_id)

        drafts: list[ScheduleDraft] = []
        for item in relevant:
            external_id = _clean(item.get("flt_id"))
            if not external_id:
                raise SourceDataError("Внуково: у рейса отсутствует идентификатор")
            if external_id in combined_ids:
                continue
            drafts.append(self._parse_item(item, direction, external_id))
        return drafts

    def _parse_item(
        self,
        item: dict[str, Any],
        direction: Direction,
        external_id: str,
    ) -> ScheduleDraft:
        planned_at = self._parse_local(item.get("st"))
        if planned_at is None:
            raise SourceDataError(
                f"Внуково: некорректное плановое время у рейса {external_id}"
            )

        number = _clean(item.get("flt_number"))
        if not number:
            raise SourceDataError(f"Внуково: не указан номер рейса {external_id}")
        airline_name = _clean(item.get("airline_name")) or "Авиакомпания не указана"

        remote_city = _clean(item.get("fls_city_name")) or _clean(item.get("fls_name"))
        if not remote_city:
            raise SourceDataError(f"Внуково: не указано направление у рейса {external_id}")
        if direction is Direction.ARRIVAL:
            origin, destination = remote_city, self.city_name
        else:
            origin, destination = self.city_name, remote_city

        status_raw = _clean(item.get("status"))
        cancelled = bool(item.get("cancelled"))
        actual_at: datetime | None = None
        if not cancelled:
            actual_at = self._parse_local(item.get("at")) or self._parse_local(
                item.get("et")
            )

        status_code, status_label = normalize_vko_status(
            status_raw,
            direction,
            cancelled=cancelled,
            actual_at=actual_at,
            planned_at=planned_at,
        )

        gates = _as_list(item.get("gates"))
        checkins = _as_list(item.get("checkins"))
        gate = ", ".join(gates) or None
        desk = ", ".join(checkins) or None

        aircraft_obj = item.get("aircraft") if isinstance(item.get("aircraft"), dict) else {}
        aircraft = _clean(aircraft_obj.get("name")) or None
        aircraft_icao = _clean(aircraft_obj.get("icao")) or None

        country_obj = item.get("country") if isinstance(item.get("country"), dict) else {}
        country = _clean(country_obj.get("name")) or None
        country_iso = _clean(country_obj.get("iso")) or None

        category = _clean(item.get("category_with_sng"))
        if category == "РОС":
            flight_type: str | None = "Внутренний"
        elif category:
            flight_type = "Международный"
        else:
            flight_type = None

        codeshare_flights = _as_list(item.get("codeshare"))
        combine = item.get("combine")
        if isinstance(combine, list):
            for entry in combine:
                if isinstance(entry, dict):
                    combined_number = _clean(entry.get("flt_number"))
                    if combined_number:
                        codeshare_flights.append(combined_number)

        place = _clean(item.get("terminal")) or None
        details: dict[str, Any] = {
            "airline_en": None,
            "airport_en": None,
            "airport_code": _clean(item.get("fls_iata")) or None,
            "flight_number_original": number,
            "flight_number_icao": None,
            "flight_type": flight_type,
            "category": category or None,
            "aircraft_icao": aircraft_icao,
            "aircraft_type_id": None,
            "registration": None,
            "codeshare_flights": _unique(codeshare_flights),
            "codeshare_airlines": [],
            "main_flight_id": None,
            "check_in_starts_at": _clean(item.get("checkins_sst")) or None,
            "check_in_ends_at": _clean(item.get("checkins_set")) or None,
            "boarding_starts_at": _clean(item.get("gates_st")) or None,
            "boarding_ends_at": _clean(item.get("gates_et")) or None,
            "baggage_belt": _clean(item.get("belt")) or None,
            "baggage_belt_starts_at": _clean(item.get("belt_start")) or None,
            "baggage_belt_ends_at": _clean(item.get("belt_end")) or None,
            "terminal_gate": None,
            "gate": gate,
            "zone": None,
            "country": country,
            "country_iso": country_iso,
            "source": "vnukovo-online",
            "source_date": planned_at.date().isoformat(),
            "source_status_en": None,
            "status_code": _clean(item.get("icon")) or None,
            "status_id": None,
            "remark": _clean(item.get("flt_status_remark")) or None,
            "extra_information": None,
            "delayed": bool(item.get("delayed")),
            "updated_at": _clean(item.get("updatedon")) or None,
            "detail_url": f"{_DETAIL_BASE}?id={external_id}",
        }

        return ScheduleDraft(
            external_id=external_id,
            code=number,
            title=airline_name,
            origin=origin,
            destination=destination,
            place=place,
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

    def _parse_local(self, value: Any) -> datetime | None:
        text = _clean(value)
        if not text:
            return None
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=self._tz)
        return parsed.astimezone(self._tz)
