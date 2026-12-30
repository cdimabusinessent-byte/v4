"""Small email helper for password-reset delivery.

This module is intentionally dependency-free: it uses the standard
``smtplib`` and reads its settings from environment variables. When
``SMTP_HOST`` is not set, no sender is wired and the password-reset
endpoint keeps its silent behaviour.
"""

from __future__ import annotations

import os
import smtplib
from email.message import EmailMessage
from typing import Callable


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def build_password_reset_deliverer() -> Callable[[str, str], None] | None:
    host = _env("SMTP_HOST")
    if not host:
        return None

    port = int(_env("SMTP_PORT", "587") or "587")
    username = _env("SMTP_USERNAME")
    password = _env("SMTP_PASSWORD")
    sender = _env("SMTP_FROM", username or "no-reply@localhost")
    use_tls = _env("SMTP_USE_TLS", "true").lower() not in {"0", "false", "no"}

    def deliver(email: str, token: str) -> None:
        message = EmailMessage()
        message["Subject"] = "Password reset"
        message["From"] = sender
        message["To"] = email
        message.set_content(
            "Use this token to reset your password: " + token + "\n"
            "If you did not request this, ignore this email."
        )
        with smtplib.SMTP(host, port, timeout=15) as smtp:
            if use_tls:
                smtp.starttls()
            if username or password:
                smtp.login(username, password)
            smtp.send_message(message)

    return deliver


def build_member_invite_deliverer() -> Callable[[str, str, str, str], None] | None:
    """Return a sender for member invite emails, or None when SMTP is off."""
    host = _env("SMTP_HOST")
    if not host:
        return None

    port = int(_env("SMTP_PORT", "587") or "587")
    username = _env("SMTP_USERNAME")
    password = _env("SMTP_PASSWORD")
    sender = _env("SMTP_FROM", username or "no-reply@localhost")
    use_tls = _env("SMTP_USE_TLS", "true").lower() not in {"0", "false", "no"}
    app_name = _env("APP_NAME", "Beacon")

    def deliver(email: str, invite_url: str, role: str, workspace_name: str) -> None:
        message = EmailMessage()
        message["Subject"] = f"You are invited to {workspace_name or app_name}"
        message["From"] = sender
        message["To"] = email
        message.set_content(
            f"You have been invited to join {workspace_name or app_name} as {role}.\n"
            f"Open this link to accept: {invite_url}\n"
            "If you did not expect this invite, ignore this email."
        )
        with smtplib.SMTP(host, port, timeout=15) as smtp:
            if use_tls:
                smtp.starttls()
            if username or password:
                smtp.login(username, password)
            smtp.send_message(message)

    return deliver


def build_mfa_recovery_deliverer() -> Callable[[str, list[str]], None] | None:
    host = _env("SMTP_HOST")
    if not host:
        return None

    port = int(_env("SMTP_PORT", "587") or "587")
    username = _env("SMTP_USERNAME")
    password = _env("SMTP_PASSWORD")
    sender = _env("SMTP_FROM", username or "no-reply@localhost")
    use_tls = _env("SMTP_USE_TLS", "true").lower() not in {"0", "false", "no"}

    def deliver(email: str, codes: list[str]) -> None:
        message = EmailMessage()
        message["Subject"] = "MFA recovery codes"
        message["From"] = sender
        message["To"] = email
        message.set_content("Your new recovery codes:\n" + "\n".join(codes))
        with smtplib.SMTP(host, port, timeout=15) as smtp:
            if use_tls:
                smtp.starttls()
            if username or password:
                smtp.login(username, password)
            smtp.send_message(message)

    return deliver
