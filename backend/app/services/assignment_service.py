"""
Assigning pantry staff (pantry managers and attendants) to pantries.

Managers and attendants see and run only the pantries they are assigned to:
pantry_service.managed_pantry_ids reads this table. Admins see every pantry.

Who may change assignments:
- admins: anyone, at any pantry;
- pantry managers: attendants only, and only at pantries they manage themselves.
  They can't assign managers, so they can't widen anyone's access beyond their own.
"""
from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.pantry import Pantry
from app.models.pantry_assignment import PantryAssignment
from app.models.user import User
from app.schemas.pantry_assignment import AssignedPantry, StaffView
from app.services import pantry_service as ps
from app.services.audit import log_action


def _assigned_pantries(db: Session, user_ids: list[int], visible: set[int] | None) -> dict[int, list[AssignedPantry]]:
    stmt = (
        select(PantryAssignment.user_id, Pantry.pantry_id, Pantry.code, Pantry.name)
        .join(Pantry, Pantry.pantry_id == PantryAssignment.pantry_id)
        .where(PantryAssignment.user_id.in_(user_ids))
        .order_by(Pantry.name)
    )
    if visible is not None:
        stmt = stmt.where(Pantry.pantry_id.in_(visible))
    by_user: dict[int, list[AssignedPantry]] = {uid: [] for uid in user_ids}
    for user_id, pantry_id, code, name in db.execute(stmt).all():
        by_user[user_id].append(AssignedPantry(pantry_id=pantry_id, code=code, name=name))
    return by_user


def _views(db: Session, actor: User, users: list[User]) -> list[StaffView]:
    # A manager sees only the part of each person's assignments that is at their own pantries.
    pantries = _assigned_pantries(db, [u.user_id for u in users], ps.managed_pantry_ids(db, actor))
    return [
        StaffView(user_id=u.user_id, name=u.name, email=u.email, role=u.role, is_active=u.is_active,
                  pantries=pantries[u.user_id])
        for u in users
    ]


def list_staff(db: Session, actor: User) -> list[StaffView]:
    """Admins see managers and attendants; managers see attendants (the people they can assign)."""
    roles = ps.ASSIGNABLE_ROLES if actor.role == "admin" else ("attendant",)
    users = db.scalars(
        select(User).where(User.role.in_(roles)).order_by(User.role, User.name, User.user_id)
    ).all()
    return _views(db, actor, list(users))


def _check_change(db: Session, actor: User, user_id: int, pantry_id: int) -> tuple[User, Pantry]:
    target = db.get(User, user_id)
    if target is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "User not found")
    if target.role not in ps.ASSIGNABLE_ROLES:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Only pantry managers and attendants are assigned to pantries. Admins already see every pantry.",
        )
    pantry = ps.get_pantry_or_404(db, pantry_id)
    if actor.role != "admin":
        if target.role != "attendant":
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Only admins can assign pantry managers")
        ps.ensure_can_manage_pantry(db, actor, pantry_id)
    return target, pantry


def _find(db: Session, user_id: int, pantry_id: int) -> PantryAssignment | None:
    return db.scalar(
        select(PantryAssignment).where(
            PantryAssignment.user_id == user_id, PantryAssignment.pantry_id == pantry_id
        )
    )


def assign(db: Session, actor: User, user_id: int, pantry_id: int, ip_address: str | None = None) -> StaffView:
    """Assigning someone who is already assigned changes nothing."""
    target, pantry = _check_change(db, actor, user_id, pantry_id)
    if _find(db, user_id, pantry_id) is None:
        db.add(PantryAssignment(user_id=user_id, pantry_id=pantry_id, assigned_by=actor.user_id))
        log_action(db, action="pantry_staff_assigned", entity_type="pantry", entity_id=pantry_id,
                   user_id=actor.user_id, ip_address=ip_address,
                   description=f"{target.name} ({target.role}) assigned to {pantry.name}")
        try:
            db.commit()
        except IntegrityError:
            db.rollback()   # assigned at the same moment by someone else: same result
    return _views(db, actor, [target])[0]


def unassign(db: Session, actor: User, user_id: int, pantry_id: int, ip_address: str | None = None) -> StaffView:
    """Removing an assignment that doesn't exist changes nothing."""
    target, pantry = _check_change(db, actor, user_id, pantry_id)
    assignment = _find(db, user_id, pantry_id)
    if assignment is not None:
        db.delete(assignment)
        log_action(db, action="pantry_staff_unassigned", entity_type="pantry", entity_id=pantry_id,
                   user_id=actor.user_id, ip_address=ip_address,
                   description=f"{target.name} ({target.role}) removed from {pantry.name}")
        db.commit()
    return _views(db, actor, [target])[0]
