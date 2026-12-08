from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, require_roles
from app.core.listing import ItemList, Page, PageParams, count_rows
from app.database.connection import get_db
from app.models.offer import Offer
from app.models.pantry import Pantry
from app.models.product import Product
from app.models.product_bundle import ProductBundle
from app.models.product_bundle_item import ProductBundleItem
from app.models.university import University
from app.models.user import User
from app.schemas.offer import (
    OfferCreate,
    OfferResponse,
    OfferUpdate,
    OfferValidateRequest,
    OfferValidateResponse,
)
from app.schemas.product_bundle import (
    BundleAvailabilityResponse,
    ProductBundleCreate,
    ProductBundleResponse,
    ProductBundleUpdate,
)
from app.services import offer_service as offers
from app.services import pantry_service as ps
from app.services.audit import log_action
from app.services.inventory_service import utcnow

router = APIRouter(tags=["Offers & Bundles"])
admin_router = APIRouter(prefix="/admin/offers", tags=["Admin: Offers"])
bundles_admin_router = APIRouter(prefix="/admin/bundles", tags=["Admin: Bundles"])

managers = require_roles("admin", "pantry_manager")


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None


# =====================================================================
# Student endpoints
# =====================================================================

@router.get("/pantries/{pantry_id}/offers", response_model=ItemList[OfferResponse])
def pantry_offers(pantry_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    pantry = ps.get_pantry_or_404(db, pantry_id)
    ps.ensure_can_view_pantry(db, user, pantry)
    active = db.scalars(offers.active_offers_stmt(utcnow(), pantry)).all()
    return ItemList[OfferResponse](items=[OfferResponse.model_validate(o) for o in active])


@router.get("/pantries/{pantry_id}/bundles", response_model=ItemList[BundleAvailabilityResponse])
def pantry_bundles(pantry_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Bundles with how many can be made from this pantry's current stock (FR-61)."""
    pantry = ps.get_pantry_or_404(db, pantry_id)
    ps.ensure_can_view_pantry(db, user, pantry)
    return ItemList[BundleAvailabilityResponse](items=offers.bundles_for_pantry(db, pantry))


@router.post("/offers/validate", response_model=OfferValidateResponse)
def validate_offer(payload: OfferValidateRequest, db: Session = Depends(get_db),
                   user: User = Depends(get_current_user)):
    """Cart preview of a promo code. Prices come from the server, never the client."""
    pantry = ps.get_pantry_or_404(db, payload.pantry_id)
    ps.ensure_can_view_pantry(db, user, pantry)
    return offers.validate_promo(db, user=user, pantry=pantry, code=payload.code, items=payload.items)


# =====================================================================
# Admin: offers
# =====================================================================

def _get_offer_or_404(db: Session, offer_id: int) -> Offer:
    offer = db.get(Offer, offer_id)
    if offer is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Offer not found")
    return offer


def _check_offer_scope(db: Session, payload: OfferCreate) -> None:
    if payload.product_id is not None and db.get(Product, payload.product_id) is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Product does not exist")
    if payload.university_id is not None and db.get(University, payload.university_id) is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "University does not exist")
    if payload.pantry_id is not None:
        pantry = db.get(Pantry, payload.pantry_id)
        if pantry is None:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Pantry does not exist")
        if payload.university_id is not None and pantry.university_id != payload.university_id:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Pantry is not in the selected university")


def _ensure_can_change_offer_at(db: Session, user: User, pantry_id: int | None) -> None:
    """Managers change offers only at their own pantries. Campus-wide offers are admin-only."""
    if user.role == "admin":
        return
    if pantry_id is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "Only admins can change campus-wide offers. Pick one of your pantries.")
    ps.ensure_can_manage_pantry(db, user, pantry_id)


def _check_offer_rules(offer: Offer) -> None:
    if offer.end_at <= offer.start_at:
        raise HTTPException(422, "Offer end date must be after start date")
    if offer.discount_type == "percentage" and offer.discount_value > 100:
        raise HTTPException(422, "Percentage discount cannot exceed 100")


def _code_taken(db: Session, code: str | None, exclude_id: int | None = None) -> bool:
    if code is None:
        return False
    stmt = select(Offer.offer_id).where(Offer.code == code)
    if exclude_id is not None:
        stmt = stmt.where(Offer.offer_id != exclude_id)
    return db.scalar(stmt) is not None


