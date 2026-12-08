from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, require_roles
from app.core.listing import ItemList, Page, PageParams, count_rows, like_pattern
from app.database.connection import get_db
from app.models.product import Product
from app.models.user import User
from app.schemas.product import ProductCreate, ProductResponse, ProductUpdate
from app.services import pantry_service as ps
from app.services.audit import log_action

router = APIRouter(prefix="/products", tags=["Catalogue"])
admin_router = APIRouter(prefix="/admin/products", tags=["Admin: Products"])

managers = require_roles("admin", "pantry_manager")


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def _get_product_or_404(db: Session, product_id: int) -> Product:
    product = db.get(Product, product_id)
    if product is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Product not found")
    return product


@router.get("/categories", response_model=ItemList[str])
def list_categories(db: Session = Depends(get_db), _user: User = Depends(get_current_user)):
    """Category chips for the catalogue filter."""
    categories = db.scalars(
        select(Product.category).where(Product.is_active.is_(True)).distinct().order_by(Product.category)
    ).all()
    return ItemList[str](items=list(categories))


@admin_router.get("", response_model=Page[ProductResponse])
def admin_list_products(
    search: str | None = Query(None, max_length=100),
    category: str | None = Query(None, max_length=100),
    is_active: bool | None = None,
    page: PageParams = Depends(),
    db: Session = Depends(get_db),
    _user: User = Depends(managers),
):
    stmt = select(Product).order_by(Product.name)
    if search and search.strip():
        pattern = like_pattern(search)
        stmt = stmt.where(or_(
            Product.name.ilike(pattern, escape="\\"),
            Product.description.ilike(pattern, escape="\\"),
        ))
    if category and category.strip():
        stmt = stmt.where(func.lower(Product.category) == category.strip().lower())
    if is_active is not None:
        stmt = stmt.where(Product.is_active.is_(is_active))
    total = count_rows(db, stmt)
    products = db.scalars(stmt.limit(page.page_size).offset(page.offset)).all()
    return Page[ProductResponse](
        items=[ProductResponse.model_validate(p) for p in products],
        total=total, page=page.page, page_size=page.page_size,
    )


@admin_router.post("", response_model=ProductResponse, status_code=status.HTTP_201_CREATED)
def create_product(
    payload: ProductCreate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(managers),
):
    ps.ensure_admin(user, "the product catalogue")
    product = Product(**payload.model_dump(), is_active=True)
    db.add(product)
    db.flush()
    log_action(db, action="product_create", entity_type="product", entity_id=product.product_id,
               user_id=user.user_id, description=product.name, ip_address=_ip(request))
    db.commit()
    db.refresh(product)
    return product


@admin_router.get("/{product_id}", response_model=ProductResponse)
def admin_get_product(product_id: int, db: Session = Depends(get_db), _user: User = Depends(managers)):
    return _get_product_or_404(db, product_id)


@admin_router.patch("/{product_id}", response_model=ProductResponse)
def update_product(
    product_id: int,
    payload: ProductUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(managers),
):
    ps.ensure_admin(user, "the product catalogue")
    product = _get_product_or_404(db, product_id)
    changes = payload.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(422, "At least one field must be provided")
    for field in ("name", "category", "is_active"):
        if field in changes and changes[field] is None:
            raise HTTPException(422, f"{field} cannot be null")
    for field, value in changes.items():
        setattr(product, field, value)
    log_action(db, action="product_update", entity_type="product", entity_id=product_id, user_id=user.user_id,
               description=f"Changed: {', '.join(sorted(changes))}", ip_address=_ip(request))
    db.commit()
    db.refresh(product)
    return product


@admin_router.delete("/{product_id}", status_code=status.HTTP_204_NO_CONTENT)
def deactivate_product(
    product_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(managers),
):
    ps.ensure_admin(user, "the product catalogue")
    """Soft delete: past orders reference this product, so it is never hard-deleted."""
    product = _get_product_or_404(db, product_id)
    product.is_active = False
    log_action(db, action="product_deactivate", entity_type="product", entity_id=product_id,
               user_id=user.user_id, ip_address=_ip(request))
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
