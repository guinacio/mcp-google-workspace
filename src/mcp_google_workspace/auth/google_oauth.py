"""Browser OAuth connection flow for one authenticated MCP principal at a time."""

from __future__ import annotations

from dataclasses import replace
import json
import logging
import secrets
from urllib.parse import parse_qs, urlsplit

import requests
from typing import Annotated, Any, Literal, get_args

from fastmcp import Context, FastMCP
from google_auth_oauthlib.flow import Flow
from google.oauth2.credentials import Credentials
from starlette.requests import Request
from starlette.responses import HTMLResponse

from ..runtime import get_google_oauth_redirect_url
from ..common.async_ops import run_blocking
from ..common.errors import RecoverableToolError
from ..tool_tiers import TOOL_TIERS, tool_tier
from .accounts import (
    AccountSet,
    BoundAccount,
    GoogleAccount,
    account_required,
    bind_account,
    google_principal,
    load_accounts,
    new_account_id,
    normalized_label,
    registry_lock,
    save_accounts,
)
from .google_auth import (
    CAPABILITY_SCOPES,
    GoogleClientNotConfigured,
    consent_options,
    get_credentials,
    get_google_scopes,
    get_token_store,
    is_apps_dashboard_enabled,
    is_chat_enabled,
    is_gemini_enabled,
    is_keep_enabled,
    is_meet_enabled,
    is_remote_oauth_mode,
    resolve_client_credentials_path,
    run_local_consent,
    store_consent,
    with_known_addresses,
)
from .identity import Principal, current_principal, trusted_gateway_auth

#: Capability names accepted by the connection tools (the keys of CAPABILITY_SCOPES).
CapabilityName = Literal[
    "calendar", "chat", "docs", "drive", "forms", "gmail",
    "keep", "meet", "people", "sheets", "slides", "tasks",
]
if set(get_args(CapabilityName)) != set(CAPABILITY_SCOPES):  # pragma: no cover - import-time guard
    raise RuntimeError("CapabilityName is out of sync with CAPABILITY_SCOPES.")

LOGGER = logging.getLogger("mcp_google_workspace.oauth")
_REGISTERED_CALLBACK_SERVERS: set[int] = set()


def _flow(
    *,
    state: str | None = None,
    code_verifier: str | None = None,
    scopes: list[str] | None = None,
) -> Flow:
    credentials_path = resolve_client_credentials_path()
    if not credentials_path.exists():
        raise GoogleClientNotConfigured()
    flow = Flow.from_client_secrets_file(
        str(credentials_path),
        scopes=scopes or get_google_scopes(["gmail"]),
        state=state,
        redirect_uri=get_google_oauth_redirect_url(),
        autogenerate_code_verifier=False,
    )
    flow.code_verifier = code_verifier
    return flow


def _connection_target(principal: Principal, name: str | None) -> tuple[AccountSet, GoogleAccount, str | None]:
    """Which account a connect call is about: ``(accounts, account, label if it is new)``.

    ``name`` is a connected account's label or address (reconnect it, add
    services) or a new label (connect another account). Without it, the default
    account, or the first one.
    """
    accounts = load_accounts(principal)
    if name is None or not name.strip():
        return accounts, accounts.default, None
    existing = accounts.find(name)
    if existing is not None:
        return accounts, existing, None
    label = normalized_label(name)
    first = not accounts.registered and get_token_store().load_credentials_json(principal) is None
    return accounts, GoogleAccount(None if first else new_account_id(), label), label


def create_google_authorization(
    capabilities: list[str] | None = None, *, principal: Principal | None = None, account: str | None = None
) -> dict[str, Any]:
    """Create a one-time, PKCE-protected Google consent URL for the MCP caller."""
    if not is_remote_oauth_mode():
        raise RuntimeError("Remote Google authorization requires the HTTP OAuth callback mode.")
    caller = principal or current_principal()
    accounts, target, label = _connection_target(caller, account)
    principal = replace(caller, account=target.id)
    # RFC 7636 permits 43–128 characters. token_urlsafe(72) is about 96.
    code_verifier = secrets.token_urlsafe(72)
    selected_capabilities = capabilities or ["gmail"]
    newly_requested_scopes = get_google_scopes(selected_capabilities)
    scopes = _cumulative_authorization_scopes(principal, newly_requested_scopes)
    pending = get_token_store().create_oauth_state(
        principal, code_verifier, scopes=scopes, account_label=label
    )
    flow = _flow(state=pending.state, code_verifier=code_verifier, scopes=scopes)
    authorization_url, returned_state = flow.authorization_url(
        state=pending.state,
        access_type="offline",
        include_granted_scopes="true",
        **{"prompt": "consent", **consent_options(principal, target)},
    )
    if returned_state != pending.state:  # pragma: no cover - defensive provider invariant
        raise RuntimeError("Google OAuth returned an unexpected state value.")
    return {
        "authorization_url": authorization_url,
        "expires_at": pending.expires_at,
        "action": "Open authorization_url in a browser and complete Google consent.",
        "after_consent": {"tool": "get_google_connection_status", "arguments": {}},
        "capabilities": selected_capabilities,
        "requested_scopes": scopes,
        "newly_requested_scopes": newly_requested_scopes,
        **({"account": target.name} if label is not None or accounts.registered else {}),
        **({"if_callback_blocked": PASTE_HINT} if trusted_gateway_auth() else {}),
    }


