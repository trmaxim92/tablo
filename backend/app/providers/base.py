from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

from app.domain.models import Direction, ScheduleDraft, TransportKind


class ProviderError(Exception):
    """Базовая ошибка источника данных."""


class SourceUnavailableError(ProviderError):
    """Источник временно недоступен или не отдал данные."""


class SourceDataError(ProviderError):
    """Источник вернул данные в неожиданном формате."""


@dataclass(frozen=True, slots=True)
class ProviderFeed:
    """Поток данных источника.

    Для транспорта это arrival/departure. Для афиши можно завести один поток
    с key="events" и direction=None — остальная инфраструктура уже готова.
    """

    key: str
    direction: Direction | None = None


class ScheduleProvider(ABC):
    source_id: str
    source_name: str
    source_url: str | None = None
    city_id: str
    city_name: str
    location_id: str
    location_name: str
    location_code: str
    timezone: str
    kind: TransportKind
    feeds: tuple[ProviderFeed, ...] = ()

    @abstractmethod
    async def fetch(self, feed: ProviderFeed) -> list[ScheduleDraft]:
        """Получить и нормализовать актуальный снимок одного потока."""

    async def aclose(self) -> None:
        return None
