from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.core.deps import require_roles
from app.database.connection import get_db
from app.models.user import User
from app.models.admin_university_assignment import AdminUniversityAssignment
from app.models.university import University
from app.schemas.analytics import (DailySales, InventoryPage, OfferUsageReport, WasteReport,
    PantrySales, ProductSales, VerificationStats)
from app.services import analytics_service as analytics
from sqlalchemy import select

router = APIRouter(prefix="/admin/analytics", tags=["Admin Analytics"])
require_admin = require_roles("admin")


def require_analytics_universities(
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> list[int]:
    """Resolve campus scope from persisted assignments; unassigned admins are denied."""
    university_ids = db.scalars(
        select(AdminUniversityAssignment.university_id)
        .join(University, University.university_id == AdminUniversityAssignment.university_id)
        .where(AdminUniversityAssignment.admin_user_id == admin.user_id)
        .order_by(AdminUniversityAssignment.university_id)
    ).all()
    if not university_ids:
        raise HTTPException(403, "No university analytics access is assigned to this admin")
    return list(university_ids)


def _date_range(start_date, end_date):
    if start_date and end_date and start_date > end_date:
        raise HTTPException(422, "start_date must be on or before end_date")


@router.get("/sales/by-pantry", response_model=list[PantrySales])
def sales_by_pantry(start_date: date | None = None, end_date: date | None = None,
                    db: Session = Depends(get_db),
                    university_ids: list[int] = Depends(require_analytics_universities)):
    _date_range(start_date, end_date)
    return analytics.sales_by_pantry(db, university_ids, start_date, end_date)


@router.get("/sales/daily", response_model=list[DailySales])
def daily_sales(start_date: date | None = None, end_date: date | None = None,
                db: Session = Depends(get_db),
                university_ids: list[int] = Depends(require_analytics_universities)):
    _date_range(start_date, end_date)
    return analytics.daily_sales(db, university_ids, start_date, end_date)


@router.get("/products/top", response_model=list[ProductSales])
def top_products(start_date: date | None = None, end_date: date | None = None,
                 pantry_id: int | None = Query(None, gt=0), limit: int = Query(20, ge=1, le=100),
                 db: Session = Depends(get_db),
                 university_ids: list[int] = Depends(require_analytics_universities)):
    _date_range(start_date, end_date)
    return analytics.top_products(db, university_ids, start_date, end_date, pantry_id, limit)


@router.get("/inventory/near-expiry", response_model=InventoryPage)
def near_expiry(page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=100),
                db: Session = Depends(get_db),
                university_ids: list[int] = Depends(require_analytics_universities)):
    items, total = analytics.near_expiry(db, university_ids, page, page_size)
    return {"items": items, "total": total, "page": page, "page_size": page_size}


@router.get("/inventory/waste", response_model=WasteReport)
def waste(page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=100),
          db: Session = Depends(get_db),
          university_ids: list[int] = Depends(require_analytics_universities)):
    expired, batch_total, transactions, transaction_total = analytics.waste_report(
        db, university_ids, page, page_size
    )
    return {"expired_batches": expired, "expired_batch_total": batch_total,
            "wastage_transactions": transactions, "wastage_transaction_total": transaction_total,
            "page": page, "page_size": page_size}


@router.get("/offers/usage", response_model=OfferUsageReport)
def offer_usage(db: Session = Depends(get_db),
                university_ids: list[int] = Depends(require_analytics_universities)):
    items = analytics.offer_usage(db, university_ids)
    return {"items": items, "total": len(items),
            "limitation": "Orders do not record an offer redemption or offer ID; usage counts and discount attribution are unavailable."}


@router.get("/verifications", response_model=VerificationStats)
def verification_stats(db: Session = Depends(get_db),
                       university_ids: list[int] = Depends(require_analytics_universities)):
    return analytics.verification_stats(db, university_ids)
