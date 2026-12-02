# Technical Design Document (TDD)
## Hostel Management & Debtors Tracking Web App (Django + Supabase + PWA)

---

## 1. Architecture Overview

The application follows a **Server-Rendered Hypermedia + Progressive Web App (PWA)** architecture powered by **Django 5.x** and **Supabase (Managed PostgreSQL)**.

### Why Django + HTMX + Alpine.js + Tailwind (instead of a heavy React SPA)?
- **Speed on mobile networks:** Delivers tiny HTML fragments instead of multi-megabyte JS bundles — critical for caretakers on mobile data in Ghana.
- **Single source of truth:** All business logic, rent calculations, RBAC, and validation live in Python/Django — zero API serialization drift.
- **Full PWA capability:** Manifest, Service Worker, offline read caching, and home-screen installability work seamlessly with server-rendered Django templates.
- **Fast delivery:** Django Admin, Django ORM, forms, and migrations accelerate MVP build and long-term maintenance.

### High-Level System Architecture

```mermaid
flowchart TB
    subgraph Clients["Clients (Mobile PWA & Desktop Browser)"]
        Owner["Landlord / Owner\n(Installed PWA / Desktop)"]
        Caretaker["Caretaker / Staff\n(Installed Mobile PWA)"]
        Tenant["Tenant\n(Public Registration Link / QR)"]
        SW["Service Worker (sw.js)\nStatic + Read-Through Cache"]
    end

    subgraph AppTier["Django Web Application (Gunicorn / WhiteNoise)"]
        Auth["Auth & RBAC Middleware\n(Owner / Caretaker Roles)"]
        Views["Django Views + HTMX Endpoints"]
        Services["Domain Services Layer\n(Tenancy, Payment, Deposit, Archive)"]
        Jobs["Management Commands / Cron\n(Monday 8 AM Africa/Accra)"]
    end

    subgraph DataTier["Supabase Platform"]
        Pooler["Supavisor Transaction Pooler\n(Port 6543)"]
        PG[("Supabase PostgreSQL\nRelational DB")]
        Storage["Supabase Storage (Optional Phase 2)\nID Scans / PDF Receipts"]
    end

    subgraph External["External Integrations"]
        Email["Transactional Email\n(Resend / Brevo via django-anymail)"]
        WA["WhatsApp Deep Links\n(wa.me/233...)"]
    end

    Owner & Caretaker & Tenant --> SW --> Auth --> Views --> Services
    Services --> Pooler --> PG
    Jobs --> Pooler
    Services --> Email
    Jobs --> Email
    Views -.-> WA
    Services -.-> Storage
```

---

## 2. Technology Stack

| Layer | Choice | Rationale |
| :--- | :--- | :--- |
| **Backend Framework** | Python 3.12 + Django 5.1+ | Mature ORM, built-in auth, security defaults, fast development. |
| **Frontend Interactivity** | HTMX 2.x + Alpine.js 3.x | Dynamic filtering, dependent Hostel->Floor->Room dropdowns, and modal forms without SPA bloat. |
| **Styling** | Tailwind CSS (compiled via standalone CLI or Node) | Utility-first mobile-first responsive UI; tiny purged CSS bundle. |
| **Charts** | Chart.js (lightweight CDN/bundled) | Expected vs. Collected bar chart on the Summary Dashboard. |
| **Database** | Supabase PostgreSQL (via `psycopg[binary]` v3) | Managed Postgres, automated backups, web SQL editor, generous free/pro tiers. |
| **Static Files** | WhiteNoise (compressed manifest storage) | Zero-config static & PWA asset serving with immutable cache headers. |
| **Transactional Email** | `django-anymail` + Resend (or Brevo) | Bypasses Gmail's 100/day cap; reliable SPF/DKIM deliverability. |
| **Scheduled Jobs** | Django Management Commands + Host Cron (Render/Railway/GitHub Actions) | Simple, zero-broker operational footprint for Monday 8:00 AM jobs (upgradeable to Celery Beat if needed). |
| **Export** | Python `csv` + `openpyxl` | Instant CSV / `.xlsx` exports for accounting. |

---

## 3. Supabase Integration Strategy