def connect_local_google_account(
    capabilities: list[str] | None = None, account: str | None = None
) -> dict[str, Any]:
    """Complete or verify the single-user loopback OAuth grant used by MCPB/stdio."""
    # Validate caller-supplied names, while intentionally granting the complete
    # enabled local catalog once so cross-service tools never churn credentials.
    get_google_scopes(capabilities)
    requested_scopes = set(get_google_scopes())
    caller = current_principal()
    accounts, target, label = _connection_target(caller, account)
    with bind_account(BoundAccount(target, accounts, account)):
        if label is None:
            get_credentials(get_google_scopes())
        else:
            run_local_consent(replace(caller, account=target.id), label=label)
    connected = load_accounts(caller)
    used = connected.resolve(account)
    status = google_connection_status(principal=replace(caller, account=used.id))
    return {
        "state": status["state"],
        "connected": status["connected"],
        "mode": "local_stdio",
        "granted_capabilities": status.get("granted_capabilities", []),
        "granted_scopes": status.get("granted_scopes", []),
        "requested_capabilities": sorted(
            name for name, scopes in CAPABILITY_SCOPES.items() if requested_scopes.issuperset(scopes)
        ),
        "action": None if status["connected"] else status.get("action"),
        **(
            {
                "connected_account": {"label": used.label, "email": used.email},
                "accounts": accounts_overview(caller),
                "next": _next_step(connected),
            }
            if connected.registered
            else {}
        ),
    }


def accounts_overview(principal: Principal | None = None) -> list[dict[str, Any]]:
    """Every connected account of the caller, without calling Google."""
    caller = (principal or current_principal()).caller
    accounts = load_accounts(caller)
    overview = []
    for account in accounts.accounts:
        status = google_connection_status(principal=replace(caller, account=account.id))
        if not accounts.registered and status["state"] == "not_connected":
            continue
        overview.append(
            {
                "label": account.label,
                "email": account.email,
                "default": account.id == accounts.default.id,
                "state": status["state"],
                "granted_capabilities": status.get("granted_capabilities", []),
            }
        )
    return overview


def _next_step(accounts: AccountSet) -> str | None:
    """What the assistant should know once several accounts are connected."""
    if not accounts.multiple:
        return None
    steps = [
        "Pass account (a label or address) to Workspace tools, also when their listed schema does not show it "
        "yet. Reads without it use the default account; changes need it."
    ]
    steps += [
        f"{item.name} has no label: ask the user what to call it, then call update_google_account."
        for item in accounts.accounts
        if item.label is None
    ]
    return " ".join(steps)


def update_account(
    account: str | None = None, *, label: str | None = None, make_default: bool = False
) -> dict[str, Any]:
    """Name a connected account or make it the default one."""
    caller = current_principal()
    if label is None and not make_default:
        raise ValueError("Pass label, make_default true, or both.")
    new_label = normalized_label(label) if label is not None else None
    store = get_token_store()
    with registry_lock(caller, store):
        accounts = load_accounts(caller, store=store)
        if not accounts.registered and store.load_credentials_json(caller) is None:
            raise RecoverableToolError(
                "reauth_required",
                "No Google account is connected yet.",
                required_action={
                    "tool": "connect_google_workspace",
                    "arguments": {"account": new_label} if new_label else {},
                },
            )
        accounts = with_known_addresses(caller, accounts, store)
        target = accounts.resolve(account)
        if new_label is not None:
            holder = accounts.find(new_label)
            if holder is not None and holder.id != target.id:
                raise ValueError(f"{holder.describe()} already has the label {new_label!r}.")
            target = replace(target, label=new_label)
        accounts = accounts.with_account(target)
        if make_default:
            accounts = replace(accounts, default_id=target.id)
        save_accounts(caller, accounts, store=store)
    return {"status": "updated", "accounts": accounts_overview(caller), "next": _next_step(accounts)}


