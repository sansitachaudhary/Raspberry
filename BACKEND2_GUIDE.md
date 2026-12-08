# Backend 2: Pantries, Catalogue, Inventory & Offers, step by step

Everything in the `backend/` folder next to this guide uses the same paths as your repo's
`backend/` folder. Do the steps in order and commit after each one, so every commit works.

> **Applying this to the Raspberry repo:** use the `raspberry-changes/` folder, not `backend/`.
> It was built and tested against the repo at commit `c2db9f3`, and `raspberry-changes/CHANGES.md` lists every file.
> The repo already has migration `e6a79529089c`, which adds the pantry and offer columns, so the
> `b7e2d41c9a05` migration described in Step 1 is **not** used there. `c3f1a9d2b6e8` adds the 4 check constraints instead.

Tested on the Raspberry repo with PostgreSQL 16 and Python 3.11:
- All migrations run from scratch, and the new one also runs down and back up.
- The full suite passes: 48 tests, your teammates' 35 plus 13 for Backend 2.
- The reservation worker starts with the app and stops on shutdown.

---

## Step 0: Create a branch

```bash
git checkout -b backend2-pantries-inventory
cd backend
```

## Step 1: Database changes (models + migration)

**Why:** students type a pantry code like `GBU-VIV-01` when the camera doesn't work. The
`pantries` table only had `qr_token`, so there was nothing to type. Offers also had no promo code
(`HOSTEL15`), minimum order or "up to ₹40" cap, and the frontend needs all three.

Copy these files:

| File | Change |
| --- | --- |
| `app/models/pantry.py` | adds `code` (unique, upper-case). If no code is given, one like `PANTRY-3F9A1C` is generated, so your teammates' existing code and tests keep working |
| `app/models/offer.py` | adds `code`, `min_order_amount`, `max_discount_amount` |
| `alembic/versions/b7e2d41c9a05_pantry_codes_and_promo_codes.py` | the migration. Existing pantries get the code `PANTRY-<id>` |

```bash
alembic heads          # must show ONE head. If a teammate also added a migration, see the note below
alembic upgrade head
```

> **Two heads?** If someone else's migration also says `down_revision = "36d688c9613f"`, edit
> `down_revision` in `b7e2d41c9a05_...py` to point at their revision id instead, then run `alembic upgrade head`.

## Step 2: Settings, shared helpers, dependency

- `app/core/config.py`: adds `PANTRY_TIMEZONE` (Asia/Kolkata), `PANTRY_QR_PREFIX`, `NEAR_EXPIRY_DAYS`, `DISCREPANCY_LOOKBACK_DAYS`. All have defaults, so `.env` needs no changes.
- `app/core/listing.py` (new): the `{items, total, page, page_size}` envelope, `?page=&page_size=`, and safe search (a `%` typed by a user is matched literally).
- `requirements.txt`: adds `qrcode[pil]`

```bash
pip install -r requirements.txt
```

## Step 3: Schemas

New: `schemas/catalogue.py`, `schemas/inventory_ops.py`, `schemas/alerts.py`
Replaced (your versions, extended): `schemas/pantry.py`, `schemas/offer.py`, `schemas/product_bundle.py`, `schemas/replenishment_order.py`

Things to know:
- Students get `PantryResponse`, which has **no `qr_token`**, so nobody can fake a QR from the API. Admins get `PantryAdminResponse`, which includes the token and the exact QR text.
- Offer and bundle dates must include a timezone (`2026-12-10T00:00:00+05:30` or `...Z`). A date without one is rejected with 422, instead of crashing later.
- Expiry dates are plain dates (`"2026-12-30"`). Stock counts as expired at the end of that day, India time.

## Step 4: Services (the business rules)

| File | What it does |
| --- | --- |
| `services/pantry_service.py` | QR token and PNG generation, scan lookup (QR text, raw token or typed code), opening hours that run past midnight (07:00–02:30), campus access rules |
| `services/inventory_service.py` | batches, FEFO (first-expiry-first-out), stock-in, adjustments, reconciliation, expired write-off, and one query that works out **sellable = available − expired** |
| `services/alert_service.py` | low stock, out of stock, near expiry, expired, count discrepancies, replenishment suggestions, in-app notifications |
| `services/offer_service.py` | which offers are live, discount maths, promo validation using **server prices**, bundle availability (FR-61) |
| `services/replenishment_service.py` | supplier-order status workflow and receiving deliveries into stock |

How the stock numbers fit together (also at the top of `inventory_service.py`):

