from __future__ import annotations

import asyncio
import logging
import os
import time
from pathlib import Path
from typing import Any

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
HEARTBEAT_FILE = Path(os.getenv("HEARTBEAT_FILE", "/tmp/bot_heartbeat"))
API_BASE = f"https://api.telegram.org/bot{TOKEN}"

WELCOME_TEXT = (
    "Avio — радар прилётов и афиши.\n\n"
    "• окна прилётов по аэропортам\n"
    "• оценка пассажиропотока\n"
    "• события городов с оценкой аудитории\n\n"
    "Нажмите кнопку ниже, чтобы открыть радар."
)

HELP_TEXT = (
    "Доступные команды:\n"
    "/start — открыть радар\n"
    "/help — эта справка\n\n"
    f"Mini App также доступен по ссылке: {WEB_APP_URL}"
)

web_app_keyboard = {
    "inline_keyboard": [
        [{"text": "Открыть радар", "web_app": {"url": WEB_APP_URL}}],
    ]
}


class AvioBot:
    def __init__(self) -> None:
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(35.0, connect=10.0),
            limits=httpx.Limits(max_connections=5),
        )
        self._username: str | None = None

    async def close(self) -> None:
        await self._client.aclose()

    def touch_heartbeat(self) -> None:
        try:
            HEARTBEAT_FILE.write_text(str(time.time()), encoding="utf-8")
        except OSError:
            logger.debug("Не удалось записать heartbeat", exc_info=True)

    async def call(self, method: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        response = await self._client.post(
            f"{API_BASE}/{method}",
            json=payload or {},
        )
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
            {"short_description": "Табло аэропортов и афиша"},
        )
        await self.call(
            "setMyDescription",
            {
                "description": (
                    "Онлайн-радар прилётов и афиша: окна пассажиропотока, "
                    "события городов и ближайшие окна."
                )
            },
        )
        self.touch_heartbeat()

    async def send_message(self, chat_id: int, text: str, keyboard: bool = True) -> None:
        payload: dict[str, Any] = {"chat_id": chat_id, "text": text}
        if keyboard:
            payload["reply_markup"] = web_app_keyboard
        await self.call("sendMessage", payload)

    async def handle_update(self, update: dict[str, Any]) -> None:
        message = update.get("message")
        if not isinstance(message, dict):
            return
        chat = message.get("chat")
        chat_id = chat.get("id") if isinstance(chat, dict) else None
        text = message.get("text")
        if not isinstance(chat_id, int) or not isinstance(text, str):
            return

        command = text.strip().split("@", 1)[0].lower()
        try:
            if command == "/start":
                await self.send_message(chat_id, WELCOME_TEXT)
            elif command == "/help":
                await self.send_message(chat_id, HELP_TEXT)
            else:
                await self.send_message(
                    chat_id,
                    "Откройте радар кнопкой ниже или отправьте /start.",
                )
        except (RuntimeError, httpx.HTTPError) as exc:
            logger.warning("Не удалось ответить в чат %s: %s", chat_id, exc)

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
                        "allowed_updates": ["message"],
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
        await self.poll_forever()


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
