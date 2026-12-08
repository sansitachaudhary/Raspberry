"""
Assigning attendants to pantries, and what an assigned attendant can then see and do.

Needs the Postgres database from .env. Every test runs inside a transaction
that is rolled back, so nothing is left behind.

Run:  cd backend && pytest tests/test_attendant_assignments.py -v
"""
import test_pickup_receipts as pickup
from sqlalchemy import func, select
from test_pickup_receipts import API, _paid_order, _receipt, api_as

from app.models.audit_log import AuditLog
from app.models.pantry_assignment import PantryAssignment
from app.services import receipt_service

# Same fixtures as the pickup tests: a university with two pantries, staff, students and stock.
db = pickup.db
shop = pickup.shop


def _assign(client, user, pantry):
    return client.put(f"{API}/admin/attendants/{user.user_id}/pantries/{pantry.pantry_id}")


def _unassign(client, user, pantry):
    return client.delete(f"{API}/admin/attendants/{user.user_id}/pantries/{pantry.pantry_id}")


def _assignment_count(db, user):
    return db.scalar(select(func.count()).select_from(PantryAssignment)
                     .where(PantryAssignment.user_id == user.user_id))


# ---------- Managing assignments ----------

def test_admin_assigns_an_attendant_and_sees_it_in_the_list(db, shop):
    with api_as(db, shop.admin) as client:
        res = _assign(client, shop.attendant, shop.pantry)
        assert res.status_code == 200
        body = res.json()
        assert body["user_id"] == shop.attendant.user_id
        assert [p["pantry_id"] for p in body["pantries"]] == [shop.pantry.pantry_id]

        listed = client.get(f"{API}/admin/attendants")
        assert listed.status_code == 200
        mine = next(a for a in listed.json() if a["user_id"] == shop.attendant.user_id)
        assert mine["pantries"][0]["name"] == "Hostel Pantry"

    audit = db.scalars(select(AuditLog).where(
        AuditLog.action == "attendant_assigned", AuditLog.entity_id == shop.pantry.pantry_id)).all()
    assert len(audit) == 1 and audit[0].user_id == shop.admin.user_id


def test_assigning_twice_changes_nothing(db, shop):
    with api_as(db, shop.admin) as client:
        assert _assign(client, shop.attendant, shop.pantry).status_code == 200
        assert _assign(client, shop.attendant, shop.pantry).status_code == 200
    assert _assignment_count(db, shop.attendant) == 1
    assert db.scalar(select(func.count()).select_from(AuditLog).where(
        AuditLog.action == "attendant_assigned", AuditLog.entity_id == shop.pantry.pantry_id)) == 1


def test_an_attendant_can_work_at_several_pantries(db, shop):
    with api_as(db, shop.admin) as client:
        _assign(client, shop.attendant, shop.pantry)
        res = _assign(client, shop.attendant, shop.library)
    assert sorted(p["name"] for p in res.json()["pantries"]) == ["Hostel Pantry", "Library Pantry"]


def test_pantry_manager_can_assign_attendants(db, shop):
    with api_as(db, shop.manager) as client:
        assert _assign(client, shop.attendant, shop.pantry).status_code == 200
    assert _assignment_count(db, shop.attendant) == 1


def test_only_attendant_accounts_can_be_assigned(db, shop):
    with api_as(db, shop.admin) as client:
        for user in (shop.student_user, shop.manager, shop.admin):
            res = _assign(client, user, shop.pantry)
            assert res.status_code == 400
            assert "Only attendant accounts" in res.json()["detail"]
        assert client.put(f"{API}/admin/attendants/999999999/pantries/{shop.pantry.pantry_id}").status_code == 404
        assert client.put(f"{API}/admin/attendants/{shop.attendant.user_id}/pantries/999999999").status_code == 404
    assert _assignment_count(db, shop.attendant) == 0


def test_attendants_and_students_cannot_manage_assignments(db, shop):
    for user in (shop.attendant, shop.student_user):
        with api_as(db, user) as client:
            assert client.get(f"{API}/admin/attendants").status_code == 403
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
        AuditLog.action == "attendant_unassigned", AuditLog.entity_id == shop.pantry.pantry_id)) == 1


# ---------- What an assigned attendant can do ----------

def test_assigned_attendant_runs_the_counter_at_their_pantry(db, shop):
    order = _paid_order(db, shop)
    code = receipt_service.qr_payload(_receipt(db, order.order_id))
    with api_as(db, shop.admin) as client:
        _assign(client, shop.attendant, shop.pantry)

    with api_as(db, shop.attendant) as client:
        queue = client.get(f"{API}/admin/orders").json()
        assert [o["order_id"] for o in queue["items"]] == [order.order_id]

        stock = client.get(f"{API}/admin/inventory").json()
        assert stock["total"] == 2
        assert {row["pantry_id"] for row in stock["items"]} == {shop.pantry.pantry_id}

        assert client.post(f"{API}/admin/orders/{order.order_id}/ready").json()["status"] == "ready"
        handed = client.post(f"{API}/admin/orders/pickup",
                             json={"code": code, "pantry_id": shop.pantry.pantry_id})
        assert handed.status_code == 200
        assert handed.json()["status"] == "collected"
        assert handed.json()["collected_by"] == shop.attendant.user_id


def test_attendant_at_another_pantry_cannot_touch_this_one(db, shop):
    order = _paid_order(db, shop)
    code = receipt_service.qr_payload(_receipt(db, order.order_id))
    with api_as(db, shop.admin) as client:
        _assign(client, shop.attendant, shop.library)

    with api_as(db, shop.attendant) as client:
        assert client.get(f"{API}/admin/orders").json()["total"] == 0
        assert client.get(f"{API}/admin/inventory").json()["total"] == 0
        assert client.get(f"{API}/admin/orders/{order.order_id}").status_code == 403
        assert client.post(f"{API}/admin/orders/{order.order_id}/ready").status_code == 403
        assert client.post(f"{API}/admin/orders/pickup", json={"code": code}).status_code == 403
        stock_url = f"{API}/admin/inventory/{shop.inv_noodles.inventory_id}"
        assert client.get(stock_url).status_code == 403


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
