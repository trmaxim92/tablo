from __future__ import annotations

from datetime import date as date_type
from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field, field_validator


class TransportKind(str, Enum):
    PLANE = "plane"
    TRAIN = "train"
    EVENT = "event"


KIND_LABELS: dict[TransportKind, str] = {
    TransportKind.PLANE: "Самолёты",
    TransportKind.TRAIN: "Поезда",
    TransportKind.EVENT: "Афиша",
}


class Direction(str, Enum):
    ARRIVAL = "arrival"
    DEPARTURE = "departure"


class StatusCode(str, Enum):
    SCHEDULED = "scheduled"
    CHECK_IN = "check_in"
    CHECK_IN_CLOSED = "check_in_closed"
    DELAYED = "delayed"
    DEPARTED = "departed"
    LANDED = "landed"
    CANCELLED = "cancelled"
    UNKNOWN = "unknown"


class ScheduleDraft(BaseModel):
    """Нормализованная запись от провайдера — ещё без привязки к городу и источнику."""

    external_id: str = Field(min_length=1)
    code: str = Field(min_length=1)
    title: str = Field(min_length=1)
    origin: str | None = None
    destination: str | None = None
    place: str | None = None
    planned_at: datetime
    actual_at: datetime | None = None
    status: StatusCode
    status_label: str
    status_raw: str | None = None
    gate: str | None = None
    desk: str | None = None
    aircraft: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)

    @field_validator("planned_at", "actual_at")
    @classmethod
    def _require_timezone(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            raise ValueError("Дата и время должны содержать часовой пояс")
        return value


class ScheduleItem(ScheduleDraft):
    """Единая запись расписания для самолётов, поездов и афиши."""

    uid: str
    source_id: str
    city_id: str
    city_name: str
    location_id: str
    location_name: str
    location_code: str
    kind: TransportKind
    direction: Direction | None = None
    planned_date: date_type
    updated_at: datetime


class DateCount(BaseModel):
    date: str
    count: int


class SourceHealth(BaseModel):
    source_id: str
    feed: str
    direction: Direction | None = None
    last_attempt_at: datetime | None = None
    last_success_at: datetime | None = None
    stale: bool = False
    error: str | None = None


class ScheduleMeta(BaseModel):
    generated_at: datetime
    city_id: str
    location: str | None = None
    kind: TransportKind
    direction: Direction | None = None
    date: str | None = None
    total: int
    limit: int
    offset: int
    available_dates: list[DateCount] = Field(default_factory=list)
    terminals: list[str] = Field(default_factory=list)
    updated_at: datetime | None = None
    stale: bool = False
    sources: list[SourceHealth] = Field(default_factory=list)


class ScheduleResponse(BaseModel):
    meta: ScheduleMeta
    items: list[ScheduleItem]


class RemovedItem(BaseModel):
    uid: str
    source_id: str
    city_id: str
    kind: TransportKind
    direction: Direction | None = None
    updated_at: datetime


class ChangesMeta(BaseModel):
    since: datetime
    server_time: datetime


class ChangesResponse(BaseModel):
    meta: ChangesMeta
    items: list[ScheduleItem]
    removed: list[RemovedItem]


class SourceInfo(BaseModel):
    id: str
    name: str
    url: str | None = None
    health: list[SourceHealth] = Field(default_factory=list)


class LocationInfo(BaseModel):
    """Аэропорт, вокзал или площадка внутри города."""

    id: str
    name: str
    code: str
    sources: list[SourceInfo] = Field(default_factory=list)


class KindInfo(BaseModel):
    kind: TransportKind
    label: str
    locations: list[LocationInfo] = Field(default_factory=list)


class CityInfo(BaseModel):
    id: str
    name: str
    timezone: str
    kinds: list[KindInfo] = Field(default_factory=list)


class CitiesResponse(BaseModel):
    cities: list[CityInfo]