def _cumulative_authorization_scopes(
    principal: Principal, newly_requested_scopes: list[str]
) -> list[str]:
    """Explicitly retain prior grants instead of relying on provider-side union behavior."""
    existing_json = get_token_store().load_credentials_json(principal)
    if existing_json is None:
        return sorted(set(newly_requested_scopes))
    try:
        existing = Credentials.from_authorized_user_info(json.loads(existing_json))
    except (TypeError, ValueError, json.JSONDecodeError):
        return sorted(set(newly_requested_scopes))
    return sorted(set(newly_requested_scopes) | set(existing.scopes or []))


def google_connection_status(
    capability: str | None = None, *, principal: Principal | None = None
) -> dict[str, Any]:
    principal = principal or google_principal()
    store = get_token_store()
    credentials_json = store.load_credentials_json(principal)
    if credentials_json is None and store.has_undecryptable_credentials(principal):
        return {
            "state": "reauth_required",
            "connected": False,
            "principal_key": principal.storage_key,
            "granted_scopes": [],
            "action": (
                "Call connect_google_workspace to sign in again. The saved sign-in was encrypted with another "
                "key: another program uses the same folder, or this server's key was replaced. It is kept."
            ),
        }
    if credentials_json is None:
        return {
            "state": "not_connected",
            "connected": False,
            "principal_key": principal.storage_key,
            "granted_scopes": [],
        }
    required_scopes = get_google_scopes([capability]) if capability else []
    try:
        credentials = Credentials.from_authorized_user_info(json.loads(credentials_json))
    except (TypeError, ValueError, json.JSONDecodeError):
        return {
            "state": "error",
            "connected": False,
            "principal_key": principal.storage_key,
            "granted_scopes": [],
            "action": "Reconnect Google Workspace.",
        }
    granted_scopes = sorted(credentials.scopes or [])
    granted_capabilities = sorted(
        name
        for name in CAPABILITY_SCOPES
        if credentials.has_scopes(get_google_scopes([name]))
    )
    if required_scopes and not credentials.has_scopes(required_scopes):
        state = "missing_scopes"
        connected = False
        action = "Reconnect Google Workspace to grant the missing capabilities."
    elif credentials.valid:
        state = "connected"
        connected = True
        action = None
    elif credentials.expired and credentials.refresh_token:
        state = "refresh_required"
        connected = True
        action = "The next Workspace request will refresh the access token."
    else:
        state = "reauth_required"
        connected = False
        action = "Reconnect Google Workspace."
    return {
        "state": state,
        "connected": connected,
        "principal_key": principal.storage_key,
        "granted_scopes": granted_scopes,
        "granted_capabilities": granted_capabilities,
        "checked_capability": capability,
        "required_scopes": required_scopes,
        "expires_at": credentials.expiry.isoformat() if credentials.expiry else None,
        "action": action,
    }


def account_to_disconnect(name: str | None) -> GoogleAccount:
    accounts = load_accounts()
    if accounts.multiple and not (name or "").strip():
        raise account_required("disconnect_google_workspace", accounts)
    return accounts.resolve(name)


def disconnect_google_account(account: str | None = None) -> dict[str, Any]:
    target = account_to_disconnect(account)
    principal = replace(current_principal(), account=target.id)
    store = get_token_store()
    credentials_json = store.load_credentials_json(principal)
    revoked = False
    revocation_error: str | None = None
    if credentials_json is not None:
        payload = json.loads(credentials_json)
        token = payload.get("refresh_token") or payload.get("token")
        if isinstance(token, str) and token:
            try:
                response = requests.post(
                    "https://oauth2.googleapis.com/revoke",
                    params={"token": token},
                    headers={"content-type": "application/x-www-form-urlencoded"},
                    timeout=15,
                )
                revoked = response.status_code in {200, 400}
                if not revoked:
                    revocation_error = f"Google revocation returned HTTP {response.status_code}."
            except requests.RequestException as exc:
                revocation_error = f"Google revocation failed: {exc}"
    store.delete_credentials(principal)
    with registry_lock(principal, store):
        accounts = load_accounts(principal, store=store)
        if accounts.registered:
            save_accounts(principal, accounts.without(target), store=store)
    return {
        "status": "disconnected",
        "grant_revoked": revoked,
        "revocation_error": revocation_error,
    }


