# App-Flow Map
## Hostel Management & Debtors Tracking Web App (PWA)

This document maps all screens, navigation paths, user journeys, and automated system flows across **Owner**, **Caretaker**, and **Tenant** roles.

---

## 1. High-Level Navigation & Information Architecture

```mermaid
flowchart TD
    Root["App Entry (/)"] --> AuthCheck{"Authenticated?"}
    AuthCheck -- "No" --> Login["Login Screen (/login/)"]
    AuthCheck -- "Yes" --> RoleCheck{"User Role"}

    PublicQR["Public Link / QR (/register/)"] --> TenantReg["Tenant Self-Registration"]

    RoleCheck -- "Owner" --> Dashboard["Dashboard (/dashboard/)"]
    RoleCheck -- "Caretaker" --> QuickHome["Caretaker Home (/dashboard/)\nScoped Summary + Quick Record Payment"]

    Dashboard --> Tenants["Tenants & Debtors (/tenants/)"]
    Dashboard --> Payments["Payments Ledger (/payments/)"]
    Dashboard --> Rooms["Rooms & Occupancy (/rooms/)"]
    Dashboard --> Settings["Settings & Hostels (/settings/)\nOwner Only"]

    Tenants --> TenantDetail["Tenant Detail (/tenants/id/)\nBalance, History, Deposits, WhatsApp"]
    TenantDetail --> RecordPayModal["Record Payment (/payments/new/)"]
    Payments --> RecordPayModal
    RecordPayModal --> ReceiptView["Receipt View (/payments/id/receipt/)"]
    Rooms --> RoomDetail["Room Detail (/rooms/id/)\nOccupants + Capacity"]
    Settings --> HostelCfg["Hostels & Floors Config"]
    Settings --> StaffMgmt["Caretaker Accounts"]
    Settings --> Exports["CSV / Excel Exports"]
```

---

## 2. Core User Journey Flows

### 2.1 Tenant Self-Registration Flow (Public, Conditional Floor Logic)

```mermaid
flowchart TD
    Start["Tenant scans QR or opens /register/"] --> SelectHostel["Select Hostel"]
    SelectHostel --> CheckFloor{"Hostel has multiple floors?"}

    CheckFloor -- "Yes (e.g., 2-floor hostel)" --> ShowFloor["HTMX renders Floor dropdown\n(Ground / First)"]
    ShowFloor --> SelectFloor["Tenant selects Floor"]
    SelectFloor --> LoadRoomsFloor["HTMX loads rooms for Hostel + Floor"]

    CheckFloor -- "No (single-level hostels)" --> LoadRoomsDirect["HTMX skips Floor & loads\nrooms for Hostel directly"]

    LoadRoomsFloor --> FillDetails["Enter Full Name, Ghana Phone,\nGuardian Contact, ID Type & No.,\nStart & End Date, Optional Email"]
    LoadRoomsDirect --> FillDetails

    FillDetails --> Submit["Submit Registration"]
    Submit --> DupCheck{"Duplicate active tenant\nin same Hostel + Room?"}

    DupCheck -- "Yes" --> DupWarn["Show friendly duplicate notice\n+ Email alert to Owner"]
    DupCheck -- "No" --> CreateTenancy["Create Tenancy\nAuto-fill amount_due from Room rent\n(Tenant cannot edit price)"]

    CreateTenancy --> Notify["Send Confirmation Email to Tenant\n+ New Registration Alert to Owner"]
    Notify --> Success["Show Confirmation Screen\nwith Room & Rent Summary"]
```

---

### 2.2 Staff Payment Recording Flow (Mobile-First, Zero Name-Matching Errors)

```mermaid
sequenceDiagram
    actor Staff as Owner / Caretaker (PWA)
    participant UI as Django + HTMX View
    participant DB as Supabase PostgreSQL
    participant Mail as Email Service

    Staff->>UI: Tap "+ Record Payment" (FAB / Bottom Nav)
    UI-->>Staff: Open Payment Form (online check)
    Staff->>UI: Search tenant by Name, Room, or Hostel
    UI->>DB: Query active tenancies with current balance
    DB-->>UI: Matching tenant cards (Name, Hostel, Room, Balance GH₵)
    Staff->>UI: Select Tenant, Type (Rent/Deposit), Amount, Method (MoMo/Cash/Bank)
    Staff->>UI: Tap "Confirm Payment"
    UI->>DB: BEGIN TRANSACTION + SELECT tenancy FOR UPDATE
    DB->>DB: Generate sequential Receipt No. (RCP-YYYY-XXXXXX)
    DB->>DB: Insert Payment (received_by = current_user)
    DB-->>UI: COMMIT + Updated Balance & Status
    UI-->>Staff: Display Shareable/Printable Receipt Screen
    UI->>Mail: On-commit: Email receipt + remaining balance to Tenant (if email exists)
```

---

### 2.3 Debtor Follow-Up & One-Tap WhatsApp Reminder Flow

