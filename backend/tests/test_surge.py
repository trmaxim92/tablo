from __future__ import annotations

from app.api.surge import _build_trend
from app.surge import layer_stats, parse_tariff_page
from tests.test_api import FakeProvider


def test_layer_stats_computes_coefficients_and_peaks():
    layer = {
        "legend": "1.2 - 3.0",
        "legend_min": 1.2,
        "legend_max": 3.0,
        "features": [
            {"lat": 55.75, "lon": 37.62, "surge": 0.0, "surge_raw": 0.0},
            {"lat": 55.76, "lon": 37.63, "surge": 1.0, "surge_raw": 0.0},
            {"lat": 55.77, "lon": 37.64, "surge": 0.5, "surge_raw": 0.0},
        ],
    }
    stats = layer_stats(layer, 55.75, 37.62, 5.0)
    assert stats["rubles"] is False
    assert stats["nearest"] == 1.2
    assert stats["max"] == 3.0
    assert stats["min"] == 1.2
    assert stats["peaks"][0]["value"] == 3.0


def test_parse_tariff_page_extracts_min_prices():
    html = (
        "<script>__init__.default("
        '{"initialState":{"zonaltariffdescription":{"max_tariffs":['
        '{"id":"econom","name":"Эконом","class":"econom","intervals":[{"price_groups":['
        '{"prices":[{"id":"taximeter.min_price_included","price":"189 ₽"}]}]}]}]}}}'
        ");</script>"
    )
    tariffs = parse_tariff_page(html)
    assert tariffs == [{"id": "econom", "name": "Эконом", "min_cost": 189.0}]


def test_build_trend_requires_enough_history():
    from datetime import datetime, timedelta, timezone

    start = datetime.now(timezone.utc)
    assert _build_trend([(start, 1.5)], 1.5)["available"] is False
    samples = [(start + timedelta(minutes=index * 2), 1.5 + index * 0.05) for index in range(4)]
    trend = _build_trend(samples, 1.65)
    assert trend["available"] is True
    assert trend["direction"] == "up"
    assert trend["forecast_30m"] > 1.65


async def test_surge_city_unavailable_without_session(app_factory):
    app, client = await app_factory(
        FakeProvider(), fleet_session_path="/nonexistent/fleet_session.txt"
    )
    response = await client.get("/api/web/surge/city?city=moscow")
    assert response.status_code == 200
    payload = response.json()
    assert payload["available"] is False
    assert payload["reason"]


class _MoscowFakeProvider(FakeProvider):
    city_id = "moscow"


async def test_geo_city_detects_supported_and_unsupported(app_factory):
    app, client = await app_factory(
        _MoscowFakeProvider(), fleet_session_path="/nonexistent/fleet_session.txt"
    )
    moscow = (
        await client.get("/api/web/geo/city", params={"lat": 55.75, "lon": 37.62})
    ).json()
    assert moscow["city_id"] == "moscow"
    assert moscow["schedule_supported"] is True

    spb = (
        await client.get("/api/web/geo/city", params={"lat": 59.9343, "lon": 30.3351})
    ).json()
    assert spb["city_id"] == "spb"
    assert spb["city_name"] == "Санкт-Петербург"
    assert spb["schedule_supported"] is False

    overview = (
        await client.get(
            "/api/web/surge/overview",
            params={"city": "moscow", "lat": 59.9343, "lon": 30.3351},
        )
    ).json()
    assert overview["available"] is False
    assert overview["city_id"] == "spb"
