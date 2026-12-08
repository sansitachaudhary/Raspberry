# Swiggy Campus Pantry Backend Audit Report

**Audit date:** 8 December 2026 (replaces the 6 December 2026 audit)

**Scope:** `backend/` at commit `54a8ee7` on `main`, the CI workflow, and the frontend API
services. Every claim below was checked against the code or a command run on this date.

## A. Executive summary

The backend has moved from a foundation to a working prototype API. On 6 December only five
business routes existed and no test passed. Now:

- **96 API operations** are registered under `/api/v1` (OpenAPI generated from `app.main`).
- **208 tests pass, 1 skipped**, locally and in GitHub Actions CI on PostgreSQL 18.
- The Alembic chain applies cleanly to an empty database and has a **single head** (`c6fcc08b44e3`).
- The full student journey works through the API: register, verify (email OTP or ID card,
  with admin review), scan a pantry QR, browse, order, pay (demo), get a receipt, and pick up
  at the counter.

Every blocker from the previous audit is resolved (section I). What remains is mostly
production hardening: real payment provider, order cancellation and refunds, refresh tokens,
rate limiting, and frontend wiring for registration, verification and notifications.

## B. Architecture

```text
backend/
  app/
    core/       config.py (validated settings), security.py (bcrypt + JWT), deps.py (auth/role/scope guards)
    database/   base.py, connection.py
    models/     27 SQLAlchemy models
    routers/    15 routers: auth, students, universities, admin, notifications, analytics, payments,
                pantries, products, inventory, alerts, suppliers, offers, orders, pantry_staff
    schemas/    Pydantic request/response models
    services/   23 services (verification, OCR, inventory, orders, payments, receipts, pickup, ...)
    workers/    reservation_worker.py (started by the app lifespan when RUN_RESERVATION_WORKER=true)
    main.py
  alembic/versions/   migration chain, single head
  scripts/            seed_demo.py, seed_verification.py, make_test_id_card.py
  tests/              13 test modules
  FRONTEND_INTEGRATION.md   auth/verification/admin contract for the frontend
.github/workflows/backend-tests.yml   CI: PostgreSQL 18 + Tesseract, migrate, pytest
```

- Stack: FastAPI, SQLAlchemy 2, Alembic, PostgreSQL (`psycopg`), pydantic-settings, PyJWT,
  bcrypt, APScheduler, pytesseract + Pillow + rapidfuzz (ID cards), qrcode.
- Settings refuse unsafe combinations at startup (e.g. `EMAIL_DEBUG=true` outside
  `APP_ENV=development|test`). `.env.example` lists every setting.
- `/health` is still static and does not check the database.
- `requirements.txt` pins only APScheduler. No lint or type-check step yet.

## C. Module-wise status

Scoring is unchanged from the previous audit: `COMPLETE` = working, covered by tests, and
exposed through the API; `PARTIALLY COMPLETE` = useful but missing a production piece.