_CORE_NAMESPACES = ("calendar", "docs", "drive", "forms", "gmail", "people", "sheets", "slides", "tasks")


def register_connection_tools(server: FastMCP) -> None:
    """Register OAuth connection tools on the composed server exactly once."""

    @server.tool(name="connect_google_workspace")
    async def connect_google_workspace(
        capabilities: Annotated[
            list[CapabilityName] | None,
            (
                "Remote mode only: services to request access for, added to the ones already "
                "granted; omit for ['gmail']. Local mode always requests every enabled service."
            ),
        ] = None,
        account: Annotated[
            str | None,
            (
                "Label for the account, e.g. 'Personal' or 'Work'. A new label connects another Google "
                "account; the label or address of a connected one reconnects it or adds services to it. "
                "Omit when the user has just one account."
            ),
        ] = None,
        authorization_response: Annotated[
            str | None,
            (
                "Remote mode only: the full URL the browser ended on after Google consent, pasted "
                "back when the server's callback page could not be reached. Completes that consent "
                "instead of starting a new one; capabilities is ignored."
            ),
        ] = None,
    ) -> dict[str, Any]:
        """Connect the user's Google account, or add services to it, so Workspace tools can run; one account needs no
        label, and for several ask the user what to call each (e.g. Personal, Work) and connect them one at a time with
        account. In local mode it opens Google's consent page in the browser on the server machine and waits up to 180
        seconds, unless the stored grant already covers every enabled service. In remote mode it returns a one-time
        authorization_url, valid for 10 minutes, for the user to open; then call get_google_connection_status. Returns
        state, connected and granted_capabilities locally, or authorization_url and expires_at remotely."""
        if not is_remote_oauth_mode():
            if authorization_response:
                raise ValueError("authorization_response applies only to remote (callback) OAuth mode.")
            return await run_blocking(connect_local_google_account, capabilities, account)
        principal = current_principal()
        if authorization_response:
            return await run_blocking(complete_pasted_authorization, authorization_response, principal)
        return await run_blocking(
            create_google_authorization, capabilities, principal=principal, account=account
        )

    @server.tool(name="get_google_connection_status")
    async def get_google_connection_status(
        capability: Annotated[
            CapabilityName | None,
            (
                "One service to verify, e.g. 'calendar'; if the grant lacks its scopes, state is "
                "missing_scopes. Omit to report the overall connection only."
            ),
        ] = None,
        account: Annotated[
            str | None, "Label or address of the account to report on; omit for the default one."
        ] = None,
    ) -> dict[str, Any]:
        """Check whether the calling user has a stored Google connection and which services it grants, and what this
        server offers, without calling Google. Use it before connect_google_workspace, after a consent finishes, or to
        learn the active tool tier; for remote users tools/list already reflects the current grants, so list tools
        again after consent. Returns state (connected, refresh_required, missing_scopes, reauth_required, not_connected
        or error), connected, granted_capabilities, granted_scopes, expires_at, an action hint when the user must
        reconnect, accounts (label, email, default, state), and server (tool_tier, enabled_namespaces, optional_namespaces, file_inputs, tool_search)."""
        from ..tool_discovery import tool_search_enabled  # imports auth; resolved at call time

        def read() -> tuple[dict[str, Any], list[dict[str, Any]]]:
            caller = current_principal()
            target = load_accounts(caller).resolve(account)
            status = google_connection_status(capability, principal=replace(caller, account=target.id))
            return status, accounts_overview(caller)

        status, accounts = await run_blocking(read)
        optional = {
            "apps": is_apps_dashboard_enabled(),
            "chat": is_chat_enabled(),
            "gemini": is_gemini_enabled(),
            "keep": is_keep_enabled(),
            "meet": is_meet_enabled(),
        }
        expires_at = status.get("expires_at")
        action = status.get("action")
        return {
            "state": str(status.get("state")),
            "connected": bool(status.get("connected")),
            "granted_capabilities": list(status.get("granted_capabilities", [])),
            "granted_scopes": list(status.get("granted_scopes", [])),
            "checked_capability": str(capability) if capability is not None else None,
            "required_scopes": list(status.get("required_scopes", [])),
            "expires_at": str(expires_at) if expires_at is not None else None,
            "action": str(action) if action is not None else None,
            "accounts": list(accounts),
            # What this deployment offers, from its configuration alone.
            "server": {
                "tool_tier": str(tool_tier()),
                "tool_tiers": list(TOOL_TIERS),
                "enabled_namespaces": sorted([*_CORE_NAMESPACES, *(name for name, on in optional.items() if on)]),
                "optional_namespaces": {
                    "apps": bool(optional["apps"]),
                    "chat": bool(optional["chat"]),
                    "gemini": bool(optional["gemini"]),
                    "keep": bool(optional["keep"]),
                    "meet": bool(optional["meet"]),
                },
                "oauth_capabilities": sorted(CAPABILITY_SCOPES),
                "file_inputs": {
                    "remote": "Call uploads_file_manager, then pass the upload's uploaded_file handle.",
                    "local": "Trusted stdio clients may pass local filesystem paths.",
                    "drive": "Gemini media tools also accept drive_file_id.",
                },
                "tool_search": bool(tool_search_enabled()),
            },
        }

    @server.tool(name="disconnect_google_workspace")
    async def disconnect_google_workspace_tool(
        account: Annotated[
            str | None,
            "Label or address of the account to disconnect. Required when several are connected.",
        ] = None,
        ctx: Context | None = None,
    ) -> dict[str, Any]:
        """Disconnect the calling user's Google account: revoke the grant at Google and delete this user's stored
        credentials; other users' connections are untouched. The user is asked to confirm first, and the call returns
        status 'cancelled' if declined. Returns status 'disconnected' with grant_revoked and revocation_error; the
        stored credentials are deleted even when revocation fails. Reconnect later with connect_google_workspace."""
        return await run_blocking(disconnect_google_account, account)

    @server.tool(name="update_google_account")
    async def update_google_account(
        account: Annotated[
            str | None, "Current label or address of the account; omit for the default (or only) one."
        ] = None,
        label: Annotated[str | None, "New label, 1 to 40 characters, e.g. 'Personal' or 'Work'."] = None,
        make_default: Annotated[
            bool, "True makes this the account that reads use when a call names none."
        ] = False,
    ) -> dict[str, Any]:
        """Name a connected Google account, or make it the default one, for a user with several accounts. Pass label,
        make_default or both; to connect another account use connect_google_workspace. Returns status 'updated' and
        accounts (label, email, default, state and granted_capabilities of each)."""
        result = await run_blocking(update_account, account, label=label, make_default=make_default)
        return {"status": "updated", "accounts": list(result["accounts"]), "next": result["next"]}


