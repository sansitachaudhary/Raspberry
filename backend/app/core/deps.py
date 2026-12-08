from datetime import datetime, timezone

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.security import TokenError, decode_access_token
from app.database.connection import get_db
from app.models.student import Student
from app.models.user import User

# auto_error=False -> we raise our own 401 with a consistent message
bearer_scheme = HTTPBearer(auto_error=False)


def _unauthorized(detail: str = "Not authenticated") -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    if credentials is None:
        raise _unauthorized()

    try:
        payload = decode_access_token(credentials.credentials)
        user_id = int(payload["sub"])
    except (TokenError, ValueError):
        raise _unauthorized("Invalid or expired token")

    # Load the user fresh from the DB on every request: a deactivated user or
    # a changed role takes effect immediately, not when the token expires.
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise _unauthorized("Account not found or deactivated")
    return user


def require_roles(*allowed_roles: str):
    """Usage: Depends(require_roles("admin", "pantry_manager"))"""
    def checker(user: User = Depends(get_current_user)) -> User:
        if user.role not in allowed_roles:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "You do not have permission for this action")
        return user
    return checker


def get_current_student(user: User = Depends(require_roles("student"))) -> Student:
    if user.student is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "No student profile found for this account")
    return user.student

def expire_verification_if_due(student: Student, db: Session) -> None:
    """If a verified student's validity date has passed, mark them expired."""
    valid_until = student.verification_valid_until
    if valid_until is not None and valid_until.tzinfo is None:
        # SQLite test databases return naive values for timezone-aware columns.
        valid_until = valid_until.replace(tzinfo=timezone.utc)
    if (
        student.verification_status == "verified"
        and valid_until is not None
        and valid_until < datetime.now(timezone.utc)
    ):
        student.verification_status = "expired"
        db.commit()

def require_verified_student(
    student: Student = Depends(get_current_student),
    db: Session = Depends(get_db),
) -> Student:
    """Guards pantry scan, catalogue, orders. Enforces FR-06 on the server."""
    expire_verification_if_due(student, db)

    if not student.institutional_email_verified or student.verification_status != "verified":
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            f"Student verification required (current status: {student.verification_status})",
        )
    return student