```
available  = on the shelf, not held by any order
reserved   = held for pending/paid orders (still physically there)
batches    = where the units came from + expiry; sum(batches) = available + reserved
sellable   = available − units in expired batches   ← what students can buy
```

Every quantity change writes an `inventory_transactions` row (the stock ledger) and an audit log.
Every write locks the inventory row (`SELECT … FOR UPDATE`), the same way the order service does.

## Step 5: Routers + main.py

Copy `routers/pantries.py`, `products.py`, `inventory.py`, `alerts.py`, `suppliers.py`, `offers.py` and the new `app/main.py`.

```bash
uvicorn app.main:app --reload
```

Open http://localhost:8000/docs, log in through `/auth/login`, click **Authorize**, and try the endpoints below.
To create the first admin, set `role = 'admin'` on a user in the database: registration only ever creates students.

### Student endpoints (verified students, own campus only)

| Method | Path | Notes |
| --- | --- | --- |
| GET | `/pantries` | `{items:[…]}`, the active pantries on the student's campus |
| POST | `/pantries/scan` | `{code}`: QR text or a typed code. **404** unknown, **403** other campus, **409** pantry inactive |
| GET | `/pantries/{id}` | one pantry, with `is_open_now` |
| GET | `/pantries/{id}/products` | `?search=&category=&in_stock_only=&page=&page_size=`. In-stock items come first |
| GET | `/products/categories` | category filter chips |
| GET | `/pantries/{id}/offers` | live offers for that pantry |
| GET | `/pantries/{id}/bundles` | bundles with `available_quantity`, worked out from live stock |
| POST | `/offers/validate` | `{code, pantry_id, items}` → `{valid, reason, subtotal, discount_amount, …}` |

### Admin / pantry-manager endpoints

| Area | Endpoints |
| --- | --- |
| Pantries | `GET/POST /admin/pantries`, `GET/PATCH/DELETE /admin/pantries/{id}`, `GET /admin/pantries/{id}/qr.png`, `POST /admin/pantries/{id}/qr/rotate` |
| Products | `GET/POST /admin/products`, `GET/PATCH/DELETE /admin/products/{id}` (DELETE = deactivate, never a hard delete) |
| Inventory | `GET/POST /admin/inventory` (`?pantry_id=&search=&status=low_stock\|out_of_stock\|near_expiry\|expired\|in_stock`), `GET/PATCH /admin/inventory/{id}`, `POST …/stock-in`, `POST …/adjust`, `POST …/reconcile`, `POST …/write-off-expired`, `GET …/batches`, `GET …/movements` |
| Alerts | `GET /admin/alerts`, `POST /admin/alerts/notify`, `GET /admin/replenishment/recommendations` |
| Suppliers | `GET/POST /admin/suppliers`, `GET/PATCH/DELETE /admin/suppliers/{id}` |
| Restocking | `GET/POST /admin/replenishment-orders`, `GET/PATCH /admin/replenishment-orders/{id}`, `POST …/{id}/receive` |
| Offers | `GET/POST /admin/offers`, `GET/PATCH/DELETE /admin/offers/{id}` |
| Bundles | `GET/POST /admin/bundles`, `GET/PATCH/DELETE /admin/bundles/{id}` |

Who can do what:

| Role | Access |
| --- | --- |
| `admin` | everything, at every pantry. The only role that can create/deactivate pantries, rotate QR codes, change the shared product catalogue, bundles and supplier directory, create campus-wide offers, assign pantry managers, and run `POST /admin/alerts/notify` |
| `pantry_manager` | only at **assigned** pantries: edit the pantry, its inventory (add products, prices, stock), alerts and restock suggestions, offers for that pantry, restock orders, the order queue and pickup, and assign attendants there. Can read (not change) the catalogue, bundles, suppliers and campus-wide offers |
| `attendant` | only at **assigned** pantries: list/view inventory, stock-in, adjust, reconcile, write off expired, batches, movements, `GET /admin/alerts`, the order queue and pickup. Cannot add products to a pantry, change prices/reorder levels, or touch suppliers, offers and bundles |

Scoping goes through `pantry_service.managed_pantry_ids(db, user)`: `None` for admins (every pantry), otherwise the pantries in `pantry_assignments` for that user. An unassigned manager or attendant sees nothing and gets a 403 everywhere (deny by default). Assign staff at `/admin/pantry-staff` (admins: anyone; managers: attendants at their own pantries). Tests: `tests/test_pantry_staff.py` tries every staff route as a manager from another pantry.