#: Authorization-response issuers accepted from Google (RFC 9207). Google is
#: the only authorization server this callback ever redirects to, so a
#: different ``iss`` indicates a mix-up or forged response and is refused.
GOOGLE_AUTHORIZATION_ISSUERS = frozenset({"https://accounts.google.com", "accounts.google.com"})

_CALLBACK_MESSAGES = {
    "invalid_state": "Invalid or expired OAuth state. Start the connection again from MCP.",
    "not_completed": "Google authorization was not completed. You may close this window and try again.",
    "issuer_mismatch": "The authorization response came from an unexpected issuer. Start the connection again from MCP.",
    "account_already_connected": (
        "This Google account is already connected. Start the connection again from MCP and choose the other account."
    ),
    "wrong_google_account": (
        "This is not the Google account being reconnected. Start the connection again from MCP and choose that account."
    ),
    "label_in_use": "Another connected account has this label. Start the connection again from MCP with another one.",
    "failed": "Google authorization could not be completed. Return to MCP and try again.",
}


def complete_google_authorization(
    state: str,
    code: str | None,
    error: str | None,
    issuer: str | None,
    *,
    expected_principal: Principal | None = None,
) -> str:
    """Finish one Google authorization response (blocking I/O; run off the loop).

    Returns ``"connected"`` or one of the ``_CALLBACK_MESSAGES`` keys. The
    opaque one-time state is consumed first, whatever the outcome, so a
    response can never be replayed. The code is exchanged directly (with the
    PKCE verifier bound to that state) rather than by re-parsing the callback
    URL, whose scheme and host are the proxy-internal ones behind TLS
    termination. The exchange result is stored only under the principal that
    created the state; the MCP bearer token is never involved.

    ``expected_principal`` is set when the response is pasted into a tool call
    instead of reaching the callback route: the state must then belong to the
    caller, so one user cannot complete another user's pending consent.
    """
    return _complete_authorization(state, code, error, issuer, expected_principal=expected_principal)[0]


