from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.deps import get_current_user
from app.core.config import settings
from app.core.rate_limit import client_ip, limiter
from app.core.security import create_access_token, hash_password, verify_password
from app.database.connection import get_db
from app.models.hostel import Hostel
from app.models.student import Student
from app.models.university import University
from app.models.user import User
from app.schemas.auth import LoginRequest, MeResponse, StudentRegisterRequest, TokenResponse
from app.schemas.user import UserResponse
from app.services.audit import log_action
from app.schemas.student import StudentProfile

router = APIRouter(prefix="/auth", tags=["Auth"])

# Used when the email doesn't exist, so a wrong email takes as long as a wrong
# password. Otherwise attackers could time responses to find registered emails.
_DUMMY_HASH = hash_password("timing-equaliser-not-a-real-password")


def _token_response(user: User) -> TokenResponse:
    token, expires_in = create_access_token(user.user_id, user.role)
    return TokenResponse(
        access_token=token,
        expires_in=expires_in,
        user=UserResponse.model_validate(user),
        verification_status=user.student.verification_status if user.student else None,
                student=StudentProfile.from_student(user.student) if user.student else None,   
    )


@router.post("/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
def register_student(payload: StudentRegisterRequest, request: Request, db: Session = Depends(get_db)):
    limiter.hit(f"register-ip:{client_ip(request)}", settings.REGISTER_LIMIT_PER_IP, 3600)
    email = payload.email.lower()

    if db.scalar(select(User).where(User.email == email)):
        raise HTTPException(status.HTTP_409_CONFLICT, "An account with this email already exists")

    university = db.get(University, payload.university_id)
    if not university:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Selected university does not exist")

    if payload.hostel_id is not None:
        hostel = db.get(Hostel, payload.hostel_id)
        if not hostel or hostel.university_id != university.university_id:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Hostel does not belong to the selected university")

    roll_taken = db.scalar(select(Student).where(
        Student.university_id == university.university_id,
        Student.enrollment_number == payload.student_roll_no,
    ))
    if roll_taken:
        raise HTTPException(status.HTTP_409_CONFLICT, "This enrollment number is already registered")

    user = User(
        name=payload.name,
        email=email,
        password_hash=hash_password(payload.password),
        role="student",   # never taken from the request: nobody can self-register as admin
    )
    user.student = Student(
        university_id=university.university_id,
        hostel_id=payload.hostel_id,
        enrollment_number=payload.student_roll_no,
        verification_status="pending",
    )
    db.add(user)

    try:
        db.flush()   # assigns user_id so the audit row can reference it
        log_action(db, action="register", entity_type="user", entity_id=user.user_id,
                   user_id=user.user_id, ip_address=request.client.host if request.client else None)
        db.commit()
    except IntegrityError:
        # two identical sign-ups at the same moment: the DB unique constraint wins
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Email or enrollment number already registered")

    db.refresh(user)
    return _token_response(user)


@router.post("/login", response_model=TokenResponse)
def login(payload: LoginRequest, request: Request, db: Session = Depends(get_db)):
    email = payload.email.lower()
    # Two limits: one per IP (one attacker trying many accounts) and one per account
    # (many IPs guessing one password). Campus Wi-Fi shares an IP, so the IP limit is generous.
    limiter.hit(f"login-ip:{client_ip(request)}", settings.LOGIN_LIMIT_PER_IP, 60)
    failure_key = f"login-fail:{email}"
    failure_window = settings.LOGIN_FAILURE_WINDOW_MINUTES * 60
    limiter.check(failure_key, settings.LOGIN_FAILURES_PER_EMAIL, failure_window)

    user = db.scalar(select(User).where(User.email == email))

    password_ok = verify_password(payload.password, user.password_hash if user else _DUMMY_HASH)
    if not user or not password_ok:
        limiter.record(failure_key, failure_window)
        # same message either way: don't reveal which emails are registered
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid email or password")

    limiter.clear(failure_key)   # a correct password wipes earlier mistakes

    if not user.is_active:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This account has been deactivated")

    log_action(db, action="login", entity_type="user", entity_id=user.user_id,
               user_id=user.user_id, ip_address=request.client.host if request.client else None)
    db.commit()
    return _token_response(user)

@router.get("/me", response_model=MeResponse)
def read_me(user: User = Depends(get_current_user)):
    return MeResponse(
                student=StudentProfile.from_student(user.student) if user.student else None,
        user=UserResponse.model_validate(user),
        verification_status=user.student.verification_status if user.student else None,
    )