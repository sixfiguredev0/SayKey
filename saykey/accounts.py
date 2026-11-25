"""OpenAI desktop sign-in with account-scoped credentials protected by Windows DPAPI."""

import base64
from collections import Counter
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
from dataclasses import dataclass
from hashlib import sha256
from http.client import HTTPException, HTTPSConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import msvcrt
import os
from pathlib import Path
import secrets
import tempfile
from threading import Lock
import time
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import uuid4
import webbrowser

import jwt

from .config import CONFIG_PATH


ISSUER = "https://auth.openai.com"
AUTH_HOST = "auth.openai.com"
RESOURCE = "https://api.openai.com/v1"
PLAN_SCOPE = "chatgpt.tokens.use.direct"
SCOPES = f"openid profile email offline_access resource.invoke {PLAN_SCOPE}"
CALLBACK_PATH = "/auth/callback"
TOKEN_PATH = "/api/accounts/oauth/token"
DISCOVERY_PATH = "/.well-known/openid-configuration"
DYNAMIC_CLIENT = "dynamic_agent_client"
USAGE_URL = "https://chatgpt.com/settings/usage"

_EXPIRED_REFRESH = {
    "invalid_grant", "invalid_refresh_token", "token_expired", "refresh_token_expired",
    "refresh_token_invalidated", "refresh_token_reused",
}


class AccountError(RuntimeError):
    """An account operation failed with a message safe to display in SayKey."""


class _OAuthError(AccountError):
    def __init__(self, code="", *, retryable=False):
        super().__init__("ChatGPT sign-in is temporarily unavailable." if retryable
                         else "ChatGPT did not accept the account connection.")
        self.code = code
        self.retryable = retryable


@dataclass(frozen=True)
class AccountProfile:
    id: str
    label: str
    authorized: bool


class _DataBlob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]


