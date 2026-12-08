"""
Pantry staff assignments, and the pantry boundary they create.

Pantry managers and attendants see and run only the pantries they are assigned to.
These tests check assignments themselves, then try every staff route as a manager
from another pantry: nothing of the first pantry may be visible or changeable.

Needs the Postgres database from .env. Every test runs inside a transaction
that is rolled back, so nothing is left behind.

Run:  cd backend && pytest tests/test_pantry_staff.py -v
"""
from datetime import datetime, timedelta, timezone

import test_pickup_receipts as pickup
from sqlalchemy import func, select
from test_pickup_receipts import API, _paid_order, _ready_order, _receipt, _user, api_as

from app.models.audit_log import AuditLog
from app.models.offer import Offer
from app.models.pantry_assignment import PantryAssignment
from app.models.supplier import Supplier
from app.services import receipt_service

# Same fixtures as the pickup tests: a university with two pantries ("Hostel Pantry" with stock,
# "Library Pantry" without), staff, students and stock. shop.manager is assigned to both pantries.
db = pickup.db
shop = pickup.shop

STAFF = f"{API}/admin/pantry-staff"


def _assign(client, user, pantry):
    return client.put(f"{STAFF}/{user.user_id}/pantries/{pantry.pantry_id}")


def _unassign(client, user, pantry):
    return client.delete(f"{STAFF}/{user.user_id}/pantries/{pantry.pantry_id}")


def _assignment_count(db, user):
    return db.scalar(select(func.count()).select_from(PantryAssignment)
                     .where(PantryAssignment.user_id == user.user_id))


def _manager_of(db, shop, name, *pantries):
    manager = _user(db, shop.uid, name, "pantry_manager")
    db.add_all([PantryAssignment(user_id=manager.user_id, pantry_id=p.pantry_id) for p in pantries])
    db.flush()
    return manager


def _offer_body(**extra):
    now = datetime.now(timezone.utc)
    return {"name": "Exam week deal", "discount_type": "percentage", "discount_value": "10",
            "start_at": (now - timedelta(days=1)).isoformat(),
            "end_at": (now + timedelta(days=7)).isoformat(), **extra}


# ---------- Managing assignments ----------

def test_admin_assigns_an_attendant_and_sees_it_in_the_list(db, shop):
    with api_as(db, shop.admin) as client:
        res = _assign(client, shop.attendant, shop.pantry)
        assert res.status_code == 200
        body = res.json()
        assert body["user_id"] == shop.attendant.user_id and body["role"] == "attendant"
        assert [p["pantry_id"] for p in body["pantries"]] == [shop.pantry.pantry_id]

        listed = client.get(STAFF).json()
        mine = next(a for a in listed if a["user_id"] == shop.attendant.user_id)
        assert mine["pantries"][0]["name"] == "Hostel Pantry"
        assert any(a["user_id"] == shop.manager.user_id and a["role"] == "pantry_manager" for a in listed)

    audit = db.scalars(select(AuditLog).where(
        AuditLog.action == "pantry_staff_assigned", AuditLog.entity_id == shop.pantry.pantry_id)).all()
    assert len(audit) == 1 and audit[0].user_id == shop.admin.user_id


def test_assigning_twice_changes_nothing(db, shop):
    with api_as(db, shop.admin) as client:
        assert _assign(client, shop.attendant, shop.pantry).status_code == 200
        assert _assign(client, shop.attendant, shop.pantry).status_code == 200
    assert _assignment_count(db, shop.attendant) == 1


def test_an_attendant_can_work_at_several_pantries(db, shop):
    with api_as(db, shop.admin) as client:
        _assign(client, shop.attendant, shop.pantry)
        res = _assign(client, shop.attendant, shop.library)
    assert sorted(p["name"] for p in res.json()["pantries"]) == ["Hostel Pantry", "Library Pantry"]


def test_admin_assigns_pantry_managers(db, shop):
    newcomer = _user(db, shop.uid, "Nina Manager", "pantry_manager")
    with api_as(db, shop.admin) as client:
        res = _assign(client, newcomer, shop.library)
    assert res.status_code == 200 and res.json()["role"] == "pantry_manager"
    assert _assignment_count(db, newcomer) == 1


def test_only_managers_and_attendants_can_be_assigned(db, shop):
    with api_as(db, shop.admin) as client:
        for user in (shop.student_user, shop.admin):
            res = _assign(client, user, shop.pantry)
            assert res.status_code == 400
            assert "Only pantry managers and attendants" in res.json()["detail"]
        assert client.put(f"{STAFF}/999999999/pantries/{shop.pantry.pantry_id}").status_code == 404
        assert client.put(f"{STAFF}/{shop.attendant.user_id}/pantries/999999999").status_code == 404
    assert _assignment_count(db, shop.attendant) == 0


