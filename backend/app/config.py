from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv

DEFAULT_DATABASE_URL = "postgresql+asyncpg://avio:avio@localhost:5432/avio"


def normalize_database_url(value: str) -> str:
    """Приводит стандартный postgresql:// к async-драйверу asyncpg."""
    if value.startswith("postgres://"):
        return "postgresql+asyncpg://" + value[len("postgres://") :]
    if value.startswith("postgresql://"):
        return "postgresql+asyncpg://" + value[len("postgresql://") :]
    return value


def _positive_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ValueError(f"Переменная окружения {name} должна быть числом") from exc
    if value <= 0:
        raise ValueError(f"Переменная окружения {name} должна быть больше нуля")
    return value


def _positive_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"Переменная окружения {name} должна быть целым числом") from exc
    if value <= 0:
        raise ValueError(f"Переменная окружения {name} должна быть больше нуля")
    return value


@dataclass(frozen=True, slots=True)
class Settings:
    database_url: str = DEFAULT_DATABASE_URL
    db_pool_size: int = 5
    poll_interval_seconds: float = 30.0
    http_timeout_seconds: float = 15.0
    stale_after_seconds: float = 120.0
    private_api_keys: tuple[str, ...] = ()
    admin_password: str = ""
    fleet_session_path: str = "/srv/secrets/fleet_session.txt"
    fleet_park_id: str = "2fbb53685e62462789347a6aebddf75a"
    surge_collect_interval_seconds: float = 120.0
    app_name: str = "Avio"

    @classmethod
    def from_env(cls) -> "Settings":
        load_dotenv()

        poll_interval = _positive_float("POLL_INTERVAL_SECONDS", 30.0)
        stale_default = max(120.0, poll_interval * 3)
        stale_raw = os.getenv("STALE_AFTER_SECONDS")
        stale_after = (
            _positive_float("STALE_AFTER_SECONDS", stale_default)
            if stale_raw and stale_raw.strip()
            else stale_default
        )
        keys_raw = os.getenv("PRIVATE_API_KEYS", "")
        keys = tuple(key.strip() for key in keys_raw.split(",") if key.strip())
        database_url = normalize_database_url(
            os.getenv("DATABASE_URL", DEFAULT_DATABASE_URL).strip() or DEFAULT_DATABASE_URL
        )

        return cls(
            database_url=database_url,
            db_pool_size=_positive_int("DB_POOL_SIZE", 5),
            poll_interval_seconds=poll_interval,
            http_timeout_seconds=_positive_float("HTTP_TIMEOUT_SECONDS", 15.0),
            stale_after_seconds=stale_after,
            private_api_keys=keys,
            admin_password=os.getenv("ADMIN_PASSWORD", "").strip(),
            fleet_session_path=(
                os.getenv("FLEET_SESSION_PATH", "").strip()
                or "/srv/secrets/fleet_session.txt"
            ),
            fleet_park_id=(
                os.getenv("FLEET_PARK_ID", "").strip()
                or "2fbb53685e62462789347a6aebddf75a"
            ),
            surge_collect_interval_seconds=_positive_float(
                "SURGE_COLLECT_INTERVAL_SECONDS", 120.0
            ),
        )
