from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date as date_type
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Float,
    Index,
    Integer,
    Text,
    delete,
    func,
    select,
    text,
    update,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.config import normalize_database_url
from app.domain.models import (
    DateCount,
    Direction,
    RemovedItem,
    ScheduleItem,
    StatusCode,
    TransportKind,
)

# Транзакционный advisory-lock: сериализует запись снимков и чтение курсора changes
# между всеми экземплярами backend, чтобы бот не терял изменения.
_ADVISORY_LOCK_KEY = 0x4156494F
# asyncpg ограничивает число параметров запроса (32767); при ~30 колонках
# на строку безопасный размер батча — 500 строк.
_UPSERT_BATCH_SIZE = 500


class Base(DeclarativeBase):
    pass


class ScheduleItemRow(Base):
    __tablename__ = "schedule_items"

    uid: Mapped[str] = mapped_column(Text, primary_key=True)
    source_id: Mapped[str] = mapped_column(Text, nullable=False)
    feed_key: Mapped[str] = mapped_column(Text, nullable=False)
    city_id: Mapped[str] = mapped_column(Text, nullable=False)
    city_name: Mapped[str] = mapped_column(Text, nullable=False)
    location_id: Mapped[str] = mapped_column(Text, nullable=False)
    location_name: Mapped[str] = mapped_column(Text, nullable=False)
    location_code: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    direction: Mapped[str | None] = mapped_column(Text, nullable=True)
    external_id: Mapped[str] = mapped_column(Text, nullable=False)
    code: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    origin: Mapped[str | None] = mapped_column(Text, nullable=True)
    destination: Mapped[str | None] = mapped_column(Text, nullable=True)
    place: Mapped[str | None] = mapped_column(Text, nullable=True)
    planned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    planned_date: Mapped[date_type] = mapped_column(Date, nullable=False)
    actual_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    status_label: Mapped[str] = mapped_column(Text, nullable=False)
    status_raw: Mapped[str | None] = mapped_column(Text, nullable=True)
    gate: Mapped[str | None] = mapped_column(Text, nullable=True)
    desk: Mapped[str | None] = mapped_column(Text, nullable=True)
    aircraft: Mapped[str | None] = mapped_column(Text, nullable=True)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    search_text: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    content_hash: Mapped[str] = mapped_column(Text, nullable=False)

    __table_args__ = (
        Index(
            "idx_schedule_location",
            "city_id",
            "location_id",
            "kind",
            "direction",
            "active",
            "planned_date",
            "planned_at",
        ),
        Index("idx_schedule_source", "source_id", "feed_key", "active"),
        Index("idx_schedule_changed", "updated_at"),
    )


class SourceStateRow(Base):
    __tablename__ = "source_state"

    source_id: Mapped[str] = mapped_column(Text, primary_key=True)
    feed_key: Mapped[str] = mapped_column(Text, primary_key=True)
    direction: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    item_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class ApiKeyRow(Base):
    __tablename__ = "api_keys"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    key_prefix: Mapped[str] = mapped_column(Text, nullable=False)
    key_hash: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class SurgeSampleRow(Base):
    __tablename__ = "surge_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    point_key: Mapped[str] = mapped_column(Text, nullable=False)
    city_id: Mapped[str] = mapped_column(Text, nullable=False)
    sampled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    value: Mapped[float] = mapped_column(Float, nullable=False)
    avg_value: Mapped[float] = mapped_column(Float, nullable=False)
    max_value: Mapped[float] = mapped_column(Float, nullable=False)

    __table_args__ = (Index("idx_surge_point_time", "point_key", "sampled_at"),)


@dataclass(frozen=True, slots=True)
class ApiKeyInfo:
    id: int
    name: str
    key_prefix: str
    created_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None


@dataclass(frozen=True, slots=True)
class SnapshotDiff:
    changed_uids: tuple[str, ...]
    removed_uids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SourceState:
    source_id: str
    feed_key: str
    direction: Direction | None
    last_attempt_at: datetime | None
    last_success_at: datetime | None
    last_error: str | None
    item_count: int


@dataclass(frozen=True, slots=True)
class ChangesResult:
    cursor: datetime
    items: list[ScheduleItem]
    removed: list[RemovedItem]


