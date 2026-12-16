# tablo

Онлайн-табло транспорта и афиша: самолёты, события и (в перспективе) поезда по городам.

## Стек

- Backend: Python 3.13, FastAPI, SQLAlchemy 2 (asyncpg), PostgreSQL 16, httpx + BeautifulSoup.
- Frontend: Vue 3, TypeScript, Vite, Tailwind CSS.
- Развёртывание: Docker Compose (db + backend + frontend/nginx).

## Возможности

- Публичное табло: прилёты/вылеты аэропортов (Казань, Москва: DME/SVO/VKO, Нижний Новгород, Уфа) и афиша мероприятий (Москва, Казань, Нижний Новгород, Уфа) с оценкой времени окончания и посещаемости.
- Real-time обновления через SSE.
- Приватный API `/api/v1/*` по ключу (`X-API-Key` или `Authorization: Bearer`).
- Админка `/admin`: создание и отзыв ключей API.

## Запуск

```bash
cp .env.example .env
docker compose up -d --build
```

- Табло: http://localhost:8080
- Админка: http://localhost:8080/admin (пароль из `ADMIN_PASSWORD`, по умолчанию `avio-admin`)
- API docs: http://localhost:8000/api/docs

## Тесты

```bash
cd backend
pip install -r requirements-dev.txt
# нужен PostgreSQL: задайте TEST_DATABASE_URL
TEST_DATABASE_URL=postgresql+asyncpg://postgres:postgres@127.0.0.1:55433/avio_test pytest -q
```