### 3.1 Connection Pooling (Critical for Supabase + Django)
Supabase exposes two Postgres endpoints:
1. **Supavisor Transaction Pooler (Port `6543`)** — Used by the live Django web application (`DATABASES['default']`).
   - Required Django settings:
     - `CONN_MAX_AGE = 0` (let Supavisor handle connection pooling cleanly).
     - `DISABLE_SERVER_SIDE_CURSORS = True` (mandatory in PgBouncer/Supavisor transaction mode).
     - `OPTIONS = {"sslmode": "require"}`.
2. **Direct / Session Connection (Port `5432`)** — Used only during CI/CD or CLI for `python manage.py migrate` via a `DIRECT_DATABASE_URL` environment variable.

### 3.2 Authentication & Row Level Security (RLS) Posture
- **Decision:** Use **Django Auth** (`accounts.User`) as the sole authentication and RBAC authority, rather than Supabase Auth (`auth.users`).
  - *Why:* All reads and writes flow through Django views. Maintaining dual user tables between Supabase Auth and Django Auth adds unnecessary sync complexity for a server-rendered app.
- **Security Hardening (PostgREST Exposure):**
  - Because Supabase automatically exposes the `public` schema via PostgREST (`anon` / `authenticated` JWT keys), we MUST either:
    1. Run Django tables in a dedicated Postgres schema (e.g., `app` schema, not exposed to PostgREST), **OR**
    2. Enable `ALTER TABLE ... ENABLE ROW LEVEL SECURITY;` with **no public policies** (default deny-all for `anon`/`authenticated` roles) while Django connects as the privileged `postgres` / service role.
  - **Recommended:** Option 2 (enable RLS with deny-all on all Django tables via a post-migration SQL check) — zero friction with Django ORM and guarantees the Supabase anon key can never read or mutate any hostel data.

---

## 4. Progressive Web App (PWA) Architecture

### 4.1 Installability (`manifest.webmanifest`)
Served at `/manifest.webmanifest` with:
- `name`: `"HostelFlow — Hostel Manager"`
- `short_name`: `"HostelFlow"`
- `start_url`: `"/dashboard/"`
- `display`: `"standalone"`
- `background_color`: `"#0F172A"`
- `theme_color`: `"#0D9488"`
- Icons: `192x192`, `512x512`, and `maskable` variants + Apple Touch Icon meta tags for iOS Safari.

### 4.2 Service Worker (`sw.js`) Caching Strategy
Served from root scope (`/sw.js` via a Django view with `Content-Type: application/javascript` and `Service-Worker-Allowed: /`):

| Request Type | Strategy | Behavior |
| :--- | :--- | :--- |
| Static assets (`/static/*`) | **Cache-First** | Instant load; versioned via WhiteNoise hashes. |
| Authenticated read pages (`/dashboard/`, `/tenants/`, `/rooms/`) | **Network-First with Cache Fallback** | Always shows fresh balances when online; falls back to last cached snapshot with an offline banner when signal drops. |
| Mutations (`POST /payments/new/`, `/register/`) | **Network-Only** | Prevents accidental duplicate payments/receipts. Shows a clear "No internet connection — retry when online" toast if offline. |
| Uncached navigation when offline | **Offline Fallback** | Serves `/offline/` with quick retry button and links to cached pages. |

### 4.3 Security Note on PWA Caching
- On **Logout**, the client executes `caches.delete('pages-v1')` via JS so sensitive tenant/debtor pages are wiped from a shared device's cache immediately.

---

## 5. Django Project & App Modularity

```text
hostel_manager/
├── config/                    # Settings (base, dev, prod), urls, wsgi, asgi
├── apps/
│   ├── accounts/              # Custom User model (OWNER, CARETAKER), login, RBAC mixins
│   ├── hostels/               # Hostel, Floor, Room models, occupancy queries, settings
│   ├── tenants/               # Tenancy model, public self-registration, directory, archiving
│   ├── payments/              # Payment & DepositTransaction models, receipts, voiding
│   ├── dashboard/             # Summary KPIs, charts, debtor alerts, CSV/XLSX exports
│   ├── notifications/         # Email templates, WhatsApp link builder, weekly cron commands
│   └── pwa/                   # manifest.webmanifest, sw.js, offline view
├── templates/                 # Base layout, mobile bottom nav, HTMX partials
├── static/                    # Tailwind output, icons, Alpine/HTMX assets
├── manage.py
└── pyproject.toml
```

