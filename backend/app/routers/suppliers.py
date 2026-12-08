from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.deps import require_roles
from app.core.listing import Page, PageParams, count_rows, like_pattern
from app.database.connection import get_db
from app.models.inventory import Inventory
from app.models.pantry import Pantry
from app.models.replenishment_order import ReplenishmentOrder
from app.models.replenishment_order_item import ReplenishmentOrderItem
from app.models.supplier import Supplier
from app.models.user import User
from app.schemas.replenishment_order import (
    ReceiveRequest,
    ReplenishmentOrderCreate,
    ReplenishmentOrderDetail,
    ReplenishmentOrderResponse,
    ReplenishmentOrderUpdate,
    ReplenishmentStatus,
)
from app.schemas.supplier import SupplierCreate, SupplierResponse, SupplierUpdate
from app.services import pantry_service as ps
from app.services import replenishment_service as rs
from app.services.audit import log_action

supplier_router = APIRouter(prefix="/admin/suppliers", tags=["Admin: Suppliers"])
replenishment_router = APIRouter(prefix="/admin/replenishment-orders", tags=["Admin: Replenishment"])

managers = require_roles("admin", "pantry_manager")


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def _get_supplier_or_404(db: Session, supplier_id: int) -> Supplier:
    supplier = db.get(Supplier, supplier_id)
    if supplier is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Supplier not found")
    return supplier


# =====================================================================
# Suppliers
# =====================================================================

@supplier_router.get("", response_model=Page[SupplierResponse])
def list_suppliers(
    search: str | None = Query(None, max_length=100),
    is_active: bool | None = None,
    page: PageParams = Depends(),
    db: Session = Depends(get_db),
    _user: User = Depends(managers),
):
    stmt = select(Supplier).order_by(Supplier.name)
    if search and search.strip():
        pattern = like_pattern(search)
        stmt = stmt.where(or_(
            Supplier.name.ilike(pattern, escape="\\"),
            Supplier.contact_person.ilike(pattern, escape="\\"),
        ))
    if is_active is not None:
        stmt = stmt.where(Supplier.is_active.is_(is_active))
    total = count_rows(db, stmt)
    suppliers = db.scalars(stmt.limit(page.page_size).offset(page.offset)).all()
    return Page[SupplierResponse](
        items=[SupplierResponse.model_validate(s) for s in suppliers],
        total=total, page=page.page, page_size=page.page_size,
    )


@supplier_router.post("", response_model=SupplierResponse, status_code=status.HTTP_201_CREATED)
def create_supplier(
    payload: SupplierCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(managers),
):
    ps.ensure_admin(user, "the supplier directory")
    supplier = Supplier(**payload.model_dump(), is_active=True)
    db.add(supplier)
    db.flush()
    log_action(db, action="supplier_create", entity_type="supplier", entity_id=supplier.supplier_id,
               user_id=user.user_id, description=supplier.name, ip_address=_ip(request))
    db.commit()
    db.refresh(supplier)
    return supplier


@supplier_router.get("/{supplier_id}", response_model=SupplierResponse)
def get_supplier(supplier_id: int, db: Session = Depends(get_db), _user: User = Depends(managers)):
    return _get_supplier_or_404(db, supplier_id)


@supplier_router.patch("/{supplier_id}", response_model=SupplierResponse)
def update_supplier(
    supplier_id: int,
    payload: SupplierUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(managers),
):
    ps.ensure_admin(user, "the supplier directory")
    supplier = _get_supplier_or_404(db, supplier_id)
    changes = payload.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(422, "At least one field must be provided")
    for field in ("name", "is_active"):
        if field in changes and changes[field] is None:
            raise HTTPException(422, f"{field} cannot be null")
    for field, value in changes.items():
        setattr(supplier, field, value)
    log_action(db, action="supplier_update", entity_type="supplier", entity_id=supplier_id,
               user_id=user.user_id, ip_address=_ip(request),
               description=f"Changed: {', '.join(sorted(changes))}")
    db.commit()
    db.refresh(supplier)
    return supplier


@supplier_router.delete("/{supplier_id}", status_code=status.HTTP_204_NO_CONTENT)
def deactivate_supplier(
    supplier_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(managers),
):
    ps.ensure_admin(user, "the supplier directory")
    supplier = _get_supplier_or_404(db, supplier_id)
    supplier.is_active = False
    log_action(db, action="supplier_deactivate", entity_type="supplier", entity_id=supplier_id,
               user_id=user.user_id, ip_address=_ip(request))
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# =====================================================================
# Replenishment orders (restock requests to suppliers)
# =====================================================================