Restock workflow: `requested → approved → ordered → (receive) → partially_received → received`, and `cancelled` is possible at any open step.
Each delivery line becomes a new batch with its own expiry date.

## Step 6: Tests

Copy `tests/test_backend2.py`, then:

```bash
pytest tests/ -v
```

There are 13 tests, covering scanning, stock-in, expired stock, adjustments, reconciliation, alerts, bundles, promos and attendant scoping. They use the same rolled-back-transaction pattern as `test_order_service.py`, so they leave nothing in your database.

---

## Hand-offs to tell your teammates

**Orders/payments teammate.** The order service still reserves stock without knowing about expiry. Three small additions:
1. Before reserving, check `inventory_service.sellable_quantity(db, inventory)` instead of `available_quantity`, so expired units can't be sold.
2. When an order is **collected** (or paid, whichever you count as the sale), call
   `inventory_service.consume_fefo(db, inventory_id, qty, skip_expired=True)` and write a `"sale"`
   transaction with a negative quantity. Replenishment suggestions are based on these sale rows.
3. For promo codes, call `offer_service.compute_discount(offer, subtotal, line_totals)` at order time.
   `/offers/validate` is only a cart preview. For bundles, `offer_service.bundle_available_quantity(db, bundle_id, pantry)`.

4. **Staff assignment (task 8): done.** `pantry_assignments` links pantry managers and attendants to pantries,
   managed at `/admin/pantry-staff`, and `managed_pantry_ids` in `pantry_service.py` reads it, so every staff
   route scopes itself (see "Who can do what"). Tests: `tests/test_pantry_staff.py`.

5. **Order cancel / refund (Person 2):** when an order is cancelled or refunded, call
   `receipt_service.void_receipt(db, order_id)` in the same transaction (with the order row locked). Pickup then
   refuses the receipt and the student no longer gets its QR. It raises `ReceiptAlreadyCollected` if the goods
   were already handed over, and does nothing if the order was never paid or was voided before.

**Frontend teammate.**
- The pantry QR contains `SCP-PANTRY:<token>`. Make sure `src/utils/qrPayload.ts` sends the scanned text as-is to `POST /pantries/scan` (or change `PANTRY_QR_PREFIX`).
- `PATCH /admin/inventory/{id}` changes only `selling_price` / `reorder_level`. Quantity changes go through `stock-in`, `adjust` (needs a reason) or `reconcile`, so every change shows up in the ledger.
- `qr.png` needs the auth header, so fetch it as a blob instead of using a plain `<img src>`.
- Field names follow the backend (`available_qty`, `expiry_date`, `purchasable`, `reorder_threshold` on catalogue items, as in BACKEND_INTEGRATION.md).

## Person 2 task status

| # | Task | Status |
| --- | --- | --- |
| 1 | Pantry CRUD + QR/code scanning | Done |
| 2 | Catalogue APIs, categories, search, pagination | Done |
| 3 | Pantry-specific inventory listing/updates | Done (attendants scoped to their assigned pantries via `pantry_assignments`) |
| 4 | Stock adjustment + transaction history | Done (`adjust`, `reconcile`, `movements`) |
| 5 | Replenishment and stock receiving | Done (suppliers, restock orders, `receive`, recommendations) |
| 6 | Batch-based expiry checking | Done (FEFO, `sellable` excludes expired, `write-off-expired`) |
| 7 | Low-stock/expiry alerts incl. missing imports | Done: moved to `app/services/alert_service.py`; misplaced copies removed from `app/models/` |
| 8 | Reservation expiry worker in the app lifecycle | Done: starts/stops with the app via FastAPI `lifespan`; `RUN_RESERVATION_WORKER=false` turns it off |
| 9 | Pantry, catalogue, inventory tests | Done (13 tests) |

"No selling of expired batches" needs both sides: the catalogue already shows expired-only stock as not purchasable, and the order service has to use `sellable_quantity` (hand-off 1 above).

## Not done yet (good next steps)

- **Scheduled alerts:** call `POST /admin/alerts/notify` from a cron job. It's safe to repeat, because it skips alerts that already have an unread notification.

## Running the frontend against this backend (API mode)

The frontend has two modes. `mock` (the default) uses the demo data in the browser, as before. `api` uses this backend for sign-in, pantries, QR scanning, the catalogue, inventory, offers, orders, receipts and pickup.