---

## 6. Key Domain Workflows & Concurrency

### 6.1 Dependent Registration Dropdowns (HTMX)
1. Tenant selects **Hostel** -> HTMX fires `GET /register/hostel-fields/?hostel_id=<id>`.
2. Server checks `hostel.has_multiple_floors`:
   - If `True`: returns a **Floor** `<select>` (`Ground`, `First`) + empty Room `<select>` (populated upon floor selection via `GET /register/rooms/?hostel_id=<id>&floor=<floor>`).
   - If `False`: omits the Floor field completely and returns the **Room** `<select>` directly.
3. Room labels show availability (e.g., `Room G2 (2 spaces left)`).

### 6.2 Concurrency & Atomic Payment Recording
- Replaces Google Apps Script's 30-second `LockService` with PostgreSQL ACID transactions (`@transaction.atomic`):
  1. Lock the `Tenancy` row (`select_for_update()`).
  2. Generate sequential receipt number (`RCP-YYYY-NNNNNN`) via a Postgres sequence.
  3. Insert `Payment` (or `DepositTransaction`).
  4. Commit transaction.
  5. Enqueue/send receipt email (using `transaction.on_commit(...)` so emails never fire if the DB transaction rolls back).

### 6.3 Scheduled Automation (Monday 8:00 AM `Africa/Accra`)
Implemented as idempotent Django management commands:
- `python manage.py run_weekly_maintenance`
  1. **Check idempotency:** Log each run in a `ScheduledJobRun` table (`job_name`, `run_week_iso`) so retries never send duplicate reminder emails in the same week.
  2. **Debtor Reminders:** Query active tenancies with `balance > 0` and non-empty `email`; send personalized reminder emails with balance in `GH₵`.
  3. **Auto-Archive:** Query active tenancies where `amount_paid >= amount_due` AND `end_date < (today - 30 days)`; set `status = ARCHIVED`, `archived_at = now()`, freeing room capacity.
  4. **Owner Weekly Digest:** Compile per-hostel summary, debtor list, overdue list, expiring-within-14-days list, over-capacity rooms, and count of newly archived tenants; email all `OWNER` users.

---

## 7. Security & Compliance Checklist

- **Public Registration Abuse Prevention:**
  - `django-ratelimit` (e.g., 10 submissions/hour per IP) + hidden honeypot field on `/register/`.
  - Optional per-hostel registration token/slug (e.g., `/register/<invite_code>/`) that the Owner can rotate anytime if a link leaks.
- **Role Enforcement:**
  - Every internal view enforces `@login_required` + custom `OwnerRequiredMixin` or `StaffRequiredMixin`.
  - Caretakers cannot access `/admin/`, hostel pricing edits, payment voiding, or deposit refunds.
- **Audit Trail:**
  - All financial records store `created_by`, `created_at`, `voided_by`, `voided_at`, `void_reason`.
- **Phone Normalization:**
  - Utility normalizes `024 123 4567`, `+233241234567`, `233241234567` into canonical E.164 (`+233241234567`) for storage and `233241234567` for WhatsApp `wa.me` links.

---

## 8. Deployment & Environments

| Environment | Hosting | Database | Cron |
| :--- | :--- | :--- | :--- |
| **Local Dev** | `manage.py runserver` | Local Postgres or Supabase Dev branch | Manual CLI invocation |
| **Staging / Prod** | Render / Railway / Fly.io (Dockerized Gunicorn) | Supabase Production Project (eu-west-1 / closest region to Ghana) | Platform Cron Job (`0 8 * * 1` UTC = Monday 8:00 AM `Africa/Accra`) |

### Key Environment Variables
- `DATABASE_URL` (Supabase Supavisor pooler URI, port `6543`)
- `DIRECT_DATABASE_URL` (Supabase direct URI, port `5432` for migrations)
- `SECRET_KEY`, `DEBUG`, `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`
- `EMAIL_BACKEND`, `ANYMAIL_RESEND_API_KEY` (or Brevo), `DEFAULT_FROM_EMAIL`
- `TIME_ZONE=Africa/Accra`
