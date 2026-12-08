"""Secure SMTP + App Password email sender backed by Windows Credential Manager."""

from __future__ import annotations

import asyncio
import mimetypes
import re
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr
from pathlib import Path

from pydantic import SecretStr

from dot.config.secrets import CredentialUnavailable, Secrets
from dot.config.settings import EmailSettings
from dot.security.permissions import Blocked

EMAIL_VAULT_SLOT = "smtp-password"
MAX_ATTACHMENT_BYTES = 25 * 1024 * 1024

SMTP_PRESETS: dict[str, dict[str, object]] = {
    "gmail": {"label": "Gmail (App Password)", "host": "smtp.gmail.com", "port": 587, "security": "starttls"},
    "outlook": {"label": "Outlook / Hotmail / Live", "host": "smtp-mail.outlook.com", "port": 587, "security": "starttls"},
    "yahoo": {"label": "Yahoo Mail", "host": "smtp.mail.yahoo.com", "port": 465, "security": "ssl"},
    "zoho": {"label": "Zoho Mail", "host": "smtp.zoho.com", "port": 587, "security": "starttls"},
    "custom": {"label": "Custom SMTP server", "host": "", "port": 587, "security": "starttls"},
}

_EMAIL_RE = re.compile(r"^[^@\s<>\"'\r\n\0]+@[^@\s<>\"'\r\n\0]+\.[^@\s<>\"'\r\n\0]+$")
_HOST_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$")


class EmailSendError(Blocked):
    """Raised when email settings are incomplete or SMTP delivery fails."""


def save_smtp_password(password: str) -> None:
    """Save or clear the SMTP password / App Password in Windows Credential Manager."""
    cleaned = password.strip()
    vault = Secrets()
    if not cleaned:
        vault.remove(EMAIL_VAULT_SLOT)
        return
    if any(ch in cleaned for ch in ("\r", "\n", "\0")) or not cleaned.isprintable():
        raise ValueError("Invalid SMTP password format.")
    vault.write(EMAIL_VAULT_SLOT, SecretStr(cleaned))


def read_smtp_password() -> str | None:
    try:
        secret = Secrets().read(EMAIL_VAULT_SLOT)
        return secret.get_secret_value() if secret else None
    except CredentialUnavailable:
        return None


def has_smtp_password() -> bool:
    return bool(read_smtp_password())


def validate_header_text(value: str, field: str, *, allow_empty: bool = False) -> str:
    cleaned = value.strip()
    if not allow_empty and not cleaned:
        raise Blocked(f"Email {field} cannot be empty.")
    if any(ch in cleaned for ch in ("\r", "\n", "\0")):
        raise Blocked(f"Email {field} contains invalid control characters.")
    return cleaned


def validate_email_address(address: str) -> str:
    cleaned = validate_header_text(address, "address")
    if len(cleaned) > 254 or not _EMAIL_RE.fullmatch(cleaned):
        raise Blocked(f"Invalid email address: '{cleaned}'.")
    return cleaned


def parse_recipients(raw: str) -> list[str]:
    parts = [part.strip() for part in re.split(r"[,;]+", raw) if part.strip()]
    if not parts:
        raise Blocked("Provide at least one recipient email address.")
    if len(parts) > 20:
        raise Blocked("Too many recipients (maximum 20 per message).")
    return [validate_email_address(part) for part in parts]


def validate_smtp_host(host: str) -> str:
    cleaned = host.strip()
    if not cleaned or not _HOST_RE.fullmatch(cleaned):
        raise Blocked("Invalid SMTP server hostname.")
    return cleaned


def _send_sync(
    host: str,
    port: int,
    security: str,
    sender_email: str,
    password: str,
    msg: EmailMessage,
) -> None:
    ctx = ssl.create_default_context()
    try:
        if security == "ssl":
            with smtplib.SMTP_SSL(host, port, timeout=25, context=ctx) as server:
                server.ehlo()
                server.login(sender_email, password)
                server.send_message(msg)
        else:
            with smtplib.SMTP(host, port, timeout=25) as server:
                server.ehlo()
                server.starttls(context=ctx)
                server.ehlo()
                server.login(sender_email, password)
                server.send_message(msg)
    except smtplib.SMTPAuthenticationError as exc:
        raise EmailSendError(
            "SMTP authentication failed. Check your sender email and App Password (Gmail requires a 16-character App Password)."
        ) from exc
    except smtplib.SMTPRecipientsRefused as exc:
        raise EmailSendError("Recipient address was rejected by the SMTP server.") from exc
    except (smtplib.SMTPException, ssl.SSLError, TimeoutError, OSError) as exc:
        raise EmailSendError(f"SMTP delivery failed: {exc}") from exc


async def send_smtp_email(
    cfg: EmailSettings,
    to: str,
    subject: str,
    body: str,
    *,
    attachment_path: Path | None = None,
    password: str | None = None,
) -> str:
    """Validate inputs, attach optional file, and send email via TLS-protected SMTP."""
    if not cfg.sender_email.strip():
        raise EmailSendError(
            "Configure your sender email and App Password in Settings -> Email first."
        )
    sender_email = validate_email_address(cfg.sender_email)
    host = validate_smtp_host(cfg.smtp_host)
    sender_name = validate_header_text(cfg.sender_name, "sender name", allow_empty=True)
    recipients = parse_recipients(to)
    clean_subject = validate_header_text(subject, "subject")
    if "\0" in body or not body.strip():
        raise Blocked("Email body cannot be empty.")

    secret = password if password is not None else await asyncio.to_thread(read_smtp_password)
    if not secret:
        raise EmailSendError(
            "SMTP App Password missing. Save it in Settings -> Email first."
        )

    msg = EmailMessage()
    msg["From"] = formataddr((sender_name, sender_email)) if sender_name else sender_email
    msg["To"] = ", ".join(recipients)
    msg["Subject"] = clean_subject
    msg.set_content(body)

    if attachment_path is not None:
        if not attachment_path.is_file():
            raise Blocked("Attachment file does not exist.")
        size = attachment_path.stat().st_size
        if size > MAX_ATTACHMENT_BYTES:
            raise Blocked("Attachment exceeds the 25 MB SMTP limit.")
        ctype, encoding = mimetypes.guess_type(str(attachment_path))
        if ctype is None or encoding is not None:
            maintype, subtype = "application", "octet-stream"
        else:
            maintype, subtype = ctype.split("/", 1)
        msg.add_attachment(
            attachment_path.read_bytes(),
            maintype=maintype,
            subtype=subtype,
            filename=attachment_path.name,
        )

    await asyncio.to_thread(
        _send_sync, host, cfg.smtp_port, cfg.security, sender_email, secret, msg
    )
    attached = f" with attachment '{attachment_path.name}'" if attachment_path else ""
    return f"Email sent to {', '.join(recipients)}{attached}."
