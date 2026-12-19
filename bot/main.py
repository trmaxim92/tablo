from __future__ import annotations

import asyncio
import logging
import math
import os
import sqlite3
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
# httpx логирует полный URL запроса, в котором содержится токен бота.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
logger = logging.getLogger("avio-bot")

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
WEB_APP_URL = os.getenv("TELEGRAM_WEB_APP_URL", "https://park-kosmo.ru/tg").strip()
BACKEND_API_URL = os.getenv("BACKEND_API_URL", "http://backend:8000").rstrip("/")
DB_PATH = Path(os.getenv("BOT_DB_PATH", "/data/bot.sqlite3"))
HEARTBEAT_FILE = Path(os.getenv("HEARTBEAT_FILE", "/tmp/bot_heartbeat"))
ALERT_POLL_SECONDS = float(os.getenv("ALERT_POLL_SECONDS", "60"))
API_BASE = f"https://api.telegram.org/bot{TOKEN}"

DEFAULT_CITY = "moscow"
DEFAULT_THRESHOLD = 1500
THRESHOLDS = (700, 1000, 1500, 2500)
LEAD_OPTIONS = (30, 60, 120)
SURGE_THRESHOLDS = (1.3, 1.5, 1.8, 2.2)

CITY_LABELS = {
    "moscow": "Москва",
    "kazan": "Казань",
    "nizhny-novgorod": "Нижний Новгород",
    "ufa": "Уфа",
    "arkhangelsk": "Архангельск",
    "saransk": "Саранск",
}
CITY_COORDS = {
    "moscow": (55.7558, 37.6173),
    "kazan": (55.7963, 49.1088),
    "nizhny-novgorod": (56.3269, 44.0059),
    "ufa": (54.7388, 55.9721),
    "arkhangelsk": (64.5393, 40.5184),
    "saransk": (54.1838, 45.1749),
}

WELCOME_TEXT = (
    "Avio — радар прилётов и афиши.\n\n"
    "• окна прилётов по аэропортам\n"
    "• оценка пассажиропотока\n"
    "• события городов с оценкой аудитории\n\n"
    "Нажмите «Открыть радар», чтобы запустить Mini App."
)

SETUP_INSTRUCTION = (
    "Как настроить приложение:\n\n"
    "1. Нажмите «Открыть радар» — откроется Mini App с окнами прилётов, событиями "
    "и разделом «Спрос» (кэф такси, карта, тарифы).\n"
    "2. Город можно выбрать кнопкой в шапке радара или в профиле Mini App.\n"
    "3. Откройте /settings — здесь включаются и отключаются уведомления о высоком потоке "
    "и росте кэфа.\n"
    "4. Выберите город вручную или определите его по геолокации.\n"
    "5. Настройте разделы (аэропорты, события, кэф), пороги, за сколько минут предупреждать "
    "и ночной режим.\n\n"
    "Бот пришлёт уведомление, когда в вашем городе ожидается высокий поток людей "
    "или вырастет спрос на такси."
)

HELP_TEXT = (
    "Команды:\n"
    "/start — открыть радар и инструкция по настройке\n"
    "/settings — настройки уведомлений\n"
    "/city — выбрать город\n"
    "/help — эта справка\n\n"
    f"Mini App: {WEB_APP_URL}"
)

WEB_APP_KEYBOARD = {
    "inline_keyboard": [[{"text": "Открыть радар", "web_app": {"url": WEB_APP_URL}}]]
}
START_KEYBOARD = {
    "inline_keyboard": [
        [{"text": "Открыть радар", "web_app": {"url": WEB_APP_URL}}],
        [{"text": "Настроить уведомления", "callback_data": "open_settings"}],
    ]
}
INSTRUCTION_KEYBOARD = {
    "inline_keyboard": [
        [{"text": "Настроить уведомления", "callback_data": "open_settings"}],
        [{"text": "Открыть радар", "web_app": {"url": WEB_APP_URL}}],
    ]
}
ALERT_KEYBOARD = {
    "inline_keyboard": [[{"text": "Открыть радар", "web_app": {"url": WEB_APP_URL}}]]
}
LOCATION_KEYBOARD = {
    "keyboard": [[{"text": "📍 Отправить геолокацию", "request_location": True}]],
    "resize_keyboard": True,
    "one_time_keyboard": True,
}


def format_number(value: int | float) -> str:
    return f"{int(round(value)):,}".replace(",", " ")


def format_time(value: datetime) -> str:
    return value.strftime("%H:%M")


def format_window(start: datetime, end: datetime, today: datetime.date) -> str:
    if start.date() != today:
        return f"{start.strftime('%d.%m')} {format_time(start)}–{format_time(end)}"
    return f"{format_time(start)}–{format_time(end)}"


