from __future__ import annotations

import asyncio
import contextlib
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from app.config import Settings
from app.domain.models import Direction, ScheduleDraft, ScheduleItem, TransportKind
from app.estimates import estimate_flight_passengers
from app.providers.base import ProviderError, ProviderFeed, ScheduleProvider
from app.store import ScheduleRepository
from app.timeutil import to_utc_iso, utc_now

logger = logging.getLogger(__name__)


class EventBroker:
    """Простая in-process шина событий для SSE-подписчиков."""

    def __init__(self) -> None:
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=64)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        self._subscribers.discard(queue)

    def publish(self, event: dict[str, Any]) -> None:
        for queue in list(self._subscribers):
            if queue.full():
                with contextlib.suppress(asyncio.QueueEmpty):
                    queue.get_nowait()
            with contextlib.suppress(asyncio.QueueFull):
                queue.put_nowait(event)


@dataclass(frozen=True, slots=True)
class FeedResult:
    feed_key: str
    ok: bool
    changed: int = 0
    removed: int = 0
    error: str | None = None


class ScheduleService:
    def __init__(
        self,
        providers: list[ScheduleProvider],
        repo: ScheduleRepository,
        broker: EventBroker,
        settings: Settings,
    ) -> None:
        self.providers = list(providers)
        self.repo = repo
        self.broker = broker
        self.settings = settings
        self._task: asyncio.Task[None] | None = None
        self._stopping = asyncio.Event()

    def supports(self, city_id: str, kind: TransportKind) -> bool:
        return bool(self.providers_for(city_id, kind))

    def providers_for(self, city_id: str, kind: TransportKind) -> list[ScheduleProvider]:
        city_key = city_id.strip().lower()
        return [
            provider
            for provider in self.providers
            if provider.city_id == city_key and provider.kind is kind
        ]

    def feeds_for(
        self,
        city_id: str,
        kind: TransportKind,
        direction: Direction | None = None,
        location_id: str | None = None,
    ) -> list[tuple[ScheduleProvider, ProviderFeed]]:
        location_key = location_id.strip().lower() if location_id else None
        result: list[tuple[ScheduleProvider, ProviderFeed]] = []
        for provider in self.providers_for(city_id, kind):
            if location_key is not None and provider.location_id != location_key:
                continue
            for feed in provider.feeds:
                if direction is None or feed.direction is direction:
                    result.append((provider, feed))
        return result

    async def start(self) -> None:
        await self.refresh_all()
        self._stopping.clear()
        self._task = asyncio.create_task(self._run(), name="avio-sync")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        for provider in self.providers:
            try:
                await provider.aclose()
            except Exception:
                logger.exception("Не удалось закрыть провайдер %s", provider.source_id)

    async def _run(self) -> None:
        while True:
            try:
                await asyncio.wait_for(
                    self._stopping.wait(),
                    timeout=self.settings.poll_interval_seconds,
                )
                return
            except asyncio.TimeoutError:
                pass
            try:
                await self.refresh_all()
            except Exception:
                logger.exception("Ошибка фонового обновления расписаний")

    async def refresh_all(self) -> None:
        results = await asyncio.gather(
            *(self.refresh_provider(provider) for provider in self.providers),
            return_exceptions=True,
        )
        for provider, result in zip(self.providers, results):
            if isinstance(result, Exception):
                logger.error(
                    "Необработанная ошибка обновления источника %s",
                    provider.source_id,
                    exc_info=(type(result), result, result.__traceback__),
                )

    async def refresh_provider(self, provider: ScheduleProvider) -> list[FeedResult]:
        attempted_at = utc_now()
        raw_results = await asyncio.gather(
            *(
                self._refresh_feed(provider, feed, attempted_at)
                for feed in provider.feeds
            ),
            return_exceptions=True,
        )

        results: list[FeedResult] = []
        for feed, raw_result in zip(provider.feeds, raw_results):
            if isinstance(raw_result, Exception):
                error = f"Внутренняя ошибка: {raw_result}"
                logger.error(
                    "Необработанная ошибка потока %s/%s",
                    provider.source_id,
                    feed.key,
                    exc_info=(type(raw_result), raw_result, raw_result.__traceback__),
                )
                await self.repo.record_failure(
                    source_id=provider.source_id,
                    feed_key=feed.key,
                    direction=feed.direction,
                    attempted_at=attempted_at,
                    error=error,
                )
                results.append(FeedResult(feed.key, False, error=error))
            else:
                results.append(raw_result)

        if any(result.ok for result in results):
            self.broker.publish(
                {
                    "type": "schedule.updated",
                    "source_id": provider.source_id,
                    "city_id": provider.city_id,
                    "kind": provider.kind.value,
                    "feeds": [result.feed_key for result in results if result.ok],
                    "changed": sum(result.changed for result in results),
                    "removed": sum(result.removed for result in results),
                    "at": to_utc_iso(utc_now()),
                }
            )
        return results

    async def _refresh_feed(
        self,
        provider: ScheduleProvider,
        feed: ProviderFeed,
        attempted_at: datetime,
    ) -> FeedResult:
        try:
            drafts = await provider.fetch(feed)
            items = [self._build_item(provider, feed, draft) for draft in drafts]
            diff = await self.repo.apply_snapshot(
                source_id=provider.source_id,
                feed_key=feed.key,
                direction=feed.direction,
                items=items,
                attempted_at=attempted_at,
            )
        except ProviderError as exc:
            error = str(exc)
            await self.repo.record_failure(
                source_id=provider.source_id,
                feed_key=feed.key,
                direction=feed.direction,
                attempted_at=attempted_at,
                error=error,
            )
            logger.warning(
                "Не удалось обновить %s/%s: %s", provider.source_id, feed.key, error
            )
            return FeedResult(feed.key, False, error=error)
        except Exception as exc:
            error = f"Внутренняя ошибка: {exc}"
            logger.exception(
                "Непредвиденная ошибка обновления %s/%s", provider.source_id, feed.key
            )
            await self.repo.record_failure(
                source_id=provider.source_id,
                feed_key=feed.key,
                direction=feed.direction,
                attempted_at=attempted_at,
                error=error,
            )
            return FeedResult(feed.key, False, error=error)

        logger.info(
            "%s/%s: получено %d, изменено %d, удалено %d",
            provider.source_id,
            feed.key,
            len(items),
            len(diff.changed_uids),
            len(diff.removed_uids),
        )
        return FeedResult(
            feed.key,
            True,
            changed=len(diff.changed_uids),
            removed=len(diff.removed_uids),
        )

    @staticmethod
    def _build_item(
        provider: ScheduleProvider,
        feed: ProviderFeed,
        draft: ScheduleDraft,
    ) -> ScheduleItem:
        tz = ZoneInfo(provider.timezone)
        details = draft.details
        if provider.kind is TransportKind.PLANE:
            aircraft_icao = details.get("aircraft_icao")
            flight_type = details.get("flight_type")
            details = {
                **details,
                "passenger_estimate": estimate_flight_passengers(
                    aircraft=draft.aircraft,
                    aircraft_icao=(
                        aircraft_icao if isinstance(aircraft_icao, str) else None
                    ),
                    flight_type=flight_type if isinstance(flight_type, str) else None,
                    airline=draft.title,
                    planned_at=draft.planned_at,
                    status=draft.status,
                ),
            }
        return ScheduleItem(
            uid=f"{provider.source_id}:{provider.kind.value}:{feed.key}:{draft.external_id}",
            source_id=provider.source_id,
            city_id=provider.city_id,
            city_name=provider.city_name,
            location_id=provider.location_id,
            location_name=provider.location_name,
            location_code=provider.location_code,
            kind=provider.kind,
            direction=feed.direction,
            external_id=draft.external_id,
            code=draft.code,
            title=draft.title,
            origin=draft.origin,
            destination=draft.destination,
            place=draft.place,
            planned_at=draft.planned_at,
            planned_date=draft.planned_at.astimezone(tz).date(),
            actual_at=draft.actual_at,
            status=draft.status,
            status_label=draft.status_label,
            status_raw=draft.status_raw,
            gate=draft.gate,
            desk=draft.desk,
            aircraft=draft.aircraft,
            details=details,
            updated_at=utc_now(),
        )
