from __future__ import annotations

import asyncio
import json
import math
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

FLEET_UI_BASE = "https://fleet.yandex.ru"
TARIFF_BASE = "https://taxi.yandex.ru"
NOMINATIM_URL = "https://nominatim.openstreetmap.org/reverse"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36"
)


class SurgeError(Exception):
    pass


class SurgeUnavailable(SurgeError):
    pass


class SurgeSessionExpired(SurgeError):
    pass


@dataclass(frozen=True, slots=True)
class CitySurgeConfig:
    id: str
    name: str
    lat: float
    lon: float
    tariff_slugs: tuple[str, ...]
    airports: tuple[tuple[str, str, float, float], ...]


CITY_CONFIG: dict[str, CitySurgeConfig] = {
    "moscow": CitySurgeConfig(
        id="moscow",
        name="Москва",
        lat=55.7558,
        lon=37.6173,
        tariff_slugs=("moscow",),
        airports=(
            ("dme", "Домодедово", 55.4088, 37.9063),
            ("svo", "Шереметьево", 55.9726, 37.4146),
            ("vko", "Внуково", 55.5915, 37.2615),
        ),
    ),
    "kazan": CitySurgeConfig(
        id="kazan",
        name="Казань",
        lat=55.7963,
        lon=49.1088,
        tariff_slugs=("kazan",),
        airports=(("kzn", "Казань", 55.6062, 49.2787),),
    ),
    "nizhny-novgorod": CitySurgeConfig(
        id="nizhny-novgorod",
        name="Нижний Новгород",
        lat=56.3269,
        lon=44.0059,
        tariff_slugs=("nizhniy-novgorod", "nizhny-novgorod", "nnovgorod"),
        airports=(("goj", "Стригино", 56.2311, 43.7840),),
    ),
    "ufa": CitySurgeConfig(
        id="ufa",
        name="Уфа",
        lat=54.7388,
        lon=55.9721,
        tariff_slugs=("ufa",),
        airports=(("ufa", "Уфа", 54.5575, 55.8744),),
    ),
    "arkhangelsk": CitySurgeConfig(
        id="arkhangelsk",
        name="Архангельск",
        lat=64.5393,
        lon=40.5184,
        tariff_slugs=("arkhangelsk",),
        airports=(("arh", "Талаги", 64.6003, 40.7167),),
    ),
    "saransk": CitySurgeConfig(
        id="saransk",
        name="Саранск",
        lat=54.1838,
        lon=45.1749,
        tariff_slugs=("saransk",),
        airports=(("skx", "Саранск", 54.1250, 45.2130),),
    ),
}

