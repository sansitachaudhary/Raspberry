"""
Assigning attendants to pantries.

An attendant can see and run (stock, order queue, pickup) only the pantries they are
assigned to: pantry_service.attendant_pantry_ids reads this table. Admins and pantry
managers keep access to every pantry.
"""
from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.pantry import Pantry
from app.models.pantry_assignment import PantryAssignment
from app.models.user import User
from app.schemas.pantry_assignment import AssignedPantry, AttendantView
from app.services import pantry_service as ps
from app.services.audit import log_action


def _assigned_pantries(db: Session, user_ids: list[int]) -> dict[int, list[AssignedPantry]]:
    rows = db.execute(
        select(PantryAssignment.user_id, Pantry.pantry_id, Pantry.code, Pantry.name)
        .join(Pantry, Pantry.pantry_id == PantryAssignment.pantry_id)
        .where(PantryAssignment.user_id.in_(user_ids))
        .order_by(Pantry.name)
    ).all()
    by_user: dict[int, list[AssignedPantry]] = {uid: [] for uid in user_ids}
    for user_id, pantry_id, code, name in rows:
        by_user[user_id].append(AssignedPantry(pantry_id=pantry_id, code=code, name=name))
    return by_user


def _views(db: Session, users: list[User]) -> list[AttendantView]:
    pantries = _assigned_pantries(db, [u.user_id for u in users])
    return [
        AttendantView(user_id=u.user_id, name=u.name, email=u.email, is_active=u.is_active,
                      pantries=pantries[u.user_id])
        for u in users
    ]


def list_attendants(db: Session) -> list[AttendantView]:
    users = db.scalars(select(User).where(User.role == "attendant").order_by(User.name, User.user_id)).all()
    return _views(db, list(users))


def _attendant_or_error(db: Session, user_id: int) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
    if user.role != "attendant":
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Only attendant accounts are assigned to pantries. Admins and pantry managers already see every pantry.",
        )
    return user


def _find(db: Session, user_id: int, pantry_id: int) -> PantryAssignment | None:
    return db.scalar(
        select(PantryAssignment).where(
            PantryAssignment.user_id == user_id, PantryAssignment.pantry_id == pantry_id
        )
    )


def assign(db: Session, actor: User, user_id: int, pantry_id: int, ip_address: str | None = None) -> AttendantView:
    """Assigning someone who is already assigned changes nothing."""
    attendant = _attendant_or_error(db, user_id)
    pantry = ps.get_pantry_or_404(db, pantry_id)
    if _find(db, user_id, pantry_id) is None:
        db.add(PantryAssignment(user_id=user_id, pantry_id=pantry_id, assigned_by=actor.user_id))
        log_action(db, action="attendant_assigned", entity_type="pantry", entity_id=pantry_id,
                   user_id=actor.user_id, ip_address=ip_address,
                   description=f"{attendant.name} assigned to {pantry.name}")
        try:
            db.commit()
        except IntegrityError:
            db.rollback()   # assigned at the same moment by someone else: same result
    return _views(db, [attendant])[0]


def unassign(db: Session, actor: User, user_id: int, pantry_id: int, ip_address: str | None = None) -> AttendantView:
    """Removing an assignment that doesn't exist changes nothing."""
    attendant = _attendant_or_error(db, user_id)
    pantry = ps.get_pantry_or_404(db, pantry_id)
    assignment = _find(db, user_id, pantry_id)
    if assignment is not None:
        db.delete(assignment)
        log_action(db, action="attendant_unassigned", entity_type="pantry", entity_id=pantry_id,
                   user_id=actor.user_id, ip_address=ip_address,
                   description=f"{attendant.name} removed from {pantry.name}")
        db.commit()
    return _views(db, [attendant])[0]