def _complete_authorization(
    state: str,
    code: str | None,
    error: str | None,
    issuer: str | None,
    *,
    expected_principal: Principal | None = None,
) -> tuple[str, Principal | None]:
    """:func:`complete_google_authorization` with the account that was connected."""
    store = get_token_store()
    pending = store.consume_oauth_state(state) if state else None
    if pending is None:
        return "invalid_state", None
    if expected_principal is not None and pending.principal.caller.storage_key != expected_principal.storage_key:
        LOGGER.warning("Pasted Google OAuth response rejected: state belongs to another principal.")
        return "invalid_state", None
    if error or not code:
        return "not_completed", None
    if issuer is not None and issuer not in GOOGLE_AUTHORIZATION_ISSUERS:
        LOGGER.warning("Google OAuth callback rejected: unexpected authorization issuer.")
        return "issuer_mismatch", None
    try:
        previous_json = store.load_credentials_json(pending.principal)
        flow = _flow(
            state=state,
            code_verifier=pending.code_verifier,
            scopes=list(pending.scopes),
        )
        flow.fetch_token(code=code)
        if not flow.credentials.has_scopes(list(pending.scopes)):
            raise RuntimeError("Google did not preserve all previously granted scopes.")
        payload = json.loads(flow.credentials.to_json())
        if not payload.get("refresh_token") and previous_json is not None:
            previous = json.loads(previous_json)
            if previous.get("refresh_token"):
                payload["refresh_token"] = previous["refresh_token"]
        connected = store_consent(
            pending.principal,
            flow.credentials,
            json.dumps(payload, separators=(",", ":")),
            label=pending.account_label,
            store=store,
        )
    except RecoverableToolError as exc:
        LOGGER.warning("Google OAuth consent refused (%s).", exc.error_code)
        return exc.error_code, None
    except Exception as exc:  # noqa: BLE001 - provider error shape varies
        LOGGER.warning("Google OAuth code exchange failed (%s).", type(exc).__name__)
        return "failed", None
    return "connected", connected


PASTE_HINT = (
    "If the browser shows an error page such as 'Bearer token required' after consent (the server "
    "sits behind an authenticating gateway that blocks the callback), copy the complete URL from the "
    "browser's address bar and call connect_google_workspace with authorization_response set to it."
)


def complete_pasted_authorization(authorization_response: str, principal: Principal) -> dict[str, Any]:
    """Finish consent from a callback URL the user copied out of the browser (blocking)."""
    raw = authorization_response.strip()
    query = urlsplit(raw).query if "://" in raw else raw.lstrip("?")
    params = parse_qs(query, keep_blank_values=False)

    def first(name: str) -> str | None:
        values = params.get(name)
        return values[0] if values else None

    outcome, connected = _complete_authorization(
        first("state") or "",
        first("code"),
        first("error"),
        first("iss"),
        expected_principal=principal,
    )
    if outcome != "connected":
        return {"state": outcome, "connected": False, "message": _CALLBACK_MESSAGES[outcome]}
    status = google_connection_status(principal=connected)
    accounts = load_accounts(principal)
    used = accounts.by_id(connected.account) if connected is not None else None
    return {
        "state": str(status.get("state")),
        "connected": bool(status.get("connected")),
        "granted_capabilities": list(status.get("granted_capabilities", [])),
        **(
            {"connected_account": {"label": used.label, "email": used.email}}
            if used is not None and accounts.registered
            else {}
        ),
        "message": "Google Workspace connected. List tools again to see the newly granted services.",
    }


def register_oauth_callback_route(server: FastMCP) -> None:
    """Register the unprotected callback; opaque one-time state authenticates it."""
    server_id = id(server)
    if server_id in _REGISTERED_CALLBACK_SERVERS:
        return
    _REGISTERED_CALLBACK_SERVERS.add(server_id)

    @server.custom_route("/google/oauth/callback", methods=["GET"], include_in_schema=False)
    async def google_oauth_callback(request: Request) -> HTMLResponse:
        params = request.query_params
        outcome = await run_blocking(
            complete_google_authorization,
            params.get("state", ""),
            params.get("code"),
            params.get("error"),
            params.get("iss"),
        )
        if outcome != "connected":
            return HTMLResponse(_CALLBACK_MESSAGES[outcome], status_code=400)
        return HTMLResponse(
            "<html><body><h2>Google Workspace connected</h2>"
            "<p>You can close this window and return to your MCP client.</p></body></html>"
        )
