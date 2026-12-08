from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.deps import get_current_user
from app.database.connection import get_db
from app.models.notification import Notification
from app.models.user import User
from app.schemas.notification import NotificationResponse
from app.services.notification_service import mark_read

router = APIRouter(prefix="/notifications", tags=["Notifications"])


class NotificationPage(BaseModel):
    items: list[NotificationResponse]
    total: int
    page: int
    page_size: int


class MarkAllReadResponse(BaseModel):
    updated: int


@router.get("", response_model=NotificationPage)
def list_notifications(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    unread_only: bool = False,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    stmt = select(Notification).where(Notification.user_id == user.user_id)
    if unread_only:
        stmt = stmt.where(Notification.is_read.is_(False))
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    items = db.scalars(stmt.order_by(Notification.created_at.desc(), Notification.notification_id.desc())
                       .offset((page - 1) * page_size).limit(page_size)).all()
    return NotificationPage(items=items, total=total, page=page, page_size=page_size)


@router.patch("/{notification_id}/read", response_model=NotificationResponse)
def read_notification(
    notification_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    item = db.scalar(select(Notification).where(
        Notification.notification_id == notification_id,
        Notification.user_id == user.user_id,
    ))
    if item is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Notification not found")
    mark_read(db, item)
    db.commit()
    db.refresh(item)
    return item


@router.patch("/read-all", response_model=MarkAllReadResponse)
def read_all_notifications(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    result = db.execute(update(Notification).where(
        Notification.user_id == user.user_id,
        Notification.is_read.is_(False),
    ).values(is_read=True, read_at=datetime.now(timezone.utc)))
    db.commit()
    return MarkAllReadResponse(updated=result.rowcount or 0)
