import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.services import email_sender


def base_settings(**overrides):
    values = {
        "DB_HOST": "localhost",
        "DB_NAME": "test_db",
        "DB_USER": "test",
        "DB_PASSWORD": "test",
        "JWT_SECRET_KEY": "test-secret-key",
        # _env_file=None skips .env, but environment variables still apply (CI sets
        # EMAIL_DEBUG=true), so pin the default here. A test can still override it.
        "EMAIL_DEBUG": False,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)

def test_production_rejects_configured_smtp_without_tls():
    with pytest.raises(ValidationError, match="Production SMTP must use SSL or STARTTLS"):
        base_settings(
            APP_ENV="production",
            SMTP_HOST="smtp.example.test",
            SMTP_FROM_EMAIL="noreply@example.test",
            SMTP_USE_STARTTLS=False,
            SMTP_USE_SSL=False,
        )


def test_production_accepts_starttls_or_ssl():
    assert base_settings(APP_ENV="production", SMTP_HOST="smtp.example.test", SMTP_FROM_EMAIL="noreply@example.test", SMTP_USE_STARTTLS=True, SMTP_USE_SSL=False)
    assert base_settings(APP_ENV="production", SMTP_HOST="smtp.example.test", SMTP_FROM_EMAIL="noreply@example.test", SMTP_USE_STARTTLS=False, SMTP_USE_SSL=True)


def test_ssl_and_starttls_are_mutually_exclusive():
    with pytest.raises(ValidationError, match="Configure SMTP_USE_SSL or SMTP_USE_STARTTLS"):
        base_settings(SMTP_USE_STARTTLS=True, SMTP_USE_SSL=True)


def test_development_can_run_without_smtp_transport():
    assert base_settings(APP_ENV="development", EMAIL_DEBUG=True)


def test_production_cannot_enable_debug_otp():
    with pytest.raises(ValidationError, match="EMAIL_DEBUG can only be enabled"):
        base_settings(APP_ENV="production", EMAIL_DEBUG=True)


def test_production_delivery_does_not_log_otp_or_smtp_credentials(monkeypatch, caplog):
    from app.core.config import settings

    monkeypatch.setattr(settings, "APP_ENV", "production")
    monkeypatch.setattr(settings, "EMAIL_DEBUG", False)
    monkeypatch.setattr(settings, "SMTP_HOST", "smtp.example.test")
    monkeypatch.setattr(settings, "SMTP_FROM_EMAIL", "noreply@example.test")
    monkeypatch.setattr(settings, "SMTP_USERNAME", "private-user")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", type("Password", (), {"get_secret_value": lambda self: "private-password"})())
    monkeypatch.setattr(settings, "SMTP_USE_SSL", False)
    monkeypatch.setattr(settings, "SMTP_USE_STARTTLS", True)

    class FakeSMTP:
        def __init__(self, *_args, **_kwargs): pass
        def __enter__(self): return self
        def __exit__(self, *_args): pass
        def ehlo(self): pass
        def starttls(self, **_kwargs): pass
        def login(self, *_args): pass
        def send_message(self, _message): pass

    monkeypatch.setattr(email_sender.smtplib, "SMTP", FakeSMTP)
    caplog.set_level("INFO", logger="campus_pantry.email")
    email_sender.send_otp_email("student@gbu.ac.in", "654321")
    assert "654321" not in caplog.text
    assert "private-user" not in caplog.text
    assert "private-password" not in caplog.text