def test_manager_assigns_attendants_at_their_own_pantry_only(db, shop):
    hostel_manager = _manager_of(db, shop, "Hari Manager", shop.pantry)
    with api_as(db, hostel_manager) as client:
        assert _assign(client, shop.attendant, shop.pantry).status_code == 200
        refused = _assign(client, shop.attendant, shop.library)
        assert refused.status_code == 403
        assert _unassign(client, shop.attendant, shop.library).status_code == 403
    assert _assignment_count(db, shop.attendant) == 1


def test_manager_cannot_assign_managers_or_widen_their_own_access(db, shop):
    hostel_manager = _manager_of(db, shop, "Hari Manager", shop.pantry)
    other = _user(db, shop.uid, "Olga Manager", "pantry_manager")
    with api_as(db, hostel_manager) as client:
        assert _assign(client, other, shop.pantry).status_code == 403
        assert _assign(client, hostel_manager, shop.library).status_code == 403   # can't give themselves more
        assert _unassign(client, hostel_manager, shop.pantry).status_code == 403
    assert _assignment_count(db, other) == 0
    assert _assignment_count(db, hostel_manager) == 1


def test_manager_sees_attendants_only_with_their_own_pantries(db, shop):
    hostel_manager = _manager_of(db, shop, "Hari Manager", shop.pantry)
    with api_as(db, shop.admin) as client:
        _assign(client, shop.attendant, shop.pantry)
        _assign(client, shop.attendant, shop.library)
    with api_as(db, hostel_manager) as client:
        listed = client.get(STAFF).json()
    assert {a["role"] for a in listed} == {"attendant"}
    mine = next(a for a in listed if a["user_id"] == shop.attendant.user_id)
    assert [p["name"] for p in mine["pantries"]] == ["Hostel Pantry"]   # the Library assignment isn't shown


def test_attendants_and_students_cannot_manage_assignments(db, shop):
    for user in (shop.attendant, shop.student_user):
        with api_as(db, user) as client:
            assert client.get(STAFF).status_code == 403
            assert _assign(client, shop.attendant, shop.pantry).status_code == 403
            assert _unassign(client, shop.attendant, shop.pantry).status_code == 403
    assert _assignment_count(db, shop.attendant) == 0


def test_unassigning_removes_the_assignment_and_is_logged(db, shop):
    with api_as(db, shop.admin) as client:
        _assign(client, shop.attendant, shop.pantry)
        res = _unassign(client, shop.attendant, shop.pantry)
        assert res.status_code == 200
        assert res.json()["pantries"] == []
        assert _unassign(client, shop.attendant, shop.pantry).status_code == 200   # already gone: no error
    assert _assignment_count(db, shop.attendant) == 0
    assert db.scalar(select(func.count()).select_from(AuditLog).where(
        AuditLog.action == "pantry_staff_unassigned", AuditLog.entity_id == shop.pantry.pantry_id)) == 1


# ---------- Attendants at their pantry ----------

def test_assigned_attendant_runs_the_counter_at_their_pantry(db, shop):
    order = _paid_order(db, shop)
    code = receipt_service.qr_payload(_receipt(db, order.order_id))
    with api_as(db, shop.admin) as client:
        _assign(client, shop.attendant, shop.pantry)

    with api_as(db, shop.attendant) as client:
        queue = client.get(f"{API}/admin/orders").json()
        assert [o["order_id"] for o in queue["items"]] == [order.order_id]
        stock = client.get(f"{API}/admin/inventory").json()
        assert {row["pantry_id"] for row in stock["items"]} == {shop.pantry.pantry_id}

        assert client.post(f"{API}/admin/orders/{order.order_id}/ready").json()["status"] == "ready"
        handed = client.post(f"{API}/admin/orders/pickup",
                             json={"code": code, "pantry_id": shop.pantry.pantry_id})
        assert handed.status_code == 200
        assert handed.json()["collected_by"] == shop.attendant.user_id


def test_unassigned_attendant_loses_access_straight_away(db, shop):
    order = _paid_order(db, shop)
    with api_as(db, shop.admin) as client:
        _assign(client, shop.attendant, shop.pantry)
    with api_as(db, shop.attendant) as client:
        assert client.get(f"{API}/admin/orders").json()["total"] == 1

    with api_as(db, shop.admin) as client:
        _unassign(client, shop.attendant, shop.pantry)
    with api_as(db, shop.attendant) as client:
        assert client.get(f"{API}/admin/orders").json()["total"] == 0
        assert client.post(f"{API}/admin/orders/{order.order_id}/ready").status_code == 403