@admin_router.get("", response_model=Page[OfferResponse])
def admin_list_offers(
    is_active: bool | None = None,
    pantry_id: int | None = Query(None, gt=0),
    page: PageParams = Depends(),
    db: Session = Depends(get_db),
    user: User = Depends(managers),
):
    stmt = select(Offer).order_by(Offer.created_at.desc())
    allowed = ps.managed_pantry_ids(db, user)
    if allowed is not None:
        # Offers at the manager's own pantries, plus campus-wide offers (read-only for them).
        stmt = stmt.where(or_(Offer.pantry_id.in_(allowed), Offer.pantry_id.is_(None)))
    if is_active is not None:
        stmt = stmt.where(Offer.is_active.is_(is_active))
    if pantry_id is not None:
        stmt = stmt.where(Offer.pantry_id == pantry_id)
    total = count_rows(db, stmt)
    rows = db.scalars(stmt.limit(page.page_size).offset(page.offset)).all()
    return Page[OfferResponse](
        items=[OfferResponse.model_validate(o) for o in rows], total=total, page=page.page, page_size=page.page_size,
    )


@admin_router.post("", response_model=OfferResponse, status_code=status.HTTP_201_CREATED)
def create_offer(payload: OfferCreate, request: Request, db: Session = Depends(get_db),
                 user: User = Depends(managers)):
    _check_offer_scope(db, payload)
    _ensure_can_change_offer_at(db, user, payload.pantry_id)
    if _code_taken(db, payload.code):
        raise HTTPException(status.HTTP_409_CONFLICT, f"Promo code {payload.code} is already in use")
    offer = Offer(**payload.model_dump(), is_active=True)
    db.add(offer)
    try:
        db.flush()
        log_action(db, action="offer_create", entity_type="offer", entity_id=offer.offer_id,
                   user_id=user.user_id, description=offer.code or offer.name, ip_address=_ip(request))
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Promo code already in use")
    db.refresh(offer)
    return offer


@admin_router.get("/{offer_id}", response_model=OfferResponse)
def admin_get_offer(offer_id: int, db: Session = Depends(get_db), user: User = Depends(managers)):
    offer = _get_offer_or_404(db, offer_id)
    if offer.pantry_id is not None:
        ps.ensure_can_manage_pantry(db, user, offer.pantry_id)
    return offer


@admin_router.patch("/{offer_id}", response_model=OfferResponse)
def update_offer(offer_id: int, payload: OfferUpdate, request: Request, db: Session = Depends(get_db),
                 user: User = Depends(managers)):
    offer = _get_offer_or_404(db, offer_id)
    _ensure_can_change_offer_at(db, user, offer.pantry_id)
    changes = payload.model_dump(exclude_unset=True)
    if "code" in changes and _code_taken(db, changes["code"], exclude_id=offer_id):
        raise HTTPException(status.HTTP_409_CONFLICT, f"Promo code {changes['code']} is already in use")
    for field, value in changes.items():
        setattr(offer, field, value)
    _check_offer_rules(offer)
    log_action(db, action="offer_update", entity_type="offer", entity_id=offer_id, user_id=user.user_id,
               description=f"Changed: {', '.join(sorted(changes))}", ip_address=_ip(request))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Promo code already in use")
    db.refresh(offer)
    return offer


@admin_router.delete("/{offer_id}", status_code=status.HTTP_204_NO_CONTENT)
def deactivate_offer(offer_id: int, request: Request, db: Session = Depends(get_db),
                     user: User = Depends(managers)):
    offer = _get_offer_or_404(db, offer_id)
    _ensure_can_change_offer_at(db, user, offer.pantry_id)
    offer.is_active = False
    log_action(db, action="offer_deactivate", entity_type="offer", entity_id=offer_id,
               user_id=user.user_id, ip_address=_ip(request))
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# =====================================================================
# Admin: bundles
# =====================================================================

def _get_bundle_or_404(db: Session, bundle_id: int) -> ProductBundle:
    bundle = db.scalar(offers.bundle_query().where(ProductBundle.bundle_id == bundle_id))
    if bundle is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Bundle not found")
    return bundle


