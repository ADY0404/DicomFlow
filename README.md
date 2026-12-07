# HostelFlow — Hostel Management & Debtors Tracking PWA

A mobile-first **Django + Supabase (PostgreSQL)** web application with **Progressive Web App (PWA)** support for managing hostel tenants, shared-room occupancy, rent payments, refundable security deposits, WhatsApp debtor reminders, and Monday 8:00 AM automated maintenance.

Built for Ghana (`GH₵`, `Africa/Accra`, `+233` phone normalization, MoMo/Cash/Bank).

---

## Documentation & Engineering Plan
- [01-PRD.md](docs/01-PRD.md) — Product Requirements Document
- [02-Technical-Design-Doc.md](docs/02-Technical-Design-Doc.md) — Technical Design Document
- [03-App-Flow-Map.md](docs/03-App-Flow-Map.md) — App-Flow Map & Diagrams
- [04-Design-Brief.md](docs/04-Design-Brief.md) — PWA UI/UX Design Brief
- [05-Backend-Schema-Plan.md](docs/05-Backend-Schema-Plan.md) — Database Schema & API Plan

---

## Local Setup (Windows PowerShell)

```powershell
# 1. Copy environment template and add your Supabase DATABASE_URL
copy .env.example .env

# 2. Apply migrations & seed the 3 starter hostels
.venv\Scripts\python.exe manage.py migrate
.venv\Scripts\python.exe manage.py seed_hostels

# 3. Create your Owner login
.venv\Scripts\python.exe manage.py createsuperuser

# 4. Run the development server
.venv\Scripts\python.exe manage.py runserver
```

- **Staff / Owner Dashboard:** `http://127.0.0.1:8000/`
- **Public Tenant Self-Registration:** `http://127.0.0.1:8000/register/`
- **Admin Panel (edit hostel names, rooms, staff):** `http://127.0.0.1:8000/admin/`

---

## Supabase Security Lockdown
After running `migrate` against Supabase, paste and run `scripts/supabase_lockdown.sql` in the Supabase **SQL Editor** to enable Row Level Security (default deny-all) on all Django tables so Supabase's public `anon` key cannot read or mutate your data.

---

## Automated Weekly Maintenance (Monday 8:00 AM `Africa/Accra`)
```powershell
# Preview without sending emails or archiving
.venv\Scripts\python.exe manage.py run_weekly_maintenance --dry-run

# Run for real (idempotent per ISO week)
.venv\Scripts\python.exe manage.py run_weekly_maintenance
```

---

## Production Deployment (Render Blueprint)
1. Push this repository to GitHub.
2. In [Render](https://render.com), choose **New → Blueprint** and select the repo (`render.yaml` configures both the Django web service and the Monday 8:00 AM cron job).
3. Fill in `DATABASE_URL`, `DIRECT_DATABASE_URL`, `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`, `BREVO_API_KEY`, `ADMIN_URL` (optional custom admin path), and self-hosted Web Push VAPID keys (`VAPID_PUBLIC_KEY` / `VAPID_PRIVATE_KEY`, generated locally via `python manage.py generate_vapid_keys` with no third-party push service). Health checks run at `/health/`.
4. After the first deploy, open the Render shell once to run `python manage.py migrate`, `python manage.py seed_hostels`, and `python manage.py createsuperuser`.

---

## Running Tests
```powershell
.venv\Scripts\python.exe manage.py test
```
