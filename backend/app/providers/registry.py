from __future__ import annotations

from app.config import Settings
from app.providers.afisha import (
    AfishaKazanProvider,
    AfishaMoscowProvider,
    AfishaNizhnyNovgorodProvider,
    AfishaSaranskProvider,
    AfishaUfaProvider,
)
from app.providers.arh import ArkhangelskProvider
from app.providers.base import ScheduleProvider
from app.providers.dme import DomodedovoProvider
from app.providers.goj import NizhnyNovgorodProvider
from app.providers.kazan_airport import KazanAirportProvider
from app.providers.mordovia import SaranskAirportProvider
from app.providers.svo import SheremetyevoProvider
from app.providers.ufa import UfaAirportProvider
from app.providers.vko import VnukovoProvider


def build_providers(settings: Settings) -> list[ScheduleProvider]:
    """Реестр источников. Новые города, аэропорты, поезда и афиша добавляются сюда."""
    return [
        KazanAirportProvider(timeout=settings.http_timeout_seconds),
        DomodedovoProvider(timeout=settings.http_timeout_seconds),
        SheremetyevoProvider(timeout=settings.http_timeout_seconds),
        VnukovoProvider(timeout=settings.http_timeout_seconds),
        NizhnyNovgorodProvider(timeout=settings.http_timeout_seconds),
        UfaAirportProvider(timeout=settings.http_timeout_seconds),
        ArkhangelskProvider(timeout=settings.http_timeout_seconds),
        SaranskAirportProvider(timeout=settings.http_timeout_seconds),
        AfishaMoscowProvider(timeout=settings.http_timeout_seconds, background=True),
        AfishaKazanProvider(timeout=settings.http_timeout_seconds, background=True),
        AfishaNizhnyNovgorodProvider(timeout=settings.http_timeout_seconds, background=True),
        AfishaUfaProvider(timeout=settings.http_timeout_seconds, background=True),
        AfishaSaranskProvider(timeout=settings.http_timeout_seconds, background=True),
    ]