```mermaid
flowchart LR
    Open["Open Tenants Directory"] --> Filter["Tap 'Debtors' or 'Overdue' chip"]
    Filter --> List["View sorted list\n(Highest balance or Overdue first)"]
    List --> Action{"Choose Action"}
    Action -- "WhatsApp" --> WA["Tap WhatsApp icon\nOpens wa.me/233... with\npre-filled GH₵ balance message"]
    Action -- "Record Payment" --> Pay["Tap 'Pay' button\nOpens pre-selected Payment Form"]
    Action -- "Inspect" --> Detail["Tap Tenant card\nView full payment history & Guardian contact"]
```

---

### 2.4 Security Deposit Lifecycle (When Deposits Are Enabled)

```mermaid
flowchart TD
    PayDep["Staff records Deposit payment\n(kept separate from Rent balance)"] --> Held["Added to Tenant 'Deposit Held'\n& Hostel 'Deposits Held' KPI"]
    Held --> MoveOut["Tenant moves out"]
    MoveOut --> Settle["Owner opens 'Settle Deposit' modal"]
    Settle --> Split["Enter Refunded Amount (GH₵)\nand/or Retained for Damages (GH₵) + Note"]
    Split --> Ledger["Record DepositTransaction(s)\nDeposit Held becomes GH₵ 0.00"]
```

---

### 2.5 Monday 8:00 AM (`Africa/Accra`) Automated Maintenance Flow

```mermaid
flowchart TD
    Cron["Cron Trigger\nEvery Monday 08:00 Africa/Accra"] --> Idemp{"Already ran for\nthis ISO week?"}
    Idemp -- "Yes" --> Exit["Exit safely (No duplicates)"]
    Idemp -- "No" --> Step1["1. Query Active Debtors with Email"]
    Step1 --> SendDebtors["Send Personalized Reminder Emails\n(Hostel, Room, Balance GH₵, End Date)"]
    SendDebtors --> Step2["2. Query Completed Tenancies\nwhere end_date < today - 30 days"]
    Step2 --> Archive["Set status = ARCHIVED\nFree up Room Capacity"]
    Archive --> Step3["3. Compile Owner Weekly Digest\n(Debtors, Overdue, Expiring <= 14d,\nOver-Capacity Rooms, Archived Count)"]
    Step3 --> SendOwner["Email Digest to Owner(s)"]
    SendOwner --> LogRun["Record ScheduledJobRun = SUCCESS"]
```

---

### 2.6 PWA Offline & Installability Flow

```mermaid
flowchart TD
    Visit["User opens app on Android / iOS"] --> InstallPrompt{"Installed as PWA?"}
    InstallPrompt -- "No" --> Banner["Show subtle 'Install App' banner\n(Add to Home Screen)"]
    InstallPrompt -- "Yes" --> Standalone["Launch full-screen standalone app"]

    Standalone --> NetCheck{"Network Available?"}
    NetCheck -- "Yes" --> Live["Fetch fresh data from Django\n& update Service Worker cache"]
    NetCheck -- "No" --> ReqType{"Action Type"}
    ReqType -- "View Dashboard / Debtors / Rooms" --> Cached["Serve last cached snapshot\n+ Top banner: 'Offline — showing cached data'"]
    ReqType -- "Submit Payment / Edit" --> Block["Show toast: 'Internet required to record payment'\nPreserve form inputs until back online"]
```

---

## 3. Screen Inventory

| Route | Screen Name | Roles | Primary Purpose |
| :--- | :--- | :--- | :--- |
| `/login/` | Staff Login | Public | Authenticate Owner or Caretaker |
| `/register/` | Tenant Self-Registration | Public | Frictionless tenant onboarding with conditional Floor selector |
| `/dashboard/` | Summary Dashboard | Owner, Caretaker | Per-hostel KPIs, Expected vs. Paid chart, Overdue & Expiring alerts |
| `/tenants/` | Tenants & Debtors Directory | Owner, Caretaker | Unified searchable/filterable list with WhatsApp quick-remind |
| `/tenants/<id>/` | Tenant Profile & Ledger | Owner, Caretaker | Full details, rent progress bar, payments history, deposit settlement |
| `/payments/` | Payments Ledger | Owner, Caretaker | Chronological filterable list of all Rent & Deposit payments |
| `/payments/new/` | Record Payment | Owner, Caretaker | Mobile-optimized payment capture form |
| `/payments/<id>/receipt/` | Payment Receipt | Owner, Caretaker | Printable / WhatsApp-shareable receipt card |
| `/rooms/` | Rooms & Occupancy | Owner, Caretaker | Grouped by Hostel & Floor; shows capacity, vacancies, and rent rate |
| `/settings/` | Hostel & System Settings | Owner Only | Manage hostels, floors, rooms, caretakers, deposit toggle, registration QR |
| `/exports/` | Data Exports | Owner Only | Download CSV / Excel snapshots of Tenants, Debtors, Payments |
| `/offline/` | Offline Fallback | All | Friendly offline notice with links to cached views |
