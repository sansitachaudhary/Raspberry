"""OTP email delivery. Debug codes are available only in isolated dev/test mode."""
from email.message import EmailMessage
import logging
import smtplib
import ssl

from app.core.config import settings

logger = logging.getLogger("campus_pantry.email")


class EmailDeliveryError(RuntimeError):
    """Raised when the configured email provider cannot accept a message."""


def send_otp_email(to_email: str, code: str) -> None:
    if settings.EMAIL_DEBUG and settings.APP_ENV in ("development", "test"):
        logger.info("Development OTP for %s: %s", to_email, code)
        return

    if not settings.SMTP_HOST or not settings.SMTP_FROM_EMAIL:
        raise EmailDeliveryError("Email delivery is not configured")

    message = EmailMessage()
    message["Subject"] = "Your Campus Pantry verification code"
    message["From"] = settings.SMTP_FROM_EMAIL
    message["To"] = to_email
    message.set_content(
        f"Your Campus Pantry verification code is {code}. "
        f"It expires in {settings.OTP_EXPIRE_MINUTES} minutes. "
        "If you did not request this code, you can ignore this email."
    )

    try:
        if settings.SMTP_USE_SSL:
            with smtplib.SMTP_SSL(
                settings.SMTP_HOST,
                settings.SMTP_PORT,
                timeout=settings.SMTP_TIMEOUT_SECONDS,
                context=ssl.create_default_context(),
            ) as server:
                _authenticate_and_send(server, message)
        else:
            with smtplib.SMTP(
                settings.SMTP_HOST,
                settings.SMTP_PORT,
                timeout=settings.SMTP_TIMEOUT_SECONDS,
            ) as server:
                server.ehlo()
                if settings.SMTP_USE_STARTTLS:
                    server.starttls(context=ssl.create_default_context())
                    server.ehlo()
                _authenticate_and_send(server, message)
    except (OSError, smtplib.SMTPException) as exc:
        # Do not include the OTP or provider response in logs/errors.
        logger.warning("OTP email delivery failed for recipient domain %s", to_email.rpartition("@")[2])
        raise EmailDeliveryError("Email provider rejected or could not deliver the message") from exc


def _authenticate_and_send(server: smtplib.SMTP, message: EmailMessage) -> None:
    if settings.SMTP_USERNAME and settings.SMTP_PASSWORD:
        server.login(settings.SMTP_USERNAME, settings.SMTP_PASSWORD.get_secret_value())
    server.send_message(message)