@replenishment_router.get("", response_model=Page[ReplenishmentOrderResponse])
def list_replenishment_orders(
    pantry_id: int | None = Query(None, gt=0),
    supplier_id: int | None = Query(None, gt=0),
    order_status: ReplenishmentStatus | None = Query(None, alias="status"),
    page: PageParams = Depends(),
    db: Session = Depends(get_db),
    user: User = Depends(managers),
):
    stmt = ps.only_managed(select(ReplenishmentOrder).order_by(ReplenishmentOrder.created_at.desc()),
                           ReplenishmentOrder.pantry_id, db, user)
    if pantry_id is not None:
        stmt = stmt.where(ReplenishmentOrder.pantry_id == pantry_id)
    if supplier_id is not None:
        stmt = stmt.where(ReplenishmentOrder.supplier_id == supplier_id)
    if order_status is not None:
        stmt = stmt.where(ReplenishmentOrder.status == order_status)
    total = count_rows(db, stmt)
    orders = db.scalars(stmt.limit(page.page_size).offset(page.offset)).all()
    return Page[ReplenishmentOrderResponse](
        items=[ReplenishmentOrderResponse.model_validate(o) for o in orders],
        total=total, page=page.page, page_size=page.page_size,
    )


@replenishment_router.post("", response_model=ReplenishmentOrderDetail, status_code=status.HTTP_201_CREATED)
def create_replenishment_order(
    payload: ReplenishmentOrderCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(managers),
):
    if db.get(Pantry, payload.pantry_id) is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Pantry does not exist")
    ps.ensure_can_manage_pantry(db, user, payload.pantry_id)
    supplier = db.get(Supplier, payload.supplier_id)
    if supplier is None or not supplier.is_active:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Supplier does not exist or is inactive")

    inventory_ids = [item.inventory_id for item in payload.items]
    pantry_of = dict(db.execute(
        select(Inventory.inventory_id, Inventory.pantry_id).where(Inventory.inventory_id.in_(inventory_ids))
    ).all())
    wrong = [i for i in inventory_ids if pantry_of.get(i) != payload.pantry_id]
    if wrong:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"Inventory items not in this pantry: {', '.join(map(str, wrong))}")

    order = ReplenishmentOrder(
        pantry_id=payload.pantry_id,
        supplier_id=payload.supplier_id,
        requested_by=user.user_id,
        status="requested",
        expected_delivery_at=payload.expected_delivery_at,
        notes=payload.notes,
        items=[
            ReplenishmentOrderItem(inventory_id=i.inventory_id, requested_quantity=i.requested_quantity,
                                   received_quantity=0)
            for i in payload.items
        ],
    )
    db.add(order)
    db.flush()
    order_id = order.replenishment_id
    log_action(db, action="replenishment_create", entity_type="replenishment_order", entity_id=order_id,
               user_id=user.user_id, ip_address=_ip(request),
               description=f"{len(payload.items)} items from {supplier.name}")
    db.commit()
    return rs.to_detail(rs.get_order_or_404(db, order_id))


@replenishment_router.get("/{replenishment_id}", response_model=ReplenishmentOrderDetail)
def get_replenishment_order(replenishment_id: int, db: Session = Depends(get_db),
                            user: User = Depends(managers)):
    order = rs.get_order_or_404(db, replenishment_id)
    ps.ensure_can_manage_pantry(db, user, order.pantry_id)
    return rs.to_detail(order)


@replenishment_router.patch("/{replenishment_id}", response_model=ReplenishmentOrderDetail)
def update_replenishment_order(
    replenishment_id: int,
    payload: ReplenishmentOrderUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(managers),
):
    order = rs.get_order_or_404(db, replenishment_id, lock=True)
    ps.ensure_can_manage_pantry(db, user, order.pantry_id)
    changes = payload.model_dump(exclude_unset=True)
    if "status" in changes:
        rs.change_status(order, changes.pop("status"))
    for field, value in changes.items():
        setattr(order, field, value)
    log_action(db, action="replenishment_update", entity_type="replenishment_order", entity_id=replenishment_id,
               user_id=user.user_id, ip_address=_ip(request), description=f"status={order.status}")
    db.commit()
    return rs.to_detail(rs.get_order_or_404(db, replenishment_id))


@replenishment_router.post("/{replenishment_id}/receive", response_model=ReplenishmentOrderDetail)
def receive_replenishment(
    replenishment_id: int,
    payload: ReceiveRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(managers),
):
    """Record a delivery: each line is stocked in as a new batch with its expiry date."""
    order = rs.get_order_or_404(db, replenishment_id, lock=True)
    ps.ensure_can_manage_pantry(db, user, order.pantry_id)
    rs.receive_items(db, order, payload.items, user_id=user.user_id)
    log_action(db, action="replenishment_receive", entity_type="replenishment_order", entity_id=replenishment_id,
               user_id=user.user_id, ip_address=_ip(request),
               description=", ".join(f"item {l.item_id}: +{l.quantity}" for l in payload.items))
    db.commit()
    return rs.to_detail(rs.get_order_or_404(db, replenishment_id))
