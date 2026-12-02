# Design Brief
## HostelFlow — Hostel Management & Debtors Tracking PWA

---

## 1. Design Vision & Principles

The app replaces a complex spreadsheet with a **calm, high-contrast, mobile-first operational tool** designed for busy landlords and caretakers working on smartphones—often outdoors, in variable lighting, and on mobile data.

### Core UX Principles
1. **Thumb-First Mobile Ergonomics:** Primary actions (Record Payment, Filter Debtors, Tap WhatsApp) sit within comfortable thumb reach via a fixed bottom navigation bar and a prominent primary CTA.
2. **Instant Financial Scannability:** Every tenant card and dashboard tile communicates money owed (`GH₵`) and payment status at a glance using clear, consistent color tokens and tabular numerals.
3. **Zero Jargon, Zero Clutter:** Built for practical daily use—clear labels (`Paid`, `Partial`, `Not Paid`, `Overdue`), large tap targets (`>= 44x44px`), and progressive disclosure for secondary details (Guardian Contact, ID Number, Notes).
4. **Trustworthy Financial Feedback:** Every recorded payment immediately displays a crisp digital receipt with Receipt No., amount in `GH₵`, and updated remaining balance.

---

## 2. Visual System

### 2.1 Color Palette (Light Mode Default — High Outdoor Legibility)

| Token | Hex | Usage |
| :--- | :--- | :--- |
| **Primary Brand (Deep Teal)** | `#0D9488` | Primary buttons, active nav tab, PWA theme bar, links |
| **Primary Hover / Dark** | `#0F766E` | Button pressed states, headers |
| **Surface Canvas** | `#F8FAFC` | App background (soft slate tint reduces glare) |
| **Card Surface** | `#FFFFFF` | Elevated cards, modals, forms (`1px solid #E2E8F0`) |
| **Text Primary** | `#0F172A` | Headings, tenant names, monetary amounts |
| **Text Secondary** | `#475569` | Room labels, dates, helper text |

### 2.2 Semantic Status Tokens (Direct Upgrade from the Sheet's Color Coding)

| Status / Alert | Background | Text / Border | Meaning |
| :--- | :--- | :--- | :--- |
| **Completed** | `#DCFCE7` | `#166534` | Rent paid in full (`Balance <= GH₵ 0.00`) |
| **Partial** | `#FEF9C3` | `#854D0E` | Some rent paid, balance remaining |
| **Not Paid** | `#FEE2E2` | `#991B1B` | Zero rent paid (`Amount Paid == 0`) |
| **Overdue Badge** | `#DC2626` | `#FFFFFF` | Unpaid balance past `End Date` |
| **Expiring Soon (`<= 14 days`)** | `#FFEDD5` | `#9A3412` | Lease ending within 14 days (renewal alert) |
| **Over Capacity** | `#FCE7F3` | `#9D174D` | Room occupants exceed room capacity |
| **WhatsApp Action** | `#25D366` | `#FFFFFF` | One-tap WhatsApp reminder button |

### 2.3 Typography
- **Font Family:** `Inter` (clean sans-serif with crisp small-screen legibility; falls back to system UI stack for instant offline rendering).
- **Tabular Numbers (`font-variant-numeric: tabular-nums`):** Mandatory on all `GH₵` currency amounts, balances, dates, and percentages so columns align neatly.
- **Currency Format:** Always prefix with `GH₵` and use comma thousands separators with 2 decimals where relevant (e.g., `GH₵ 2,400.00`).

---

## 3. Responsive Layout & Navigation

### Mobile (< 768px — Primary Experience)
- **Top App Bar (56px):** Current screen title + Hostel filter pill (`All Hostels` / specific hostel) + User avatar/menu.
- **Offline Status Strip (Conditional):** Amber slim banner directly below top bar when offline (`Offline — viewing cached data`).
- **Main Content:** Single-column stacked cards with `16px` horizontal padding and generous spacing.
- **Fixed Bottom Navigation (64px + safe-area inset):**
  1. `Dashboard` (Home icon)
  2. `Tenants` (Users icon — badge shows debtor count)
  3. **`+ Pay`** (Elevated center primary button for 1-tap Payment Recording)
  4. `Rooms` (Door/Bed icon)
  5. `More` (Payments ledger, Settings, Exports, Logout)

