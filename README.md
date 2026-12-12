# Drishti — Build & Execution Guide

Step-by-step guide to build, run and deploy the Drishti audit app
(Django 5 + DRF + Channels/Daphne backend, vanilla JS SPA frontend, Gemini AI).

---

## 1. Prerequisites

| Requirement | Version | Notes |
|---|---|---|
| Python | 3.12+ | Backend runtime |
| Node.js | — | Not required (frontend is vanilla JS + Tailwind CDN) |
| Gemini API key | — | Optional — app runs in demo mode without it |
| Google OAuth client ID | — | Optional — only for "Continue with Google" |
| PostgreSQL | — | Optional — SQLite is used by default |
| Docker | — | Only for container/Cloud Run deploys |
| gcloud CLI | — | Only for Cloud Run deploys |

Verify Python:

```bash
python --version
```

---

## 2. Project layout

```
Drishti-Audit-AI/
├── backend/
│   ├── apps/
│   │   ├── accounts/        # users, roles, stores, auth, throttles
│   │   └── audits/          # POs, sessions, scans, anomalies, claims, logs
│   │       └── services/    # gemini.py, tools.py, claims.py
│   ├── config/              # settings.py, urls.py, asgi.py
│   ├── static/              # css/app.css, js/app.js, img/
│   ├── templates/index.html # SPA shell
│   ├── manage.py
│   ├── requirements.txt     # pinned versions
│   ├── Dockerfile
│   └── .env.example
├── cloudbuild.yaml
├── home.png / test.png      # login artwork (home.png is copied into static/img)
└── README.md
```

---

## 3. Backend setup (local)

### 3.1 Create virtual environment

Windows (PowerShell/CMD):

```bash
cd backend
python -m venv .venv
.venv\Scripts\activate
```

Linux/macOS:

```bash
cd backend
python -m venv .venv
source .venv/bin/activate
```

### 3.2 Install dependencies

```bash
pip install -r requirements.txt
```

Pinned versions: Django 5.2.17, DRF 3.18.3, Channels 4.3.2, Daphne 4.2.3,
google-genai 3.9.0, Pillow 13.0.0, pypdf 7.3.1, WhiteNoise 6.12.0.

### 3.3 Configure environment

```bash
copy .env.example .env        # Windows
# cp .env.example .env        # Linux/macOS
```

Edit `backend/.env`:

```ini
DJANGO_SECRET_KEY=generate-a-long-random-string
DJANGO_DEBUG=1
DJANGO_ALLOWED_HOSTS=localhost,127.0.0.1

GEMINI_API_KEY=your-key-here          # optional — demo mode without it
GEMINI_MODEL=gemini-3.5-flash-lite
GEMINI_LIVE_ENABLED=0

GOOGLE_CLIENT_ID=your-client-id.apps.googleusercontent.com   # optional

CLAIM_EMAIL_BACKEND=console
DEFAULT_FROM_EMAIL=drishti@localhost
SUPPLIER_EMAIL=supplier@example.com
# DATABASE_URL=postgres://user:pass@host:5432/drishti       # optional
```

Generate a secret key:

```bash
python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
```

### 3.4 Database migrations

```bash
python manage.py migrate
```

Default DB is `backend/db.sqlite3`. For PostgreSQL set `DATABASE_URL` first —
no other changes needed (`dj_database-url` parses it automatically).

### 3.5 Seed demo data

```bash
python manage.py seed_demo
```

Creates: store "Ganesh Kirana Store – Hub 04", four role users, one supplier,
PO `PO-2026-884` with 2 SKUs, and the default expiry rule.

### 3.6 Collect static files (production only)

```bash
python manage.py collectstatic --noinput
```

Not needed for `runserver` (it serves `static/` directly).

---

## 4. Run the application

```bash
cd backend
python manage.py runserver            # http://127.0.0.1:8000
# or explicit ASGI (same thing — Channels/Daphne is wired via ASGI_APPLICATION)
python manage.py runserver 0.0.0.0:8000
```

Daphne/Channels serve both HTTP and WebSocket (`/ws/audit/<id>/`).

### 4.1 Log in

Open http://127.0.0.1:8000 and use either:

