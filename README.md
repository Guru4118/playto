# Playto Payout Engine

Django + DRF payout API with PostgreSQL row locking, Celery workers, idempotent payout creation, and a React (Vite) dashboard.

## Prerequisites

- Python 3.12+
- PostgreSQL 15+ (no SQLite)
- Redis (for Celery)
- Node 20+ (for the frontend)

## Backend setup

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows
pip install -r requirements.txt
cp .env.example .env            # adjust DB_* and REDIS_URL
python manage.py migrate
python manage.py seed_merchants
python manage.py runserver
```

Each seeded merchant uses password `testpass123`. The seed command prints a DRF auth token per merchant.

Obtain a token via API:

`POST /api/v1/auth/token/` with JSON `{"username": "<email>", "password": "testpass123"}`.

## Celery (local)

```bash
celery -A playto worker --loglevel=info
celery -A playto beat --loglevel=info
```

## Frontend

```bash
cd frontend
npm install
npm run dev
```

Vite proxies `/api` to `http://127.0.0.1:8000`. Sign in with a seeded merchant email and `testpass123`, or paste a token into `localStorage` as `auth_token`.

Optional: `frontend/.env` with `VITE_API_URL=http://localhost:8000/api/v1` when not using the proxy.

## Docker Compose

```bash
cp .env.example .env
docker compose up --build
```

Compose overrides `DB_HOST` and `REDIS_URL` for containers. Run migrations inside the web container:

```bash
docker compose exec web python manage.py migrate
docker compose exec web python manage.py seed_merchants
```

Note: inside Docker, services connect to Postgres as `db:5432` (container port), even if the host publishes Postgres on `5433`.

## Tests

Requires a running PostgreSQL instance matching `.env`.

```bash
pytest tests/ -v --tb=short
```

## API (authenticated)

- `GET /api/v1/merchants/me/`
- `GET /api/v1/merchants/me/balance/`
- `GET /api/v1/merchants/me/bank-accounts/`
- `POST /api/v1/payouts/` — header `Idempotency-Key: <uuid>`, body `{"amount_paise": int, "bank_account_id": int}`
- `GET /api/v1/payouts/list/`
- `GET /api/v1/payouts/<id>/`
- `GET /api/v1/ledger/`

## Deployment

Use the included `Procfile` on Railway/Render: web (Gunicorn), Celery worker, and Celery beat processes.