def _bundle_items(db: Session, items) -> list[ProductBundleItem]:
    ids = [item.product_id for item in items]
    products = {p.product_id: p for p in db.scalars(select(Product).where(Product.product_id.in_(ids)))}
    bad = [pid for pid in ids if pid not in products or not products[pid].is_active]
    if bad:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"Products missing or inactive: {', '.join(map(str, bad))}")
    return [ProductBundleItem(product_id=i.product_id, quantity=i.quantity) for i in items]


@bundles_admin_router.get("", response_model=Page[ProductBundleResponse])
def admin_list_bundles(
    is_active: bool | None = None,
    page: PageParams = Depends(),
    db: Session = Depends(get_db),
    _user: User = Depends(managers),
):
    stmt = offers.bundle_query().order_by(ProductBundle.name)
    if is_active is not None:
        stmt = stmt.where(ProductBundle.is_active.is_(is_active))
    total = count_rows(db, stmt)
    rows = db.scalars(stmt.limit(page.page_size).offset(page.offset)).all()
    return Page[ProductBundleResponse](
        items=[offers.to_bundle_response(b) for b in rows], total=total, page=page.page, page_size=page.page_size,
    )


@bundles_admin_router.post("", response_model=ProductBundleResponse, status_code=status.HTTP_201_CREATED)
def create_bundle(payload: ProductBundleCreate, request: Request, db: Session = Depends(get_db),
                  user: User = Depends(managers)):
    ps.ensure_admin(user, "bundles")
    bundle = ProductBundle(
        name=payload.name.strip(),
        description=payload.description,
        bundle_price=payload.bundle_price,
        start_at=payload.start_at,
        end_at=payload.end_at,
        is_active=True,
        items=_bundle_items(db, payload.items),
    )
    db.add(bundle)
    db.flush()
    bundle_id = bundle.bundle_id
    log_action(db, action="bundle_create", entity_type="bundle", entity_id=bundle_id,
               user_id=user.user_id, description=bundle.name, ip_address=_ip(request))
    db.commit()
    return offers.to_bundle_response(_get_bundle_or_404(db, bundle_id))


@bundles_admin_router.get("/{bundle_id}", response_model=ProductBundleResponse)
def admin_get_bundle(bundle_id: int, db: Session = Depends(get_db), _user: User = Depends(managers)):
    return offers.to_bundle_response(_get_bundle_or_404(db, bundle_id))


@bundles_admin_router.patch("/{bundle_id}", response_model=ProductBundleResponse)
def update_bundle(bundle_id: int, payload: ProductBundleUpdate, request: Request,
                  db: Session = Depends(get_db), user: User = Depends(managers)):
    ps.ensure_admin(user, "bundles")
    bundle = _get_bundle_or_404(db, bundle_id)
    changes = payload.model_dump(exclude_unset=True, exclude={"items"})
    for field, value in changes.items():
        setattr(bundle, field, value)
    if bundle.start_at and bundle.end_at and bundle.end_at <= bundle.start_at:
        raise HTTPException(422, "End date must be after start date")
    if payload.items is not None:
        new_items = _bundle_items(db, payload.items)
        bundle.items.clear()
        db.flush()   # delete old rows first so (bundle_id, product_id) stays unique
        bundle.items.extend(new_items)
    log_action(db, action="bundle_update", entity_type="bundle", entity_id=bundle_id, user_id=user.user_id,
               description=f"Changed: {', '.join(sorted(payload.model_fields_set))}", ip_address=_ip(request))
    db.commit()
    return offers.to_bundle_response(_get_bundle_or_404(db, bundle_id))


@bundles_admin_router.delete("/{bundle_id}", status_code=status.HTTP_204_NO_CONTENT)
def deactivate_bundle(bundle_id: int, request: Request, db: Session = Depends(get_db),
                      user: User = Depends(managers)):
    ps.ensure_admin(user, "bundles")
    bundle = _get_bundle_or_404(db, bundle_id)
    bundle.is_active = False
    log_action(db, action="bundle_deactivate", entity_type="bundle", entity_id=bundle_id,
               user_id=user.user_id, ip_address=_ip(request))
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