# Остальные города, где доступен слой спроса (для раздела «Спрос» по геолокации).
_OTHER_CITIES: tuple[tuple[str, str, float, float], ...] = (
    ("spb", "Санкт-Петербург", 59.9343, 30.3351),
    ("novosibirsk", "Новосибирск", 55.0084, 82.9357),
    ("ekb", "Екатеринбург", 56.8389, 60.6057),
    ("chelyabinsk", "Челябинск", 55.1644, 61.4368),
    ("samara", "Самара", 53.1959, 50.1002),
    ("omsk", "Омск", 54.9885, 73.3242),
    ("rostov", "Ростов-на-Дону", 47.2225, 39.7188),
    ("krasnoyarsk", "Красноярск", 56.0153, 92.8932),
    ("voronezh", "Воронеж", 51.6720, 39.1843),
    ("perm", "Пермь", 58.0105, 56.2502),
    ("volgograd", "Волгоград", 48.7080, 44.5133),
    ("krasnodar", "Краснодар", 45.0355, 38.9753),
    ("saratov", "Саратов", 51.5336, 46.0343),
    ("tumen", "Тюмень", 57.1522, 65.5272),
    ("tolyatti", "Тольятти", 53.5078, 49.4204),
    ("izhevsk", "Ижевск", 56.8527, 53.2115),
    ("barnaul", "Барнаул", 53.3548, 83.7698),
    ("ulianovsk", "Ульяновск", 54.3142, 48.4031),
    ("irkutsk", "Иркутск", 52.2870, 104.3050),
    ("khabarovsk", "Хабаровск", 48.4827, 135.0838),
    ("yaroslavl", "Ярославль", 57.6261, 39.8845),
    ("vladivostok", "Владивосток", 43.1155, 131.8855),
    ("makhachkala", "Махачкала", 42.9764, 47.5024),
    ("tomsk", "Томск", 56.4846, 84.9476),
    ("orenburg", "Оренбург", 51.7682, 55.0969),
    ("kemerovo", "Кемерово", 55.3547, 86.0873),
    ("novokuznetsk", "Новокузнецк", 53.7557, 87.1099),
    ("ryazan", "Рязань", 54.6269, 39.6916),
    ("astrakhan", "Астрахань", 46.3497, 48.0408),
    ("penza", "Пенза", 53.2007, 45.0046),
    ("lipetsk", "Липецк", 52.6031, 39.5708),
    ("tula", "Тула", 54.1961, 37.6182),
    ("kirov", "Киров", 58.6035, 49.6679),
    ("cheboksary", "Чебоксары", 56.1439, 47.2489),
    ("kaliningrad", "Калининград", 54.7104, 20.4522),
    ("kursk", "Курск", 51.7304, 36.1926),
    ("stavropol", "Ставрополь", 45.0428, 41.9734),
    ("sochi", "Сочи", 43.5855, 39.7231),
    ("tver", "Тверь", 56.8587, 35.9176),
    ("ivanovo", "Иваново", 57.0004, 40.9739),
    ("bryansk", "Брянск", 53.2436, 34.3634),
    ("belgorod", "Белгород", 50.5952, 36.5873),
    ("surgut", "Сургут", 61.2540, 73.3962),
    ("vladimir", "Владимир", 56.1290, 40.4070),
    ("murmansk", "Мурманск", 68.9585, 33.0825),
    ("simferopol", "Симферополь", 44.9521, 34.1024),
    ("sevastopol", "Севастополь", 44.6166, 33.5254),
    ("grozniy", "Грозный", 43.3169, 45.6981),
    ("ulanude", "Улан-Удэ", 51.8335, 107.5841),
    ("chita", "Чита", 52.0340, 113.4994),
    ("blagoveshchensk", "Благовещенск", 50.2907, 127.5272),
    ("smolensk", "Смоленск", 54.7818, 32.0401),
)
for _city_id, _city_name, _lat, _lon in _OTHER_CITIES:
    CITY_CONFIG.setdefault(
        _city_id,
        CitySurgeConfig(
            id=_city_id,
            name=_city_name,
            lat=_lat,
            lon=_lon,
            tariff_slugs=(_city_id,),
            airports=(),
        ),
    )