| # | Module | Status | Evidence | Remaining |
|---|---|---|---|---|
| 1 | Authentication and authorization | **COMPLETE** | `deps.py`: current user reloaded from DB, role guards, `require_verified_student`, pantry-scope checks for managers/attendants. | — |
| 2 | Registration and login | **COMPLETE** | `routers/auth.py`; role forced to `student`, hostel/university check, generic login error with timing-safe dummy hash; `test_auth.py`. | — |
| 3 | JWT refresh and logout | **PARTIALLY COMPLETE** | 60-minute access tokens with issuer/audience/expiry checks; frontend keeps them in memory only. | No refresh token, revocation or server logout. |
| 4 | Student management | **COMPLETE** | `GET /students/status`, verification expiry handling, attempts counters. | — |
| 5 | Universities and hostels | **PARTIALLY COMPLETE** | Public `GET /universities` with hostels and search; data loaded by seed scripts. | No admin create/edit API. |
| 6 | Email OTP verification | **COMPLETE** | `email_verification.py`: hashed codes, 10-min expiry, 60 s resend cooldown, account-wide lockout after 5 wrong codes, SMTP with 503 on failure, dev-only `dev_otp`. | — |
| 7 | ID card verification | **COMPLETE** | `id_storage.py` (real image decoding, size/pixel limits, PNG re-encode), `ocr.py`, `id_matching.py` (registry match, fuzzy name, course-end check), `id_verification.py` (row lock, 5 attempts, last attempt goes to a human, photo kept only for review). | — |
| 8 | Admin verification review | **COMPLETE** | `/admin/verifications/*`: pending queue, image (`no-store`), approve/reject with reason; photo deleted after decision; audit + notification. | — |
| 9 | Pantry management | **COMPLETE** | `/admin/pantries` CRUD, hostel/university consistency check. | — |
| 10 | Pantry QR | **COMPLETE** | `POST /pantries/scan`, `qr.png`, `qr/rotate`; student schema omits `qr_token`. | — |
| 11 | Product catalogue | **COMPLETE** | `/admin/products`, `/products/categories`, `/pantries/{id}/products` (sellable stock only). | — |
| 12 | Pantry inventory | **COMPLETE** | `/admin/inventory`: stock-in, adjust, reconcile, batches, movements ledger; managers scoped to assigned pantries. | — |
| 13 | Reservations, adjustments, replenishment | **COMPLETE** | Row-locked reservations; worker releases expired ones; suppliers and replenishment orders with receive. | — |
| 14 | Expiry and low-stock alerts | **COMPLETE** | `alert_service.py` (now in services, importable), `/admin/alerts`, recommendations, write-off-expired. | — |
| 15 | Orders and history | **COMPLETE** | `POST/GET /orders`, `/orders/{id}`; verified students only; pantry must be in the student's university; idempotency key; orders reserve only sellable (non-expired) stock. | Cancellation (see 19). |
| 16 | Pricing and offers | **COMPLETE** | Server-side prices from inventory; promo codes validated by `offer_service`; `/offers/validate`. | Tax fixed at zero by design. |
| 17 | Payment initiation | **PARTIALLY COMPLETE** | `POST /orders/{id}/pay` (demo, behind `DEMO_PAYMENTS_ENABLED`), `POST /payments/` creates a pending payment; one successful payment per order. | No real provider (Razorpay etc.). |
| 18 | Payment webhook | **COMPLETE** | `/payments/webhook`: HMAC signature, event-id idempotency, state checks; `test_webhook_security.py`. | — |
| 19 | Cancellation and refunds | **NOT IMPLEMENTED** | Only automatic reservation expiry. | Student/staff cancel with stock release; refund flow. |
| 20 | Digital receipts | **COMPLETE** | Issued in the payment transaction; `GET /orders/{id}/receipt`; `void_receipt`; portable numbering. | — |
| 21 | Attendant pickup/redemption | **COMPLETE** | `/admin/orders` queue, lookup, ready, pickup; row locks; one-time redemption; pantry assignment checks. | — |
| 22 | Admin management | **COMPLETE** | Pantries, products, inventory, suppliers, offers, bundles, pantry staff assignment. | — |
| 23 | Analytics | **COMPLETE** | 7 `/admin/analytics/*` reports (sales, top products, near-expiry, waste, offers, verifications); refunded/cancelled excluded. | — |
| 24 | Audit logs | **PARTIALLY COMPLETE** | `log_action` used by auth, verification, admin, inventory, pantries, products, offers, suppliers, pickup. | No API to read the audit log; orders/payments not logged. |

## D. API inventory (96 operations)

