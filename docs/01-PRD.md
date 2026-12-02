# Product Requirements Document (PRD)
## Hostel Management & Debtors Tracking Web App (PWA)

| Field | Value |
| :--- | :--- |
| **Product Name** | HostelFlow *(working title)* |
| **Version** | 1.0 (MVP) |
| **Platform** | Responsive Web App + Installable Progressive Web App (PWA) |
| **Tech Stack** | Django (Python) + Supabase (PostgreSQL) |
| **Locale & Currency** | Ghana (`GH₵` / `GHS`), Timezone: `Africa/Accra` (GMT/UTC+0), Phone: `+233` |
| **Origin** | Evolved from the 3-hostel Google Sheets + Google Forms + Apps Script tracker |

---

## 1. Executive Summary & Problem Statement

Managing rent collection, room occupancy, deposits, and debtor follow-ups across **3 hostels** (one multi-floor hostel with Ground & First floors, and two single-level hostels) using Google Sheets, Google Forms, and Apps Script introduces major operational friction:

- **Desktop-bound setup & fragile formulas:** Apps Script menus do not work on mobile, and accidental edits break `SUMIFS`/`COUNTIFS` formulas or WhatsApp link formulas.
- **Fragile name-matching:** Recording payments via free-text Google Forms causes mismatches whenever a caretaker misspells a tenant's name or room number.
- **Hard row & email limits:** Pre-formatted sheets cap out at 300 tenants / 1,000 payments, and free Gmail caps automated emails at ~100/day.
- **Weak access control:** Sharing a spreadsheet with caretakers risks accidental deletion or exposure of financial summaries.

**Solution:** Replace the spreadsheet system with a **mobile-first Django + Supabase Web App with PWA support**. Landlords and caretakers install it directly on their phone home screens, record payments with zero name-matching errors, track real-time room vacancies and debtor balances in `GH₵`, send one-tap WhatsApp reminders, and run reliable automated Monday 8:00 AM reminders, receipts, and archiving.

---

## 2. Goals & Success Metrics

### Product Goals
1. **Zero-friction mobile daily operations:** Caretakers can record a payment or check a debtor's balance in under 15 seconds on a smartphone.
2. **Eliminate data-entry errors:** Relational foreign keys replace string matching; room rents auto-populate so tenants cannot alter pricing.
3. **Full financial clarity per hostel:** Real-time dashboards showing Expected Rent, Paid, Outstanding Balance, Collection Rate (%), Debtor Count, and Deposits Held.
4. **Hands-off automation:** Automatic confirmation emails, payment receipts, Monday 8:00 AM debtor reminders & owner digest, and 30-day post-expiry archiving.

### Success Metrics (KPIs)
| Metric | Target |
| :--- | :--- |
| Time to record a payment (mobile) | < 15 seconds |
| Unmatched payment rate | 0% (enforced by relational tenant selection) |
| Monday 8:00 AM job reliability | 99.9% delivery |
| PWA Lighthouse score (Performance / PWA) | >= 90 |
| Mobile page load on 3G/4G networks | < 2.0 seconds |

---

## 3. Target Users & Roles

### 3.1 Landlord / Owner (`OWNER` — Admin)
- **Context:** Manages all 3 hostels, sets room pricing/capacities, monitors cash flow, handles special rent discounts and deposit refunds.
- **Permissions:** Full CRUD across hostels, floors, rooms, tenants, payments, deposits, staff accounts, exports, and system settings. Receives automated registration alerts and Monday 8:00 AM executive summary emails.

### 3.2 Caretaker / Partner (`CARETAKER` — Staff)
- **Context:** On-site staff using a smartphone to collect Cash/MoMo/Bank payments, check room availability, and follow up with debtors.
- **Permissions:**
  - Can view tenants, debtors, and room occupancy (scoped to all hostels or assigned hostels).
  - Can record Rent and Deposit payments (system auto-tags `received_by` with their logged-in user account).
  - Can trigger one-tap WhatsApp reminders.
  - **Cannot** delete payments/tenants, change room rent rates, edit hostel config, or refund/adjust deposits without Owner privileges.

