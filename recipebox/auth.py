"""Admin login for the editor: a local password and/or Microsoft Entra ID (OpenID Connect), or,
for the editor on Azure Static Web Apps, the platform's built-in sign-in.

Configuration (environment variables, or a .env file; see .env.example):

  RECIPEBOX_AUTH                  app (default): the editor's own login, below.
                                  swa: Azure Static Web Apps built-in sign-in. The platform signs
                                  people in and passes the user to the app in the
                                  x-ms-client-principal header, which it strips from requests. Only
                                  trustworthy behind Static Web Apps: the Function sets it there.
  RECIPEBOX_AUTH_PROVIDERS        swa: sign-in providers offered, comma-separated: github, aad
                                  (default: github)
  RECIPEBOX_ADMIN_ROLE            swa: role that may edit, given by invitation (default: admin)

  RECIPEBOX_SECRET_KEY            signs the session cookie. Set it, or every restart logs you out.
  RECIPEBOX_ADMIN_USER            local admin username (default: admin)
  RECIPEBOX_ADMIN_PASSWORD_HASH   from `python -m recipebox hash-password`; enables password login.
                                  Until this (or Entra ID) is set, admin/admin works from localhost only.
  RECIPEBOX_ALLOW_DEFAULT_LOGIN   false turns that admin/admin fallback off (default: true, but false
                                  on Azure App Service, which sets WEBSITE_SITE_NAME)
  RECIPEBOX_SESSION_HOURS         log out after this many hours without activity (default: 8)
  RECIPEBOX_LOGIN_MAX_ATTEMPTS    failed password logins allowed per address... (default: 5)
  RECIPEBOX_LOGIN_LOCKOUT_MINUTES ...within this many minutes before locking it out (default: 15)

  RECIPEBOX_ENTRA_TENANT_ID       directory (tenant) ID of your Entra app registration
  RECIPEBOX_ENTRA_CLIENT_ID       application (client) ID
  RECIPEBOX_ENTRA_CLIENT_SECRET   client secret value
  RECIPEBOX_ENTRA_ADMINS          comma-separated emails / UPNs / object IDs allowed in
  RECIPEBOX_ENTRA_ADMIN_ROLE      app role that also grants access (default: Recipes.Admin)
  RECIPEBOX_ENTRA_REDIRECT_URI    override the callback URL (needed behind a reverse proxy)

Entra login is enabled when tenant, client ID and secret are all set. It needs `pip install msal`.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from dataclasses import dataclass, field

from .config import ConfigError, env_bool, env_float, env_int

DEFAULT_PASSWORD = "admin"
LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost"}
SWA_PROVIDERS = {"github": "GitHub", "aad": "Microsoft"}  # Static Web Apps' preconfigured providers

_GUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)


# ---------------------------------------------------------------- passwords
def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def hash_password(password: str, *, n: int = 2**15, r: int = 8, p: int = 1) -> str:
    """scrypt hash, stored as scrypt$n$r$p$salt$hash."""
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, maxmem=2**26, dklen=32)
    return f"scrypt${n}${r}${p}${_b64(salt)}${_b64(dk)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt, dk = stored.strip().split("$")
        if algo != "scrypt":
            return False
        expected = _unb64(dk)
        got = hashlib.scrypt(password.encode(), salt=_unb64(salt), n=int(n), r=int(r), p=int(p),
                             maxmem=2**26, dklen=len(expected))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(got, expected)


# ---------------------------------------------------------------- config
@dataclass
class AuthConfig:
    secret_key: str = ""
    secret_is_random: bool = False
    admin_user: str = "admin"
    password_hash: str | None = None
    entra_tenant: str | None = None
    entra_client_id: str | None = None
    entra_client_secret: str | None = None
    entra_admins: set[str] = field(default_factory=set)
    entra_admin_role: str = "Recipes.Admin"
    entra_redirect_uri: str | None = None
    session_hours: float = 8
    login_max_attempts: int = 5
    login_lockout_minutes: float = 15
    allow_default_login: bool = True
    mode: str = "app"                                   # app | swa
    swa_providers: list[str] = field(default_factory=lambda: ["github"])
    swa_admin_role: str = "admin"

    @classmethod
    def from_env(cls) -> "AuthConfig":
        e = os.environ.get
        key = e("RECIPEBOX_SECRET_KEY", "")
        mode = (e("RECIPEBOX_AUTH") or "app").strip().lower()
        if mode not in ("app", "swa"):
            raise ConfigError(f"RECIPEBOX_AUTH must be app or swa, not {mode!r}.")
        providers = [x.strip().lower() for x in (e("RECIPEBOX_AUTH_PROVIDERS") or "github").split(",") if x.strip()]
        unknown = [x for x in providers if x not in SWA_PROVIDERS]
        if unknown or not providers:
            raise ConfigError(f"RECIPEBOX_AUTH_PROVIDERS can list {', '.join(SWA_PROVIDERS)}; "
                              f"got {', '.join(unknown) or 'nothing'}.")
        return cls(
            mode=mode, swa_providers=providers, swa_admin_role=e("RECIPEBOX_ADMIN_ROLE") or "admin",
            secret_key=key or secrets.token_urlsafe(32), secret_is_random=not key,
            admin_user=e("RECIPEBOX_ADMIN_USER") or "admin",
            password_hash=e("RECIPEBOX_ADMIN_PASSWORD_HASH") or None,
            entra_tenant=e("RECIPEBOX_ENTRA_TENANT_ID") or None,
            entra_client_id=e("RECIPEBOX_ENTRA_CLIENT_ID") or None,
            entra_client_secret=e("RECIPEBOX_ENTRA_CLIENT_SECRET") or None,
            entra_admins={x.strip().lower() for x in (e("RECIPEBOX_ENTRA_ADMINS") or "").split(",") if x.strip()},
            entra_admin_role=e("RECIPEBOX_ENTRA_ADMIN_ROLE") or "Recipes.Admin",
            entra_redirect_uri=e("RECIPEBOX_ENTRA_REDIRECT_URI") or None,
            session_hours=env_float("RECIPEBOX_SESSION_HOURS", 8, minimum=0.05),
            login_max_attempts=env_int("RECIPEBOX_LOGIN_MAX_ATTEMPTS", 5, minimum=1),
            login_lockout_minutes=env_float("RECIPEBOX_LOGIN_LOCKOUT_MINUTES", 15, minimum=0),
            # A hosted server sits behind a proxy, where "localhost" can't be trusted: no default login.
            allow_default_login=env_bool("RECIPEBOX_ALLOW_DEFAULT_LOGIN", default=not e("WEBSITE_SITE_NAME")),
        )

    @property
    def default_password_active(self) -> bool:
        """admin/admin works until a real password or Entra ID is configured (localhost only)."""
        return self.allow_default_login and not self.password_hash and not self.entra_enabled

    @property
    def password_enabled(self) -> bool:
        return bool(self.password_hash) or self.default_password_active

    def check_password(self, password: str) -> bool:
        if self.password_hash:
            return verify_password(password, self.password_hash)
        if self.default_password_active:
            return hmac.compare_digest(password.encode(), DEFAULT_PASSWORD.encode())
        return False

    @property
    def entra_enabled(self) -> bool:
        return bool(self.entra_tenant and self.entra_client_id and self.entra_client_secret)

    @property
    def any_enabled(self) -> bool:
        return self.password_enabled or self.entra_enabled

    @property
    def swa(self) -> bool:
        return self.mode == "swa"


# ---------------------------------------------------------------- Static Web Apps sign-in
def swa_principal(header: str | None) -> dict | None:
    """The signed-in user from Static Web Apps' x-ms-client-principal header (base64 JSON)."""
    if not header:
        return None
    try:
        data = json.loads(base64.b64decode(header, validate=False))
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict) or not data.get("userId"):
        return None
    roles = data.get("userRoles") or []
    return {"name": str(data.get("userDetails") or data["userId"]), "provider": str(data.get("identityProvider") or ""),
            "roles": [str(r) for r in roles] if isinstance(roles, list) else []}