| Area | Operations | Who |
|---|---|---|
| Auth | `POST /auth/register`, `POST /auth/login`, `GET /auth/me` | public / signed in |
| Universities | `GET /universities` | public |
| Student verification | `GET /students/status`, `POST /students/verify/email/request`, `POST /students/verify/email/confirm`, `POST /students/verify/id-card` | student |
| Supplementary documents | `POST /students/verification/document`, `/students/admin/verification/documents` (list, file, decision) | student / admin. Approval does **not** verify the student. |
| Admin verification | `GET /admin/verifications/pending`, `GET .../{id}/document`, `POST .../{id}/approve`, `POST .../{id}/reject` | admin |
| Notifications | `GET /notifications`, `PATCH /notifications/{id}/read`, `PATCH /notifications/read-all` | signed in |
| Pantries (student) | `GET /pantries`, `POST /pantries/scan`, `GET /pantries/{id}`, `/products`, `/offers`, `/bundles`, `POST /offers/validate`, `GET /products/categories` | verified student |
| Orders (student) | `POST /orders`, `GET /orders`, `GET /orders/{id}`, `POST /orders/{id}/pay`, `GET /orders/{id}/receipt` | verified student |
| Payments | `POST /payments/`, `POST /payments/webhook` | student / provider (signed) |
| Staff counter | `GET /admin/orders`, `GET /admin/orders/{id}`, `POST /admin/orders/lookup`, `/{id}/ready`, `/pickup` | attendant, manager, admin (pantry-scoped) |
| Inventory | 10 operations under `/admin/inventory` | manager (scoped), admin |
| Admin catalogue | `/admin/pantries` (7), `/admin/products` (5), `/admin/offers` (5), `/admin/bundles` (5), `/admin/suppliers` (5), `/admin/replenishment-orders` (5), `/admin/alerts` (3), `/admin/pantry-staff` (3) | admin |
| Analytics | 7 under `/admin/analytics` | admin |
| Misc | `GET /`, `GET /health` | public |

Full request/response examples for auth, verification and admin review are in
`backend/FRONTEND_INTEGRATION.md`; pantries/orders are in `BACKEND2_GUIDE.md`.

## E. Database and migrations

- 27 models, all imported by `app/models/__init__.py` for Alembic metadata.
- Migration chain merged into one head `c6fcc08b44e3`; CI runs `alembic upgrade head` on an
  empty PostgreSQL 18 database on every push.
- New since the last audit: email OTP lockout columns, verification attempts with review
  fields, pantry assignments, payment webhook events, receipt void status, notifications.
- Campus consistency (student ↔ pantry university, hostel ↔ university) is enforced in
  service code, not by composite foreign keys.

## F. Tests

| Run | Result |
|---|---|
| `python -m pytest -q` (local, PostgreSQL 18) | **208 passed, 1 skipped** in 45 s |
| GitHub Actions `backend-tests.yml` | green on `main` |
| Skipped | `test_notifications_analytics.py:539` needs `TEST_POSTGRES_URL` (isolated DB) |

Test modules: `test_auth`, `test_email_verification`, `test_id_verification`,
`test_student_verification_api`, `test_verification_config`, `test_document_storage`,
`test_api`, `test_backend2`, `test_order_service`, `test_pickup_receipts`,
`test_pantry_staff`, `test_webhook_security`, `test_notifications_analytics`.

Tests run inside a rolled-back transaction, except the concurrency test in
`test_order_service.py`, which commits real rows. Run it only against a throwaway database.

## G. Security

### Controls in place

- bcrypt (with SHA-256 prehash) passwords; JWT with fixed algorithm, issuer, audience, expiry.
- User, role and active flag reloaded from the database on every request.
- Shopping requires `verification_status == "verified"`; orders checked against the
  student's university; managers and attendants limited to assigned pantries.
- OTPs stored hashed, compared in constant time, returned in responses only in development.
- ID images: content decoded and re-encoded, size and pixel limits, stored outside the web
  root with generated names, served admin-only with `no-store`, deleted after decision or
  when not needed for review.
