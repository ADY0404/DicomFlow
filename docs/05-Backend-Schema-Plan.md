# Backend & Database Schema Plan
## Django 5.x + Supabase (PostgreSQL)

---

## 1. Entity-Relationship Diagram (ERD)

```mermaid
erDiagram
    USER ||--o{ PAYMENT : "receives / records"
    USER ||--o{ DEPOSIT_TRANSACTION : "records"
    USER ||--o{ TENANCY : "overrides rent"

    HOSTEL ||--o{ ROOM : "contains"
    ROOM ||--o{ TENANCY : "hosts (shared room)"
    TENANCY ||--o{ PAYMENT : "has rent payments"
    TENANCY ||--o{ DEPOSIT_TRANSACTION : "has deposit ledger"

    USER {
        uuid id PK
        string email UK
        string full_name
        string role "OWNER | CARETAKER"
        boolean is_active
        timestamp created_at
    }

    HOSTEL {
        uuid id PK
        string name UK
        string slug UK
        boolean has_multiple_floors
        boolean enable_deposits
        string registration_token UK
        boolean is_active
        timestamp created_at
    }

    ROOM {
        uuid id PK
        uuid hostel_id FK
        string floor "NULL | GROUND | FIRST"
        string room_number "Unique per hostel"
        int capacity
        decimal rent_per_person "GHS"
        boolean is_active
    }

    TENANCY {
        uuid id PK
        uuid room_id FK
        string full_name
        string normalized_name
        string phone_e164
        string email
        string guardian_contact
        string id_type
        string id_number
        date start_date
        date end_date
        decimal amount_due "Locked from room rent"
        boolean is_custom_rent
        string status "ACTIVE | ARCHIVED"
        timestamp archived_at
        text notes
        timestamp created_at
    }

    PAYMENT {
        uuid id PK
        uuid tenancy_id FK
        string receipt_number UK
        decimal amount "GHS > 0"
        string method "CASH | MOMO | BANK"
        string reference_no
        date payment_date
        uuid received_by_id FK
        boolean is_voided
        uuid voided_by_id FK
        text void_reason
        timestamp created_at
    }

    DEPOSIT_TRANSACTION {
        uuid id PK
        uuid tenancy_id FK
        string tx_type "COLLECTED | REFUNDED | RETAINED"
        decimal amount "GHS > 0"
        string method "CASH | MOMO | BANK"
        date tx_date
        uuid recorded_by_id FK
        text notes
        timestamp created_at
    }

    SCHEDULED_JOB_RUN {
        uuid id PK
        string job_name
        string run_period_key UK "e.g. 2026-W48"
        string status "SUCCESS | FAILED"
        jsonb summary
        timestamp ran_at
    }
```

---

## 2. Django Models & PostgreSQL Schema Specification

### 2.1 `accounts.User`
- Extends `AbstractBaseUser` + `PermissionsMixin` (email as login username).
- `id`: `UUIDField(primary_key=True, default=uuid.uuid4, editable=False)`
- `email`: `EmailField(unique=True)`
- `full_name`: `CharField(max_length=120)`
- `phone_e164`: `CharField(max_length=20, blank=True)`
- `role`: `CharField(choices=[("OWNER", "Owner / Admin"), ("CARETAKER", "Caretaker / Staff")], default="CARETAKER")`
- `assigned_hostels`: `ManyToManyField("hostels.Hostel", blank=True)` *(optional scoping if a caretaker only manages specific hostels; empty = all hostels for Owner)*.

### 2.2 `hostels.Hostel`
- `id`: `UUIDField(primary_key=True)`
- `name`: `CharField(max_length=100, unique=True)`
- `slug`: `SlugField(unique=True)`
- `has_multiple_floors`: `BooleanField(default=False)` — `True` for the 1 hostel with Ground & First floors; `False` for the other 2.
- `enable_deposits`: `BooleanField(default=True)` — toggles deposit tracking UI & forms cleanly.
- `registration_token`: `CharField(max_length=32, unique=True)` — rotatable token for public `/register/<token>/` links if desired.
- `is_active`: `BooleanField(default=True)`

