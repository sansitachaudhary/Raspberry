"""
Assign pantry managers and attendants to pantries.

    GET    /admin/pantry-staff                                  managers and attendants, with their pantries
    PUT    /admin/pantry-staff/{user_id}/pantries/{pantry_id}   assign (repeating it is harmless)
    DELETE /admin/pantry-staff/{user_id}/pantries/{pantry_id}   remove the assignment

Managers and attendants see and run only their assigned pantries: stock, alerts, offers,
restock orders, the order queue and pickup. Admins can assign anyone. A pantry manager can
assign attendants, and only at pantries they manage.
"""
from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.core.deps import require_roles
from app.database.connection import get_db
from app.models.user import User
from app.schemas.pantry_assignment import StaffView
from app.services import assignment_service
from app.services import pantry_service as ps

router = APIRouter(prefix="/admin/pantry-staff", tags=["Admin: Pantry staff"])

managers = require_roles(*ps.ADMIN_ROLES)


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None


@router.get("", response_model=list[StaffView])
def list_staff(db: Session = Depends(get_db), user: User = Depends(managers)):
    return assignment_service.list_staff(db, user)


@router.put("/{user_id}/pantries/{pantry_id}", response_model=StaffView)
def assign_pantry(
    user_id: int,
    pantry_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(managers),
):
    return assignment_service.assign(db, user, user_id, pantry_id, ip_address=_ip(request))


@router.delete("/{user_id}/pantries/{pantry_id}", response_model=StaffView)
def unassign_pantry(
    user_id: int,
    pantry_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(managers),
):
    return assignment_service.unassign(db, user, user_id, pantry_id, ip_address=_ip(request))