def _normalize_search(value: str) -> str:
    return value.strip().lower().replace("ё", "е")


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _build_search_text(item: ScheduleItem) -> str:
    parts: list[str] = [
        item.code,
        item.title,
        item.origin or "",
        item.destination or "",
        item.place or "",
    ]
    details = item.details
    for key in ("airline_en", "airport_en", "flight_number_original", "registration"):
        value = details.get(key)
        if isinstance(value, str):
            parts.append(value)
    for key in ("codeshare_flights", "codeshare_airlines"):
        value = details.get(key)
        if isinstance(value, list):
            parts.extend(str(entry) for entry in value if entry)
    return _normalize_search(" ".join(parts))


def _content_hash(item: ScheduleItem) -> str:
    payload = item.model_dump(mode="json", exclude={"updated_at"})
    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


class ScheduleRepository:
    def __init__(self, database_url: str, *, pool_size: int = 5) -> None:
        self._engine: AsyncEngine = create_async_engine(
            normalize_database_url(database_url),
            pool_pre_ping=True,
            pool_size=pool_size,
            max_overflow=pool_size,
        )
        self._sessionmaker = async_sessionmaker(self._engine, expire_on_commit=False)

    async def init_schema(self) -> None:
        async with self._engine.begin() as connection:
            # Безопасное создание схемы при одновременном старте нескольких реплик.
            await connection.execute(select(func.pg_advisory_xact_lock(_ADVISORY_LOCK_KEY)))
            # Мягкая миграция существующей базы: выделяем локации (аэропорты) в городе.
            await connection.execute(
                text(
                    "ALTER TABLE IF EXISTS schedule_items "
                    "ADD COLUMN IF NOT EXISTS location_id TEXT"
                )
            )
            await connection.execute(
                text(
                    "ALTER TABLE IF EXISTS schedule_items "
                    "ADD COLUMN IF NOT EXISTS location_name TEXT"
                )
            )
            await connection.execute(
                text(
                    "ALTER TABLE IF EXISTS schedule_items "
                    "ADD COLUMN IF NOT EXISTS location_code TEXT"
                )
            )
            await connection.run_sync(Base.metadata.create_all)
            await connection.execute(
                text(
                    "UPDATE schedule_items "
                    "SET location_id = 'kzn', location_name = 'Казань', location_code = 'KZN' "
                    "WHERE location_id IS NULL AND source_id = 'kazan-airport'"
                )
            )
            await connection.execute(
                text("ALTER TABLE schedule_items ALTER COLUMN location_id SET NOT NULL")
            )
            await connection.execute(
                text("ALTER TABLE schedule_items ALTER COLUMN location_name SET NOT NULL")
            )
            await connection.execute(
                text("ALTER TABLE schedule_items ALTER COLUMN location_code SET NOT NULL")
            )
            await connection.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS idx_schedule_location "
                    "ON schedule_items(city_id, location_id, kind, direction, active, "
                    "planned_date, planned_at)"
                )
            )

    async def dispose(self) -> None:
        await self._engine.dispose()

    # --- запись снимков -------------------------------------------------

    async def apply_snapshot(
        self,
        *,
        source_id: str,
        feed_key: str,
        direction: Direction | None,
        items: Iterable[ScheduleItem],
        attempted_at: datetime,
    ) -> SnapshotDiff:
        by_uid = {item.uid: item for item in items}
        direction_value = direction.value if direction is not None else None

        async with self._sessionmaker() as session:
            async with session.begin():
                await session.execute(select(func.pg_advisory_xact_lock(_ADVISORY_LOCK_KEY)))
                applied_at = (await session.execute(select(func.clock_timestamp()))).scalar_one()

                existing_rows = (
                    await session.execute(
                        select(
                            ScheduleItemRow.uid,
                            ScheduleItemRow.active,
                            ScheduleItemRow.content_hash,
                        ).where(
                            ScheduleItemRow.source_id == source_id,
                            ScheduleItemRow.feed_key == feed_key,
                        )
                    )
                ).all()
                existing = {row.uid: row for row in existing_rows}

                upserts: list[dict[str, Any]] = []
                changed_uids: list[str] = []

                for uid, item in by_uid.items():
                    content_hash = _content_hash(item)
                    row = existing.get(uid)
                    if row is not None and row.active and row.content_hash == content_hash:
                        continue
                    changed_uids.append(uid)
                    upserts.append(
                        {
                            "uid": item.uid,
                            "source_id": source_id,
                            "feed_key": feed_key,
                            "city_id": item.city_id,
                            "city_name": item.city_name,
                            "location_id": item.location_id,
                            "location_name": item.location_name,
                            "location_code": item.location_code,
                            "kind": item.kind.value,
                            "direction": (
                                item.direction.value if item.direction is not None else None
                            ),
                            "external_id": item.external_id,
                            "code": item.code,
                            "title": item.title,
                            "origin": item.origin,
                            "destination": item.destination,
                            "place": item.place,
                            "planned_at": item.planned_at,
                            "planned_date": item.planned_date,
                            "actual_at": item.actual_at,
                            "status": item.status.value,
                            "status_label": item.status_label,
                            "status_raw": item.status_raw,
                            "gate": item.gate,
                            "desk": item.desk,
                            "aircraft": item.aircraft,
                            "details": item.details,
                            "search_text": _build_search_text(item),
                            "updated_at": applied_at,
                            "active": True,
                            "content_hash": content_hash,
                        }
                    )

                removed_uids = [
                    uid
                    for uid, row in existing.items()
                    if row.active and uid not in by_uid
                ]

                update_columns: dict[str, Any] | None = None
                for start in range(0, len(upserts), _UPSERT_BATCH_SIZE):
                    insert_stmt = pg_insert(ScheduleItemRow).values(
                        upserts[start : start + _UPSERT_BATCH_SIZE]
                    )
                    if update_columns is None:
                        update_columns = {
                            column.name: getattr(insert_stmt.excluded, column.name)
                            for column in ScheduleItemRow.__table__.columns
                            if column.name != "uid"
                        }
                    await session.execute(
                        insert_stmt.on_conflict_do_update(
                            index_elements=[ScheduleItemRow.uid],
                            set_=update_columns,
                        )
                    )

                for start in range(0, len(removed_uids), _UPSERT_BATCH_SIZE):
                    await session.execute(
                        update(ScheduleItemRow)
                        .where(
                            ScheduleItemRow.uid.in_(
                                removed_uids[start : start + _UPSERT_BATCH_SIZE]
                            ),
                            ScheduleItemRow.active.is_(True),
                        )
                        .values(active=False, updated_at=applied_at)
                    )

                state_stmt = pg_insert(SourceStateRow).values(
                    source_id=source_id,
                    feed_key=feed_key,
                    direction=direction_value,
                    last_attempt_at=attempted_at,
                    last_success_at=applied_at,
                    last_error=None,
                    item_count=len(by_uid),
                )
                state_stmt = state_stmt.on_conflict_do_update(
                    index_elements=[SourceStateRow.source_id, SourceStateRow.feed_key],
                    set_={
                        "direction": state_stmt.excluded.direction,
                        "last_attempt_at": state_stmt.excluded.last_attempt_at,
                        "last_success_at": state_stmt.excluded.last_success_at,
                        "last_error": None,
                        "item_count": state_stmt.excluded.item_count,
                    },
                )
                await session.execute(state_stmt)

        return SnapshotDiff(
            changed_uids=tuple(changed_uids),
            removed_uids=tuple(removed_uids),
        )

    async def record_failure(
        self,
        *,
        source_id: str,
        feed_key: str,
        direction: Direction | None,
        attempted_at: datetime,
        error: str,
    ) -> None:
        direction_value = direction.value if direction is not None else None
        async with self._sessionmaker() as session:
            async with session.begin():
                stmt = pg_insert(SourceStateRow).values(
                    source_id=source_id,
                    feed_key=feed_key,
                    direction=direction_value,
                    last_attempt_at=attempted_at,
                    last_success_at=None,
                    last_error=error,
                    item_count=0,
                )
                stmt = stmt.on_conflict_do_update(
                    index_elements=[SourceStateRow.source_id, SourceStateRow.feed_key],
                    set_={
                        "direction": stmt.excluded.direction,
                        "last_attempt_at": stmt.excluded.last_attempt_at,
                        "last_error": stmt.excluded.last_error,
                    },
                )
                await session.execute(stmt)

    # --- ключи API ------------------------------------------------------

    @staticmethod
    def _api_key_info(row: ApiKeyRow) -> ApiKeyInfo:
        return ApiKeyInfo(
            id=row.id,
            name=row.name,
            key_prefix=row.key_prefix,
            created_at=row.created_at,
            last_used_at=row.last_used_at,
            revoked_at=row.revoked_at,
        )

    async def create_api_key(
        self,
        *,
        name: str,
        key_prefix: str,
        key_hash: str,
    ) -> ApiKeyInfo:
        row = ApiKeyRow(
            name=name,
            key_prefix=key_prefix,
            key_hash=key_hash,
            created_at=datetime.now(timezone.utc),
        )
        async with self._sessionmaker() as session:
            async with session.begin():
                session.add(row)
        return self._api_key_info(row)

    async def list_api_keys(self) -> list[ApiKeyInfo]:
        async with self._sessionmaker() as session:
            rows = (
                await session.execute(
                    select(ApiKeyRow).order_by(ApiKeyRow.created_at.desc(), ApiKeyRow.id.desc())
                )
            ).scalars().all()
        return [self._api_key_info(row) for row in rows]

    async def revoke_api_key(self, key_id: int) -> bool:
        async with self._sessionmaker() as session:
            async with session.begin():
                result = await session.execute(
                    update(ApiKeyRow)
                    .where(
                        ApiKeyRow.id == key_id,
                        ApiKeyRow.revoked_at.is_(None),
                    )
                    .values(revoked_at=datetime.now(timezone.utc))
                )
        return bool(result.rowcount)

    async def find_active_api_key(self, key_hash: str) -> ApiKeyInfo | None:
        async with self._sessionmaker() as session:
            async with session.begin():
                row = (
                    await session.execute(
                        select(ApiKeyRow).where(
                            ApiKeyRow.key_hash == key_hash,
                            ApiKeyRow.revoked_at.is_(None),
                        )
                    )
                ).scalar_one_or_none()
                if row is None:
                    return None
                row.last_used_at = datetime.now(timezone.utc)
            return self._api_key_info(row)

    async def has_active_api_keys(self) -> bool:
        async with self._sessionmaker() as session:
            exists = await session.execute(
                select(ApiKeyRow.id)
                .where(ApiKeyRow.revoked_at.is_(None))
                .limit(1)
            )
        return exists.scalar_one_or_none() is not None

    # --- история спроса (кэф) -------------------------------------------

    async def add_surge_sample(
        self,
        *,
        point_key: str,
        city_id: str,
        value: float,
        avg_value: float,
        max_value: float,
    ) -> None:
        row = SurgeSampleRow(
            point_key=point_key,
            city_id=city_id,
            sampled_at=datetime.now(timezone.utc),
            value=value,
            avg_value=avg_value,
            max_value=max_value,
        )
        async with self._sessionmaker() as session:
            async with session.begin():
                session.add(row)

    async def surge_samples(
        self, point_key: str, *, hours: int = 3
    ) -> list[tuple[datetime, float]]:
        since = datetime.now(timezone.utc).timestamp() - hours * 3600
        since_dt = datetime.fromtimestamp(since, tz=timezone.utc)
        async with self._sessionmaker() as session:
            rows = (
                await session.execute(
                    select(SurgeSampleRow.sampled_at, SurgeSampleRow.value)
                    .where(
                        SurgeSampleRow.point_key == point_key,
                        SurgeSampleRow.sampled_at >= since_dt,
                    )
                    .order_by(SurgeSampleRow.sampled_at)
                )
            ).all()
        return [(row[0], float(row[1])) for row in rows]

    async def prune_surge_samples(self, *, days: int = 3) -> None:
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        async with self._sessionmaker() as session:
            async with session.begin():
                await session.execute(
                    delete(SurgeSampleRow).where(SurgeSampleRow.sampled_at < cutoff)
                )

    # --- чтение ---------------------------------------------------------

    async def list_states(self) -> list[SourceState]:
        async with self._sessionmaker() as session:
            rows = (
                await session.execute(
                    select(SourceStateRow).order_by(
                        SourceStateRow.source_id, SourceStateRow.feed_key
                    )
                )
            ).scalars().all()
        return [
            SourceState(
                source_id=row.source_id,
                feed_key=row.feed_key,
                direction=Direction(row.direction) if row.direction else None,
                last_attempt_at=row.last_attempt_at,
                last_success_at=row.last_success_at,
                last_error=row.last_error,
                item_count=row.item_count,
            )
            for row in rows
        ]

    async def query(
        self,
        *,
        city_id: str,
        kind: TransportKind,
        direction: Direction | None,
        date: date_type | None,
        q: str | None,
        terminal: str | None,
        statuses: tuple[StatusCode, ...],
        limit: int,
        offset: int,
        location_id: str | None = None,
    ) -> tuple[list[ScheduleItem], int]:
        conditions = self._filter_conditions(
            city_id=city_id,
            location_id=location_id,
            kind=kind,
            direction=direction,
            date=date,
            q=q,
            terminal=terminal,
            statuses=statuses,
        )
        conditions.append(ScheduleItemRow.active.is_(True))

        async with self._sessionmaker() as session:
            total = (
                await session.execute(
                    select(func.count()).select_from(ScheduleItemRow).where(*conditions)
                )
            ).scalar_one()
            rows = (
                await session.execute(
                    select(ScheduleItemRow)
                    .where(*conditions)
                    .order_by(
                        ScheduleItemRow.planned_at.asc(),
                        ScheduleItemRow.code.asc(),
                        ScheduleItemRow.uid.asc(),
                    )
                    .limit(limit)
                    .offset(offset)
                )
            ).scalars().all()
        return [self._row_to_item(row) for row in rows], int(total)

    async def date_counts(
        self,
        *,
        city_id: str,
        kind: TransportKind,
        direction: Direction | None,
        location_id: str | None = None,
    ) -> list[DateCount]:
        conditions = self._filter_conditions(
            city_id=city_id,
            location_id=location_id,
            kind=kind,
            direction=direction,
            date=None,
            q=None,
            terminal=None,
            statuses=(),
        )
        conditions.append(ScheduleItemRow.active.is_(True))

        async with self._sessionmaker() as session:
            rows = (
                await session.execute(
                    select(ScheduleItemRow.planned_date, func.count())
                    .where(*conditions)
                    .group_by(ScheduleItemRow.planned_date)
                    .order_by(ScheduleItemRow.planned_date.asc())
                )
            ).all()
        return [
            DateCount(date=planned_date.isoformat(), count=int(count))
            for planned_date, count in rows
        ]

    async def list_terminals(
        self,
        *,
        city_id: str,
        kind: TransportKind,
        direction: Direction | None,
        location_id: str | None = None,
    ) -> list[str]:
        conditions = self._filter_conditions(
            city_id=city_id,
            location_id=location_id,
            kind=kind,
            direction=direction,
            date=None,
            q=None,
            terminal=None,
            statuses=(),
        )
        conditions.extend(
            [
                ScheduleItemRow.active.is_(True),
                ScheduleItemRow.place.is_not(None),
                ScheduleItemRow.place != "",
            ]
        )

        async with self._sessionmaker() as session:
            rows = (
                await session.execute(
                    select(ScheduleItemRow.place)
                    .where(*conditions)
                    .distinct()
                    .order_by(ScheduleItemRow.place.asc())
                )
            ).scalars().all()
        return [place for place in rows if place]

    async def get_active(self, uid: str) -> ScheduleItem | None:
        async with self._sessionmaker() as session:
            row = await session.get(ScheduleItemRow, uid)
        if row is None or not row.active:
            return None
        return self._row_to_item(row)

    async def changes(
        self,
        *,
        since: datetime,
        city_id: str | None = None,
        kind: TransportKind | None = None,
        direction: Direction | None = None,
        location_id: str | None = None,
    ) -> ChangesResult:
        if since.tzinfo is None:
            raise ValueError("since должен содержать часовой пояс")

        conditions = self._filter_conditions(
            city_id=city_id.strip().lower() if city_id else None,
            location_id=location_id.strip().lower() if location_id else None,
            kind=kind,
            direction=direction,
            date=None,
            q=None,
            terminal=None,
            statuses=(),
        )

        # Курсор и чтение выполняются под тем же advisory-lock, что и запись снимков.
        async with self._sessionmaker() as session:
            async with session.begin():
                await session.execute(select(func.pg_advisory_xact_lock(_ADVISORY_LOCK_KEY)))
                cursor = (await session.execute(select(func.clock_timestamp()))).scalar_one()

                active_rows = (
                    await session.execute(
                        select(ScheduleItemRow)
                        .where(
                            *conditions,
                            ScheduleItemRow.active.is_(True),
                            ScheduleItemRow.updated_at > since,
                            ScheduleItemRow.updated_at <= cursor,
                        )
                        .order_by(
                            ScheduleItemRow.updated_at.asc(),
                            ScheduleItemRow.uid.asc(),
                        )
                    )
                ).scalars().all()

                removed_rows = (
                    await session.execute(
                        select(ScheduleItemRow)
                        .where(
                            *conditions,
                            ScheduleItemRow.active.is_(False),
                            ScheduleItemRow.updated_at > since,
                            ScheduleItemRow.updated_at <= cursor,
                        )
                        .order_by(
                            ScheduleItemRow.updated_at.asc(),
                            ScheduleItemRow.uid.asc(),
                        )
                    )
                ).scalars().all()

        removed = [
            RemovedItem(
                uid=row.uid,
                source_id=row.source_id,
                city_id=row.city_id,
                kind=row.kind,
                direction=row.direction,
                updated_at=row.updated_at,
            )
            for row in removed_rows
        ]
        return ChangesResult(
            cursor=cursor,
            items=[self._row_to_item(row) for row in active_rows],
            removed=removed,
        )

    # --- внутренние помощники ------------------------------------------

    @staticmethod
    def _filter_conditions(
        *,
        city_id: str | None,
        kind: TransportKind | None,
        direction: Direction | None,
        date: date_type | None,
        q: str | None,
        terminal: str | None,
        statuses: tuple[StatusCode, ...],
        location_id: str | None = None,
    ) -> list[Any]:
        conditions: list[Any] = []

        if city_id:
            conditions.append(ScheduleItemRow.city_id == city_id.strip().lower())
        if location_id:
            conditions.append(ScheduleItemRow.location_id == location_id.strip().lower())
        if kind is not None:
            conditions.append(ScheduleItemRow.kind == kind.value)
        if direction is not None:
            conditions.append(ScheduleItemRow.direction == direction.value)
        if date is not None:
            conditions.append(ScheduleItemRow.planned_date == date)
        if terminal and terminal.strip():
            conditions.append(
                func.lower(ScheduleItemRow.place) == terminal.strip().lower()
            )
        if statuses:
            conditions.append(
                ScheduleItemRow.status.in_([status.value for status in statuses])
            )
        if q and q.strip():
            pattern = f"%{_escape_like(_normalize_search(q))}%"
            conditions.append(ScheduleItemRow.search_text.like(pattern, escape="\\"))

        return conditions

    @staticmethod
    def _row_to_item(row: ScheduleItemRow) -> ScheduleItem:
        return ScheduleItem(
            uid=row.uid,
            source_id=row.source_id,
            city_id=row.city_id,
            city_name=row.city_name,
            location_id=row.location_id,
            location_name=row.location_name,
            location_code=row.location_code,
            kind=row.kind,
            direction=row.direction,
            external_id=row.external_id,
            code=row.code,
            title=row.title,
            origin=row.origin,
            destination=row.destination,
            place=row.place,
            planned_at=row.planned_at,
            planned_date=row.planned_date,
            actual_at=row.actual_at,
            status=row.status,
            status_label=row.status_label,
            status_raw=row.status_raw,
            gate=row.gate,
            desk=row.desk,
            aircraft=row.aircraft,
            details=row.details or {},
            updated_at=row.updated_at,
        )
