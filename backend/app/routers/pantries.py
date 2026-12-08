from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, require_roles
from app.core.listing import ItemList, Page, PageParams, count_rows, like_pattern
from app.database.connection import get_db
from app.models.hostel import Hostel
from app.models.inventory import Inventory
from app.models.pantry import Pantry
from app.models.product import Product
from app.models.university import University
from app.models.user import User
from app.schemas.catalogue import CatalogueItem
from app.schemas.pantry import (
    PantryAdminResponse,
    PantryCreate,
    PantryResponse,
    PantryScanRequest,
    PantryScanResponse,
    PantryUpdate,
)
from app.services import inventory_service as inv
from app.services import pantry_service as ps
from app.services.audit import log_action

router = APIRouter(prefix="/pantries", tags=["Pantries"])
admin_router = APIRouter(prefix="/admin/pantries", tags=["Admin: Pantries"])

managers = require_roles(*ps.ADMIN_ROLES)
admins = require_roles("admin")


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None


# =====================================================================
# Student / staff endpoints
# =====================================================================

@router.get("", response_model=ItemList[PantryResponse])
def list_pantries(
    university_id: int | None = Query(None, gt=0),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Students see the active pantries of their own campus. Staff can filter by university."""
    stmt = select(Pantry).order_by(Pantry.name)
    if user.role == "student":
        student = ps.verified_student_for(db, user)
        stmt = stmt.where(Pantry.university_id == student.university_id, Pantry.is_active.is_(True))
    elif user.role in ps.STAFF_ROLES:
        stmt = ps.only_managed(stmt, Pantry.pantry_id, db, user)
        if university_id is not None:
            stmt = stmt.where(Pantry.university_id == university_id)
    else:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You do not have permission for this action")
    return ItemList[PantryResponse](items=[ps.to_public(p) for p in db.scalars(stmt)])


@router.post("/scan", response_model=PantryScanResponse)
def scan_pantry(
    payload: PantryScanRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """QR scan or manual code entry. 404 unknown code, 403 other campus, 409 pantry inactive."""
    pantry = ps.find_pantry_by_scan(db, payload.code)
    if pantry is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No pantry matches this QR code or pantry code")
    ps.ensure_can_view_pantry(db, user, pantry)

    response = PantryScanResponse(
        pantry=ps.to_public(pantry),
        catalogue_url=f"/pantries/{pantry.pantry_id}/products",
    )
    log_action(db, action="pantry_scan", entity_type="pantry", entity_id=pantry.pantry_id,
               user_id=user.user_id, ip_address=_ip(request))
    db.commit()
    return response


@router.get("/{pantry_id}", response_model=PantryResponse)
def get_pantry(pantry_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    pantry = ps.get_pantry_or_404(db, pantry_id)
    ps.ensure_can_view_pantry(db, user, pantry)
    return ps.to_public(pantry)


@router.get("/{pantry_id}/products", response_model=Page[CatalogueItem])
def pantry_catalogue(
    pantry_id: int,
    search: str | None = Query(None, max_length=100),
    category: str | None = Query(None, max_length=100),
    in_stock_only: bool = False,
    page: PageParams = Depends(),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Catalogue for one pantry: search, category filter, live stock. In-stock items first."""
    pantry = ps.get_pantry_or_404(db, pantry_id)
    ps.ensure_can_view_pantry(db, user, pantry)

    now = inv.utcnow()
    q = inv.overview_query(now)
    stmt = q.stmt.where(Inventory.pantry_id == pantry_id, Product.is_active.is_(True))
    if search and search.strip():
        pattern = like_pattern(search)
        stmt = stmt.where(or_(
            Product.name.ilike(pattern, escape="\\"),
            Product.description.ilike(pattern, escape="\\"),
            Product.category.ilike(pattern, escape="\\"),
        ))
    if category and category.strip():
        stmt = stmt.where(func.lower(Product.category) == category.strip().lower())
    if in_stock_only:
        stmt = stmt.where(q.sellable > 0)
    stmt = stmt.order_by((q.sellable > 0).desc(), Product.name)

    total = count_rows(db, stmt)
    rows = db.execute(stmt.limit(page.page_size).offset(page.offset)).all()
    return Page[CatalogueItem](
        items=[inv.to_catalogue_item(r, now, pantry_active=pantry.is_active) for r in rows],
        total=total, page=page.page, page_size=page.page_size,
    )


# =====================================================================
# Admin endpoints
# =====================================================================

def _check_hostel(db: Session, hostel_id: int | None, university_id: int) -> None:
    if hostel_id is None:
        return
    hostel = db.get(Hostel, hostel_id)
    if hostel is None or hostel.university_id != university_id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Hostel does not belong to this pantry's university")


def _code_taken(db: Session, code: str, exclude_id: int | None = None) -> bool:
    stmt = select(Pantry.pantry_id).where(Pantry.code == code)
    if exclude_id is not None:
        stmt = stmt.where(Pantry.pantry_id != exclude_id)
    return db.scalar(stmt) is not None


@admin_router.get("", response_model=Page[PantryAdminResponse])
def admin_list_pantries(
    university_id: int | None = Query(None, gt=0),
    is_active: bool | None = None,
    search: str | None = Query(None, max_length=100),
    page: PageParams = Depends(),
    db: Session = Depends(get_db),
    user: User = Depends(managers),
):
    stmt = ps.only_managed(select(Pantry).order_by(Pantry.name), Pantry.pantry_id, db, user)
    if university_id is not None:
        stmt = stmt.where(Pantry.university_id == university_id)
    if is_active is not None:
        stmt = stmt.where(Pantry.is_active.is_(is_active))
    if search and search.strip():
        pattern = like_pattern(search)
        stmt = stmt.where(or_(
            Pantry.name.ilike(pattern, escape="\\"),
            Pantry.code.ilike(pattern, escape="\\"),
            Pantry.location.ilike(pattern, escape="\\"),
        ))
    total = count_rows(db, stmt)
    pantries = db.scalars(stmt.limit(page.page_size).offset(page.offset)).all()
    return Page[PantryAdminResponse](
        items=[ps.to_admin(p) for p in pantries], total=total, page=page.page, page_size=page.page_size,
    )


@admin_router.post("", response_model=PantryAdminResponse, status_code=status.HTTP_201_CREATED)
def create_pantry(
    payload: PantryCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(admins),
):
    if db.get(University, payload.university_id) is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "University does not exist")
    _check_hostel(db, payload.hostel_id, payload.university_id)
    if _code_taken(db, payload.code):
        raise HTTPException(status.HTTP_409_CONFLICT, f"Pantry code {payload.code} is already in use")

    pantry = Pantry(**payload.model_dump(), qr_token=ps.generate_qr_token(), is_active=True)
    db.add(pantry)
    try:
        db.flush()
        log_action(db, action="pantry_create", entity_type="pantry", entity_id=pantry.pantry_id,
                   user_id=user.user_id, description=f"Created pantry {pantry.code}", ip_address=_ip(request))
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Pantry code already in use")
    db.refresh(pantry)
    return ps.to_admin(pantry)