- **Continue with Google** (requires `GOOGLE_CLIENT_ID`), or
- **Auditor ID login** with a seeded account:

| Username | Password | Role |
|---|---|---|
| `auditor@drishti.demo` | `auditor123` | Auditor |
| `manager@drishti.demo` | `manager123` | Manager |
| `admin@drishti.demo` | `admin123` | Admin |
| `owner@drishti.demo` | `owner123` | Store Owner |

Language can be picked on the login screen footer pills
(English / हिन्दी / বাংলা / தமிழ் / Hinglish) and in Welcome & store setup.

### 4.2 Demo mode (no Gemini key)

If `GEMINI_API_KEY` is empty the app still runs end-to-end:

- PO upload returns a sample parsed PO
- Voice endpoint uses a rule-based parser
- Frame analysis returns a stub response

---

## 5. Verify the build

```bash
# Django system check
python manage.py check

# Login smoke test
curl -X POST http://127.0.0.1:8000/api/auth/demo/ \
  -H "Content-Type: application/json" \
  -d '{"username":"auditor@drishti.demo","password":"auditor123"}'

# Authenticated API check (use the token from the response)
curl http://127.0.0.1:8000/api/dashboard/ \
  -H "Authorization: Token <token>"

# Audit trail endpoints
curl "http://127.0.0.1:8000/api/audit-logs/?from=2020-01-01&to=2030-01-01" \
  -H "Authorization: Token <token>"
curl "http://127.0.0.1:8000/api/anomalies/" -H "Authorization: Token <token>"
curl "http://127.0.0.1:8000/api/claims/" -H "Authorization: Token <token>"
```

Rate limits to be aware of during testing: `10/min` per IP on login endpoints,
`60/min` on public auth endpoints.

---

## 6. Docker build (local image)

```bash
cd backend
docker build -t drishti-audit .
docker run -p 8080:8080 \
  -e GEMINI_API_KEY=... -e GOOGLE_CLIENT_ID=... -e DJANGO_DEBUG=0 \
  -e DJANGO_SECRET_KEY=... -e DJANGO_ALLOWED_HOSTS=your-host \
  drishti-audit
```

The image runs `collectstatic` at build time and starts Daphne on `$PORT`
(default 8000; Cloud Run injects 8080).

---

## 7. Deploy to Google Cloud Run

```bash
# from repo root
gcloud builds submit --config cloudbuild.yaml

gcloud run deploy drishti-audit \
  --image gcr.io/$PROJECT_ID/drishti-audit \
  --region asia-south1 \
  --set-env-vars "GEMINI_API_KEY=...,GOOGLE_CLIENT_ID=...,DJANGO_SECRET_KEY=...,DJANGO_DEBUG=0,DJANGO_ALLOWED_HOSTS=<your-run-url>,DATABASE_URL=..." \
  --allow-unauthenticated \
  --port 8080
```

Production checklist:

- `DJANGO_DEBUG=0` (required — debug enables `CORS *` and demo role override)
- Strong `DJANGO_SECRET_KEY`, real `DJANGO_ALLOWED_HOSTS`
- `DATABASE_URL` → Cloud SQL Postgres
- Redis channel layer for multi-instance WebSockets
- `CLAIM_WHATSAPP_WEBHOOK` → real BSP endpoint

---

## 8. API quick reference

```
POST /api/auth/google/ | /api/auth/demo/ | GET /api/auth/me/ | /api/auth/config/
GET/POST /api/purchase-orders/          GET/POST /api/purchase-orders/<id>/
GET/POST /api/audit-sessions/           GET      /api/audit-sessions/<id>/
POST      /api/audit-sessions/<id>/{count,scan,anomalies,voice,frame,end,sync,claims,reconciliation}/
GET       /api/anomalies/               # from,to,type,severity,q
GET/POST  /api/claims/                  POST     /api/claims/<id>/{confirm,send,cancel}/
GET       /api/audit-logs/              # event,sku,session,date,from,to,q
GET/PUT   /api/expiry-rule/             GET      /api/dashboard/
WS        /ws/audit/<session_id>/?token=<drf-token>
```

All endpoints require `Authorization: Token <key>` except `/api/auth/*`.