- Webhooks: HMAC signature and replay protection. Demo payments off unless explicitly enabled.
- Student pantry responses don't include the QR secret; QR tokens can be rotated.
- Pickup redemption uses row locks so a receipt can be redeemed only once.

### Open items

1. No rate limiting on login, register or OTP request beyond the OTP cooldown and lockout.
2. No refresh tokens or token revocation; a stolen token works until it expires (60 min).
3. Failed payments leave the order pending until the reservation expires; there is no
   cancel endpoint to release stock earlier.
4. `/health` does not check the database.
5. Dependencies are not version-pinned, so builds aren't reproducible.

## H. Frontend integration readiness

- **Wired to the API:** login and `/auth/me` (`authApi.ts`), pantries/catalogue/inventory/admin
  (`backend2Api.ts`), orders and receipts (`ordersApi.ts`), pantry staff (`pantryStaffApi.ts`).
  `VITE_APP_MODE=api` switches these on; the token stays in memory (`session.ts`).
- **Not wired yet:** registration, email OTP, ID card upload, admin verification review,
  notifications, analytics. All backend endpoints for these exist and are documented in
  `FRONTEND_INTEGRATION.md`.
- **Known blocker for ID card upload:** `apiRequest` always sets
  `Content-Type: application/json`; it must skip that header for `FormData` bodies (fix shown
  in `FRONTEND_INTEGRATION.md`).

## I. Previous blockers: status

| 6 Dec blocker | Now |
|---|---|
| Tests could not run without DB credentials | Fixed: local `.env` + CI PostgreSQL service; 208 pass |
| App import blocked (bcrypt missing) | Fixed: app imports, OpenAPI generates 96 operations |
| Frontend never called the API | Mostly fixed: API mode works for login, pantries, orders, staff (see H) |
| Core API modules absent | Fixed: all except cancellation/refunds |
| Orders didn't check student/pantry university | Fixed in `student_order_service.py` |
| Alert module not importable | Fixed: `services/alert_service.py`, `/admin/alerts` |
| Orders ignored expired batches | Fixed: orders reserve sellable stock only |
| `EMAIL_DEBUG=True` default | Fixed: default off, only allowed in development/test |
| Worker not started by the app | Fixed: started in the app lifespan |

## J. Remaining work

| Owner | Task | Priority |
|---|---|---|
| Backend 3 (orders) | Order cancellation (student before payment, staff before pickup) releasing reservations; make the concurrency test use a throwaway DB; end-to-end order test | P1 |
| Frontend | Wire registration, verification (OTP + ID card), admin review, notifications, analytics; `FormData` fix in `apiClient.ts` | P1 |
| Backend 1 (auth) | Rate limiting on login/register/OTP request; optional refresh tokens | P2 |
| Backend 1 (platform) | `/health` DB check; pin `requirements.txt`; optional Docker Compose | P2 |
| Any | Audit-log read API for admins; admin university/hostel CRUD; real payment provider and refunds | P3 |

## K. Completion estimate

Same rule as the previous audit: `COMPLETE = 1`, `PARTIALLY COMPLETE = 0.25`,
`NOT IMPLEMENTED = 0`, divided by 24 modules.

19 complete, 4 partial (3, 5, 17, 24), 1 not implemented (19):
`(19 + 4 × 0.25) / 24 = 20 / 24` = **83.3%** (was 11.5% on 6 December).

This measures the backend as a working prototype. Production readiness additionally needs the
open security items in G and a real payment provider.

## L. Recommendation

The backend is ready for frontend integration in API mode. Next, in order: the frontend wires
the remaining auth/verification/notification screens using `FRONTEND_INTEGRATION.md`;
Backend 3 adds order cancellation; then add rate limiting and the `/health` DB check before
any public deployment.

### Commands run for this audit (from `backend/`)

```powershell
python -m pytest -q -p no:cacheprovider -rs
alembic heads
python -c "from app.main import app; print(len(app.openapi()['paths']))"
```