@admin_router.get("/{pantry_id}", response_model=PantryAdminResponse)
def admin_get_pantry(pantry_id: int, db: Session = Depends(get_db), user: User = Depends(managers)):
    pantry = ps.get_pantry_or_404(db, pantry_id)
    ps.ensure_can_manage_pantry(db, user, pantry_id)
    return ps.to_admin(pantry)


@admin_router.patch("/{pantry_id}", response_model=PantryAdminResponse)
def update_pantry(
    pantry_id: int,
    payload: PantryUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(managers),
):
    pantry = ps.get_pantry_or_404(db, pantry_id)
    ps.ensure_can_manage_pantry(db, user, pantry_id)
    changes = payload.model_dump(exclude_unset=True)

    if "code" in changes and _code_taken(db, changes["code"], exclude_id=pantry_id):
        raise HTTPException(status.HTTP_409_CONFLICT, f"Pantry code {changes['code']} is already in use")
    if "hostel_id" in changes:
        _check_hostel(db, changes["hostel_id"], pantry.university_id)

    for field, value in changes.items():
        setattr(pantry, field, value)

    if (pantry.opening_time is None) != (pantry.closing_time is None):
        raise HTTPException(422,
                            "Set both opening_time and closing_time, or clear both")
    if pantry.opening_time is not None and pantry.opening_time == pantry.closing_time:
        raise HTTPException(422,
                            "opening_time and closing_time cannot be the same")

    log_action(db, action="pantry_update", entity_type="pantry", entity_id=pantry_id, user_id=user.user_id,
               description=f"Changed: {', '.join(sorted(changes))}", ip_address=_ip(request))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Pantry code already in use")
    db.refresh(pantry)
    return ps.to_admin(pantry)


@admin_router.delete("/{pantry_id}", status_code=status.HTTP_204_NO_CONTENT)
def deactivate_pantry(
    pantry_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(admins),
):
    """Soft delete: orders and stock history still reference the pantry."""
    pantry = ps.get_pantry_or_404(db, pantry_id)
    pantry.is_active = False
    log_action(db, action="pantry_deactivate", entity_type="pantry", entity_id=pantry_id,
               user_id=user.user_id, ip_address=_ip(request))
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@admin_router.get(
    "/{pantry_id}/qr.png",
    response_class=Response,
    responses={200: {"content": {"image/png": {}}, "description": "Printable pantry QR code"}},
)
def pantry_qr_image(pantry_id: int, db: Session = Depends(get_db), user: User = Depends(managers)):
    pantry = ps.get_pantry_or_404(db, pantry_id)
    ps.ensure_can_manage_pantry(db, user, pantry_id)
    return Response(
        content=ps.render_qr_png(ps.qr_payload(pantry)),
        media_type="image/png",
        headers={
            "Content-Disposition": f'inline; filename="pantry-{pantry.code}.png"',
            "Cache-Control": "no-store",
        },
    )


@admin_router.post("/{pantry_id}/qr/rotate", response_model=PantryAdminResponse)
def rotate_pantry_qr(
    pantry_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(admins),
):
    """New QR token. Old printed QR codes stop working; the typed pantry code still works."""
    pantry = ps.get_pantry_or_404(db, pantry_id)
    pantry.qr_token = ps.generate_qr_token()
    log_action(db, action="pantry_qr_rotate", entity_type="pantry", entity_id=pantry_id,
               user_id=user.user_id, ip_address=_ip(request))
    db.commit()
    db.refresh(pantry)
    return ps.to_admin(pantry)