### Desktop (>= 1024px — Owner Review & Admin Experience)
- **Left Sidebar (240px):** Full navigation + Hostel quick switcher + `+ Record Payment` button.
- **Main Area:** Multi-column KPI grid, full data tables for Tenants & Payments (replacing stacked cards), and side-by-side Expected vs. Collected charts.

---

## 4. Key Screen Wireframe Specifications

### 4.1 Summary Dashboard
- **Top KPI Row (2x2 on mobile, 4-col on desktop):**
  - Total Expected (`GH₵`)
  - Total Collected (`GH₵` + Collection Rate `%` pill)
  - Total Owed (`GH₵` in red/amber + Debtor count)
  - Deposits Held (`GH₵`, shown only when `enable_deposits` is enabled)
- **Attention Needed Strip:** Actionable alert pills (`3 Overdue`, `5 Expiring <= 14d`, `1 Room Over Capacity`) — tapping any pill jumps straight to the filtered list.
- **Per-Hostel Breakdown Cards / Bar Chart:** Side-by-side comparison of Expected vs. Paid across the 3 hostels.

### 4.2 Tenants & Debtors Directory
- **Sticky Search & Filter Bar:** Search input (`Name, Room, Phone...`) + horizontal scrollable filter chips (`All`, `Debtors`, `Overdue`, `Expiring <= 14d`, `Completed`, `Archived`) + Hostel dropdown.
- **Mobile Tenant Card:**
  - **Row 1:** Tenant Full Name (bold) + Status Pill (`Partial` / `Not Paid` / `Completed`) + `OVERDUE` badge if applicable.
  - **Row 2:** `Hostel A • Ground Floor • Room G2` (single-floor hostels omit floor cleanly: `Hostel B • Room 4`) + `12 days left` chip.
  - **Row 3 (Financial Bar):** Slim progress bar (`Paid GH₵ 1,500 / GH₵ 2,400`) + bold `Bal: GH₵ 900.00`.
  - **Row 4 (Quick Actions):** `[ WhatsApp Remind ]` button (only if balance > 0) + `[ Record Payment ]` button.

### 4.3 Record Payment Screen (Optimized for < 15s Entry)
- **Step 1:** Searchable Tenant Selector (auto-preselected if launched from a tenant card). Shows selected tenant's current `Balance: GH₵ 900.00` right below the picker.
- **Step 2:** Segmented Toggle: `Rent` | `Deposit` (toggle hidden if deposits disabled).
- **Step 3:** Large numeric keypad input (`inputmode="decimal"`) for **Amount (`GH₵`)** with a handy **"Pay Full Balance"** quick-fill chip.
- **Step 4:** Payment Method pills (`MoMo`, `Cash`, `Bank`) + optional `Reference / MoMo ID` + collapsible `Date` (defaults to Today).
- **Primary CTA:** Full-width `Confirm Payment — GH₵ 900.00`.

### 4.4 Public Tenant Self-Registration Form
- Clean, distraction-free branded header (Hostel logo/name, no staff navigation).
- Single-column progressive form with clear section dividers:
  1. **Accommodation:** Hostel -> Conditional Floor (slides in smoothly via HTMX only for the 2-floor hostel) -> Room (shows vacancy count).
  2. **Personal Details:** Full Name, Phone (`024 XXX XXXX`), Email (optional, labeled *"For payment receipts & reminders"*).
  3. **Emergency & ID:** Guardian/Emergency Contact, ID Type dropdown + ID Number.
  4. **Stay Duration:** Start Date, End Date.
- Clear notice: *"Room rent is automatically applied based on your selected room."*

---

## 5. Accessibility & PWA Polish
- **WCAG AA Contrast:** All text/badge pairs >= 4.5:1 contrast ratio.
- **Touch Targets:** Minimum `44px x 44px` on all buttons, chips, and nav items.
- **Haptic / Visual Feedback:** Loading spinners on HTMX requests (`hx-indicator`), clear success toasts after saving, and confirmation dialogs before destructive/void actions.
- **iOS & Android Safe Areas:** Respect `env(safe-area-inset-bottom)` on the bottom nav bar for notched phones in standalone PWA mode.