### 2.3 `hostels.Room`
- `id`: `UUIDField(primary_key=True)`
- `hostel`: `ForeignKey(Hostel, on_delete=models.PROTECT, related_name="rooms")`
- `floor`: `CharField(max_length=16, choices=[("GROUND", "Ground Floor"), ("FIRST", "First Floor")], null=True, blank=True)`
- `room_number`: `CharField(max_length=20)` (e.g., `G1`, `F1`, `101`)
- `capacity`: `PositiveSmallIntegerField(default=1)` (DB `CheckConstraint(capacity >= 1)`)
- `rent_per_person`: `DecimalField(max_digits=10, decimal_places=2)` (DB `CheckConstraint(rent_per_person >= 0)`)
- `is_active`: `BooleanField(default=True)`
- **Constraints:**
  - `UniqueConstraint(fields=["hostel", "room_number"], name="uq_room_hostel_number")` — preserves unique room numbering per hostel.
  - Validation rule in `clean()`: if `hostel.has_multiple_floors` is `True`, `floor` is required; if `False`, `floor` must be `None`.

### 2.4 `tenants.Tenancy`
Represents one occupant's stay in a room (supports shared rooms with multiple rows pointing to the same `Room`, and allows returning tenants to have clean new lease records across academic years).
- `id`: `UUIDField(primary_key=True)`
- `room`: `ForeignKey(Room, on_delete=models.PROTECT, related_name="tenancies")`
- `full_name`: `CharField(max_length=150)`
- `normalized_name`: `CharField(max_length=150, db_index=True)` — trimmed, collapsed whitespace, lowercase (for duplicate detection).
- `phone_e164`: `CharField(max_length=20, db_index=True)` — normalized `+233XXXXXXXXX`.
- `email`: `EmailField(blank=True, default="")`
- `guardian_contact`: `CharField(max_length=150)`
- `id_type`: `CharField(max_length=30, choices=[("GHANA_CARD", "Ghana Card"), ("STUDENT_ID", "Student ID"), ("PASSPORT", "Passport"), ("VOTER_ID", "Voter ID"), ("OTHER", "Other")])`
- `id_number`: `CharField(max_length=60)`
- `start_date`: `DateField()`
- `end_date`: `DateField(db_index=True)`
- `amount_due`: `DecimalField(max_digits=10, decimal_places=2)` — auto-populated from `room.rent_per_person` on creation.
- `is_custom_rent`: `BooleanField(default=False)` — set `True` if Owner overrides `amount_due`.
- `status`: `CharField(max_length=16, choices=[("ACTIVE", "Active"), ("ARCHIVED", "Archived")], default="ACTIVE", db_index=True)`
- `archived_at`: `DateTimeField(null=True, blank=True)`
- `notes`: `TextField(blank=True, default="")`
- `created_at`: `DateTimeField(auto_now_add=True)`
- **Constraints:**
  - `CheckConstraint(end_date >= start_date)`
  - Partial `UniqueConstraint(fields=["room", "normalized_name"], condition=Q(status="ACTIVE"), name="uq_active_tenant_per_room")` — enforces duplicate prevention at the database level!

### 2.5 `payments.Payment` (Rent Payments Only)
- `id`: `UUIDField(primary_key=True)`
- `tenancy`: `ForeignKey(Tenancy, on_delete=models.PROTECT, related_name="payments")`
- `receipt_number`: `CharField(max_length=32, unique=True)` — e.g. `RCP-2026-000142`
- `amount`: `DecimalField(max_digits=10, decimal_places=2)` (`CheckConstraint(amount > 0)`)
- `method`: `CharField(max_length=16, choices=[("MOMO", "Mobile Money"), ("CASH", "Cash"), ("BANK", "Bank Transfer")])`
- `reference_no`: `CharField(max_length=80, blank=True, default="")`
- `payment_date`: `DateField(default=timezone.localdate, db_index=True)`
- `received_by`: `ForeignKey(User, on_delete=models.PROTECT, related_name="recorded_payments")`
- `is_voided`: `BooleanField(default=False, db_index=True)`
- `voided_by`: `ForeignKey(User, null=True, blank=True, on_delete=models.PROTECT, related_name="voided_payments")`
- `voided_at`: `DateTimeField(null=True, blank=True)`
- `void_reason`: `TextField(blank=True, default="")`
- `created_at`: `DateTimeField(auto_now_add=True)`

