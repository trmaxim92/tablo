from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from app.domain.models import StatusCode

# Приблизительные вместимости популярных типов ВС (кресел).
_CAPACITY_RULES: tuple[tuple[str, int], ...] = (
    (r"\bA38[08]\b|AIRBUS\s*A380", 520),
    (r"\bB77[7WL]\b|\b777(?:-\d{0,3})?\b|BOEING\s*777", 350),
    (r"\bA35[09]\b|AIRBUS\s*A350", 330),
    (r"\bB78[789]\b|\b787\b|BOEING\s*787|DREAMLINER", 280),
    (r"\bA33[023]\b|AIRBUS\s*A330", 290),
    (r"\bIL-?96\b", 280),
    (r"\bB76[47]\b|\b767\b|BOEING\s*767", 250),
    (r"\bA321(?:NEO)?\b|\bA21N\b|AIRBUS\s*A321", 210),
    (r"\bB75[237]\b|\b757\b|BOEING\s*757", 200),
    (r"\bB39M\b|\b737-?900\b|MAX\s*9", 190),
    (r"\bB73[789]\b|\bB38M\b|\b737(?:-\d{3})?\b|BOEING\s*737", 170),
    (r"\bA320(?:NEO)?\b|\bA20N\b|AIRBUS\s*A320", 165),
    (r"\bA319(?:NEO)?\b|\bA19N\b|AIRBUS\s*A319", 140),
    (r"\bMC-?21\b", 180),
    (r"\bTU-?21[4]\b|\bTY-?214\b|\bTU-?204\b", 190),
    (r"\bB71[78]\b", 110),
    (r"\bSU95\b|\bSU9\b|\bSSJ\b|SUPERJET|\bRRJ\b", 98),
    (r"\bE195\b|EMBRAER\s*195", 110),
    (r"\bE190\b|EMBRAER\s*190", 100),
    (r"\bE17[05]\b|EMBRAER\s*17", 76),
    (r"\bCRJ-?9", 90),
    (r"\bCRJ", 70),
    (r"\bATR-?72\b|\bAT72\b", 70),
    (r"\bATR-?42\b|\bAT42\b", 46),
    (r"\bDASH\s*8\b|\bDH8D\b|\bQ400\b", 72),
    (r"\bAN-?24\b|\bAN-?26\b", 48),
    (r"\bYAK-?40\b", 32),
    (r"\bYAK-?42\b", 100),
    (r"\bTU-?134\b", 80),
    (r"\bTU-?154\b", 160),
    (r"\bAN-?148\b", 75),
)

_CYRILLIC_TO_LATIN = str.maketrans("АВСЕНКМОРТХ", "ABCEHKMOPTX")
_LOW_COST_MARKERS = ("победа", "pobeda", "ryanair", "wizz", "easyjet")


def _round_people(value: float) -> int:
    if value >= 20:
        return max(10, int(round(value / 10.0) * 10))
    return max(1, int(round(value / 5.0) * 5))


def _aircraft_capacity(
    aircraft: str | None,
    aircraft_icao: str | None,
    flight_type: str | None,
) -> int:
    raw = " ".join(part for part in (aircraft, aircraft_icao) if part)
    text = raw.upper().replace("Ё", "Е").translate(_CYRILLIC_TO_LATIN)
    for pattern, capacity in _CAPACITY_RULES:
        if re.search(pattern, text):
            return capacity

    kind = (flight_type or "").lower()
    if "внутрен" in kind:
        return 160
    if "международ" in kind:
        return 190
    return 170


def estimate_flight_passengers(
    *,
    aircraft: str | None,
    aircraft_icao: str | None,
    flight_type: str | None,
    airline: str | None,
    planned_at: datetime,
    status: StatusCode,
) -> dict[str, Any]:
    """Грубая эвристическая оценка числа пассажиров на рейс.

    Источники не публикуют загрузку рейсов, поэтому берётся оценочная
    вместимость типа ВС и типичный диапазон загрузки.
    """
    if status is StatusCode.CANCELLED:
        return {
            "min": 0,
            "max": 0,
            "expected": 0,
            "unit": "человек",
            "scope": "per_flight",
            "confidence": "low",
            "method": "heuristic_v1",
        }

    capacity = _aircraft_capacity(aircraft, aircraft_icao, flight_type)
    airline_low = (airline or "").lower()
    is_low_cost = any(marker in airline_low for marker in _LOW_COST_MARKERS)
    kind = (flight_type or "").lower()
    is_international = "международ" in kind

    if is_low_cost:
        min_lf, max_lf, mid_lf = 0.72, 0.96, 0.84
    elif is_international:
        min_lf, max_lf, mid_lf = 0.55, 0.90, 0.74
    else:
        min_lf, max_lf, mid_lf = 0.60, 0.92, 0.76

    factor = 1.0
    hour = planned_at.hour
    if 6 <= hour <= 9 or 17 <= hour <= 21:
        factor *= 1.04
    elif hour >= 23 or hour <= 5:
        factor *= 0.9
    if planned_at.weekday() in (4, 6):
        factor *= 1.03

    min_est = _round_people(capacity * min_lf * factor)
    max_est = _round_people(capacity * max_lf * factor)
    expected = _round_people(capacity * mid_lf * factor)
    expected = max(min_est, min(max_est, expected))
    return {
        "min": min_est,
        "max": max_est,
        "expected": expected,
        "unit": "человек",
        "scope": "per_flight",
        "confidence": "low",
        "method": "heuristic_v1",
    }