### 3.3 Tenant / Student (`TENANT` — Public / Unauthenticated in MVP)
- **Context:** Occupants moving into shared or single rooms.
- **Interactions (MVP):**
  - Uses a public, mobile-friendly **Tenant Self-Registration** URL / QR code to submit personal details, guardian info, ID, and lease dates.
  - Receives automated registration confirmation email, emailed payment receipts (with remaining balance), and Monday 8:00 AM debtor reminder emails (if email is provided).
  - Receives WhatsApp reminders initiated by Owner/Caretaker.

---

## 4. Functional Requirements

### 4.1 Hostel, Floor & Room Management
- **FR-01:** Support multiple hostels (seeded with 3 hostels; extensible without code changes).
- **FR-02:** Per-hostel `has_multiple_floors` toggle (enabled for the 1 hostel with `Ground` & `First` floors; disabled for the 2 single-level hostels).
- **FR-03:** Room catalog with `hostel`, optional `floor`, `room_number` (unique per hostel, e.g., `G1`, `F1`), `capacity` (supports shared rooms with multiple occupants), and `rent_per_person` (`GH₵`).
- **FR-04:** Real-time computed room occupancy: `active_occupants`, `vacancies = capacity - active_occupants`, and status badges (`Available`, `Full`, `Over Capacity`).

### 4.2 Tenant Self-Registration & Management
- **FR-05 (Public Onboarding Form):** Shareable link/QR code where tenants enter:
  - `Hostel` (dropdown) -> dynamically reveals `Floor` (`Ground`/`First`) **only** if `hostel.has_multiple_floors == True`.
  - `Room` (dropdown filtered by selected Hostel & Floor, showing available rooms).
  - `Full Name`, `Phone Number` (validated Ghana format `024...` / `+233...`), `Guardian / Emergency Contact`, `ID Type` (Ghana Card, Student ID, Passport, Voter ID) & `ID Number`, `Email` (optional), `Start Date`, `End Date`.
- **FR-06 (Server-side Rent Lock):** `amount_due` is automatically populated from `room.rent_per_person` at registration time. Tenants never see or edit the rent field. Owners may manually apply a custom rent/discount override afterwards with an audit note.
- **FR-07 (Duplicate Detection):** Prevent duplicate active tenancies for the same normalized `(hostel, room, full_name)` or phone number; show a friendly message and alert the Owner.
- **FR-08 (Unified Tenant Directory):** Single consolidated view across all hostels with instant search and filter chips: `All`, `Debtors` (`Not Paid` + `Partial`), `Overdue`, `Expiring Soon (<= 14 days)`, `Completed`, `Archived`.
- **FR-09 (Computed Tenancy Metrics):**
  - `amount_paid` = sum of `RENT` payments for the tenancy.
  - `balance = amount_due - amount_paid`.
  - `status`: `Completed` (`amount_paid >= amount_due`), `Not Paid` (`amount_paid == 0`), `Partial` (`0 < amount_paid < amount_due`).
  - `is_overdue`: `status != Completed` AND `end_date < today`.
  - `days_left`: `(end_date - today).days` (warning highlight when `<= 14`).

### 4.3 Payment Recording & Receipts
- **FR-10 (Fast Staff Payment Form):** Authenticated Owner/Caretaker selects a tenant via searchable picker (filtering by Hostel/Room/Name), selects `Payment Type` (`Rent` or `Deposit`, if deposits enabled), enters `Amount (GH₵)`, `Method` (`Cash`, `MoMo`, `Bank`), optional `Reference / MoMo ID`, and optional `Payment Date` (defaults to today).
- **FR-11 (Auto-Attribution & Receipt Number):** `received_by` is automatically set to the logged-in user. A unique `receipt_number` (e.g., `RCP-2026-000142`) is auto-generated.
- **FR-12 (Instant Receipt):** Displays a printable/shareable receipt screen immediately after submission and automatically emails the receipt (with updated remaining balance) to the tenant if an email is on file.
- **FR-13 (Voiding, Not Deleting):** Payments are immutable for audit integrity; Owners can mark a payment as `voided` with a reason rather than hard-deleting it.

### 4.4 Security Deposits / Caution Fees (Configurable)
- **FR-14:** Optional feature flag (`enable_deposits` in hostel/system settings) so the Owner can turn deposits on or off cleanly.
- **FR-15:** Deposit payments are tracked strictly separately from rent (never affect rent `balance` or `status`).
- **FR-16:** Deposit settlement workflow on move-out: Owner records `Refunded` amount and/or `Retained (Damages)` amount with notes, updating `Deposits Held` accurately.