### 2.6 `payments.DepositTransaction` (Refundable Caution Fee Ledger)
Kept strictly separate from `Payment` so deposits never distort rent balances or collection rates.
- `id`: `UUIDField(primary_key=True)`
- `tenancy`: `ForeignKey(Tenancy, on_delete=models.PROTECT, related_name="deposit_transactions")`
- `tx_type`: `CharField(max_length=16, choices=[("COLLECTED", "Collected"), ("REFUNDED", "Refunded to Tenant"), ("RETAINED", "Retained for Damages")])`
- `amount`: `DecimalField(max_digits=10, decimal_places=2)` (`CheckConstraint(amount > 0)`)
- `method`: `CharField(max_length=16, choices=[("MOMO", "Mobile Money"), ("CASH", "Cash"), ("BANK", "Bank Transfer")])`
- `tx_date`: `DateField(default=timezone.localdate)`
- `recorded_by`: `ForeignKey(User, on_delete=models.PROTECT)`
- `notes`: `TextField(blank=True, default="")`
- `created_at`: `DateTimeField(auto_now_add=True)`
- **Computed `deposit_held`:** `SUM(COLLECTED) - SUM(REFUNDED) - SUM(RETAINED)`.

### 2.7 `notifications.ScheduledJobRun`
- `id`: `UUIDField(primary_key=True)`
- `job_name`: `CharField(max_length=64)` (e.g. `weekly_maintenance`)
- `run_period_key`: `CharField(max_length=32)` (e.g. `2026-W48`)
- `status`: `CharField(max_length=16, choices=[("SUCCESS", "Success"), ("FAILED", "Failed")])`
- `summary`: `JSONField(default=dict)` (counts of reminders sent, archived tenancies, errors)
- `ran_at`: `DateTimeField(auto_now_add=True)`
- **Constraint:** `UniqueConstraint(fields=["job_name", "run_period_key"], name="uq_job_run_period")`

---

## 3. Computed Business Logic (Annotated QuerySets)

Instead of storing redundant mutable `balance` or `status` columns that can drift out of sync, compute them via a reusable Django `TenancyQuerySet.with_financials()` using PostgreSQL aggregation:

- `amount_paid` = `Coalesce(Sum("payments__amount", filter=Q(payments__is_voided=False)), Value(Decimal("0.00")))`
- `balance` = `F("amount_due") - F("amount_paid")`
- `payment_status`:
  - `Completed` when `amount_paid >= amount_due`
  - `Not Paid` when `amount_paid == 0`
  - `Partial` when `0 < amount_paid < amount_due`
- `is_overdue` = `(amount_paid < amount_due) AND (end_date < today)`
- `days_left` = `(end_date - today).days`
- `deposit_held` = `Coalesce(Sum("deposit_transactions__amount", filter=Q(tx_type="COLLECTED")), 0) - Coalesce(Sum("deposit_transactions__amount", filter=Q(tx_type__in=["REFUNDED", "RETAINED"])), 0)`

---

## 4. Supabase PostgreSQL Indexes & Security Hardening

### 4.1 Key Indexes
- `tenancy (status, end_date)` — accelerates Overdue, Expiring <= 14 days, and 30-day Auto-Archive queries.
- `tenancy (room_id, status)` — accelerates live room occupancy `COUNT` queries.
- `payment (tenancy_id, is_voided)` — accelerates `SUM(amount)` financial aggregations.
- `payment (payment_date DESC)` — accelerates the Payments Ledger chronological view.

### 4.2 Supabase PostgREST Lockdown (Mandatory)
Because Supabase exposes the `public` schema via its auto-generated REST API, run a post-migration SQL command (or Django data migration) to enable Row Level Security with **no public policies** on all Django tables:

```sql
DO $$
DECLARE
    tbl RECORD;
BEGIN
    FOR tbl IN
        SELECT tablename FROM pg_tables WHERE schemaname = 'public'
    LOOP
        EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY;', tbl.tablename);
    END LOOP;
END $$;
```
Django connects via the privileged database role (`postgres` / custom app role with `BYPASSRLS`), so Django operates normally while `anon` and `authenticated` Supabase API keys are completely blocked from reading or writing any table.

