from __future__ import annotations

import logging
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Request

from app.api.deps import SettingsDep

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/telegram", include_in_schema=False)


@router.post("/webhook")
async def telegram_webhook(request: Request, settings: SettingsDep) -> dict[str, bool]:
    if not settings.telegram_bot_token:
        return {"ok": True}

    if settings.telegram_webhook_secret:
        header = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
        if header != settings.telegram_webhook_secret:
            raise HTTPException(status_code=401, detail="Неверный секрет webhook")

    try:
        update: Any = await request.json()
    except Exception:
        return {"ok": True}
    if not isinstance(update, dict):
        return {"ok": True}

    message = update.get("message")
    if not isinstance(message, dict):
        return {"ok": True}
    text = message.get("text")
    chat = message.get("chat")
    chat_id = chat.get("id") if isinstance(chat, dict) else None
    if not isinstance(text, str) or not isinstance(chat_id, int):
        return {"ok": True}

    if text.strip().split("@")[0].lower() != "/start":
        return {"ok": True}

    payload = {
        "chat_id": chat_id,
        "text": (
            "Онлайн-табло аэропортов и афиша. Откройте радар, чтобы увидеть "
            "ближайшие окна прилётов и события города."
        ),
        "reply_markup": {
            "inline_keyboard": [
                [
                    {
                        "text": "Открыть радар",
                        "web_app": {"url": settings.telegram_web_app_url},
                    }
                ]
            ]
        },
    }
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(
                f"https://api.telegram.org/bot{settings.telegram_bot_token}/sendMessage",
                json=payload,
            )
            if response.status_code >= 400:
                logger.warning(
                    "Telegram sendMessage вернул %s: %s",
                    response.status_code,
                    response.text[:300],
                )
    except httpx.HTTPError as exc:
        logger.warning("Не удалось отправить сообщение в Telegram: %s", exc)
    return {"ok": True}
