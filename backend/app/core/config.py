
from typing import Literal

from pydantic import SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    DB_HOST: str
    DB_PORT: int = 5432
    DB_NAME: str
    DB_USER: str
    DB_PASSWORD: str
     # --- Auth / JWT ---
    JWT_SECRET_KEY: str
    JWT_ALGORITHM: str = "HS256"
    JWT_ISSUER: str = "campus-pantry-api"
    JWT_AUDIENCE: str = "campus-pantry-app"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60


    
    # --- Rate limits (per server process) ---
    RATE_LIMIT_ENABLED: bool = True
    LOGIN_LIMIT_PER_IP: int = 20            # login attempts per IP per minute
    LOGIN_FAILURES_PER_EMAIL: int = 5       # wrong passwords per account ...
    LOGIN_FAILURE_WINDOW_MINUTES: int = 15  # ... in this many minutes
    REGISTER_LIMIT_PER_IP: int = 20         # sign-ups per IP per hour

    # --- Payment webhook security ---
    PAYMENT_WEBHOOK_SECRET: str | None = None

    # --- Student verification ---
    OTP_EXPIRE_MINUTES: int = 10
    OTP_MAX_ATTEMPTS: int = 5
    OTP_LOCKOUT_MINUTES: int = 15
    MAX_VERIFICATION_ATTEMPTS: int = 5
    VERIFICATION_VALID_DAYS: int = 365
    UPLOAD_DIR: str = "uploads/id_cards"
    MAX_UPLOAD_MB: int = 5
    ID_CARD_ALLOWED_FORMATS: str = "JPEG,PNG"
    ID_CARD_MAX_PIXELS: int = 20_000_000
    APP_ENV: Literal["development", "test", "staging", "production"] = "production"
    EMAIL_DEBUG: bool = False
    OTP_RESEND_COOLDOWN_SECONDS: int = 60
    TESSERACT_CMD: str | None = None   # full path to tesseract.exe; None = use PATH

    # --- Pantries, inventory & alerts (Backend 2) ---
    PANTRY_TIMEZONE: str = "Asia/Kolkata"     # opening hours and expiry dates are local time
    PANTRY_QR_PREFIX: str = "SCP-PANTRY:"     # QR content = prefix + pantry.qr_token
    NEAR_EXPIRY_DAYS: int = 7                 # "near expiry" alert window
    DISCREPANCY_LOOKBACK_DAYS: int = 7        # how far back reconciliation alerts look

    # --- Background jobs ---
    # Run the reservation-expiry job inside the API process. Safe with several
    # uvicorn workers (the job uses SKIP LOCKED). Set to false if you run
    # `python -m app.workers.reservation_worker` as its own process instead.
    RUN_RESERVATION_WORKER: bool = True
    RESERVATION_EXPIRY_INTERVAL_SECONDS: int = 60

    # --- Demo payments ---
    # POST /orders/{id}/pay marks an order paid without a real gateway, so the
    # prototype can be demonstrated end to end. Never turn this on in production.
    DEMO_PAYMENTS_ENABLED: bool = False


    # SMTP credentials come only from environment variables / the private .env.
    SMTP_HOST: str | None = None
    SMTP_PORT: int = 587
    SMTP_USERNAME: str | None = None
    SMTP_PASSWORD: SecretStr | None = None
    SMTP_FROM_EMAIL: str | None = None
    SMTP_USE_STARTTLS: bool = True
    SMTP_USE_SSL: bool = False
    SMTP_TIMEOUT_SECONDS: int = 10
    # --- Frontend ---
    CORS_ORIGINS: list[str] = ["http://localhost:5173"]

    @field_validator("SMTP_HOST", "SMTP_USERNAME", "SMTP_FROM_EMAIL", mode="before")
    @classmethod
    def empty_smtp_text_is_unset(cls, value):
        return value.strip() or None if isinstance(value, str) else value

    @field_validator("SMTP_PASSWORD", mode="before")
    @classmethod
    def empty_smtp_password_is_unset(cls, value):
        return value or None if isinstance(value, str) and not value.strip() else value

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore"
    )

    @model_validator(mode="after")
    def validate_verification_settings(self):
        if self.EMAIL_DEBUG and self.APP_ENV not in ("development", "test"):
            raise ValueError("EMAIL_DEBUG can only be enabled in development or test")
        if self.SMTP_USE_SSL and self.SMTP_USE_STARTTLS:
            raise ValueError("Configure SMTP_USE_SSL or SMTP_USE_STARTTLS, not both")
        if bool(self.SMTP_USERNAME) != bool(self.SMTP_PASSWORD):
            raise ValueError("SMTP_USERNAME and SMTP_PASSWORD must be configured together")
        if self.ID_CARD_MAX_PIXELS <= 0 or self.MAX_UPLOAD_MB <= 0:
            raise ValueError("Document upload limits must be positive")
        if self.OTP_MAX_ATTEMPTS <= 0 or self.OTP_LOCKOUT_MINUTES <= 0:
            raise ValueError("OTP attempt and lockout limits must be positive")
        if self.APP_ENV == "production" and (self.SMTP_HOST or self.SMTP_FROM_EMAIL):
            if not (self.SMTP_USE_SSL or self.SMTP_USE_STARTTLS):
                raise ValueError("Production SMTP must use SSL or STARTTLS")
        return self


settings = Settings()
