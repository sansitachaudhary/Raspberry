"""
Assign attendants to pantries (admins and pantry managers).

    GET    /admin/attendants                                  every attendant and their pantries
    PUT    /admin/attendants/{user_id}/pantries/{pantry_id}   assign (repeating it is harmless)
    DELETE /admin/attendants/{user_id}/pantries/{pantry_id}   remove the assignment

An attendant sees and runs only their assigned pantries: stock, alerts, the order queue and pickup.
"""
from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.core.deps import require_roles
from app.database.connection import get_db
from app.models.user import User
from app.schemas.pantry_assignment import AttendantView
from app.services import assignment_service
from app.services import pantry_service as ps

router = APIRouter(prefix="/admin/attendants", tags=["Admin: Attendants"])

managers = require_roles(*ps.ADMIN_ROLES)


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None


@router.get("", response_model=list[AttendantView])
def list_attendants(db: Session = Depends(get_db), user: User = Depends(managers)):
    return assignment_service.list_attendants(db)


@router.put("/{user_id}/pantries/{pantry_id}", response_model=AttendantView)
def assign_pantry(
    user_id: int,
    pantry_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(managers),
):
    return assignment_service.assign(db, user, user_id, pantry_id, ip_address=_ip(request))


@router.delete("/{user_id}/pantries/{pantry_id}", response_model=AttendantView)
def unassign_pantry(
    user_id: int,
    pantry_id: int,
    request: Request,
    db: Session = Depends(get_db),
    user: User = Depends(managers),
):
    return assignment_service.unassign(db, user, user_id, pantry_id, ip_address=_ip(request))
