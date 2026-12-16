from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

from app.api.deps import RepoDep, ServiceDep
from app.surge import (
    CITY_CONFIG,
    SurgeError,
    SurgeService,
    SurgeSessionExpired,
    SurgeUnavailable,
    haversine_km,
    nearest_city_id,
)

router = APIRouter(prefix="/api/web", include_in_schema=False)


def get_surge(request: Request) -> SurgeService:
    return request.app.state.surge


def _build_trend(samples: list[tuple[datetime, float]], here: float) -> dict[str, Any]:
    if len(samples) < 2:
        return {"available": False, "samples": len(samples)}
    ordered = sorted(samples, key=lambda item: item[0])
    latest_at = ordered[-1][0]
    cutoff = latest_at - timedelta(minutes=30)
    recent = [(at, value) for at, value in ordered if at >= cutoff] or ordered
    span_minutes = (latest_at - recent[0][0]).total_seconds() / 60.0
    if len(recent) < 2 or span_minutes < 4:
        return {"available": False, "samples": len(ordered)}
    base_value = recent[0][1]
    delta = here - base_value
    pct = delta / base_value if base_value else 0.0
    # Линейная регрессия по последним наблюдениям сглаживает шум.
    start_at = recent[0][0]
    xs = [(at - start_at).total_seconds() / 60.0 for at, _ in recent]
    ys = [value for _, value in recent]
    mean_x = sum(xs) / len(xs)
    mean_y = sum(ys) / len(ys)
    denominator = sum((x - mean_x) ** 2 for x in xs)
    slope = 0.0
    if denominator > 0:
        slope = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys)) / denominator
    forecast = here + slope * 30.0
    forecast = min(max(forecast, here * 0.75), here * 1.35)
    forecast = max(0.0, forecast)
    if abs(pct) < 0.03:
        direction = "flat"
    elif delta > 0:
        direction = "up"
    else:
        direction = "down"
    return {
        "available": True,
        "samples": len(ordered),
        "minutes": round(span_minutes, 1),
        "change_30m": round(delta, 3),
        "change_pct": round(pct, 3),
        "forecast_30m": round(forecast, 3),
        "direction": direction,
    }


@router.get("/geo/city")
async def geo_city(
    service: ServiceDep,
    lat: float = Query(..., ge=-90, le=90),
    lon: float = Query(..., ge=-180, le=180),
) -> dict[str, Any]:
    city_id = nearest_city_id(lat, lon)
    config = CITY_CONFIG[city_id]
    schedule_supported = any(
        provider.city_id == city_id for provider in service.providers
    )
    return {
        "city_id": city_id,
        "city_name": config.name,
        "lat": lat,
        "lon": lon,
        "distance_km": round(haversine_km(lat, lon, config.lat, config.lon), 1),
        "schedule_supported": schedule_supported,
        "surge_supported": True,
    }


@router.get("/surge/city")
async def surge_city(
    request: Request,
    repo: RepoDep,
    city: str = Query(..., min_length=1, max_length=64),
) -> dict[str, Any]:
    city_id = city.strip().lower()
    if city_id not in CITY_CONFIG:
        raise HTTPException(status_code=404, detail="Спрос для этого города не настроен")
    service = get_surge(request)
    try:
        summary = await service.city_summary(city_id)
        summary["available"] = True
        samples = await repo.surge_samples(f"city:{city_id}")
        summary["trend"] = _build_trend(samples, float(summary["here"]))
        return summary
    except SurgeSessionExpired:
        return {
            "available": False,
            "city_id": city_id,
            "reason": "Сессия Диспетчерской истекла",
        }
    except SurgeUnavailable as exc:
        return {
            "available": False,
            "city_id": city_id,
            "reason": str(exc),
        }


@router.get("/surge/overview")
async def surge_overview(
    request: Request,
    repo: RepoDep,
    city: str | None = Query(None, max_length=64),
    lat: float | None = Query(None, ge=-90, le=90),
    lon: float | None = Query(None, ge=-180, le=180),
    radius: float = Query(5.0, ge=1, le=30),
) -> dict[str, Any]:
    city_id = (city or "").strip().lower()
    custom_point = lat is not None and lon is not None
    if custom_point:
        # Для точки на карте/геолокации город определяем по координатам.
        city_id = nearest_city_id(float(lat), float(lon))  # type: ignore[arg-type]
    elif city_id not in CITY_CONFIG:
        raise HTTPException(
            status_code=404, detail="Спрос для этого города не настроен"
        )
    config = CITY_CONFIG[city_id]
    point_lat = float(lat) if custom_point else config.lat
    point_lon = float(lon) if custom_point else config.lon
    service = get_surge(request)
    try:
        overview = await service.point_overview(
            city_id, point_lat, point_lon, float(radius)
        )
    except SurgeSessionExpired:
        return {
            "available": False,
            "city_id": city_id,
            "reason": "Сессия Диспетчерской истекла",
        }
    except SurgeUnavailable as exc:
        return {
            "available": False,
            "city_id": city_id,
            "reason": str(exc),
        }

    samples = await repo.surge_samples(f"city:{city_id}")
    overview["trend"] = _build_trend(samples, float(overview["here"]))
    cities: list[dict[str, Any]] = []
    for candidate_id in ("moscow", "kazan", "nizhny-novgorod", "ufa"):
        candidate = CITY_CONFIG[candidate_id]
        try:
            summary = await service.city_summary(candidate.id)
        except SurgeError:
            continue
        cities.append(
            {
                "city_id": summary["city_id"],
                "city_name": summary["city_name"],
                "here": summary["here"],
                "avg": summary["avg"],
                "max": summary["max"],
                "rubles": summary["rubles"],
                "legend": summary["legend"],
            }
        )
    overview["cities"] = cities
    overview["selected_point"] = {
        "lat": point_lat,
        "lon": point_lon,
        "custom": custom_point,
    }
    return overview
