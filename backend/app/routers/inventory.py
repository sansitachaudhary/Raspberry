from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.deps import require_roles
from app.core.listing import Page, PageParams, count_rows, like_pattern
from app.database.connection import get_db
from app.models.inventory import Inventory
from app.models.inventory_batch import InventoryBatch
from app.models.inventory_transaction import InventoryTransaction
from app.models.pantry import Pantry
from app.models.product import Product
from app.models.user import User
from app.schemas.inventory import InventoryUpdate
from app.schemas.inventory_batch import InventoryBatchResponse
from app.schemas.inventory_ops import (
    AdjustRequest,
    InventoryCreateRequest,
    InventoryRow,
    ReconcileRequest,
    ReconcileResult,
    StockInRequest,
    StockStatus,
    WriteOffResult,
)
from app.schemas.inventory_transaction import InventoryTransactionResponse
from app.services import inventory_service as inv
from app.services import pantry_service as ps
from app.services.audit import log_action

router = APIRouter(prefix="/admin/inventory", tags=["Staff: Inventory"])

managers = require_roles(*ps.ADMIN_ROLES)        # create rows, change prices
stock_staff = require_roles(*ps.STOCK_ROLES)     # count, receive, adjust: attendants only at their pantries


def _lock_managed(db: Session, user: User, inventory_id: int) -> Inventory:
    inventory = inv.lock_inventory(db, inventory_id)
    ps.ensure_can_manage_pantry(db, user, inventory.pantry_id)
    return inventory


def _check_managed(db: Session, user: User, inventory_id: int) -> None:
    inventory = db.get(Inventory, inventory_id)
    if inventory is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Inventory item not found")
    ps.ensure_can_manage_pantry(db, user, inventory.pantry_id)


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def _load_row(db: Session, inventory_id: int) -> InventoryRow:
    now = inv.utcnow()
    q = inv.overview_query(now)
    row = db.execute(q.stmt.where(Inventory.inventory_id == inventory_id)).one_or_none()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Inventory item not found")
    return inv.to_inventory_row(row, now)


@router.get("", response_model=Page[InventoryRow])
def list_inventory(
    pantry_id: int | None = Query(None, gt=0),
    product_id: int | None = Query(None, gt=0),
    search: str | None = Query(None, max_length=100),
    stock_status: StockStatus | None = Query(None, alias="status"),
    page: PageParams = Depends(),
    db: Session = Depends(get_db),
    user: User = Depends(stock_staff),
):
    now = inv.utcnow()
    q = inv.overview_query(now)
    stmt = q.stmt
    allowed = ps.managed_pantry_ids(db, user)
    if allowed is not None:
        stmt = stmt.where(Inventory.pantry_id.in_(allowed))
    if pantry_id is not None:
        stmt = stmt.where(Inventory.pantry_id == pantry_id)
    if product_id is not None:
        stmt = stmt.where(Inventory.product_id == product_id)
    if search and search.strip():
        pattern = like_pattern(search)
        stmt = stmt.where(or_(
            Product.name.ilike(pattern, escape="\\"),
            Product.category.ilike(pattern, escape="\\"),
        ))
    if stock_status is not None:
        stmt = inv.apply_status_filter(q, stmt, stock_status, now)
    stmt = stmt.order_by(Pantry.name, Product.name)

    total = count_rows(db, stmt)
    rows = db.execute(stmt.limit(page.page_size).offset(page.offset)).all()
    return Page[InventoryRow](
        items=[inv.to_inventory_row(r, now) for r in rows],
        total=total, page=page.page, page_size=page.page_size,
    )


@router.post("", response_model=InventoryRow, status_code=status.HTTP_201_CREATED)
def add_product_to_pantry(
    payload: InventoryCreateRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(managers),
):
    if db.get(Pantry, payload.pantry_id) is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Pantry does not exist")
    ps.ensure_can_manage_pantry(db, user, payload.pantry_id)
    product = db.get(Product, payload.product_id)
    if product is None or not product.is_active:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Product does not exist or is inactive")
    existing = db.scalar(select(Inventory.inventory_id).where(
        Inventory.pantry_id == payload.pantry_id,
        Inventory.product_id == payload.product_id,
    ))
    if existing is not None:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"This product is already stocked in this pantry (inventory #{existing})")

    inventory = Inventory(
        pantry_id=payload.pantry_id,
        product_id=payload.product_id,
        selling_price=payload.selling_price,
        reorder_level=payload.reorder_level,
        available_quantity=0,
        reserved_quantity=0,
    )
    db.add(inventory)
    try:
        db.flush()
        inventory_id = inventory.inventory_id
        if payload.initial_quantity:
            inv.stock_in(db, inventory, quantity=payload.initial_quantity, expiry_date=payload.expiry_date,
                         user_id=user.user_id, notes="Opening stock")
        log_action(db, action="inventory_create", entity_type="inventory", entity_id=inventory_id,
                   user_id=user.user_id, ip_address=_ip(request),
                   description=f"{product.name} added with {payload.initial_quantity} units")
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "This product is already stocked in this pantry")
    return _load_row(db, inventory_id)


@router.get("/{inventory_id}", response_model=InventoryRow)
def get_inventory(inventory_id: int, db: Session = Depends(get_db), user: User = Depends(stock_staff)):
    _check_managed(db, user, inventory_id)
    return _load_row(db, inventory_id)


