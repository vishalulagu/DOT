"""Google Gmail OAuth 2.0 (PKCE + Loopback) and Gmail REST API tools backed by Windows DPAPI."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import html
import json
import mimetypes
import os
import re
import secrets
import tempfile
import time
import urllib.parse
import webbrowser
from collections.abc import Callable
from contextlib import suppress
from email.message import EmailMessage
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx
import win32crypt  # type: ignore[import-untyped]

from dot.config.secrets import CredentialUnavailable
from dot.security.permissions import Blocked

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_REVOKE_URL = "https://oauth2.googleapis.com/revoke"
GMAIL_API_BASE = "https://gmail.googleapis.com/gmail/v1"
GMAIL_SCOPES = (
    "https://www.googleapis.com/auth/gmail.modify "
    "https://www.googleapis.com/auth/gmail.send "
    "openid email"
)
MAX_ATTACHMENT_BYTES = 25 * 1024 * 1024

_REFRESH_LOCKS: dict[Path, asyncio.Lock] = {}
_EMAIL_RE = re.compile(r"^[^@\s<>\"'\r\n\0]+@[^@\s<>\"'\r\n\0]+\.[^@\s<>\"'\r\n\0]+$")
_MSG_ID_RE = re.compile(r"^[A-Za-z0-9_-]{4,128}$")
_TAG_RE = re.compile(r"<[^>]+>")


class GmailAuthError(Blocked):
    """Raised when Gmail OAuth configuration, sign-in, or API calls fail."""


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    pad = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + pad)


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        dir=path.parent, delete=False, suffix=".tmp"
    ) as handle:
        tmp = Path(handle.name)
    try:
        with tmp.open("wb") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _protect(plaintext: bytes) -> bytes:
    try:
        return bytes(
            win32crypt.CryptProtectData(plaintext, "DOT.GmailAuth", None, None, None, 0)
        )
    except Exception as exc:
        raise CredentialUnavailable("Windows DPAPI credential encryption failed.") from exc


def _unprotect(blob: bytes) -> bytes:
    try:
        _, raw = win32crypt.CryptUnprotectData(blob, None, None, None, 0)
        return bytes(raw)
    except Exception as exc:
        raise CredentialUnavailable("Windows DPAPI credential decryption failed.") from exc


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


def validate_message_id(raw: str) -> str:
    cleaned = raw.strip()
    if not _MSG_ID_RE.fullmatch(cleaned):
        raise Blocked("Invalid Gmail message ID.")
    return cleaned


def _callback_html(ok: bool, message: str) -> bytes:
    title = "Gmail Connected to DOT" if ok else "Gmail Sign-In Failed"
    accent = "#ffae56" if ok else "#ff8e80"
    escaped = html.escape(message)
    page = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>{title}</title>
<style>
body{{margin:0;background:#000;color:#e9eded;font-family:'Segoe UI',sans-serif;display:grid;place-items:center;height:100vh}}
.card{{max-width:440px;padding:28px;border:1px solid #1c2022;border-radius:10px;background:#050607;text-align:center}}
h1{{margin:0 0 10px;font-size:20px;color:{accent}}}
p{{margin:0;color:#a7b1b3;font-size:14px;line-height:1.5}}
</style></head><body><div class="card"><h1>{title}</h1><p>{escaped}</p></div></body></html>"""
    return page.encode("utf-8")