def _dpapi(data, *, encrypt):
    buffer = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    source = _DataBlob(len(data), buffer)
    result = _DataBlob()

    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    transform = crypt32.CryptProtectData if encrypt else crypt32.CryptUnprotectData
    transform.argtypes = [ctypes.POINTER(_DataBlob), ctypes.c_void_p, ctypes.c_void_p,
                          ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD,
                          ctypes.POINTER(_DataBlob)]
    transform.restype = wintypes.BOOL

    # CRYPTPROTECT_UI_FORBIDDEN, with the default current-user scope.
    if not transform(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
        raise AccountError("Windows could not access the protected ChatGPT accounts.")
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        local_free = ctypes.WinDLL("kernel32").LocalFree
        local_free.argtypes = [ctypes.c_void_p]
        local_free.restype = ctypes.c_void_p
        local_free(result.data)


def _auth_request(path, fields=None, *, timeout=8.0):
    connection = HTTPSConnection(AUTH_HOST, timeout=timeout)
    try:
        if fields is None:
            connection.request("GET", path, headers={"Accept": "application/json"})
        else:
            connection.request(
                "POST", path, body=urlencode(fields),
                headers={"Content-Type": "application/x-www-form-urlencoded",
                         "Accept": "application/json"},
            )
        response = connection.getresponse()
        status = response.status
        raw = response.read(65537)
    except (OSError, HTTPException):
        raise _OAuthError(retryable=True) from None
    finally:
        connection.close()
    try:
        data = json.loads(raw) if raw and len(raw) <= 65536 else {}
    except (ValueError, UnicodeError):
        data = {}
    if status != 200:
        error = data.get("error") if isinstance(data, dict) else None
        code = error.get("code") if isinstance(error, dict) else error
        raise _OAuthError(code if isinstance(code, str) else "", retryable=status >= 500)
    if not isinstance(data, dict):
        raise _OAuthError()
    return data


def _authorize(client_id, host_id, previous):
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(sha256(verifier.encode("ascii")).digest()).rstrip(b"=")
    callback = None

    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(1)
            super().setup()

        def log_message(self, *args):
            pass  # The browser callback URL contains a one-time authorization code.

        def do_GET(self):
            nonlocal callback
            try:
                parts = urlsplit(self.path)
                params = parse_qs(parts.query, max_num_fields=16)
            except ValueError:
                self.send_error(400, "Invalid SayKey sign-in request")
                return
            states = params.get("state", [])
            if parts.path != CALLBACK_PATH or len(states) != 1 or not secrets.compare_digest(
                states[0].encode("utf-8"), state.encode("ascii")
            ):
                self.send_error(400, "Invalid SayKey sign-in request")
                return
            callback = params
            body = b"SayKey received the sign-in response. You can close this tab and return to SayKey."
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Length", str(len(body)))
            try:
                self.end_headers()
                self.wfile.write(body)
            except OSError:
                pass  # The authorized callback can still be exchanged if the tab closes.

    try:
        server = HTTPServer(("127.0.0.1", 0), Handler)
    except OSError:
        raise AccountError("SayKey could not start the local ChatGPT sign-in listener.") from None
    with server:
        server.timeout = 0.5
        redirect = f"http://127.0.0.1:{server.server_port}{CALLBACK_PATH}"
        params = {
            "client_id": client_id,
            "ext_agent_host_id": host_id,
            "response_type": "code",
            "redirect_uri": redirect,
            "scope": SCOPES,
            "resource": RESOURCE,
            "state": state,
            "nonce": nonce,
            "code_challenge_method": "S256",
            "code_challenge": challenge.decode("ascii"),
        }
        if previous is None:
            params["agent_name_hint"] = "SayKey"
        else:
            if previous.get("id_token"):
                params["id_token_hint"] = previous["id_token"]
            if previous.get("email"):
                params["login_hint"] = previous["email"]
            if not _has_plan(previous):
                params["prompt"] = "consent"
        try:
            browser_opened = webbrowser.open(f"{ISSUER}/api/accounts/authorize?{urlencode(params)}")
        except (OSError, webbrowser.Error):
            browser_opened = False
        if not browser_opened:
            raise AccountError("SayKey could not open your browser for ChatGPT sign-in.")
        deadline = time.monotonic() + 180
        while callback is None and time.monotonic() < deadline:
            server.handle_request()

    if callback is None:
        raise AccountError("ChatGPT sign-in timed out. Try again from Accounts.")
    if "error" in callback:
        raise AccountError("ChatGPT sign-in was canceled or declined.")
    code, issued = callback.get("code", []), callback.get("client_id", [])
    if len(code) != 1 or len(issued) > 1:
        raise AccountError("ChatGPT returned an incomplete sign-in response.")
    if previous is None:
        if not issued or issued[0] == DYNAMIC_CLIENT:
            raise AccountError("ChatGPT did not issue a SayKey account connection.")
        client_id = issued[0]
    elif issued and issued[0] != client_id:
        raise AccountError("ChatGPT returned a different SayKey account connection.")
    return client_id, nonce, _auth_request(TOKEN_PATH, {
        "grant_type": "authorization_code",
        "client_id": client_id,
        "code": code[0],
        "code_verifier": verifier,
        "redirect_uri": redirect,
        "resource": RESOURCE,
    })


def _verified_identity(id_token, client_id, nonce):
    if not isinstance(id_token, str):
        raise AccountError("ChatGPT did not return a verifiable account identity.")
    try:
        jwks = jwt.PyJWKClient(f"{ISSUER}/.well-known/jwks.json", timeout=8)
        key = jwks.get_signing_key_from_jwt(id_token)
        claims = jwt.decode(id_token, key.key, algorithms=["RS256"], issuer=ISSUER,
                            audience=client_id, options={"require": ["exp", "sub", "nonce"]})
        if claims["nonce"] != nonce or not claims["sub"]:
            raise ValueError
    except (jwt.PyJWTError, ValueError, OSError):
        raise AccountError("SayKey could not verify the ChatGPT account identity.") from None
    return claims


def _has_plan(record):
    return bool(record.get("access_token") and PLAN_SCOPE in record.get("scopes", []))


def _token_fields(response, previous=None):
    previous = previous or {}
    token = response.get("access_token")
    refresh = response.get("refresh_token")
    expiry = response.get("expires_in")
    scope = response.get("scope")
    if (not isinstance(token, str) or not token or not token.isascii()
            or any(not character.isprintable() or character.isspace() for character in token)
            or type(expiry) not in (int, float) or not 0 < expiry <= 86400
            or not isinstance(response.get("token_type"), str)
            or response["token_type"].lower() != "bearer"
            or (scope is not None and not isinstance(scope, str))
            or (refresh is not None and not isinstance(refresh, str))):
        raise AccountError("ChatGPT returned an incomplete account token response.")
    scopes = scope.split() if scope is not None else previous.get("scopes", [])
    if "offline_access" in scopes and not refresh:
        raise AccountError("ChatGPT did not return a renewable account connection.")
    return {
        "access_token": token,
        "refresh_token": refresh,
        "expires_at": time.time() + expiry,
        "scopes": scopes,
    }


def _clear_tokens(record):
    for name in ("access_token", "refresh_token", "id_token", "expires_at", "scopes"):
        record.pop(name, None)


def _revoke(client_id, refresh_token):
    for delay in (0, 0.25):
        if delay:
            time.sleep(delay)
        try:
            discovery = _auth_request(DISCOVERY_PATH, timeout=3)
            endpoint = urlsplit(discovery.get("revocation_endpoint", ""))
            if (endpoint.scheme != "https" or endpoint.netloc != AUTH_HOST
                    or not endpoint.path or endpoint.query or endpoint.fragment):
                return False
            _auth_request(endpoint.path, {
                "token": refresh_token,
                "token_type_hint": "refresh_token",
                "client_id": client_id,
            }, timeout=3)
            return True
        except _OAuthError as error:
            if not error.retryable:
                return False
        except (TypeError, ValueError):
            return False
    return False


class AccountStore:
    """Store each registration independently in one atomic encrypted snapshot."""

    def __init__(self, path=None):
        self._path = Path(path) if path is not None else CONFIG_PATH.with_name("chatgpt-accounts.dat")
        self._sign_in_lock = Lock()

    def _read(self):
        try:
            raw = self._path.read_bytes()
        except FileNotFoundError:
            return {"host_id": None, "active_id": None, "accounts": {}}
        except OSError:
            raise AccountError("SayKey could not read the saved ChatGPT accounts.") from None
        try:
            data = json.loads(_dpapi(raw, encrypt=False))
            if (not isinstance(data, dict) or not isinstance(data.get("accounts"), dict)
                    or any(not isinstance(record, dict) for record in data["accounts"].values())):
                raise ValueError
            return data
        except (ValueError, UnicodeError):
            raise AccountError("SayKey could not read the saved ChatGPT accounts.") from None

    def _write(self, data):
        blob = _dpapi(json.dumps(data, ensure_ascii=False).encode("utf-8"), encrypt=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=self._path.parent, delete=False) as file:
                temporary = Path(file.name)
                file.write(blob)
                file.flush()
                os.fsync(file.fileno())
            # A concurrent Windows reader can hold the file briefly while we replace it.
            for attempt in range(10):
                try:
                    os.replace(temporary, self._path)
                    return
                except PermissionError:
                    if attempt == 9:
                        raise
                    time.sleep(0.025)
        except OSError:
            raise AccountError("SayKey could not save the protected ChatGPT accounts.") from None
        finally:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass  # The temporary file contains only DPAPI ciphertext.

    @contextmanager
    def _locked(self, deadline):
        lock_path = self._path.with_suffix(".lock")
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            lock_file = lock_path.open("a+b")
        except OSError:
            raise AccountError("SayKey could not lock the ChatGPT account storage.") from None
        with lock_file:
            while True:
                try:
                    lock_file.seek(0)
                    msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise AccountError("ChatGPT account storage is busy. Try again.") from None
                    time.sleep(min(remaining, 0.025))
            try:
                yield
            finally:
                lock_file.seek(0)
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)

    @property
    def active_id(self):
        return self._read().get("active_id")

    @staticmethod
    def _profiles(data):
        accounts = data["accounts"]
        labels = {
            key: record.get("email") or record.get("name") or "ChatGPT account"
            for key, record in accounts.items()
        }
        counts = Counter(label.casefold() for label in labels.values())
        return [
            AccountProfile(
                key,
                f"{label} (connection {number})" if counts[label.casefold()] > 1 else label,
                _has_plan(accounts[key]),
            )
            for number, (key, label) in enumerate(labels.items(), 1)
        ]

    def profiles(self):
        return self._profiles(self._read())

    def select(self, profile_id):
        with self._locked(time.monotonic() + 8):
            data = self._read()
            record = data["accounts"].get(profile_id)
            if record is None or not _has_plan(record):
                raise AccountError("Reconnect this ChatGPT account before selecting it.")
            if data.get("active_id") != profile_id:
                data["active_id"] = profile_id
                self._write(data)

    def sign_in(self, profile_id=None):
        if not self._sign_in_lock.acquire(blocking=False):
            raise AccountError("ChatGPT sign-in is already open in your browser.")
        try:
            return self._sign_in(profile_id)
        finally:
            self._sign_in_lock.release()

    def _sign_in(self, profile_id):
        with self._locked(time.monotonic() + 8):
            data = self._read()
            previous = data["accounts"].get(profile_id)
            if profile_id is not None and previous is None:
                raise AccountError("This ChatGPT account is no longer saved.")
            generations = {key: value.get("generation", 0) for key, value in data["accounts"].items()}
            host_id = data.get("host_id")
            if not host_id:
                host_id = f"urn:uuid:{uuid4()}"
                data["host_id"] = host_id
                self._write(data)

        client_id, nonce, response = _authorize(profile_id or DYNAMIC_CLIENT, host_id, previous)
        id_token = response.get("id_token")
        claims = _verified_identity(id_token, client_id, nonce)
        subject = claims["sub"]
        if previous is not None and subject != previous.get("subject"):
            raise AccountError("The browser returned a different ChatGPT account. Use Add account for it.")
        record = {
            "subject": subject,
            "email": claims["email"] if isinstance(claims.get("email"), str) else "",
            "name": claims["name"] if isinstance(claims.get("name"), str) else "",
            "id_token": id_token,
            **_token_fields(response),
        }
        with self._locked(time.monotonic() + 8):
            data = self._read()
            existing = data["accounts"].get(client_id)
            if existing is not None and existing.get("subject") != subject:
                raise AccountError("The returned ChatGPT account conflicts with a saved registration.")
            generation = existing.get("generation", 0) if existing is not None else None
            if generation != generations.get(client_id):
                raise AccountError("This ChatGPT connection changed while you were signing in. Try again from Accounts.")
            record["generation"] = (generation or 0) + 1
            data["accounts"][client_id] = record
            if _has_plan(record):
                data["active_id"] = client_id
            elif data.get("active_id") == client_id:
                data["active_id"] = None
            self._write(data)
            return next(profile for profile in self._profiles(data) if profile.id == client_id)

    def sign_out(self, profile_id):
        with self._locked(time.monotonic() + 8):
            data = self._read()
            record = data["accounts"].get(profile_id)
            if record is None:
                raise AccountError("This ChatGPT account is no longer saved.")
            refresh = record.get("refresh_token")
            confirmed = _revoke(profile_id, refresh) if refresh else not _has_plan(record)
            _clear_tokens(record)
            record["generation"] = record.get("generation", 0) + 1
            if data.get("active_id") == profile_id:
                data["active_id"] = None
            self._write(data)
            return confirmed

    def access_token(self, profile_id, *, timeout=8.0):
        deadline = time.monotonic() + timeout
        with self._locked(deadline):
            data = self._read()
            record = data["accounts"].get(profile_id)
            if record is None or not _has_plan(record):
                raise AccountError("This ChatGPT account has no active plan permission.")
            if record.get("expires_at", 0) > time.time() + 15:
                return record["access_token"]
            refresh = record.get("refresh_token")
            if not refresh:
                raise AccountError("Reconnect this ChatGPT account in SayKey.")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise AccountError("ChatGPT account refresh timed out.")
            try:
                renewed = _auth_request(TOKEN_PATH, {
                    "grant_type": "refresh_token",
                    "client_id": profile_id,
                    "refresh_token": refresh,
                    "resource": RESOURCE,
                }, timeout=remaining)
            except _OAuthError as error:
                if error.code not in _EXPIRED_REFRESH:
                    raise
                _clear_tokens(record)
                if data.get("active_id") == profile_id:
                    data["active_id"] = None
                self._write(data)
                raise AccountError("Reconnect this ChatGPT account in SayKey.") from None
            record.update(_token_fields(renewed, record))
            if not _has_plan(record) and data.get("active_id") == profile_id:
                data["active_id"] = None
            self._write(data)
            if not _has_plan(record):
                raise AccountError("This ChatGPT account has no active plan permission.")
            return record["access_token"]