### 4.5 Analytics Dashboard
- **FR-17:** Executive summary across all hostels and per-hostel breakdown:
  - Total Active Tenants, Debtor Count, Overdue Count.
  - Total Expected Rent (`GH₵`), Total Collected (`GH₵`), Total Owed (`GH₵`), Collection Rate (`%`), Deposits Held (`GH₵`).
  - Visual comparison chart (Expected vs. Collected per hostel).
  - Actionable alert cards: Overdue tenants, leases expiring within 14 days, and over-capacity rooms.

### 4.6 Reminders & Weekly Automation
- **FR-18 (One-Tap WhatsApp Remind):** Every debtor row displays a WhatsApp button linking to `https://wa.me/233XXXXXXXXX?text=...` with a pre-filled message containing tenant name, hostel, room, and exact balance in `GH₵`.
- **FR-19 (Event-Driven Emails):**
  - On tenant registration: Confirmation email to tenant + alert email to Owner.
  - On payment recorded: Receipt email to tenant (with remaining balance).
- **FR-20 (Monday 8:00 AM `Africa/Accra` Automation):**
  1. Email payment reminders to all active debtors who have an email address.
  2. Email weekly summary digest to the Owner (debtors, overdue, expiring <= 14 days, over-capacity rooms).
  3. **Auto-Archive:** Automatically transition tenancies that are `Completed` AND more than **30 days** past `end_date` to `archived = True`, freeing room capacity while retaining full history.
- **FR-21 (CSV / Excel Export):** Owner can export Tenants, Debtors, and Payments tables to CSV/XLSX at any time for offline accounting or backup.

### 4.7 Progressive Web App (PWA) Requirements
- **FR-22 (Installability):** Valid Web App Manifest + Service Worker so Android (Chrome) and iOS (Safari) prompt/allow "Add to Home Screen" with standalone full-screen experience.
- **FR-23 (Offline Resilience):**
  - Static UI shell loads instantly from cache.
  - Last-viewed Dashboard, Debtors list, and Room Occupancy remain readable offline with a clear "Offline — showing cached data" banner.
  - Mutations (recording payments) detect offline state gracefully and prevent duplicate submissions.

---

## 5. Non-Functional Requirements

| Category | Requirement |
| :--- | :--- |
| **Security** | HTTPS everywhere; CSRF protection; hashed passwords (Argon2/PBKDF2); role-based access control (RBAC); rate-limiting on public tenant registration; Supabase PostgREST locked down so public keys cannot read Django tables. |
| **Data Integrity** | PostgreSQL transactions (`atomic()`) for payment recording and receipt numbering; `DECIMAL(10,2)` for all currency fields (never floating point). |
| **Performance** | Aggregated SQL queries (`annotate`/`Sum`/`Count`) with proper DB indexes; no N+1 queries; lightweight HTML/HTMX payloads (< 50 KB per view). |
| **Timezone & Locale** | All scheduled jobs and date calculations anchored to `Africa/Accra` (UTC+0). |
| **Maintainability** | Clean Django app modularity (`hostels`, `tenants`, `payments`, `notifications`, `accounts`), automated unit & integration tests. |

---

## 6. Out of Scope for MVP (Phase 2 Backlog)
- Automated paid WhatsApp Business API / SMS gateway (e.g., Hubtel / Arkesel / Twilio).
- Online Mobile Money (MoMo) payment gateway checkout (e.g., Paystack / Hubtel) for self-service rent payment.
- Tenant login portal with self-service maintenance tickets.
- Offline IndexedDB payment queue with Background Sync.
- Multi-landlord SaaS tenancy (MVP is dedicated to the Owner's hostels).

---

## 7. Open Decisions Needed Before Development
1. **Hostel Names & Multi-Floor Selection:** Confirm the actual names of the 3 hostels and which one has Ground & First floors.
2. **Deposits Toggle:** Confirm whether your hostels currently collect refundable security deposits / caution fees (if not, `enable_deposits` defaults to `False` and deposit UI stays hidden).
3. **Self-Registration Approval:** Should self-registered tenants become `Active` immediately (matching the Google Form behavior) or land in a `Pending Verification` queue for Owner/Caretaker one-tap approval?