# ---------------------------------------------------------------- brute-force guard
class LoginThrottle:
    """At most `limit` failed password attempts per client address per `window` seconds."""

    def __init__(self, limit: int = 5, window: float = 900):
        self.limit, self.window = limit, window
        self._fails: dict[str, list[float]] = {}

    def _recent(self, key: str) -> list[float]:
        now = time.monotonic()
        recent = [t for t in self._fails.get(key, []) if now - t < self.window]
        self._fails[key] = recent
        return recent

    def blocked(self, key: str) -> bool:
        return len(self._recent(key)) >= self.limit

    def fail(self, key: str) -> None:
        self._recent(key).append(time.monotonic())

    def reset(self, key: str) -> None:
        self._fails.pop(key, None)


# ---------------------------------------------------------------- Entra ID
class EntraError(Exception):
    pass


class EntraLogin:
    """Authorization-code flow (with PKCE) via MSAL, which also validates the ID token."""

    def __init__(self, cfg: AuthConfig):
        self.cfg = cfg
        self._msal_app = None

    def client(self):
        if self._msal_app is None:
            try:
                import msal
            except ImportError as e:  # pragma: no cover - depends on environment
                raise EntraError("Entra ID login needs the msal package: pip install msal") from e
            self._msal_app = msal.ConfidentialClientApplication(
                self.cfg.entra_client_id, client_credential=self.cfg.entra_client_secret,
                authority=f"https://login.microsoftonline.com/{self.cfg.entra_tenant}")
        return self._msal_app

    def start(self, redirect_uri: str) -> tuple[str, dict]:
        """Returns (URL to send the browser to, flow state to keep in the session)."""
        flow = self.client().initiate_auth_code_flow(scopes=[], redirect_uri=redirect_uri,
                                                      prompt="select_account")
        url = flow.pop("auth_uri")
        flow.pop("claims_challenge", None)
        return url, flow

    def finish(self, flow: dict, params: dict) -> dict:
        """Exchange the code; return the admin's identity or raise EntraError."""
        if not flow:
            raise EntraError("Login session expired. Please try again.")
        try:
            result = self.client().acquire_token_by_auth_code_flow(flow, params)
        except ValueError as e:  # state mismatch etc.
            raise EntraError("Login response didn't match this session. Please try again.") from e
        if "error" in result:
            raise EntraError(result.get("error_description") or result["error"])
        claims = result.get("id_token_claims") or {}
        return self.authorize(claims)

    def authorize(self, claims: dict) -> dict:
        tenant = self.cfg.entra_tenant or ""
        if _GUID.match(tenant) and claims.get("tid", "").lower() != tenant.lower():
            raise EntraError("That account belongs to a different organization.")
        ids = {str(claims.get(k, "")).lower() for k in ("oid", "preferred_username", "email", "upn")} - {""}
        roles = set(claims.get("roles") or [])
        if not (ids & self.cfg.entra_admins or self.cfg.entra_admin_role in roles):
            who = claims.get("preferred_username") or claims.get("email") or claims.get("oid", "this account")
            raise EntraError(f"{who} isn't allowed to edit recipes.")
        name = claims.get("name") or claims.get("preferred_username") or claims.get("oid")
        return {"name": name, "method": "entra", "oid": claims.get("oid")}


def safe_next(target: str | None, default: str = "/") -> str:
    """Only allow redirects to a path on this site."""
    if not target or not target.startswith("/") or target.startswith(("//", "/\\")):
        return default
    return target