1. Start the backend:

   ```bash
   cd backend
   alembic upgrade head
   python scripts/seed_demo.py      # once: loads the frontend's demo pantries, products, stock and offers
   uvicorn app.main:app --reload --port 8000
   ```

   `CORS_ORIGINS` in `backend/.env` must include the frontend's address, for example `http://localhost:5173`.
   Set `DEMO_PAYMENTS_ENABLED=true` there too (it is in `.env.example`): checkout then settles payments without a gateway. Leave it off on any real server.

2. Create `frontend/.env.local` (git ignores it) and start the frontend:

   ```
   VITE_APP_MODE=api
   VITE_API_BASE_URL=http://localhost:8000/api/v1
   ```

   ```bash
   cd frontend
   npm run dev
   ```

3. Sign in with a seeded account. All of them use the password `password123` (local demo only):

   | Account | Role |
   | --- | --- |
   | arjun.sharma@gbu.ac.in | student, verified (can shop) |
   | ananya.verma@gbu.ac.in | student, pending verification |
   | rohan.mehta@gbu.ac.in | student, rejected |
   | kavya.ops@campuspantry.demo | admin |
   | ramesh.pantry@campuspantry.demo | attendant |

### What is connected

| Screen | Backend calls |
| --- | --- |
| Sign-in (all three tabs) | `POST /auth/login`, `GET /auth/me` |
| Startup (university list) | `GET /universities` |
| Student home, pantry list | `GET /pantries` |
| QR scan and manual code | `POST /pantries/scan` (accepts `SCP-PANTRY:<token>`, a bare code, or the old `SCP:PANTRY:<code>`) |
| Explore pantry | `GET /pantries/{id}/products`, `GET /pantries/{id}/offers` |
| Admin overview, pantries, products, inventory, offers | `/admin/pantries`, `/admin/products`, `/admin/inventory`, `/admin/offers`, `/admin/alerts` |
| Admin "Available" edit | `POST /admin/inventory/{id}/reconcile` (logged as a stock count) |
| Admin "Restock +20" | `POST /admin/inventory/{id}/stock-in` (new batch, expires in 90 days) |
| Admin "Fresh Batch" | `write-off-expired`, then `stock-in` |
| Checkout | `POST /orders` (with an `Idempotency-Key`, so a retry never creates a second order), then `POST /orders/{id}/pay` (demo payment) |
| Order history, receipt | `GET /orders`, `GET /orders/{id}/receipt` (only the student who ordered gets the pickup QR, and only until it is used) |
| Admin orders, attendant queue | `GET /admin/orders`, `POST /admin/orders/{id}/ready` |
| Pickup counter (admin "Pickup", attendant "Verify & Handover") | `POST /admin/orders/lookup`, then `POST /admin/orders/pickup` |
| Admin pantries: Pantry staff box | `GET /admin/pantry-staff`, `PUT` / `DELETE /admin/pantry-staff/{user_id}/pantries/{pantry_id}` |

The code is in `frontend/src/services/api/` (`backend2Api.ts` and `ordersApi.ts` map server data to the frontend's existing types, so pages barely changed), `frontend/src/services/apiClient.ts` and the API branches in `frontend/src/store/useAppStore.ts`.

### Known limits in API mode

- **Payments are simulated.** `POST /orders/{id}/pay` only works with `DEMO_PAYMENTS_ENABLED=true`; there is no real gateway, cancel or refund flow yet.
- **The counter scans the receipt QR** (`SCP-RECEIPT:<token>`), not the receipt number, so a receipt number read aloud can't be used to collect someone else's order.
- **Analytics** still use the in-browser demo data.
- **Student registration and ID verification** are not wired: use the seeded accounts (Person 1's APIs).
- **Pantry managers and attendants see only the pantries they are assigned to.** Assign them on the admin Pantries page (each pantry card has a Pantry staff box). The seed assigns the demo attendant (and the demo manager `meera.manager@campuspantry.demo`, if `seed_verification.py` created it) to Vivekananda Hostel Pantry; run `python scripts/seed_demo.py` again on an older database to add those assignments.
- **Managers get a 403 when they try to change shared records** (products, bundles, suppliers, campus-wide offers). The admin screens still show those buttons to managers.
- **Reloading the page signs you out.** The token is kept in memory only, on purpose, not in local storage.
- **Expiry dates are per batch,** so the admin inventory expiry field is read-only. New stock gets its date from Restock or Fresh Batch.
- **An offer's discount type** can't be changed after it is created (the update API ignores it).
- **Deleting** a pantry, product or offer deactivates it, as the API does.
- The "Product bundles" section still treats bundles as products in the "Student bundles" category. The component-based bundle API (`/admin/bundles`) is not used yet.