@router.patch("/{inventory_id}", response_model=InventoryRow)
def update_inventory(
    inventory_id: int,
    payload: InventoryUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(managers),
):
    """Price and reorder level only. Quantities change through stock-in / adjust / reconcile."""
    inventory = _lock_managed(db, user, inventory_id)
    changes = payload.model_dump(exclude_unset=True)
    for field, value in changes.items():
        if value is None:
            raise HTTPException(422, f"{field} cannot be null")
        setattr(inventory, field, value)
    log_action(db, action="inventory_update", entity_type="inventory", entity_id=inventory_id,
               user_id=user.user_id, ip_address=_ip(request),
               description=", ".join(f"{k}={v}" for k, v in changes.items()))
    db.commit()
    return _load_row(db, inventory_id)


@router.post("/{inventory_id}/stock-in", response_model=InventoryRow)
def stock_in(
    inventory_id: int,
    payload: StockInRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(stock_staff),
):
    inventory = _lock_managed(db, user, inventory_id)
    inv.stock_in(db, inventory, quantity=payload.quantity, expiry_date=payload.expiry_date,
                 user_id=user.user_id, reference=payload.reference, notes=payload.notes)
    log_action(db, action="inventory_stock_in", entity_type="inventory", entity_id=inventory_id,
               user_id=user.user_id, ip_address=_ip(request),
               description=f"+{payload.quantity} (expiry {payload.expiry_date or 'none'})")
    db.commit()
    return _load_row(db, inventory_id)


@router.post("/{inventory_id}/adjust", response_model=InventoryRow)
def adjust(
    inventory_id: int,
    payload: AdjustRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(stock_staff),
):
    inventory = _lock_managed(db, user, inventory_id)
    inv.adjust_stock(db, inventory, change=payload.quantity_change, reason=payload.reason,
                     user_id=user.user_id, notes=payload.notes)
    log_action(db, action="inventory_adjust", entity_type="inventory", entity_id=inventory_id,
               user_id=user.user_id, ip_address=_ip(request),
               description=f"{payload.reason} {payload.quantity_change:+d}: {payload.notes}")
    db.commit()
    return _load_row(db, inventory_id)


@router.post("/{inventory_id}/reconcile", response_model=ReconcileResult)
def reconcile(
    inventory_id: int,
    payload: ReconcileRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(stock_staff),
):
    inventory = _lock_managed(db, user, inventory_id)
    expected, difference = inv.reconcile_stock(db, inventory, counted=payload.counted_quantity,
                                               user_id=user.user_id, notes=payload.notes)
    log_action(db, action="inventory_reconcile", entity_type="inventory", entity_id=inventory_id,
               user_id=user.user_id, ip_address=_ip(request),
               description=f"counted {payload.counted_quantity}, expected {expected}, difference {difference:+d}")
    db.commit()
    return ReconcileResult(
        inventory=_load_row(db, inventory_id),
        expected_quantity=expected,
        counted_quantity=payload.counted_quantity,
        difference=difference,
    )


@router.post("/{inventory_id}/write-off-expired", response_model=WriteOffResult)
def write_off_expired(
    inventory_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(stock_staff),
):
    inventory = _lock_managed(db, user, inventory_id)
    written_off, still_reserved = inv.write_off_expired(db, inventory, user_id=user.user_id)
    if written_off:
        log_action(db, action="inventory_write_off", entity_type="inventory", entity_id=inventory_id,
                   user_id=user.user_id, ip_address=_ip(request), description=f"-{written_off} expired")
    db.commit()
    return WriteOffResult(
        inventory=_load_row(db, inventory_id),
        written_off=written_off,
        expired_still_reserved=still_reserved,
    )


@router.get("/{inventory_id}/batches", response_model=list[InventoryBatchResponse])
def list_batches(
    inventory_id: int,
    include_empty: bool = False,
    db: Session = Depends(get_db),
    user: User = Depends(stock_staff),
):
    _check_managed(db, user, inventory_id)
    stmt = select(InventoryBatch).where(InventoryBatch.inventory_id == inventory_id)
    if not include_empty:
        stmt = stmt.where(InventoryBatch.quantity > 0)
    stmt = stmt.order_by(InventoryBatch.expiry_date.asc().nulls_last(), InventoryBatch.received_at)
    return db.scalars(stmt).all()


@router.get("/{inventory_id}/movements", response_model=Page[InventoryTransactionResponse])
def list_movements(
    inventory_id: int,
    transaction_type: str | None = Query(None, max_length=30),
    page: PageParams = Depends(),
    db: Session = Depends(get_db),
    user: User = Depends(stock_staff),
):
    """The stock ledger for one item, newest first."""
    _check_managed(db, user, inventory_id)
    stmt = select(InventoryTransaction).where(InventoryTransaction.inventory_id == inventory_id)
    if transaction_type:
        stmt = stmt.where(InventoryTransaction.transaction_type == transaction_type)
    stmt = stmt.order_by(InventoryTransaction.created_at.desc(), InventoryTransaction.transaction_id.desc())
    total = count_rows(db, stmt)
    rows = db.scalars(stmt.limit(page.page_size).offset(page.offset)).all()
    return Page[InventoryTransactionResponse](
        items=[InventoryTransactionResponse.model_validate(r) for r in rows],
        total=total, page=page.page, page_size=page.page_size,
    )