_TARIFF_CLASSES = ("econom", "business", "comfortplus", "vip")
_TARIFF_NAMES = {
    "econom": "Эконом",
    "business": "Комфорт",
    "comfortplus": "Комфорт+",
    "vip": "Бизнес",
}
_PRICE_RE = re.compile(r"\d+(?:[.,]\d+)?")
_DIRECTIONS = (
    "север",
    "северо-восток",
    "восток",
    "юго-восток",
    "юг",
    "юго-запад",
    "запад",
    "северо-запад",
)


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = (
        math.sin(dphi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    )
    return 2 * radius * math.asin(math.sqrt(a))


def bearing_name(lat1: float, lon1: float, lat2: float, lon2: float) -> str:
    dlon = math.radians(lon2 - lon1)
    lat1r, lat2r = math.radians(lat1), math.radians(lat2)
    y = math.sin(dlon) * math.cos(lat2r)
    x = math.cos(lat1r) * math.sin(lat2r) - math.sin(lat1r) * math.cos(lat2r) * math.cos(dlon)
    deg = math.degrees(math.atan2(y, x))
    if deg < 0:
        deg += 360
    return _DIRECTIONS[int((deg + 22.5) / 45) % 8]


def nearest_city_id(lat: float, lon: float) -> str:
    best_id = "moscow"
    best_distance = math.inf
    for city in CITY_CONFIG.values():
        distance = haversine_km(lat, lon, city.lat, city.lon)
        if distance < best_distance:
            best_distance = distance
            best_id = city.id
    return best_id


def _parse_price(value: Any) -> float | None:
    if not isinstance(value, str):
        return None
    cleaned = value.replace("\u00a0", "").replace("\u202f", "").replace(" ", "")
    match = _PRICE_RE.search(cleaned)
    if match is None:
        return None
    try:
        return float(match.group(0).replace(",", "."))
    except ValueError:
        return None


def _pick_tariffs(raw_tariffs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_class: dict[str, dict[str, Any]] = {}
    others: list[dict[str, Any]] = []
    for raw in raw_tariffs:
        cost: float | None = None
        for interval in raw.get("intervals") or []:
            for group in interval.get("price_groups") or []:
                for price in group.get("prices") or []:
                    if price.get("id") not in (
                        "taximeter.min_price_included_distance_and_time",
                        "taximeter.min_price_included",
                        "taximeter.once_price",
                    ):
                        continue
                    parsed = _parse_price(price.get("price"))
                    if parsed is not None and parsed > 0:
                        cost = parsed
                        break
                if cost is not None:
                    break
            if cost is not None:
                break
        if cost is None:
            continue
        tariff_class = str(raw.get("class") or "")
        name = _TARIFF_NAMES.get(tariff_class) or str(raw.get("name") or "Тариф")
        item = {"id": str(raw.get("id") or name), "name": name, "min_cost": cost}
        if tariff_class and tariff_class not in by_class:
            by_class[tariff_class] = item
        others.append(item)

    result: list[dict[str, Any]] = []
    for tariff_class in _TARIFF_CLASSES:
        if tariff_class in by_class:
            result.append(by_class[tariff_class])
    return result or others[:4]


def parse_tariff_page(html: str) -> list[dict[str, Any]]:
    marker = "__init__.default("
    position = html.find(marker)
    if position < 0:
        return []
    rest = html[position + len(marker) :]
    end_script = rest.find("</script>")
    if end_script >= 0:
        rest = rest[:end_script]
    close = rest.rfind(")")
    if close < 0:
        return []
    try:
        data = json.loads(rest[:close])
    except ValueError:
        return []
    state = data.get("initialState") if isinstance(data, dict) else None
    description = state.get("zonaltariffdescription") if isinstance(state, dict) else None
    raw = description.get("max_tariffs") if isinstance(description, dict) else None
    if not isinstance(raw, list):
        return []
    return _pick_tariffs([entry for entry in raw if isinstance(entry, dict)])


def _layer_rubles(layer: dict[str, Any]) -> bool:
    return "₽" in str(layer.get("legend") or "")


def _feature_value(layer: dict[str, Any], feature: dict[str, Any]) -> float:
    legend_min = float(layer.get("legend_min") or 0)
    legend_max = float(layer.get("legend_max") or 0)
    surge = float(feature.get("surge") or 0)
    if legend_max > legend_min:
        return legend_min + surge * (legend_max - legend_min)
    return float(feature.get("surge_raw") or surge)


def _normalize_layer(payload: dict[str, Any]) -> dict[str, Any]:
    features: list[dict[str, Any]] = []
    raw_features = payload.get("surge_features")
    if isinstance(raw_features, list):
        for feature in raw_features:
            if not isinstance(feature, dict):
                continue
            coords = feature.get("coordinates")
            if not isinstance(coords, list) or len(coords) < 2:
                continue
            try:
                lon = float(coords[0])
                lat = float(coords[1])
            except (TypeError, ValueError):
                continue
            features.append(
                {
                    "lat": lat,
                    "lon": lon,
                    "surge": float(feature.get("surge") or 0),
                    "surge_raw": float(feature.get("surge_raw") or 0),
                }
            )
    return {
        "legend": str(payload.get("legend") or ""),
        "legend_min": float(payload.get("legend_min") or 0),
        "legend_max": float(payload.get("legend_max") or 0),
        "features": features,
    }


def layer_stats(
    layer: dict[str, Any],
    point_lat: float,
    point_lon: float,
    radius_km: float,
    *,
    zones_limit: int = 500,
) -> dict[str, Any]:
    features: list[dict[str, Any]] = layer.get("features") or []
    rubles = _layer_rubles(layer)
    entries: list[dict[str, Any]] = []
    nearest_distance = -1.0
    nearest_value = 0.0
    for feature in features:
        distance = haversine_km(point_lat, point_lon, feature["lat"], feature["lon"])
        value = _feature_value(layer, feature)
        if nearest_distance < 0 or distance < nearest_distance:
            nearest_distance = distance
            nearest_value = value
        entries.append(
            {
                "value": value,
                "distance": distance,
                "lat": feature["lat"],
                "lon": feature["lon"],
            }
        )
    if not entries:
        return {
            "count": 0,
            "avg": 0.0,
            "min": 0.0,
            "median": 0.0,
            "max": 0.0,
            "nearest": 0.0,
            "rubles": rubles,
            "legend": layer.get("legend") or "",
            "legend_min": float(layer.get("legend_min") or 0),
            "legend_max": float(layer.get("legend_max") or 0),
            "peaks": [],
            "zones": [],
        }

    inside = [entry for entry in entries if entry["distance"] <= radius_km]
    if not inside:
        inside = sorted(entries, key=lambda entry: entry["distance"])[:10]
    values = sorted(entry["value"] for entry in inside)
    stats = {
        "count": len(values),
        "avg": sum(values) / len(values),
        "min": values[0],
        "median": values[len(values) // 2],
        "max": values[-1],
        "nearest": nearest_value,
        "rubles": rubles,
        "legend": layer.get("legend") or "",
        "legend_min": float(layer.get("legend_min") or 0),
        "legend_max": float(layer.get("legend_max") or 0),
    }

    selected: list[dict[str, Any]] = []
    for entry in sorted(inside, key=lambda item: item["value"], reverse=True):
        if any(
            haversine_km(entry["lat"], entry["lon"], other["lat"], other["lon"]) < 0.6
            for other in selected
        ):
            continue
        selected.append(entry)
        if len(selected) >= 4:
            break

    peaks: list[dict[str, Any]] = []
    for entry in selected:
        peak_min = entry["value"]
        peak_max = entry["value"]
        for other in entries:
            if haversine_km(entry["lat"], entry["lon"], other["lat"], other["lon"]) <= 0.6:
                peak_min = min(peak_min, other["value"])
                peak_max = max(peak_max, other["value"])
        peaks.append(
            {
                "lat": entry["lat"],
                "lon": entry["lon"],
                "value": entry["value"],
                "min": peak_min,
                "max": peak_max,
                "distance_km": round(entry["distance"], 2),
                "bearing": bearing_name(point_lat, point_lon, entry["lat"], entry["lon"]),
            }
        )

    zones_sorted = sorted(inside, key=lambda entry: entry["distance"])[:zones_limit]
    zones = [
        {
            "lat": round(entry["lat"], 6),
            "lon": round(entry["lon"], 6),
            "value": round(entry["value"], 4),
        }
        for entry in zones_sorted
    ]
    stats["peaks"] = peaks
    stats["zones"] = zones
    return stats


class AddressClient:
    def __init__(self) -> None:
        self._cache: dict[str, str] = {}
        self._lock = asyncio.Lock()
        self._last = 0.0

    async def reverse(self, client: httpx.AsyncClient, lat: float, lon: float) -> str:
        key = f"{lat:.3f}:{lon:.3f}"
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        async with self._lock:
            cached = self._cache.get(key)
            if cached is not None:
                return cached
            wait = 1.1 - (time.monotonic() - self._last)
            if wait > 0:
                await asyncio.sleep(wait)
            try:
                response = await client.get(
                    NOMINATIM_URL,
                    params={
                        "format": "jsonv2",
                        "lat": f"{lat:.6f}",
                        "lon": f"{lon:.6f}",
                        "zoom": "18",
                        "addressdetails": "1",
                        "accept-language": "ru",
                    },
                    headers={"User-Agent": "avio-surge/1.0"},
                    timeout=4.0,
                )
                self._last = time.monotonic()
                if response.status_code != 200:
                    return ""
                payload = response.json()
            except (httpx.HTTPError, ValueError):
                self._last = time.monotonic()
                return ""
            address = ""
            if isinstance(payload, dict) and isinstance(payload.get("address"), dict):
                addr = payload["address"]
                district = (
                    addr.get("city_district")
                    or addr.get("suburb")
                    or addr.get("neighbourhood")
                    or ""
                )
                street = addr.get("road") or ""
                parts = [part for part in (district, street) if part]
                address = ", ".join(str(part).strip() for part in parts if str(part).strip())
            self._cache[key] = address
            return address


class SurgeService:
    def __init__(
        self,
        *,
        session_path: str,
        park_id: str = "2fbb53685e62462789347a6aebddf75a",
        ui_base: str = FLEET_UI_BASE,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._session_path = Path(session_path)
        self._park_id = park_id
        self._ui_base = ui_base.rstrip("/")
        self._client = client or httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=10.0))
        self._owns_client = client is None
        self._layer_cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._tariff_cache: dict[str, tuple[float, list[dict[str, Any]]]] = {}
        self._cookie_cache: tuple[float, float, str] | None = None
        self._addresses = AddressClient()

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    @property
    def available(self) -> bool:
        return self._session_path.is_file()

    def _read_cookie(self) -> str:
        try:
            stat = self._session_path.stat()
        except OSError as exc:
            raise SurgeUnavailable("Сессия Диспетчерской не настроена") from exc
        if self._cookie_cache is not None:
            cached_at, cached_mtime, cached_value = self._cookie_cache
            if cached_mtime == stat.st_mtime and time.monotonic() - cached_at < 300:
                return cached_value
        try:
            value = self._session_path.read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise SurgeUnavailable("Не удалось прочитать сессию Диспетчерской") from exc
        if not value:
            raise SurgeUnavailable("Пустая сессия Диспетчерской")
        self._cookie_cache = (time.monotonic(), stat.st_mtime, value)
        return value

    async def fetch_layer(self, lat: float, lon: float) -> dict[str, Any]:
        cache_key = f"{lat:.1f}:{lon:.1f}"
        cached = self._layer_cache.get(cache_key)
        if cached is not None and time.monotonic() - cached[0] < 60:
            return cached[1]
        cookie = self._read_cookie()
        try:
            response = await self._client.post(
                f"{self._ui_base}/api/fleet/map/v1/surge",
                json={"lat": lat, "lon": lon, "options": ["surge_raw"]},
                headers={
                    "Cookie": cookie,
                    "User-Agent": USER_AGENT,
                    "Accept": "*/*",
                    "Content-Type": "application/json",
                    "x-park-id": self._park_id,
                    "x-client-version": "fleet/22524.1",
                    "Origin": self._ui_base,
                    "Referer": f"{self._ui_base}/map?park_id={self._park_id}",
                },
            )
        except httpx.HTTPError as exc:
            raise SurgeUnavailable("Сервис спроса временно недоступен") from exc
        if response.status_code in (401, 403):
            raise SurgeSessionExpired("Сессия Диспетчерской истекла")
        if response.status_code != 200:
            raise SurgeUnavailable(f"Сервис спроса вернул HTTP {response.status_code}")
        try:
            payload = response.json()
        except ValueError as exc:
            raise SurgeUnavailable("Некорректный ответ сервиса спроса") from exc
        if not isinstance(payload, dict):
            raise SurgeUnavailable("Некорректный ответ сервиса спроса")
        layer = _normalize_layer(payload)
        self._layer_cache[cache_key] = (time.monotonic(), layer)
        return layer

    async def tariffs_for(self, city_id: str) -> list[dict[str, Any]]:
        config = CITY_CONFIG.get(city_id)
        if config is None:
            return []
        cached = self._tariff_cache.get(city_id)
        if cached is not None and time.monotonic() - cached[0] < 6 * 3600:
            return cached[1]
        for slug in config.tariff_slugs:
            try:
                response = await self._client.get(
                    f"{TARIFF_BASE}/{slug}/tariff",
                    headers={"User-Agent": USER_AGENT, "Accept": "text/html"},
                    timeout=20.0,
                )
            except httpx.HTTPError:
                continue
            if response.status_code != 200:
                continue
            parsed = parse_tariff_page(response.text)
            if parsed:
                self._tariff_cache[city_id] = (time.monotonic(), parsed)
                return parsed
        self._tariff_cache[city_id] = (time.monotonic(), [])
        return []

    @staticmethod
    def format_tariffs(
        tariffs: list[dict[str, Any]], value: float, rubles: bool
    ) -> list[dict[str, Any]]:
        result = []
        for item in tariffs:
            min_cost = float(item.get("min_cost") or 0)
            total = min_cost + value if rubles else min_cost * value
            result.append(
                {
                    "name": item.get("name") or "Тариф",
                    "min_cost": round(min_cost, 2),
                    "total": round(total, 2),
                }
            )
        return result

    async def city_summary(self, city_id: str, radius_km: float = 10.0) -> dict[str, Any]:
        config = CITY_CONFIG.get(city_id)
        if config is None:
            raise SurgeUnavailable("Город не поддерживается")
        layer = await self.fetch_layer(config.lat, config.lon)
        stats = layer_stats(layer, config.lat, config.lon, radius_km, zones_limit=0)
        tariffs = await self.tariffs_for(city_id)
        here = float(stats["nearest"])
        return {
            "city_id": config.id,
            "city_name": config.name,
            "lat": config.lat,
            "lon": config.lon,
            "here": round(here, 3),
            "avg": round(float(stats["avg"]), 3),
            "min": round(float(stats["min"]), 3),
            "max": round(float(stats["max"]), 3),
            "median": round(float(stats["median"]), 3),
            "rubles": bool(stats["rubles"]),
            "legend": stats["legend"],
            "tariffs": self.format_tariffs(tariffs, here, bool(stats["rubles"])),
        }

    async def point_overview(
        self,
        city_id: str,
        point_lat: float,
        point_lon: float,
        radius_km: float,
    ) -> dict[str, Any]:
        config = CITY_CONFIG[city_id]
        layer = await self.fetch_layer(point_lat, point_lon)
        stats = layer_stats(layer, point_lat, point_lon, radius_km, zones_limit=5000)
        rubles = bool(stats["rubles"])
        peaks = stats["peaks"]
        for peak in peaks:
            try:
                address = await self._addresses.reverse(
                    self._client, peak["lat"], peak["lon"]
                )
            except Exception:
                address = ""
            peak["address"] = address
        tariffs = await self.tariffs_for(city_id)
        here = float(stats["nearest"])

        airports: list[dict[str, Any]] = []
        for location_id, name, lat, lon in config.airports:
            try:
                airport_layer = await self.fetch_layer(lat, lon)
                airport_stats = layer_stats(airport_layer, lat, lon, 4.0, zones_limit=0)
                airports.append(
                    {
                        "location_id": location_id,
                        "name": name,
                        "lat": lat,
                        "lon": lon,
                        "here": round(float(airport_stats["nearest"]), 3),
                        "avg": round(float(airport_stats["avg"]), 3),
                        "max": round(float(airport_stats["max"]), 3),
                        "rubles": bool(airport_stats["rubles"]),
                        "distance_km": round(
                            haversine_km(point_lat, point_lon, lat, lon), 1
                        ),
                        "bearing": bearing_name(point_lat, point_lon, lat, lon),
                    }
                )
            except SurgeError:
                continue

        return {
            "available": True,
            "city_id": config.id,
            "city_name": config.name,
            "lat": point_lat,
            "lon": point_lon,
            "radius_km": radius_km,
            "rubles": rubles,
            "legend": stats["legend"],
            "legend_min": stats["legend_min"],
            "legend_max": stats["legend_max"],
            "here": round(here, 3),
            "avg": round(float(stats["avg"]), 3),
            "min": round(float(stats["min"]), 3),
            "median": round(float(stats["median"]), 3),
            "max": round(float(stats["max"]), 3),
            "tariffs": self.format_tariffs(tariffs, here, rubles),
            "peaks": peaks,
            "zones": stats["zones"],
            "airports": airports,
        }