def parse_iso(value: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return None
    if parsed.tzinfo is None:
        return None
    return parsed


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * radius * math.asin(math.sqrt(a))


class Storage:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                chat_id INTEGER PRIMARY KEY,
                username TEXT,
                first_name TEXT,
                city_id TEXT NOT NULL DEFAULT 'moscow',
                city_name TEXT,
                alerts_enabled INTEGER NOT NULL DEFAULT 1,
                airports_enabled INTEGER NOT NULL DEFAULT 1,
                events_enabled INTEGER NOT NULL DEFAULT 1,
                threshold INTEGER NOT NULL DEFAULT 1500,
                lead_minutes INTEGER NOT NULL DEFAULT 60,
                quiet_night INTEGER NOT NULL DEFAULT 0,
                surge_enabled INTEGER NOT NULL DEFAULT 1,
                surge_threshold REAL NOT NULL DEFAULT 1.5,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sent_alerts (
                chat_id INTEGER NOT NULL,
                alert_key TEXT NOT NULL,
                sent_at REAL NOT NULL,
                PRIMARY KEY (chat_id, alert_key)
            );
            """
        )
        columns = {
            row["name"]
            for row in self._conn.execute("PRAGMA table_info(users)").fetchall()
        }
        if "surge_enabled" not in columns:
            self._conn.execute(
                "ALTER TABLE users ADD COLUMN surge_enabled INTEGER NOT NULL DEFAULT 1"
            )
        if "surge_threshold" not in columns:
            self._conn.execute(
                "ALTER TABLE users ADD COLUMN surge_threshold REAL NOT NULL DEFAULT 1.5"
            )
        if "city_name" not in columns:
            self._conn.execute("ALTER TABLE users ADD COLUMN city_name TEXT")
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def _row_to_user(self, row: sqlite3.Row) -> dict[str, Any]:
        user = dict(row)
        for key in (
            "alerts_enabled",
            "airports_enabled",
            "events_enabled",
            "quiet_night",
            "surge_enabled",
        ):
            user[key] = bool(user.get(key))
        user["surge_threshold"] = float(user.get("surge_threshold") or 1.5)
        return user

    def get_user(self, chat_id: int) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT * FROM users WHERE chat_id = ?", (chat_id,)
        ).fetchone()
        return self._row_to_user(row) if row is not None else None

    def get_or_create_user(
        self, chat_id: int, info: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        user = self.get_user(chat_id)
        info = info or {}
        username = info.get("username")
        first_name = info.get("first_name")
        now = datetime.now().isoformat(timespec="seconds")
        if user is None:
            self._conn.execute(
                """
                INSERT INTO users (chat_id, username, first_name, city_id, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (chat_id, username, first_name, DEFAULT_CITY, now, now),
            )
            self._conn.commit()
        elif username or first_name:
            self._conn.execute(
                "UPDATE users SET username = COALESCE(?, username), "
                "first_name = COALESCE(?, first_name), updated_at = ? WHERE chat_id = ?",
                (username, first_name, now, chat_id),
            )
            self._conn.commit()
        return self.get_user(chat_id) or {}

    def update_user(self, chat_id: int, **fields: Any) -> dict[str, Any] | None:
        allowed = {
            "city_id",
            "city_name",
            "alerts_enabled",
            "airports_enabled",
            "events_enabled",
            "threshold",
            "lead_minutes",
            "quiet_night",
            "surge_enabled",
            "surge_threshold",
            "username",
            "first_name",
        }
        updates = {key: value for key, value in fields.items() if key in allowed}
        if updates:
            updates["updated_at"] = datetime.now().isoformat(timespec="seconds")
            assignments = ", ".join(f"{key} = ?" for key in updates)
            values = [int(value) if isinstance(value, bool) else value for value in updates.values()]
            self._conn.execute(
                f"UPDATE users SET {assignments} WHERE chat_id = ?",
                (*values, chat_id),
            )
            self._conn.commit()
        return self.get_user(chat_id)

    def enabled_users_by_city(self) -> dict[str, list[dict[str, Any]]]:
        rows = self._conn.execute(
            "SELECT * FROM users WHERE alerts_enabled = 1"
        ).fetchall()
        groups: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            user = self._row_to_user(row)
            groups.setdefault(user["city_id"], []).append(user)
        return groups

    def was_alert_sent(self, chat_id: int, alert_key: str) -> bool:
        row = self._conn.execute(
            "SELECT 1 FROM sent_alerts WHERE chat_id = ? AND alert_key = ?",
            (chat_id, alert_key),
        ).fetchone()
        return row is not None

    def mark_alert_sent(self, chat_id: int, alert_key: str) -> None:
        self._conn.execute(
            "INSERT OR REPLACE INTO sent_alerts (chat_id, alert_key, sent_at) VALUES (?, ?, ?)",
            (chat_id, alert_key, time.time()),
        )
        self._conn.commit()

    def cleanup_alerts(self, keep_seconds: float = 3 * 24 * 3600) -> None:
        self._conn.execute(
            "DELETE FROM sent_alerts WHERE sent_at < ?", (time.time() - keep_seconds,)
        )
        self._conn.commit()


class AvioBot:
    def __init__(self) -> None:
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(35.0, connect=10.0),
            limits=httpx.Limits(max_connections=10),
        )
        self._storage = Storage(DB_PATH)
        self._catalog_cache: tuple[float, dict[str, Any]] | None = None
        self._username: str | None = None

    async def close(self) -> None:
        await self._client.aclose()
        self._storage.close()

    def touch_heartbeat(self) -> None:
        try:
            HEARTBEAT_FILE.write_text(str(time.time()), encoding="utf-8")
        except OSError:
            logger.debug("Не удалось записать heartbeat", exc_info=True)

    async def call(self, method: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        response = await self._client.post(f"{API_BASE}/{method}", json=payload or {})
        try:
            data = response.json()
        except ValueError as exc:
            raise RuntimeError(f"Telegram API {method}: некорректный ответ") from exc
        if not isinstance(data, dict):
            raise RuntimeError(f"Telegram API {method}: неожиданный ответ")
        if not data.get("ok"):
            description = data.get("description", "unknown error")
            raise RuntimeError(f"Telegram API {method}: {description}")
        return data

    async def answer_callback(self, callback_id: str | None) -> None:
        if not callback_id:
            return
        try:
            await self.call("answerCallbackQuery", {"callback_query_id": callback_id})
        except (RuntimeError, httpx.HTTPError):
            logger.debug("Не удалось ответить на callback", exc_info=True)

    async def setup(self) -> None:
        me = await self.call("getMe")
        result = me.get("result") if isinstance(me.get("result"), dict) else {}
        self._username = result.get("username") or None
        logger.info("Бот запущен: @%s", self._username or "unknown")

        await self.call("deleteWebhook", {"drop_pending_updates": False})
        await self.call(
            "setChatMenuButton",
            {
                "menu_button": {
                    "type": "web_app",
                    "text": "Радар",
                    "web_app": {"url": WEB_APP_URL},
                }
            },
        )
        await self.call(
            "setMyShortDescription",
            {"short_description": "Табло аэропортов, афиша и оповещения о высоком потоке"},
        )
        await self.call(
            "setMyDescription",
            {
                "description": (
                    "Онлайн-радар прилётов и афиша: окна пассажиропотока, события городов "
                    "и уведомления о высоком потоке людей в вашем городе."
                )
            },
        )
        self.touch_heartbeat()

    async def send_message(
        self,
        chat_id: int,
        text: str,
        reply_markup: dict[str, Any] | None = None,
    ) -> None:
        payload: dict[str, Any] = {"chat_id": chat_id, "text": text}
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        await self.call("sendMessage", payload)

    async def edit_settings_message(
        self,
        chat_id: int,
        message_id: int | None,
        user: dict[str, Any],
        text: str | None = None,
        keyboard: dict[str, Any] | None = None,
    ) -> None:
        if message_id is None:
            await self.send_message(
                chat_id,
                text or self.settings_text(user),
                reply_markup=keyboard or self.settings_keyboard(user),
            )
            return
        payload = {
            "chat_id": chat_id,
            "message_id": message_id,
            "text": text or self.settings_text(user),
            "reply_markup": keyboard or self.settings_keyboard(user),
        }
        try:
            await self.call("editMessageText", payload)
        except (RuntimeError, httpx.HTTPError) as exc:
            if "not modified" in str(exc).lower():
                return
            logger.debug("Не удалось отредактировать сообщение: %s", exc)
            await self.send_message(chat_id, payload["text"], reply_markup=payload["reply_markup"])

    def city_label(self, user: dict[str, Any]) -> str:
        return (
            str(user.get("city_name") or "")
            or CITY_LABELS.get(user["city_id"], user["city_id"])
        )

    def settings_text(self, user: dict[str, Any]) -> str:
        city_label = self.city_label(user)
        alerts = "включены" if user["alerts_enabled"] else "выключены"
        airports = "вкл" if user["airports_enabled"] else "выкл"
        events = "вкл" if user["events_enabled"] else "выкл"
        surge = "вкл" if user["surge_enabled"] else "выкл"
        quiet = "не беспокоить" if user["quiet_night"] else "уведомлять"
        return (
            "⚙️ Настройки уведомлений\n\n"
            f"Город: {city_label}\n"
            f"Уведомления: {alerts}\n"
            f"Высокий поток в аэропортах: {airports}\n"
            f"Пик выхода с событий: {events}\n"
            f"Кэф такси: {surge}\n"
            f"Порог потока: от {format_number(user['threshold'])} человек\n"
            f"Порог кэфа: {user['surge_threshold']:.1f}×\n"
            f"Предупреждать заранее: за {user['lead_minutes']} мин\n"
            f"Ночью (23:00–07:00): {quiet}\n\n"
            "Нажмите на кнопку, чтобы изменить параметр."
        )

    def settings_keyboard(self, user: dict[str, Any]) -> dict[str, Any]:
        city_label = self.city_label(user)
        alerts = "Вкл" if user["alerts_enabled"] else "Выкл"
        airports = "Вкл" if user["airports_enabled"] else "Выкл"
        events = "Вкл" if user["events_enabled"] else "Выкл"
        surge = "Вкл" if user["surge_enabled"] else "Выкл"
        quiet = "не беспокоить" if user["quiet_night"] else "уведомлять"
        return {
            "inline_keyboard": [
                [
                    {"text": f"Город: {city_label}", "callback_data": "city_menu"},
                    {"text": f"Уведомления: {alerts}", "callback_data": "toggle_alerts"},
                ],
                [
                    {"text": f"Аэропорты: {airports}", "callback_data": "toggle_airports"},
                    {"text": f"События: {events}", "callback_data": "toggle_events"},
                ],
                [
                    {"text": f"Кэф: {surge}", "callback_data": "toggle_surge"},
                    {
                        "text": f"Порог кэфа: {user['surge_threshold']:.1f}×",
                        "callback_data": "cycle_surge_threshold",
                    },
                ],
                [
                    {
                        "text": f"Порог: {format_number(user['threshold'])} чел.",
                        "callback_data": "cycle_threshold",
                    },
                    {
                        "text": f"За {user['lead_minutes']} мин",
                        "callback_data": "cycle_lead",
                    },
                ],
                [{"text": f"Ночью: {quiet}", "callback_data": "toggle_quiet"}],
                [{"text": "📍 Определить город по геолокации", "callback_data": "location_prompt"}],
                [{"text": "Закрыть", "callback_data": "close_settings"}],
            ]
        }

    def city_menu_text(self, user: dict[str, Any]) -> str:
        city_label = CITY_LABELS.get(user["city_id"], user["city_id"])
        return (
            "📍 Город для уведомлений\n\n"
            f"Сейчас выбран: {city_label}\n"
            "Выберите город кнопкой ниже или определите по геолокации."
        )

    def city_menu_keyboard(self) -> dict[str, Any]:
        rows: list[list[dict[str, str]]] = []
        city_ids = list(CITY_LABELS.keys())
        for index in range(0, len(city_ids), 2):
            row = []
            for city_id in city_ids[index : index + 2]:
                row.append(
                    {
                        "text": CITY_LABELS[city_id],
                        "callback_data": f"set_city:{city_id}",
                    }
                )
            rows.append(row)
        rows.append(
            [{"text": "📍 Определить по геолокации", "callback_data": "location_prompt"}]
        )
        rows.append([{"text": "‹ Назад к настройкам", "callback_data": "open_settings_edit"}])
        return {"inline_keyboard": rows}

    async def open_settings(self, chat_id: int, info: dict[str, Any] | None = None) -> None:
        user = self._storage.get_or_create_user(chat_id, info)
        await self.send_message(
            chat_id, self.settings_text(user), reply_markup=self.settings_keyboard(user)
        )

    async def handle_update(self, update: dict[str, Any]) -> None:
        callback = update.get("callback_query")
        if isinstance(callback, dict):
            await self.handle_callback(callback)
            return
        message = update.get("message")
        if not isinstance(message, dict):
            return
        chat = message.get("chat")
        chat_id = chat.get("id") if isinstance(chat, dict) else None
        if not isinstance(chat_id, int):
            return
        from_user = message.get("from") if isinstance(message.get("from"), dict) else {}
        location = message.get("location")
        if isinstance(location, dict):
            await self.handle_location(chat_id, from_user, location)
            return
        text = message.get("text")
        if not isinstance(text, str):
            return
        command = text.strip().split("@", 1)[0].lower()
        self._storage.get_or_create_user(chat_id, from_user)

        try:
            if command == "/start":
                await self.send_message(chat_id, WELCOME_TEXT, reply_markup=START_KEYBOARD)
                await self.send_message(
                    chat_id, SETUP_INSTRUCTION, reply_markup=INSTRUCTION_KEYBOARD
                )
            elif command == "/help":
                await self.send_message(chat_id, HELP_TEXT, reply_markup=WEB_APP_KEYBOARD)
            elif command in ("/settings", "/notifications"):
                await self.open_settings(chat_id, from_user)
            elif command == "/city":
                user = self._storage.get_user(chat_id) or {}
                await self.send_message(
                    chat_id, self.city_menu_text(user), reply_markup=self.city_menu_keyboard()
                )
            else:
                await self.send_message(
                    chat_id,
                    "Откройте радар кнопкой ниже или настройте уведомления через /settings.",
                    reply_markup=START_KEYBOARD,
                )
        except (RuntimeError, httpx.HTTPError) as exc:
            logger.warning("Не удалось ответить в чат %s: %s", chat_id, exc)

    async def handle_location(
        self, chat_id: int, from_user: dict[str, Any], location: dict[str, Any]
    ) -> None:
        self._storage.get_or_create_user(chat_id, from_user)
        latitude = location.get("latitude")
        longitude = location.get("longitude")
        city_id: str | None = None
        city_name: str | None = None
        schedule_supported = False
        if isinstance(latitude, (int, float)) and isinstance(longitude, (int, float)):
            geo = await self.api_get(
                "/api/web/geo/city", {"lat": latitude, "lon": longitude}
            )
            if isinstance(geo, dict) and geo.get("city_id"):
                city_id = str(geo["city_id"])
                city_name = str(geo.get("city_name") or "")
                schedule_supported = bool(geo.get("schedule_supported"))
            else:
                best_distance = math.inf
                for candidate, (lat, lon) in CITY_COORDS.items():
                    distance = haversine_km(latitude, longitude, lat, lon)
                    if distance < best_distance:
                        best_distance = distance
                        city_id = candidate
                if best_distance > 300:
                    city_id = None
                schedule_supported = city_id is not None
        try:
            if city_id is None:
                await self.send_message(
                    chat_id,
                    "Не удалось определить город рядом с вами. Выберите город вручную в /settings.",
                    reply_markup={"remove_keyboard": True},
                )
                return
            label = city_name or CITY_LABELS.get(city_id, city_id)
            user = (
                self._storage.update_user(
                    chat_id, city_id=city_id, city_name=label
                )
                or {}
            )
            if schedule_supported:
                text = (
                    f"Город определён: {label}. Уведомления о высоком потоке будут "
                    "приходить по нему."
                )
            else:
                text = (
                    f"Город определён: {label}. Данных об аэропортах и событиях в этом "
                    "городе пока нет, но раздел «Спрос» и уведомления о кэфе доступны."
                )
            await self.send_message(
                chat_id,
                text,
                reply_markup={"remove_keyboard": True},
            )
            await self.send_message(
                chat_id, self.settings_text(user), reply_markup=self.settings_keyboard(user)
            )
        except (RuntimeError, httpx.HTTPError) as exc:
            logger.warning("Не удалось обработать геолокацию для %s: %s", chat_id, exc)

    async def handle_callback(self, callback: dict[str, Any]) -> None:
        await self.answer_callback(callback.get("id"))
        message = callback.get("message") if isinstance(callback.get("message"), dict) else {}
        chat = message.get("chat") if isinstance(message.get("chat"), dict) else {}
        chat_id = chat.get("id")
        if not isinstance(chat_id, int):
            return
        message_id = message.get("message_id")
        from_user = callback.get("from") if isinstance(callback.get("from"), dict) else {}
        user = self._storage.get_or_create_user(chat_id, from_user)
        data = callback.get("data") if isinstance(callback.get("data"), str) else ""

        try:
            if data == "open_settings":
                await self.send_message(
                    chat_id, self.settings_text(user), reply_markup=self.settings_keyboard(user)
                )
                return
            if data == "open_settings_edit":
                await self.edit_settings_message(chat_id, message_id, user)
                return
            if data == "city_menu":
                await self.edit_settings_message(
                    chat_id,
                    message_id,
                    user,
                    text=self.city_menu_text(user),
                    keyboard=self.city_menu_keyboard(),
                )
                return
            if data.startswith("set_city:"):
                city_id = data.split(":", 1)[1]
                if city_id in CITY_LABELS:
                    user = (
                        self._storage.update_user(
                            chat_id, city_id=city_id, city_name=CITY_LABELS[city_id]
                        )
                        or user
                    )
                await self.edit_settings_message(chat_id, message_id, user)
                return
            if data == "toggle_alerts":
                user = self._storage.update_user(
                    chat_id, alerts_enabled=not user["alerts_enabled"]
                ) or user
                await self.edit_settings_message(chat_id, message_id, user)
                return
            if data == "toggle_airports":
                user = self._storage.update_user(
                    chat_id, airports_enabled=not user["airports_enabled"]
                ) or user
                await self.edit_settings_message(chat_id, message_id, user)
                return
            if data == "toggle_events":
                user = self._storage.update_user(
                    chat_id, events_enabled=not user["events_enabled"]
                ) or user
                await self.edit_settings_message(chat_id, message_id, user)
                return
            if data == "toggle_surge":
                user = self._storage.update_user(
                    chat_id, surge_enabled=not user["surge_enabled"]
                ) or user
                await self.edit_settings_message(chat_id, message_id, user)
                return
            if data == "cycle_surge_threshold":
                current = user["surge_threshold"]
                try:
                    index = SURGE_THRESHOLDS.index(current)
                except ValueError:
                    index = -1
                next_value = SURGE_THRESHOLDS[(index + 1) % len(SURGE_THRESHOLDS)]
                user = self._storage.update_user(
                    chat_id, surge_threshold=next_value
                ) or user
                await self.edit_settings_message(chat_id, message_id, user)
                return
            if data == "toggle_quiet":
                user = self._storage.update_user(
                    chat_id, quiet_night=not user["quiet_night"]
                ) or user
                await self.edit_settings_message(chat_id, message_id, user)
                return
            if data == "cycle_threshold":
                current = user["threshold"]
                try:
                    index = THRESHOLDS.index(current)
                except ValueError:
                    index = -1
                next_value = THRESHOLDS[(index + 1) % len(THRESHOLDS)]
                user = self._storage.update_user(chat_id, threshold=next_value) or user
                await self.edit_settings_message(chat_id, message_id, user)
                return
            if data == "cycle_lead":
                current = user["lead_minutes"]
                try:
                    index = LEAD_OPTIONS.index(current)
                except ValueError:
                    index = -1
                next_value = LEAD_OPTIONS[(index + 1) % len(LEAD_OPTIONS)]
                user = self._storage.update_user(chat_id, lead_minutes=next_value) or user
                await self.edit_settings_message(chat_id, message_id, user)
                return
            if data == "location_prompt":
                await self.send_message(
                    chat_id,
                    "Нажмите «Отправить геолокацию» — бот определит ближайший поддерживаемый город.",
                    reply_markup=LOCATION_KEYBOARD,
                )
                return
            if data == "close_settings":
                await self.edit_settings_message(
                    chat_id,
                    message_id,
                    user,
                    text="Настройки сохранены. Открыть снова: /settings",
                    keyboard={"inline_keyboard": []},
                )
                return
        except (RuntimeError, httpx.HTTPError) as exc:
            logger.warning("Ошибка обработки callback %s: %s", data, exc)

    # --- данные и оповещения ------------------------------------------------

    async def api_get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any] | None:
        try:
            response = await self._client.get(
                f"{BACKEND_API_URL}{path}", params=params, timeout=15.0
            )
        except httpx.HTTPError as exc:
            logger.warning("Backend API недоступен (%s): %s", path, exc)
            return None
        if response.status_code != 200:
            logger.warning("Backend API %s вернул %s", path, response.status_code)
            return None
        try:
            data = response.json()
        except ValueError:
            return None
        return data if isinstance(data, dict) else None

    async def get_catalog(self) -> dict[str, Any] | None:
        now = time.monotonic()
        if self._catalog_cache is not None and now - self._catalog_cache[0] < 600:
            return self._catalog_cache[1]
        data = await self.api_get("/api/web/catalog")
        if data is not None:
            self._catalog_cache = (now, data)
            return data
        return self._catalog_cache[1] if self._catalog_cache is not None else None

    async def fetch_schedule(
        self,
        city_id: str,
        kind: str,
        date: str,
        *,
        location: str | None = None,
        direction: str | None = None,
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {
            "city": city_id,
            "kind": kind,
            "date": date,
            "limit": 500,
        }
        if location:
            params["location"] = location
        if direction:
            params["direction"] = direction
        data = await self.api_get("/api/web/schedule", params)
        if data is None:
            return []
        items = data.get("items")
        if not isinstance(items, list):
            return []
        return [item for item in items if isinstance(item, dict)]

    @staticmethod
    def build_flight_windows(
        items: list[dict[str, Any]], location: dict[str, Any], tz: ZoneInfo
    ) -> list[dict[str, Any]]:
        buckets: dict[datetime, dict[str, Any]] = {}
        for item in items:
            if item.get("status") == "cancelled":
                continue
            planned = parse_iso(str(item.get("planned_at") or ""))
            if planned is None:
                continue
            local = planned.astimezone(tz)
            slot = local.replace(minute=(local.minute // 30) * 30, second=0, microsecond=0)
            details = item.get("details") if isinstance(item.get("details"), dict) else {}
            estimate = details.get("passenger_estimate") if isinstance(details, dict) else None
            expected = 0
            if isinstance(estimate, dict) and isinstance(estimate.get("expected"), (int, float)):
                expected = int(estimate["expected"])
            entry = buckets.setdefault(
                slot,
                {
                    "location_id": location.get("id"),
                    "location_name": location.get("name") or location.get("id"),
                    "start": slot,
                    "end": slot + timedelta(minutes=30),
                    "flights": 0,
                    "estimate": 0,
                },
            )
            entry["flights"] += 1
            entry["estimate"] += expected
        return list(buckets.values())

    @staticmethod
    def build_event_windows(items: list[dict[str, Any]], tz: ZoneInfo) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for item in items:
            details = item.get("details") if isinstance(item.get("details"), dict) else {}
            estimate = details.get("attendance_estimate") if isinstance(details, dict) else None
            if not isinstance(estimate, dict):
                continue
            expected_raw = estimate.get("expected")
            if not isinstance(expected_raw, (int, float)):
                continue
            expected = int(expected_raw)
            ends_at = details.get("ends_at")
            precision = details.get("end_precision")
            if not isinstance(ends_at, str) or precision not in ("estimated", "datetime"):
                continue
            end_dt = parse_iso(ends_at)
            if end_dt is None:
                continue
            base = end_dt.astimezone(tz) + timedelta(minutes=30)
            remainder = base.minute % 30
            if remainder or base.second or base.microsecond:
                add_minutes = (30 - remainder) % 30 or 30
                base = (base + timedelta(minutes=add_minutes)).replace(
                    second=0, microsecond=0
                )
            start = base
            end = start + timedelta(minutes=30)
            venue = details.get("venue") if isinstance(details.get("venue"), str) else item.get("place")
            result.append(
                {
                    "uid": item.get("uid") or item.get("external_id"),
                    "title": item.get("title") or "Событие",
                    "venue": venue or "",
                    "address": details.get("venue_address")
                    if isinstance(details.get("venue_address"), str)
                    else "",
                    "start": start,
                    "end": end,
                    "estimate": expected,
                }
            )
        return result

    @staticmethod
    def is_quiet(user: dict[str, Any], now: datetime) -> bool:
        if not user["quiet_night"]:
            return False
        return now.hour >= 23 or now.hour < 7

    async def check_alerts(self) -> None:
        groups = self._storage.enabled_users_by_city()
        if not groups:
            return
        catalog = await self.get_catalog()
        if not catalog:
            return
        cities = {
            city.get("id"): city
            for city in catalog.get("cities", [])
            if isinstance(city, dict)
        }
        max_lead = max(LEAD_OPTIONS)
        for city_id, users in groups.items():
            city = cities.get(city_id) or {}
            city_name = (
                city.get("name")
                or next(
                    (user.get("city_name") for user in users if user.get("city_name")),
                    None,
                )
                or CITY_LABELS.get(city_id, city_id)
            )
            tz = ZoneInfo(city.get("timezone") or "Europe/Moscow")
            now = datetime.now(tz)
            today = now.date()
            dates = [today.isoformat(), (today + timedelta(days=1)).isoformat()]
            kinds = city.get("kinds") if isinstance(city.get("kinds"), list) else []
            locations: list[dict[str, Any]] = []
            has_events = False
            for kind in kinds:
                if not isinstance(kind, dict):
                    continue
                if kind.get("kind") == "plane":
                    locations = [
                        location
                        for location in kind.get("locations", [])
                        if isinstance(location, dict)
                    ]
                if kind.get("kind") == "event":
                    has_events = True

            users_airports = [user for user in users if user["airports_enabled"]]
            if users_airports and locations:
                windows: list[dict[str, Any]] = []
                for date_key in dates:
                    for location in locations:
                        items = await self.fetch_schedule(
                            city_id,
                            "plane",
                            date_key,
                            location=str(location.get("id") or ""),
                            direction="arrival",
                        )
                        windows.extend(self.build_flight_windows(items, location, tz))
                windows.sort(key=lambda entry: entry["start"])
                for window in windows:
                    if window["end"] <= now or window["start"] > now + timedelta(minutes=max_lead):
                        continue
                    for user in users_airports:
                        if window["estimate"] < user["threshold"]:
                            continue
                        if window["start"] > now + timedelta(minutes=user["lead_minutes"]):
                            continue
                        if self.is_quiet(user, now):
                            continue
                        alert_key = (
                            f"flight:{city_id}:{window['location_id']}:{window['start'].isoformat()}"
                        )
                        if self._storage.was_alert_sent(user["chat_id"], alert_key):
                            continue
                        text = self.flight_alert_text(city_name, window, today)
                        try:
                            await self.send_message(
                                user["chat_id"], text, reply_markup=ALERT_KEYBOARD
                            )
                            self._storage.mark_alert_sent(user["chat_id"], alert_key)
                        except (RuntimeError, httpx.HTTPError) as exc:
                            logger.warning(
                                "Не удалось отправить оповещение %s: %s", user["chat_id"], exc
                            )

            users_events = [user for user in users if user["events_enabled"]]
            if users_events and has_events:
                event_windows: list[dict[str, Any]] = []
                for date_key in dates:
                    items = await self.fetch_schedule(city_id, "event", date_key)
                    event_windows.extend(self.build_event_windows(items, tz))
                event_windows.sort(key=lambda entry: entry["start"])
                for window in event_windows:
                    if window["end"] <= now or window["start"] > now + timedelta(minutes=max_lead):
                        continue
                    for user in users_events:
                        if window["estimate"] < user["threshold"]:
                            continue
                        if window["start"] > now + timedelta(minutes=user["lead_minutes"]):
                            continue
                        if self.is_quiet(user, now):
                            continue
                        alert_key = (
                            f"event:{city_id}:{window['uid']}:{window['start'].isoformat()}"
                        )
                        if self._storage.was_alert_sent(user["chat_id"], alert_key):
                            continue
                        text = self.event_alert_text(city_name, window, today)
                        try:
                            await self.send_message(
                                user["chat_id"], text, reply_markup=ALERT_KEYBOARD
                            )
                            self._storage.mark_alert_sent(user["chat_id"], alert_key)
                        except (RuntimeError, httpx.HTTPError) as exc:
                            logger.warning(
                                "Не удалось отправить оповещение %s: %s", user["chat_id"], exc
                            )

            users_surge = [user for user in users if user["surge_enabled"]]
            if users_surge:
                summary = await self.api_get("/api/web/surge/city", {"city": city_id})
                if (
                    isinstance(summary, dict)
                    and summary.get("available")
                    and isinstance(summary.get("here"), (int, float))
                ):
                    here = float(summary["here"])
                    rubles = bool(summary.get("rubles"))
                    metric = here if not rubles else here / 100.0
                    hour_bucket = int(time.time() // 3600)
                    for user in users_surge:
                        if metric < float(user["surge_threshold"]):
                            continue
                        if self.is_quiet(user, now):
                            continue
                        alert_key = (
                            f"surge:{city_id}:{user['surge_threshold']:.1f}:{hour_bucket}"
                        )
                        if self._storage.was_alert_sent(user["chat_id"], alert_key):
                            continue
                        text = self.surge_alert_text(city_name, summary, here, rubles)
                        try:
                            await self.send_message(
                                user["chat_id"], text, reply_markup=ALERT_KEYBOARD
                            )
                            self._storage.mark_alert_sent(user["chat_id"], alert_key)
                        except (RuntimeError, httpx.HTTPError) as exc:
                            logger.warning(
                                "Не удалось отправить оповещение %s: %s", user["chat_id"], exc
                            )

    @staticmethod
    def surge_alert_text(
        city_name: str, summary: dict[str, Any], here: float, rubles: bool
    ) -> str:
        value = f"+{round(here)} ₽" if rubles else f"×{here:.2f}"
        lines = [f"🚕 Спрос на такси · {city_name}", f"Кэф сейчас: {value}"]
        tariffs = summary.get("tariffs")
        if isinstance(tariffs, list):
            parts = [
                f"{item.get('name')} — {round(float(item.get('total') or 0))} ₽"
                for item in tariffs[:3]
                if isinstance(item, dict)
            ]
            if parts:
                lines.append("Минимальная поездка: " + ", ".join(parts))
        legend = summary.get("legend")
        if isinstance(legend, str) and legend:
            lines.append(legend)
        return "\n".join(lines)

    @staticmethod
    def flight_alert_text(
        city_name: str, window: dict[str, Any], today: datetime.date
    ) -> str:
        flights = int(window["flights"])
        word = "рейс" if flights % 10 == 1 and flights % 100 != 11 else "рейсов"
        if 2 <= flights % 10 <= 4 and not 12 <= flights % 100 <= 14:
            word = "рейса"
        return (
            f"🚨 Высокий поток · {city_name}\n"
            f"✈️ {window['location_name']}: окно "
            f"{format_window(window['start'], window['end'], today)}\n"
            f"≈ {format_number(window['estimate'])} пассажиров · {flights} {word}\n"
            "Прилёт, выход пассажиров."
        )

    @staticmethod
    def event_alert_text(
        city_name: str, window: dict[str, Any], today: datetime.date
    ) -> str:
        lines = [
            f"🚨 Высокий поток · {city_name}",
            f"🎟 {window['title']}",
            f"Окно выхода {format_window(window['start'], window['end'], today)} · "
            f"≈ {format_number(window['estimate'])} зрителей",
        ]
        place_parts = [part for part in (window.get("venue"), window.get("address")) if part]
        if place_parts:
            lines.append("📍 " + ", ".join(place_parts))
        return "\n".join(lines)

    async def alert_loop(self) -> None:
        last_cleanup = 0.0
        while True:
            self.touch_heartbeat()
            try:
                await self.check_alerts()
                if time.time() - last_cleanup > 3600:
                    self._storage.cleanup_alerts()
                    last_cleanup = time.time()
            except Exception:
                logger.exception("Ошибка проверки оповещений")
            await asyncio.sleep(ALERT_POLL_SECONDS)

    async def poll_forever(self) -> None:
        offset = 0
        while True:
            self.touch_heartbeat()
            try:
                response = await self.call(
                    "getUpdates",
                    {
                        "offset": offset,
                        "timeout": 25,
                        "allowed_updates": ["message", "callback_query"],
                    },
                )
            except httpx.HTTPError as exc:
                logger.warning("Сеть Telegram недоступна: %s", exc)
                await asyncio.sleep(3)
                continue
            except RuntimeError as exc:
                logger.warning("Ошибка getUpdates: %s", exc)
                await asyncio.sleep(5)
                continue

            self.touch_heartbeat()
            updates = response.get("result")
            if not isinstance(updates, list):
                continue
            for update in updates:
                if not isinstance(update, dict):
                    continue
                update_id = update.get("update_id")
                if isinstance(update_id, int):
                    offset = max(offset, update_id + 1)
                await self.handle_update(update)

    async def run(self) -> None:
        while True:
            try:
                await self.setup()
                break
            except (RuntimeError, httpx.HTTPError) as exc:
                logger.warning("Не удалось настроить бота: %s. Повтор через 5 сек.", exc)
                await asyncio.sleep(5)
        await asyncio.gather(self.poll_forever(), self.alert_loop())


async def main() -> None:
    if not TOKEN:
        logger.error("Не задан TELEGRAM_BOT_TOKEN")
        raise SystemExit(1)
    bot = AvioBot()
    try:
        await bot.run()
    finally:
        await bot.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