class GmailAuthStore:
    """Manages Google OAuth 2.0 credentials and DPAPI-encrypted Gmail tokens."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self.cred_file = data_dir / "gmail-auth.bin"

    def _lock(self) -> asyncio.Lock:
        resolved = self.cred_file.resolve()
        lock = _REFRESH_LOCKS.get(resolved)
        if lock is None:
            lock = asyncio.Lock()
            _REFRESH_LOCKS[resolved] = lock
        return lock

    def load(self) -> dict[str, Any] | None:
        if not self.cred_file.is_file():
            return None
        try:
            blob = self.cred_file.read_bytes()
            if not blob:
                return None
            raw = _unprotect(blob)
            data = json.loads(raw.decode("utf-8"))
            return data if isinstance(data, dict) else None
        except (OSError, ValueError, UnicodeDecodeError, CredentialUnavailable):
            return None

    def save(self, state: dict[str, Any]) -> None:
        payload = json.dumps(state, ensure_ascii=False).encode("utf-8")
        _atomic_write_bytes(self.cred_file, _protect(payload))

    def status_summary(self) -> dict[str, Any]:
        data = self.load() or {}
        client_id = str(data.get("client_id", "")).strip()
        has_secret = bool(str(data.get("client_secret", "")).strip())
        email = str(data.get("email", "")).strip()
        has_tokens = bool(data.get("access_token") or data.get("refresh_token"))
        if data.get("reauth_required"):
            status = "reauth_required"
        elif client_id and has_tokens:
            status = "connected"
        else:
            status = "disconnected"
        return {
            "status": status,
            "client_id": client_id,
            "has_secret": has_secret,
            "email": email,
        }

    def save_client_credentials(
        self, client_id: str, client_secret: str = ""
    ) -> dict[str, Any]:
        cid = client_id.strip()
        secret = client_secret.strip()
        if not cid:
            raise GmailAuthError("Enter your Google OAuth Client ID.")
        if any(ch in cid for ch in ("\r", "\n", "\0")) or len(cid) > 256:
            raise GmailAuthError("Invalid Google OAuth Client ID.")
        if secret and (any(ch in secret for ch in ("\r", "\n", "\0")) or len(secret) > 256):
            raise GmailAuthError("Invalid Google OAuth Client Secret.")
        existing = self.load() or {}
        if existing.get("client_id") == cid:
            updated = dict(existing)
            if secret:
                updated["client_secret"] = secret
        else:
            updated = {
                "client_id": cid,
                "client_secret": secret,
                "updated_at": time.time(),
            }
        self.save(updated)
        return self.status_summary()

    def clear_all(self) -> None:
        self.cred_file.unlink(missing_ok=True)

    async def disconnect(self, *, clear_client: bool = False) -> dict[str, Any]:
        data = self.load()
        if data:
            for key in ("refresh_token", "access_token"):
                tok = str(data.get(key, "")).strip()
                if tok:
                    try:
                        async with httpx.AsyncClient(
                            timeout=httpx.Timeout(10, connect=5),
                            follow_redirects=False,
                            trust_env=False,
                        ) as client:
                            await client.post(GOOGLE_REVOKE_URL, params={"token": tok})
                    except (httpx.HTTPError, OSError):
                        pass
            if clear_client:
                self.clear_all()
            else:
                self.save(
                    {
                        "client_id": str(data.get("client_id", "")),
                        "client_secret": str(data.get("client_secret", "")),
                        "updated_at": time.time(),
                    }
                )
        else:
            self.clear_all()
        return self.status_summary()

    async def start_sign_in(
        self,
        *,
        open_browser: Callable[[str], bool] = webbrowser.open,
        timeout_seconds: float = 300.0,
    ) -> dict[str, Any]:
        saved = self.load() or {}
        client_id = str(saved.get("client_id", "")).strip()
        client_secret = str(saved.get("client_secret", "")).strip()
        if not client_id:
            raise GmailAuthError(
                "Save your Google OAuth Client ID (and Client Secret) in Settings -> Email first."
            )

        verifier = _b64url_encode(secrets.token_bytes(32))
        challenge = _b64url_encode(hashlib.sha256(verifier.encode("ascii")).digest())
        expected_state = secrets.token_urlsafe(24)

        loop = asyncio.get_running_loop()
        callback_future: asyncio.Future[dict[str, str]] = loop.create_future()

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                return

            def do_GET(self) -> None:
                parsed = urllib.parse.urlparse(self.path)
                if parsed.path != "/callback":
                    self.send_response(404)
                    self.end_headers()
                    return
                params = {
                    k: v[0]
                    for k, v in urllib.parse.parse_qs(parsed.query, keep_blank_values=True).items()
                    if v
                }
                ok = "error" not in params and bool(params.get("code"))
                body = _callback_html(
                    ok,
                    "You can close this browser tab and return to DOT."
                    if ok
                    else params.get("error_description")
                    or params.get("error")
                    or "Authorization failed.",
                )
                self.send_response(200 if ok else 400)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                if not callback_future.done():
                    loop.call_soon_threadsafe(callback_future.set_result, params)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        port = server.server_address[1]
        redirect_uri = f"http://127.0.0.1:{port}/callback"
        thread = loop.run_in_executor(None, server.serve_forever)

        try:
            auth_params = {
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "scope": GMAIL_SCOPES,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "access_type": "offline",
                "prompt": "consent",
                "state": expected_state,
            }
            auth_url = f"{GOOGLE_AUTH_URL}?{urllib.parse.urlencode(auth_params)}"
            if not open_browser(auth_url):
                raise GmailAuthError("Could not open your browser for Google sign-in.")

            params = await asyncio.wait_for(callback_future, timeout=timeout_seconds)
            if params.get("state") != expected_state:
                raise GmailAuthError("Google sign-in state mismatch. Please try again.")
            if err := params.get("error"):
                desc = params.get("error_description") or err
                raise GmailAuthError(f"Google sign-in declined: {desc}")
            code = params.get("code", "")
            if not code:
                raise GmailAuthError("Google sign-in did not return an authorization code.")

            token_form = {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
                "client_id": client_id,
                "code_verifier": verifier,
            }
            if client_secret:
                token_form["client_secret"] = client_secret

            async with httpx.AsyncClient(
                timeout=httpx.Timeout(20, connect=10),
                follow_redirects=False,
                trust_env=False,
            ) as client:
                resp = await client.post(GOOGLE_TOKEN_URL, data=token_form)
                if resp.status_code != 200:
                    detail = ""
                    try:
                        err_data = resp.json()
                        detail = str(
                            err_data.get("error_description")
                            or err_data.get("error")
                            or ""
                        )
                    except ValueError:
                        pass
                    hint = f" ({detail})" if detail else ""
                    raise GmailAuthError(
                        f"Google token exchange failed{hint}. Verify Client ID & Client Secret."
                    )
                tokens = resp.json()
                access_token = str(tokens.get("access_token", "")).strip()
                refresh_token = str(tokens.get("refresh_token", "")).strip()
                expires_in = int(tokens.get("expires_in", 3600) or 3600)
                if not access_token:
                    raise GmailAuthError("Google did not return an access token.")

                prof = await client.get(
                    f"{GMAIL_API_BASE}/users/me/profile",
                    headers={"Authorization": f"Bearer {access_token}"},
                )
                email = ""
                if prof.status_code == 200:
                    email = str(prof.json().get("emailAddress", "")).strip()

            state = {
                "client_id": client_id,
                "client_secret": client_secret,
                "access_token": access_token,
                "refresh_token": refresh_token,
                "expires_at": time.time() + max(60, expires_in),
                "scope": str(tokens.get("scope", GMAIL_SCOPES)),
                "email": email,
                "reauth_required": False,
                "updated_at": time.time(),
            }
            self.save(state)
            return self.status_summary()
        except TimeoutError as exc:
            raise GmailAuthError("Google sign-in timed out. Please try again.") from exc
        except httpx.HTTPError as exc:
            raise GmailAuthError("Network error while communicating with Google OAuth.") from exc
        finally:
            server.shutdown()
            server.server_close()
            with suppress(OSError, asyncio.CancelledError):
                await thread

    async def valid_access_token(self) -> tuple[str, str]:
        async with self._lock():
            data = self.load()
            if not data or not data.get("client_id"):
                raise GmailAuthError(
                    "Connect your Gmail account in Settings -> Email first."
                )
            if data.get("reauth_required"):
                raise GmailAuthError(
                    "Gmail session expired. Re-connect in Settings -> Email."
                )
            access = str(data.get("access_token", "")).strip()
            refresh = str(data.get("refresh_token", "")).strip()
            expires_at = float(data.get("expires_at", 0.0) or 0.0)
            email = str(data.get("email", "")).strip()
            if access and time.time() < expires_at - 60:
                return access, email
            if not refresh:
                raise GmailAuthError(
                    "Gmail session missing refresh token. Sign in again in Settings -> Email."
                )

            form = {
                "grant_type": "refresh_token",
                "refresh_token": refresh,
                "client_id": str(data["client_id"]),
            }
            if data.get("client_secret"):
                form["client_secret"] = str(data["client_secret"])

            try:
                async with httpx.AsyncClient(
                    timeout=httpx.Timeout(15, connect=8),
                    follow_redirects=False,
                    trust_env=False,
                ) as client:
                    resp = await client.post(GOOGLE_TOKEN_URL, data=form)
            except (httpx.HTTPError, OSError) as exc:
                raise GmailAuthError("Could not refresh Gmail access token.") from exc

            if resp.status_code != 200:
                if resp.status_code in {400, 401}:
                    updated = dict(data)
                    updated["reauth_required"] = True
                    self.save(updated)
                raise GmailAuthError(
                    "Gmail authorization expired. Re-connect in Settings -> Email."
                )
            refreshed = resp.json()
            new_access = str(refreshed.get("access_token", "")).strip()
            if not new_access:
                raise GmailAuthError("Gmail token refresh returned no access token.")
            updated = dict(data)
            updated["access_token"] = new_access
            if refreshed.get("refresh_token"):
                updated["refresh_token"] = str(refreshed["refresh_token"])
            updated["expires_at"] = time.time() + int(
                refreshed.get("expires_in", 3600) or 3600
            )
            updated["reauth_required"] = False
            updated["updated_at"] = time.time()
            self.save(updated)
            return new_access, email


def _headers_map(payload: dict[str, Any]) -> dict[str, str]:
    out: dict[str, str] = {}
    for item in payload.get("headers") or []:
        name = str(item.get("name", "")).casefold()
        value = str(item.get("value", ""))
        if name and name not in out:
            out[name] = value
    return out


def _extract_body_and_attachments(
    payload: dict[str, Any],
) -> tuple[str, list[str]]:
    plain_parts: list[str] = []
    html_parts: list[str] = []
    attachments: list[str] = []

    def walk(node: dict[str, Any]) -> None:
        filename = str(node.get("filename") or "").strip()
        if filename:
            attachments.append(filename)
        mime = str(node.get("mimeType") or "").casefold()
        body = node.get("body") or {}
        raw_data = body.get("data")
        if isinstance(raw_data, str) and raw_data:
            try:
                decoded = _b64url_decode(raw_data).decode("utf-8", errors="replace")
            except (ValueError, UnicodeDecodeError):
                decoded = ""
            if decoded:
                if mime == "text/plain":
                    plain_parts.append(decoded)
                elif mime == "text/html":
                    text = html.unescape(_TAG_RE.sub(" ", decoded))
                    html_parts.append(text)
        for child in node.get("parts") or []:
            if isinstance(child, dict):
                walk(child)

    walk(payload)
    raw_text = "\n\n".join(plain_parts) if plain_parts else "\n\n".join(html_parts)
    normalized = re.sub(r"[ \t]+", " ", raw_text)
    normalized = re.sub(r"\n{3,}", "\n\n", normalized).strip()
    return normalized, attachments


async def _gmail_request(
    client: httpx.AsyncClient,
    token: str,
    method: str,
    path: str,
    *,
    params: Any = None,
    json_body: dict[str, Any] | None = None,
) -> dict[str, Any]:
    try:
        resp = await client.request(
            method,
            f"{GMAIL_API_BASE}{path}",
            headers={"Authorization": f"Bearer {token}"},
            params=params,
            json=json_body,
        )
    except (httpx.HTTPError, OSError) as exc:
        raise GmailAuthError("Could not reach Gmail API.") from exc

    if resp.status_code in {401, 403}:
        raise GmailAuthError(
            "Gmail authorization rejected or missing permissions. Re-connect in Settings -> Email."
        )
    if resp.status_code >= 400:
        detail = ""
        try:
            detail = str((resp.json().get("error") or {}).get("message", ""))
        except ValueError:
            pass
        raise GmailAuthError(
            f"Gmail API error ({resp.status_code}): {detail or 'request failed.'}"
        )
    data = resp.json()
    return data if isinstance(data, dict) else {}


def _build_mime_message(
    sender_email: str,
    recipients: list[str],
    subject: str,
    body: str,
    *,
    attachment_path: Path | None = None,
    in_reply_to: str = "",
    references: str = "",
) -> str:
    if "\0" in body or not body.strip():
        raise Blocked("Email body cannot be empty.")
    msg = EmailMessage()
    if sender_email:
        msg["From"] = validate_email_address(sender_email)
    msg["To"] = ", ".join(recipients)
    msg["Subject"] = validate_header_text(subject, "subject")
    if in_reply_to:
        msg["In-Reply-To"] = validate_header_text(in_reply_to, "In-Reply-To")
    if references:
        msg["References"] = validate_header_text(references, "References")
    msg.set_content(body)

    if attachment_path is not None:
        if not attachment_path.is_file():
            raise Blocked("Attachment file does not exist.")
        if attachment_path.stat().st_size > MAX_ATTACHMENT_BYTES:
            raise Blocked("Attachment exceeds the 25 MB Gmail limit.")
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
    return _b64url_encode(msg.as_bytes())


async def read_emails(
    store: GmailAuthStore, query: str, limit: int = 5
) -> str:
    """List matching Gmail messages or read one message by 'id:<message_id>'."""
    token, _ = await store.valid_access_token()
    cleaned_query = validate_header_text(query, "query")
    count = max(1, min(20, limit))
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(20, connect=8),
        follow_redirects=False,
        trust_env=False,
    ) as client:
        if cleaned_query.casefold().startswith("id:"):
            msg_id = validate_message_id(cleaned_query[3:])
            data = await _gmail_request(
                client,
                token,
                "GET",
                f"/users/me/messages/{msg_id}",
                params={"format": "full"},
            )
            payload = data.get("payload") or {}
            hdrs = _headers_map(payload)
            body, attachments = _extract_body_and_attachments(payload)
            detail = {
                "id": data.get("id", msg_id),
                "thread_id": data.get("threadId", ""),
                "from": hdrs.get("from", ""),
                "to": hdrs.get("to", ""),
                "subject": hdrs.get("subject", "(No subject)"),
                "date": hdrs.get("date", ""),
                "unread": "UNREAD" in (data.get("labelIds") or []),
                "attachments": attachments,
                "body": body[:6000],
            }
            return json.dumps(detail, ensure_ascii=False)

        listed = await _gmail_request(
            client,
            token,
            "GET",
            "/users/me/messages",
            params={"q": cleaned_query, "maxResults": count},
        )
        refs = listed.get("messages") or []
        if not refs:
            return json.dumps([], ensure_ascii=False)

        async def fetch_one(item: dict[str, Any]) -> dict[str, Any] | None:
            mid = str(item.get("id", "")).strip()
            if not mid:
                return None
            msg = await _gmail_request(
                client,
                token,
                "GET",
                f"/users/me/messages/{mid}",
                params={"format": "full"},
            )
            payload = msg.get("payload") or {}
            hdrs = _headers_map(payload)
            body, attachments = _extract_body_and_attachments(payload)
            preview_cap = 3000 if count == 1 else 900
            return {
                "id": msg.get("id", mid),
                "thread_id": msg.get("threadId", ""),
                "from": hdrs.get("from", ""),
                "to": hdrs.get("to", ""),
                "subject": hdrs.get("subject", "(No subject)"),
                "date": hdrs.get("date", ""),
                "unread": "UNREAD" in (msg.get("labelIds") or []),
                "attachments": attachments,
                "snippet": html.unescape(str(msg.get("snippet", ""))),
                "body_preview": body[:preview_cap],
            }

        fetched = await asyncio.gather(*(fetch_one(ref) for ref in refs[:count]))
        rows = [row for row in fetched if row is not None]
        return json.dumps(rows, ensure_ascii=False)


async def send_gmail_email(
    store: GmailAuthStore,
    to: str,
    subject: str,
    body: str,
    *,
    attachment_path: Path | None = None,
) -> str:
    """Send an email directly via Gmail REST API v1."""
    token, sender_email = await store.valid_access_token()
    recipients = parse_recipients(to)
    raw = _build_mime_message(
        sender_email,
        recipients,
        subject,
        body,
        attachment_path=attachment_path,
    )
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(25, connect=10),
        follow_redirects=False,
        trust_env=False,
    ) as client:
        sent = await _gmail_request(
            client,
            token,
            "POST",
            "/users/me/messages/send",
            json_body={"raw": raw},
        )
    attached = f" with attachment '{attachment_path.name}'" if attachment_path else ""
    msg_id = sent.get("id", "")
    suffix = f" (ID: {msg_id})" if msg_id else ""
    return f"Email sent to {', '.join(recipients)}{attached}{suffix}."


def _extract_email_addr(header_val: str) -> str:
    match = re.search(r"<([^<>\s]+@[^<>\s]+)>", header_val)
    candidate = match.group(1) if match else header_val.strip()
    return validate_email_address(candidate)


async def reply_gmail_email(
    store: GmailAuthStore,
    message_id: str,
    body: str,
    *,
    attachment_path: Path | None = None,
) -> str:
    """Reply inside an existing Gmail thread by message_id."""
    mid = validate_message_id(message_id)
    token, sender_email = await store.valid_access_token()
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(25, connect=10),
        follow_redirects=False,
        trust_env=False,
    ) as client:
        original = await _gmail_request(
            client,
            token,
            "GET",
            f"/users/me/messages/{mid}",
            params=[
                ("format", "metadata"),
                ("metadataHeaders", "From"),
                ("metadataHeaders", "Reply-To"),
                ("metadataHeaders", "Subject"),
                ("metadataHeaders", "Message-ID"),
                ("metadataHeaders", "References"),
            ],
        )
        hdrs = _headers_map(original.get("payload") or {})
        reply_target = hdrs.get("reply-to") or hdrs.get("from") or ""
        if not reply_target:
            raise GmailAuthError("Original message has no sender address to reply to.")
        to_addr = _extract_email_addr(reply_target)
        orig_subject = (hdrs.get("subject") or "").strip() or "(No subject)"
        subject = (
            orig_subject
            if orig_subject.casefold().startswith("re:")
            else f"Re: {orig_subject}"
        )
        orig_msg_id = hdrs.get("message-id", "").strip()
        prev_refs = hdrs.get("references", "").strip()
        references = " ".join(part for part in (prev_refs, orig_msg_id) if part)
        thread_id = str(original.get("threadId", "")).strip()

        raw = _build_mime_message(
            sender_email,
            [to_addr],
            subject,
            body,
            attachment_path=attachment_path,
            in_reply_to=orig_msg_id,
            references=references,
        )
        payload: dict[str, Any] = {"raw": raw}
        if thread_id:
            payload["threadId"] = thread_id
        sent = await _gmail_request(
            client,
            token,
            "POST",
            "/users/me/messages/send",
            json_body=payload,
        )
    attached = f" with attachment '{attachment_path.name}'" if attachment_path else ""
    reply_id = sent.get("id", "")
    suffix = f" (ID: {reply_id})" if reply_id else ""
    return f"Reply sent to {to_addr}{attached}{suffix}."
