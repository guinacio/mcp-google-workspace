"""Request-scoped authenticated identities for Google Workspace access."""

from __future__ import annotations

from dataclasses import dataclass, replace
from hashlib import sha256
import os
from typing import Any

from fastmcp.server.dependencies import get_access_token


class PrincipalRequiredError(PermissionError):
    """Raised when Workspace data is requested without an authenticated user."""


@dataclass(frozen=True, slots=True)
class Principal:
    """Stable tenant identity derived from a verified MCP bearer token."""

    issuer: str
    subject: str
    client_id: str | None = None
    #: One of the caller's further Google accounts (``auth.accounts``); ``None``
    #: for the caller itself and its first account.
    account: str | None = None

    @property
    def storage_key(self) -> str:
        """Opaque filesystem-safe key; never expose the raw subject in a path."""
        key = sha256(f"{self.issuer}\x00{self.subject}".encode("utf-8")).hexdigest()
        if self.account is None:
            return key
        return sha256(f"{key}\x00account\x00{self.account}".encode("utf-8")).hexdigest()

    @property
    def caller(self) -> Principal:
        """The MCP caller, whichever of their Google accounts this names."""
        return self if self.account is None else replace(self, account=None)


UNAUTHENTICATED_ISSUER = "unauthenticated"


TRUSTED_GATEWAY_AUTH_ENV = "MCP_TRUSTED_GATEWAY_AUTH"


def trusted_gateway_auth() -> bool:
    """Whether an upstream gateway authenticates every request for one owner.

    Set by the hosted-gateway entrypoint (``horizon_server.py``), where a
    platform such as Prefect Horizon authenticates callers before they reach
    the server and forwards no verifiable identity. The process then serves a
    single trusted principal (``MCP_LOCAL_PRINCIPAL``) while still using the
    remote Google OAuth callback flow. Never enable it on a server reachable
    without that gateway: every caller would act as the owner.
    """
    return os.getenv(TRUSTED_GATEWAY_AUTH_ENV, "").strip().lower() in {"1", "true", "yes", "on"}


def remote_identity_required() -> bool:
    """Whether this process serves remote, bearer-authenticated users.

    True for the authenticated HTTP entrypoint and any task worker sharing its
    configuration (``MCP_GOOGLE_OAUTH_REDIRECT_URL`` selects remote Google
    OAuth; ``MCP_HTTP_JWT_ISSUER`` configures MCP bearer verification), unless
    a trusted gateway authenticates callers (:func:`trusted_gateway_auth`).
    """
    if trusted_gateway_auth():
        return False
    return bool(
        os.getenv("MCP_GOOGLE_OAUTH_REDIRECT_URL", "").strip()
        or os.getenv("MCP_HTTP_JWT_ISSUER", "").strip()
    )


def current_principal(*, require_authenticated: bool = True) -> Principal:
    """Return the verified bearer-token subject for the active MCP request.

    FastMCP verifies the bearer token before invoking a tool and makes its
    claims available through ``get_access_token``. Stdio uses a local identity;
    the Streamable HTTP entrypoint installs bearer authentication before Workspace tools
    can be reached.
    """
    token = get_access_token()
    if token is not None:
        claims: dict[str, Any] = token.claims or {}
        subject = claims.get("sub")
        issuer = claims.get("iss")
        if isinstance(subject, str) and subject and isinstance(issuer, str) and issuer:
            return Principal(issuer=issuer, subject=subject, client_id=token.client_id)
        raise PrincipalRequiredError("Authenticated access token must contain non-empty iss and sub claims.")

    if remote_identity_required():
        # Remote HTTP (and its task workers) never fall back to the trusted
        # local principal: a request or a background task whose bearer token
        # is missing or expired has no identity at all.
        if not require_authenticated:
            return Principal(issuer=UNAUTHENTICATED_ISSUER, subject="anonymous")
        raise PrincipalRequiredError(
            "An authenticated MCP bearer token is required to access Google Workspace data."
        )
    local_subject = os.getenv("MCP_LOCAL_PRINCIPAL", "local-user").strip()
    if local_subject:
        return Principal(issuer="local", subject=local_subject)
    if not require_authenticated:
        return Principal(issuer="local", subject="anonymous")
    raise PrincipalRequiredError(
        "An authenticated MCP bearer token is required to access Google Workspace data."
    )
