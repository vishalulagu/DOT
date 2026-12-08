"""Official Sign in with ChatGPT (OAuth 2.0 PKCE + DCR) and DPAPI credential store."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import tempfile
import time
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4

import httpx
import win32crypt  # type: ignore[import-untyped]

from dot.config.secrets import CredentialUnavailable
from dot.providers.client import ProviderError, map_chatgpt_error

ISSUER = "https://auth.openai.com"
RESOURCE = "https://api.openai.com/v1"
SCOPES = "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"
CALLBACK_PATH = "/auth/callback"
APP_NAME = "DOT"

_CLIENT_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{1,200}$")
_REFRESH_LOCKS: dict[Path, asyncio.Lock] = {}

_REAUTH_CODES = frozenset(
    {
        "invalid_grant",
        "invalid_refresh_token",
        "token_expired",
        "refresh_token_expired",
        "refresh_token_invalidated",
        "refresh_token_reused",
    }
)


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _decode_jwt_payload(token: str) -> dict[str, Any]:
    parts = token.split(".")
    if len(parts) != 3:
        raise ProviderError("Invalid ID token format.")
    try:
        padded = parts[1] + "=" * (-len(parts[1]) % 4)
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        data = json.loads(raw)
    except (ValueError, UnicodeDecodeError) as exc:
        raise ProviderError("ChatGPT identity token could not be parsed.") from exc
    if not isinstance(data, dict):
        raise ProviderError("Invalid ID token payload.")
    return data


def _verify_id_token_claims(
    id_token: str,
    client_id: str,
    *,
    expected_nonce: str | None = None,
    received_at: float | None = None,
) -> tuple[str, dict[str, str]]:
    payload = _decode_jwt_payload(id_token)
    now = received_at if received_at is not None else time.time()
    iss = payload.get("iss")
    sub = payload.get("sub")
    exp = payload.get("exp")
    aud = payload.get("aud")
    azp = payload.get("azp")
    if iss != ISSUER or not isinstance(sub, str) or not sub:
        raise ProviderError("ChatGPT identity could not be verified.")
    if not isinstance(exp, (int, float)) or exp <= now - 10:
        raise ProviderError("ChatGPT identity token is expired.")
    aud_list = [aud] if isinstance(aud, str) else (list(aud) if isinstance(aud, list) else [])
    if client_id not in aud_list:
        raise ProviderError("ChatGPT identity audience mismatch.")
    if azp is not None and azp != client_id:
        raise ProviderError("ChatGPT identity client mismatch.")
    if expected_nonce is not None and payload.get("nonce") != expected_nonce:
        raise ProviderError("ChatGPT sign-in nonce mismatch.")
    identity: dict[str, str] = {}
    if isinstance(payload.get("name"), str) and payload["name"].strip():
        identity["name"] = payload["name"].strip()
    if isinstance(payload.get("email"), str) and payload["email"].strip():
        identity["email"] = payload["email"].strip()
    return sub, identity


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
            win32crypt.CryptProtectData(plaintext, "DOT.ChatGPTAuth", None, None, None, 0)
        )
    except Exception as exc:
        raise CredentialUnavailable("Windows DPAPI credential encryption failed.") from exc


def _unprotect(blob: bytes) -> bytes:
    try:
        _, raw = win32crypt.CryptUnprotectData(blob, None, None, None, 0)
        return bytes(raw)
    except Exception as exc:
        raise CredentialUnavailable("Windows DPAPI credential decryption failed.") from exc


@dataclass(frozen=True)
class OIDCConfig:
    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    userinfo_endpoint: str | None = None
    revocation_endpoint: str | None = None


class ChatGPTAuthStore:
    """Manages ChatGPT Plus OAuth 2.0 PKCE + DCR lifecycle and DPAPI-encrypted tokens."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self.host_file = data_dir / "chatgpt-host.json"
        self.cred_file = data_dir / "chatgpt-auth.bin"

    def _lock(self) -> asyncio.Lock:
        resolved = self.cred_file.resolve()
        lock = _REFRESH_LOCKS.get(resolved)
        if lock is None:
            lock = asyncio.Lock()
            _REFRESH_LOCKS[resolved] = lock
        return lock

    def host_id(self) -> str:
        if self.host_file.is_file():
            try:
                data = json.loads(self.host_file.read_text(encoding="utf-8"))
                hid = data.get("hostId")
                if isinstance(hid, str) and hid.strip():
                    return hid
            except (OSError, ValueError):
                pass
        generated = f"urn:uuid:{uuid4()}"
        _atomic_write_bytes(
            self.host_file, json.dumps({"hostId": generated}, indent=2).encode("utf-8")
        )
        return generated

    def load_connection(self) -> dict[str, Any] | None:
        if not self.cred_file.is_file():
            return None
        try:
            raw = _unprotect(self.cred_file.read_bytes())
            data = json.loads(raw.decode("utf-8"))
            return data if isinstance(data, dict) else None
        except (OSError, ValueError, CredentialUnavailable):
            return None

    def save_connection(self, conn: dict[str, Any]) -> None:
        payload = json.dumps(conn, ensure_ascii=False).encode("utf-8")
        _atomic_write_bytes(self.cred_file, _protect(payload))

    def clear_connection(self) -> None:
        self.cred_file.unlink(missing_ok=True)

    def session_summary(self) -> dict[str, Any]:
        conn = self.load_connection()
        if not conn:
            return {
                "status": "disconnected",
                "name": "",
                "email": "",
                "clientId": "",
                "sharing": False,
                "expiresAt": 0,
            }
        scopes = conn.get("scopes") or []
        identity = conn.get("identity") or {}
        return {
            "status": str(conn.get("status", "disconnected")),
            "name": str(identity.get("name", "")),
            "email": str(identity.get("email", "")),
            "clientId": str(conn.get("clientId", "")),
            "sharing": "chatgpt.tokens.use.direct" in scopes,
            "expiresAt": int(conn.get("expiresAt", 0)),
        }

    @staticmethod
    async def discover(client: httpx.AsyncClient) -> OIDCConfig:
        resp = await client.get(f"{ISSUER}/.well-known/openid-configuration")
        if resp.status_code != 200:
            raise ProviderError("Could not reach OpenAI authentication configuration.", True)
        body = resp.json()
        if not isinstance(body, dict) or body.get("issuer") != ISSUER:
            raise ProviderError("OpenAI authentication issuer could not be verified.")
        for key in ("authorization_endpoint", "token_endpoint"):
            val = body.get(key)
            if not isinstance(val, str) or urlsplit(val).scheme != "https" or f"https://{urlsplit(val).netloc}" != ISSUER:
                raise ProviderError("Invalid OpenAI OAuth endpoint configuration.")
        return OIDCConfig(
            issuer=ISSUER,
            authorization_endpoint=str(body["authorization_endpoint"]),
            token_endpoint=str(body["token_endpoint"]),
            userinfo_endpoint=body.get("userinfo_endpoint"),
            revocation_endpoint=body.get("revocation_endpoint"),
        )

    async def sign_in(
        self,
        *,
        reconsent: bool = False,
        timeout_seconds: float = 180.0,
        open_browser: Any | None = None,
    ) -> dict[str, Any]:
        """Run interactive browser OAuth 2.0 PKCE + Dynamic Client Registration."""
        previous = self.load_connection()
        saved_client_id = (
            str(previous["clientId"])
            if previous and isinstance(previous.get("clientId"), str) and previous["clientId"]
            else None
        )
        prev_subject = str(previous.get("subject", "")) if previous else ""
        prev_email = (
            str((previous.get("identity") or {}).get("email", "")) if previous else ""
        )

        state = _b64url(secrets.token_bytes(32))
        nonce = _b64url(secrets.token_bytes(32))
        verifier = _b64url(secrets.token_bytes(32))
        challenge = _b64url(hashlib.sha256(verifier.encode("ascii")).digest())
        host_id = self.host_id()

        loop = asyncio.get_running_loop()
        callback_future: asyncio.Future[tuple[str, str]] = loop.create_future()

        async def handle_client(
            reader: asyncio.StreamReader, writer: asyncio.StreamWriter
        ) -> None:
            try:
                raw_req = await asyncio.wait_for(reader.read(8192), timeout=10)
                text = raw_req.decode("latin1", errors="replace")
                lines = text.split("\r\n")
                req_line = lines[0] if lines else ""
                parts = req_line.split(" ")
                method = parts[0] if len(parts) >= 1 else ""
                target = parts[1] if len(parts) >= 2 else "/"
                headers_map = {
                    k.strip().lower(): v.strip()
                    for line in lines[1:]
                    if ":" in line
                    for k, _, v in [line.partition(":")]
                }
                split = urlsplit(target)
                host_ok = headers_map.get("host", "") == f"127.0.0.1:{port}"
                if (
                    method != "GET"
                    or not host_ok
                    or split.path != CALLBACK_PATH
                    or callback_future.done()
                ):
                    writer.write(b"HTTP/1.1 404 Not Found\r\nContent-Length: 9\r\nConnection: close\r\n\r\nNot found")
                    await writer.drain()
                    return

                qs = parse_qs(split.query, keep_blank_values=True)
                ret_states = qs.get("state", [])
                if len(ret_states) != 1 or not hmac.compare_digest(ret_states[0], state):
                    body = b"Invalid sign-in state. Return to the browser tab that started sign-in."
                    writer.write(
                        f"HTTP/1.1 400 Bad Request\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode("ascii")
                        + body
                    )
                    await writer.drain()
                    return

                script = 'history.replaceState(null, "", "/auth/complete");'
                script_hash = base64.b64encode(
                    hashlib.sha256(script.encode()).digest()
                ).decode("ascii")
                html = (
                    "<!doctype html><html lang='en'><meta charset='utf-8'>"
                    "<title>Return to DOT</title>"
                    "<style>body{font:16px system-ui;max-width:32rem;margin:18vh auto;padding:24px;background:#050607;color:#e9eded}h1{color:#ffae56}</style>"
                    "<h1>Return to DOT</h1><p>ChatGPT authentication received. You can close this browser tab.</p>"
                    f"<script>{script}</script></html>"
                ).encode()
                writer.write(
                    (
                        "HTTP/1.1 200 OK\r\n"
                        "Content-Type: text/html; charset=utf-8\r\n"
                        "Cache-Control: no-store\r\n"
                        "Referrer-Policy: no-referrer\r\n"
                        f"Content-Security-Policy: default-src 'none'; script-src 'sha256-{script_hash}'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'\r\n"
                        f"Content-Length: {len(html)}\r\n"
                        "Connection: close\r\n\r\n"
                    ).encode("ascii")
                    + html
                )
                await writer.drain()

                if "error" in qs:
                    _, err_msg, _ = map_chatgpt_error({"error": qs["error"][0]})
                    if not callback_future.done():
                        callback_future.set_exception(ProviderError(err_msg))
                    return

                codes = qs.get("code", [])
                ret_clients = qs.get("client_id", [])
                returned_cid = ret_clients[0] if len(ret_clients) == 1 else None
                cid = returned_cid or saved_client_id
                if (
                    len(codes) != 1
                    or not codes[0]
                    or len(ret_clients) > 1
                    or not cid
                    or not _CLIENT_ID_RE.fullmatch(cid)
                    or cid == "dynamic_agent_client"
                    or (saved_client_id and returned_cid and saved_client_id != returned_cid)
                ):
                    if not callback_future.done():
                        callback_future.set_exception(
                            ProviderError(
                                "ChatGPT did not complete app registration. Please try signing in again."
                            )
                        )
                    return
                if not callback_future.done():
                    callback_future.set_result((codes[0], cid))
            except (OSError, TimeoutError):
                pass
            finally:
                writer.close()

        server = await asyncio.start_server(handle_client, "127.0.0.1", 0)
        sock = server.sockets[0]
        port = int(sock.getsockname()[1])
        redirect_uri = f"http://127.0.0.1:{port}{CALLBACK_PATH}"

        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(30, connect=10),
                follow_redirects=False,
                trust_env=False,
            ) as client:
                oidc = await self.discover(client)
                params: dict[str, str] = {
                    "client_id": saved_client_id or "dynamic_agent_client",
                    "response_type": "code",
                    "redirect_uri": redirect_uri,
                    "scope": SCOPES,
                    "resource": RESOURCE,
                    "state": state,
                    "nonce": nonce,
                    "code_challenge_method": "S256",
                    "code_challenge": challenge,
                    "ext_agent_host_id": host_id,
                }
                if not saved_client_id:
                    params["agent_name_hint"] = APP_NAME
                if prev_email:
                    params["login_hint"] = prev_email
                if reconsent:
                    params["prompt"] = "consent"

                auth_url = f"{oidc.authorization_endpoint}?{urlencode(params)}"
                opened = (
                    open_browser(auth_url)
                    if open_browser is not None
                    else webbrowser.open(auth_url)
                )
                if not opened:
                    raise ProviderError(
                        "Could not open your browser for ChatGPT sign-in."
                    )

                try:
                    code, client_id = await asyncio.wait_for(
                        callback_future, timeout=timeout_seconds
                    )
                except TimeoutError:
                    raise ProviderError(
                        "ChatGPT sign-in timed out before completing in the browser."
                    ) from None

                # Persist issued registration before consuming the one-time authorization code.
                if not saved_client_id:
                    self.save_connection(
                        {
                            "version": 1,
                            "clientId": client_id,
                            "status": "disconnected",
                            "scopes": [],
                        }
                    )

                token_resp = await client.post(
                    oidc.token_endpoint,
                    data={
                        "grant_type": "authorization_code",
                        "client_id": client_id,
                        "code": code,
                        "code_verifier": verifier,
                        "redirect_uri": redirect_uri,
                        "resource": RESOURCE,
                    },
                    headers={"Accept": "application/json"},
                )
                token_body = token_resp.json()
                if token_resp.status_code != 200 or not isinstance(token_body, dict):
                    _, msg, transient = map_chatgpt_error(
                        token_body, token_resp.status_code
                    )
                    raise ProviderError(msg, transient)

                access_token = token_body.get("access_token")
                refresh_token = token_body.get("refresh_token")
                expires_in = token_body.get("expires_in")
                id_token = token_body.get("id_token")
                scope_str = str(token_body.get("scope", ""))
                if (
                    not isinstance(access_token, str)
                    or not access_token
                    or not isinstance(expires_in, (int, float))
                    or expires_in <= 0
                    or not isinstance(id_token, str)
                ):
                    raise ProviderError(
                        "ChatGPT returned incomplete OAuth credentials. Please sign in again."
                    )

                subject, identity = _verify_id_token_claims(
                    id_token, client_id, expected_nonce=nonce
                )
                if prev_subject and subject != prev_subject:
                    raise ProviderError(
                        "This sign-in returned a different ChatGPT account. Disconnect first to switch accounts."
                    )

                # Confirm identity against OIDC userinfo endpoint over TLS when available.
                if oidc.userinfo_endpoint:
                    try:
                        ui_resp = await client.get(
                            oidc.userinfo_endpoint,
                            headers={"Authorization": f"Bearer {access_token}"},
                        )
                        if ui_resp.status_code == 200:
                            ui = ui_resp.json()
                            if isinstance(ui, dict):
                                if ui.get("sub") and ui["sub"] != subject:
                                    raise ProviderError(
                                        "ChatGPT userinfo subject mismatch."
                                    )
                                if isinstance(ui.get("name"), str) and ui["name"].strip():
                                    identity["name"] = ui["name"].strip()
                                if isinstance(ui.get("email"), str) and ui["email"].strip():
                                    identity["email"] = ui["email"].strip()
                    except httpx.HTTPError:
                        pass

                conn = {
                    "version": 1,
                    "clientId": client_id,
                    "status": "connected",
                    "subject": subject,
                    "identity": identity,
                    "scopes": [s for s in scope_str.split() if s],
                    "accessToken": access_token,
                    "refreshToken": str(refresh_token or ""),
                    "expiresAt": int(time.time() + float(expires_in)),
                    "savedAt": int(time.time()),
                }
                self.save_connection(conn)
                return self.session_summary()
        finally:
            server.close()
            await server.wait_closed()

    async def ensure_valid_access_token(self) -> str:
        """Return a valid Bearer access token, rotating via refresh_token if expired."""
        async with self._lock():
            conn = self.load_connection()
            if not conn or conn.get("status") != "connected":
                raise ProviderError(
                    "ChatGPT Auth is not signed in. Open Settings → Providers → ChatGPT Auth and click Sign in with ChatGPT."
                )
            access = conn.get("accessToken")
            expires_at = float(conn.get("expiresAt", 0))
            if isinstance(access, str) and access and expires_at > time.time() + 60:
                return access

            refresh_token = conn.get("refreshToken")
            client_id = conn.get("clientId")
            if not isinstance(refresh_token, str) or not refresh_token or not isinstance(client_id, str):
                conn["status"] = "reauth_required"
                self.save_connection(conn)
                raise ProviderError(
                    "Your ChatGPT Auth session expired. Sign in again in Settings → Providers."
                )

            async with httpx.AsyncClient(
                timeout=httpx.Timeout(30, connect=10),
                follow_redirects=False,
                trust_env=False,
            ) as client:
                oidc = await self.discover(client)
                resp = await client.post(
                    oidc.token_endpoint,
                    data={
                        "grant_type": "refresh_token",
                        "client_id": client_id,
                        "refresh_token": refresh_token,
                        "resource": RESOURCE,
                    },
                    headers={"Accept": "application/json"},
                )
                body = resp.json()
                if resp.status_code != 200 or not isinstance(body, dict):
                    code, msg, transient = map_chatgpt_error(body, resp.status_code)
                    if code in _REAUTH_CODES:
                        conn["status"] = "reauth_required"
                        self.save_connection(conn)
                    raise ProviderError(msg, transient)

                new_access = body.get("access_token")
                expires_in = body.get("expires_in")
                if (
                    not isinstance(new_access, str)
                    or not new_access
                    or not isinstance(expires_in, (int, float))
                    or expires_in <= 0
                ):
                    raise ProviderError("ChatGPT returned incomplete refreshed credentials.")

                new_refresh = body.get("refresh_token") or refresh_token
                new_scopes = (
                    [s for s in str(body["scope"]).split() if s]
                    if isinstance(body.get("scope"), str)
                    else conn.get("scopes", [])
                )
                if isinstance(body.get("id_token"), str) and body["id_token"]:
                    subject, identity = _verify_id_token_claims(
                        body["id_token"], client_id
                    )
                    if conn.get("subject") and subject != conn["subject"]:
                        raise ProviderError(
                            "Refreshed ChatGPT identity mismatch. Sign in again."
                        )
                    conn["identity"] = identity

                conn.update(
                    {
                        "status": "connected",
                        "accessToken": new_access,
                        "refreshToken": str(new_refresh),
                        "scopes": new_scopes,
                        "expiresAt": int(time.time() + float(expires_in)),
                        "savedAt": int(time.time()),
                    }
                )
                self.save_connection(conn)
                return new_access

    async def disconnect(self) -> None:
        """Revoke refresh token remotely (best-effort) and clear local DPAPI credentials."""
        conn = self.load_connection()
        try:
            if conn and conn.get("refreshToken") and conn.get("clientId"):
                async with httpx.AsyncClient(
                    timeout=httpx.Timeout(10, connect=5),
                    follow_redirects=False,
                    trust_env=False,
                ) as client:
                    oidc = await self.discover(client)
                    if oidc.revocation_endpoint:
                        await client.post(
                            oidc.revocation_endpoint,
                            data={
                                "token": str(conn["refreshToken"]),
                                "token_type_hint": "refresh_token",
                                "client_id": str(conn["clientId"]),
                            },
                        )
        except (httpx.HTTPError, ProviderError, OSError):
            pass
        finally:
            self.clear_connection()
