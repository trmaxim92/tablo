from __future__ import annotations

from tests.test_api import FakeProvider


async def test_admin_disabled_without_password(app_factory):
    app, client = await app_factory(FakeProvider())

    login = await client.post("/api/admin/login", json={"password": "anything"})
    assert login.status_code == 503
    assert "ADMIN_PASSWORD" in login.json()["detail"]

    keys = await client.get("/api/admin/keys", headers={"Authorization": "Bearer token"})
    assert keys.status_code == 503


async def test_admin_key_lifecycle(app_factory):
    app, client = await app_factory(
        FakeProvider(),
        private_api_keys=(),
        admin_password="s3cret",
    )

    wrong = await client.post("/api/admin/login", json={"password": "nope"})
    assert wrong.status_code == 401

    login = await client.post("/api/admin/login", json={"password": "s3cret"})
    assert login.status_code == 200
    token = login.json()["token"]
    assert login.json()["expires_at"]
    auth = {"Authorization": f"Bearer {token}"}

    assert (await client.get("/api/admin/keys")).status_code == 401
    assert (
        await client.get("/api/admin/keys", headers={"Authorization": "Bearer bad"})
    ).status_code == 401

    created = await client.post("/api/admin/keys", json={"name": "  Telegram-бот  "}, headers=auth)
    assert created.status_code == 201
    payload = created.json()
    raw_key = payload["key"]
    assert raw_key.startswith("avio_")
    assert payload["api_key"]["name"] == "Telegram-бот"
    assert payload["api_key"]["active"] is True
    assert payload["api_key"]["key_prefix"] == raw_key[:12]
    key_id = payload["api_key"]["id"]

    listed = await client.get("/api/admin/keys", headers=auth)
    assert listed.status_code == 200
    entries = listed.json()["keys"]
    assert len(entries) == 1
    assert "key" not in entries[0]

    schedule_url = (
        "/api/v1/schedule?city=testcity&kind=plane&direction=arrival&date=2026-12-16"
    )
    by_header = await client.get(schedule_url, headers={"X-API-Key": raw_key})
    assert by_header.status_code == 200
    assert by_header.json()["meta"]["total"] == 2

    by_bearer = await client.get(schedule_url, headers={"Authorization": f"Bearer {raw_key}"})
    assert by_bearer.status_code == 200

    listed_after_use = await client.get("/api/admin/keys", headers=auth)
    assert listed_after_use.json()["keys"][0]["last_used_at"] is not None

    revoked = await client.delete(f"/api/admin/keys/{key_id}", headers=auth)
    assert revoked.status_code == 204
    assert (await client.delete(f"/api/admin/keys/{key_id}", headers=auth)).status_code == 404

    after_revoke = await client.get(schedule_url, headers={"X-API-Key": raw_key})
    assert after_revoke.status_code == 503
    assert "PRIVATE_API_KEYS" in after_revoke.json()["detail"]

    listed_final = await client.get("/api/admin/keys", headers=auth)
    entry = listed_final.json()["keys"][0]
    assert entry["active"] is False
    assert entry["revoked_at"] is not None
