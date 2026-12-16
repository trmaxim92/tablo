from __future__ import annotations

from tests.test_api import FakeProvider


async def test_telegram_webhook_disabled_without_token(app_factory):
    app, client = await app_factory(FakeProvider())
    response = await client.post(
        "/api/telegram/webhook",
        json={"message": {"text": "/start", "chat": {"id": 1}}},
    )
    assert response.status_code == 200
    assert response.json()["ok"] is True


async def test_telegram_webhook_checks_secret_and_ignores_other_updates(app_factory):
    app, client = await app_factory(
        FakeProvider(),
        telegram_bot_token="123456:TEST",
        telegram_webhook_secret="s3cret",
    )
    unauthorized = await client.post(
        "/api/telegram/webhook",
        json={"message": {"text": "/start", "chat": {"id": 1}}},
    )
    assert unauthorized.status_code == 401

    ignored = await client.post(
        "/api/telegram/webhook",
        headers={"X-Telegram-Bot-Api-Secret-Token": "s3cret"},
        json={"edited_message": {}},
    )
    assert ignored.status_code == 200
    assert ignored.json()["ok"] is True