# ---------- The pantry boundary for managers ----------

def test_manager_from_another_pantry_cannot_see_or_run_its_orders(db, shop):
    library_manager = _manager_of(db, shop, "Lata Manager", shop.library)
    with api_as(db, shop.admin) as admin_client:
        order, _code = _ready_order(db, shop, admin_client)
    code = receipt_service.qr_payload(_receipt(db, order.order_id))
    paid = _paid_order(db, shop, noodles=1, juice=0)

    with api_as(db, library_manager) as client:
        assert client.get(f"{API}/admin/orders").json()["total"] == 0
        assert client.get(f"{API}/admin/orders?status=collected").json()["total"] == 0
        assert client.get(f"{API}/admin/orders/{order.order_id}").status_code == 403
        assert client.post(f"{API}/admin/orders/{paid.order_id}/ready").status_code == 403
        assert client.post(f"{API}/admin/orders/lookup", json={"code": code}).status_code == 403
        assert client.post(f"{API}/admin/orders/pickup", json={"code": code}).status_code == 403
        assert client.get(f"{API}/orders/{order.order_id}/receipt").status_code == 403
    assert _receipt(db, order.order_id).redemption_status == "unused"


def test_manager_from_another_pantry_cannot_see_or_change_its_stock(db, shop):
    library_manager = _manager_of(db, shop, "Lata Manager", shop.library)
    item = f"{API}/admin/inventory/{shop.inv_noodles.inventory_id}"
    with api_as(db, library_manager) as client:
        assert client.get(f"{API}/admin/inventory").json()["total"] == 0
        assert client.get(f"{API}/admin/inventory?pantry_id={shop.pantry.pantry_id}").json()["total"] == 0
        assert client.get(item).status_code == 403
        assert client.get(f"{item}/batches").status_code == 403
        assert client.get(f"{item}/movements").status_code == 403
        assert client.patch(item, json={"selling_price": "1.00"}).status_code == 403
        assert client.post(f"{item}/stock-in", json={"quantity": 5}).status_code == 403
        assert client.post(f"{API}/admin/inventory", json={
            "pantry_id": shop.pantry.pantry_id, "product_id": shop.juice.product_id, "selling_price": "5.00",
        }).status_code == 403

        alerts = client.get(f"{API}/admin/alerts").json()
        assert shop.pantry.pantry_id not in {
            row.get("pantry_id") for rows in alerts.values() if isinstance(rows, list) for row in rows
        }
        assert client.get(f"{API}/admin/replenishment/recommendations?pantry_id={shop.pantry.pantry_id}").status_code == 403
        recs = client.get(f"{API}/admin/replenishment/recommendations").json()
        assert all(r["pantry_id"] != shop.pantry.pantry_id for r in recs)
        assert client.post(f"{API}/admin/alerts/notify").status_code == 403
    assert str(db.get(type(shop.inv_noodles), shop.inv_noodles.inventory_id).selling_price) == "15.00"


def test_manager_sees_and_edits_only_their_own_pantries(db, shop):
    library_manager = _manager_of(db, shop, "Lata Manager", shop.library)
    hostel = f"{API}/admin/pantries/{shop.pantry.pantry_id}"
    with api_as(db, library_manager) as client:
        listed = client.get(f"{API}/admin/pantries").json()
        assert [p["pantry_id"] for p in listed["items"]] == [shop.library.pantry_id]
        assert [p["pantry_id"] for p in client.get(f"{API}/pantries").json()["items"]] == [shop.library.pantry_id]
        assert client.get(hostel).status_code == 403
        assert client.get(f"{API}/pantries/{shop.pantry.pantry_id}").status_code == 403
        assert client.patch(hostel, json={"name": "Taken over"}).status_code == 403
        assert client.get(f"{hostel}/qr.png").status_code == 403

        own = client.patch(f"{API}/admin/pantries/{shop.library.pantry_id}", json={"location": "Ground floor"})
        assert own.status_code == 200
    assert db.get(type(shop.pantry), shop.pantry.pantry_id).name == "Hostel Pantry"