---

## 5. URL & HTMX Endpoint Map

| Method & Path | Access | Purpose |
| :--- | :--- | :--- |
| `GET/POST /login/`, `POST /logout/` | Public / Auth | Session authentication (clears PWA cache on logout) |
| `GET/POST /register/` | Public (Rate-limited) | Tenant self-registration form |
| `GET /register/htmx/hostel-fields/` | Public | Returns conditional Floor + Room fields based on `hostel.has_multiple_floors` |
| `GET /register/htmx/rooms/` | Public | Returns Rooms filtered by `hostel` + `floor` with vacancy counts |
| `GET /dashboard/` | Owner, Caretaker | Summary KPIs, hostel breakdown, Expected vs. Paid chart, alerts |
| `GET /tenants/` | Owner, Caretaker | Unified tenant directory (HTMX live search & filter chips) |
| `GET /tenants/<uuid>/` | Owner, Caretaker | Tenant profile, rent progress, payments, WhatsApp link |
| `POST /tenants/<uuid>/override-rent/` | Owner Only | Apply discounted/custom rent with audit note |
| `POST /tenants/<uuid>/archive/` | Owner Only | Manual archive / unarchive |
| `GET /payments/` | Owner, Caretaker | Chronological payments ledger with filters |
| `GET/POST /payments/new/` | Owner, Caretaker | Mobile-first Record Payment (Rent or Deposit) |
| `GET /payments/<uuid>/receipt/` | Owner, Caretaker | Printable / shareable receipt view |
| `POST /payments/<uuid>/void/` | Owner Only | Void payment with mandatory reason |
| `POST /tenants/<uuid>/settle-deposit/` | Owner Only | Record deposit refund and/or damages retention |
| `GET /rooms/` | Owner, Caretaker | Rooms grouped by Hostel & Floor with occupancy badges |
| `GET/POST /settings/hostels/` | Owner Only | Manage hostels, `has_multiple_floors`, `enable_deposits`, rooms |
| `GET /exports/<type>.csv` | Owner Only | Export `tenants`, `debtors`, or `payments` as CSV/XLSX |
| `GET /manifest.webmanifest`, `GET /sw.js`, `GET /offline/` | Public | PWA manifest, Service Worker, offline fallback |

---

## 6. Recommended Implementation Phases

### Phase 1 — Foundation & Supabase Setup (Week 1)
- Initialize Django 5.x project, Tailwind CSS, HTMX, Alpine.js, WhiteNoise.
- Configure Supabase PostgreSQL (`DATABASE_URL` pooler + `DIRECT_DATABASE_URL` direct) and RLS lockdown.
- Implement `accounts` (Owner & Caretaker roles) and `hostels` (3 hostels, conditional floors, rooms, seed data).

### Phase 2 — Core Workflows (Week 2)
- Implement `tenants` (Public Self-Registration with HTMX conditional Floor->Room dropdowns, server-side rent lock, duplicate prevention, unified directory & filters).
- Implement `payments` (Atomic Rent & Deposit recording, sequential receipt numbers, receipt view, voiding, deposit settlement).
- Add Ghana phone normalizer & one-tap WhatsApp `wa.me/233...` reminder links.

### Phase 3 — Dashboard, Automation & Exports (Week 3)
- Build Summary Dashboard (per-hostel KPIs, Expected vs. Paid Chart.js bar chart, Overdue/Expiring/Over-Capacity alerts).
- Wire transactional emails via `django-anymail` (registration confirmation, owner alert, payment receipt).
- Build `run_weekly_maintenance` management command (Monday 8:00 AM `Africa/Accra`: debtor emails, 30-day auto-archive, owner weekly digest) with idempotency tracking.
- Add CSV/Excel exports.

### Phase 4 — PWA, Testing & Production Launch (Week 4)
- Add `manifest.webmanifest`, app icons, `sw.js` (static cache-first, read views network-first with cache fallback, `/offline/` view, logout cache wipe).
- End-to-end test suite (models, concurrency, RBAC, conditional registration, weekly cron idempotency).
- Deploy to production (Render/Railway + Supabase) with Monday 8:00 AM cron job and Lighthouse PWA audit.