def test_manager_runs_offers_only_at_their_own_pantries(db, shop):
    library_manager = _manager_of(db, shop, "Lata Manager", shop.library)
    hostel_offer = Offer(name="Hostel deal", discount_type="fixed", discount_value=5, min_order_amount=0,
                         pantry_id=shop.pantry.pantry_id, university_id=shop.university.university_id,
                         start_at=datetime.now(timezone.utc) - timedelta(days=1),
                         end_at=datetime.now(timezone.utc) + timedelta(days=5), is_active=True)
    db.add(hostel_offer)
    db.flush()

    with api_as(db, library_manager) as client:
        assert client.post(f"{API}/admin/offers", json=_offer_body(pantry_id=shop.pantry.pantry_id)).status_code == 403
        assert client.post(f"{API}/admin/offers", json=_offer_body()).status_code == 403   # campus-wide: admins only
        mine = client.post(f"{API}/admin/offers", json=_offer_body(pantry_id=shop.library.pantry_id))
        assert mine.status_code == 201

        listed = {o["offer_id"] for o in client.get(f"{API}/admin/offers").json()["items"]}
        assert mine.json()["offer_id"] in listed and hostel_offer.offer_id not in listed
        assert client.get(f"{API}/admin/offers/{hostel_offer.offer_id}").status_code == 403
        assert client.patch(f"{API}/admin/offers/{hostel_offer.offer_id}", json={"name": "Mine now"}).status_code == 403
        assert client.delete(f"{API}/admin/offers/{hostel_offer.offer_id}").status_code == 403
    db.refresh(hostel_offer)
    assert hostel_offer.name == "Hostel deal" and hostel_offer.is_active


def test_manager_orders_restock_only_for_their_own_pantries(db, shop):
    library_manager = _manager_of(db, shop, "Lata Manager", shop.library)
    supplier = Supplier(name=f"Wholesale {shop.uid}", is_active=True)
    db.add(supplier)
    db.flush()
    body = {"pantry_id": shop.pantry.pantry_id, "supplier_id": supplier.supplier_id,
            "items": [{"inventory_id": shop.inv_noodles.inventory_id, "requested_quantity": 10}]}

    with api_as(db, shop.manager) as client:   # assigned to the hostel pantry
        created = client.post(f"{API}/admin/replenishment-orders", json=body)
        assert created.status_code == 201
    restock = f"{API}/admin/replenishment-orders/{created.json()['replenishment_id']}"

    with api_as(db, library_manager) as client:
        assert client.post(f"{API}/admin/replenishment-orders", json=body).status_code == 403
        assert client.get(f"{API}/admin/replenishment-orders").json()["total"] == 0
        assert client.get(restock).status_code == 403
        assert client.patch(restock, json={"status": "cancelled"}).status_code == 403


def test_shared_catalogue_bundles_and_suppliers_are_admin_only_to_change(db, shop):
    with api_as(db, shop.manager) as client:
        assert client.get(f"{API}/admin/products").status_code == 200   # managers can still read them
        assert client.post(f"{API}/admin/products",
                           json={"name": "Manager snack", "category": "Snacks"}).status_code == 403
        assert client.patch(f"{API}/admin/products/{shop.noodles.product_id}",
                            json={"name": "Renamed"}).status_code == 403
        assert client.delete(f"{API}/admin/products/{shop.noodles.product_id}").status_code == 403
        assert client.post(f"{API}/admin/suppliers", json={"name": "Manager supplier"}).status_code == 403
        assert client.post(f"{API}/admin/bundles", json={
            "name": "Night combo", "bundle_price": "40.00",
            "items": [{"product_id": shop.noodles.product_id, "quantity": 2}],
        }).status_code == 403

    with api_as(db, shop.admin) as client:
        assert client.post(f"{API}/admin/products",
                           json={"name": f"Admin snack {shop.uid}", "category": "Snacks"}).status_code == 201
    db.refresh(shop.noodles)
    assert shop.noodles.is_active and not shop.noodles.name.startswith("Renamed")


def test_unassigned_manager_sees_nothing(db, shop):
    nobody = _user(db, shop.uid, "Uma Manager", "pantry_manager")
    _paid_order(db, shop)
    with api_as(db, nobody) as client:
        assert client.get(f"{API}/admin/orders").json()["total"] == 0
        assert client.get(f"{API}/admin/inventory").json()["total"] == 0
        assert client.get(f"{API}/admin/pantries").json()["total"] == 0
        assert client.get(f"{API}/pantries").json()["items"] == []


def test_admin_still_sees_every_pantry(db, shop):
    _paid_order(db, shop)
    with api_as(db, shop.admin) as client:
        assert client.get(f"{API}/admin/orders").json()["total"] >= 1
        pantry_ids = {p["pantry_id"] for p in client.get(f"{API}/admin/pantries?page_size=100&search={shop.uid}").json()["items"]}
        assert {shop.pantry.pantry_id, shop.library.pantry_id} <= pantry_ids
