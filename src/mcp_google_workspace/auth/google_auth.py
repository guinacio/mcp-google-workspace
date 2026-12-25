"""Shared OAuth2 helpers for Google Workspace API services."""

from __future__ import annotations

import logging
import json
from hashlib import sha256
import os
from dataclasses import replace
from threading import Lock, RLock
from pathlib import Path
from typing import Any
from weakref import WeakValueDictionary

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_httplib2 import AuthorizedHttp
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import HttpRequest

from ..common.errors import RecoverableToolError
from ..runtime import (
    RuntimeSettings,
    get_runtime_settings,
    get_token_storage_settings,
    is_local_runtime,
    local_home_dir,
)
from ..tool_tiers import optional_namespaces_default_on
from .accounts import (
    AccountSet,
    GoogleAccount,
    bound_account,
    google_principal,
    load_accounts,
    new_account_id,
    with_default_labels,
    registry_lock,
    save_accounts,
)
from .connections import ReusingHttp
from .identity import Principal
from .token_store import (
    EncryptedTokenStore,
    RedisEncryptedTokenStore,
    TokenStore,
    TokenStoreError,
)

GMAIL_SCOPES = [
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/gmail.compose",
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/gmail.settings.basic",
]

CALENDAR_SCOPES = [
    "https://www.googleapis.com/auth/calendar",
]

ACCOUNT_TIMEZONE_SCOPES = [
    "https://www.googleapis.com/auth/calendar.settings.readonly",
]

DRIVE_SCOPES = [
    "https://www.googleapis.com/auth/drive",
]

SHEETS_SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
]

DOCS_SCOPES = [
    "https://www.googleapis.com/auth/documents",
]

TASKS_SCOPES = [
    "https://www.googleapis.com/auth/tasks",
]

PEOPLE_SCOPES = [
    "https://www.googleapis.com/auth/contacts",
]

FORMS_SCOPES = [
    "https://www.googleapis.com/auth/forms.body",
    "https://www.googleapis.com/auth/forms.responses.readonly",
]

SLIDES_SCOPES = [
    "https://www.googleapis.com/auth/presentations",
]

KEEP_SCOPES = [
    "https://www.googleapis.com/auth/keep",
]

CHAT_SCOPES = [
    "https://www.googleapis.com/auth/chat.messages",
    "https://www.googleapis.com/auth/chat.messages.readonly",
    "https://www.googleapis.com/auth/chat.memberships.readonly",
    "https://www.googleapis.com/auth/chat.spaces.readonly",
]

MEET_SCOPES = [
    "https://www.googleapis.com/auth/meetings.space.created",
    "https://www.googleapis.com/auth/meetings.space.readonly",
]

CAPABILITY_SCOPES: dict[str, list[str]] = {
    "gmail": GMAIL_SCOPES,
    "calendar": CALENDAR_SCOPES,
    "drive": DRIVE_SCOPES,
    "sheets": SHEETS_SCOPES,
    "docs": DOCS_SCOPES,
    "tasks": TASKS_SCOPES,
    "people": PEOPLE_SCOPES,
    "forms": FORMS_SCOPES,
    "slides": SLIDES_SCOPES,
    "keep": KEEP_SCOPES,
    "chat": CHAT_SCOPES,
    "meet": MEET_SCOPES,
}

# These namespaces normalize provider timestamps in the user's Google Calendar
# timezone. They need only Calendar settings metadata, not broad Calendar access.
TIMEZONE_DEPENDENT_CAPABILITIES = {
    "gmail",
    "drive",
    "tasks",
    "forms",
    "keep",
    "chat",
    "meet",
}

API_CAPABILITY = {
    "gmail": "gmail",
    "calendar": "calendar",
    "drive": "drive",
    "sheets": "sheets",
    "docs": "docs",
    "tasks": "tasks",
    "people": "people",
    "forms": "forms",
    "slides": "slides",
    "keep": "keep",
    "chat": "chat",
    "meet": "meet",
}

LOGGER = logging.getLogger(__name__)
_CREDENTIAL_LOCKS_GUARD = Lock()
_CREDENTIAL_LOCKS: WeakValueDictionary[str, RLock] = WeakValueDictionary()


def _credential_lock(storage_key: str) -> RLock:
    with _CREDENTIAL_LOCKS_GUARD:
        return _CREDENTIAL_LOCKS.setdefault(storage_key, RLock())


class GoogleAccountConnectionRequired(PermissionError):
    """Raised when the authenticated MCP user has not connected Google yet."""


class GoogleAccountReauthenticationRequired(PermissionError):
    """Raised after an invalid per-user Google refresh token is discarded."""


def is_remote_oauth_mode() -> bool:
    """Return whether OAuth uses the authenticated remote callback flow."""
    return bool(os.getenv("MCP_GOOGLE_OAUTH_REDIRECT_URL", "").strip())


def google_account_email(credentials: Credentials) -> str | None:
    """Address of the Google account a grant belongs to, from a service it covers.

    The granted scopes include no identity scope (asking for one now would send
    every existing user back through consent), so the first granted service
    that knows the address answers. ``None`` when none does.
    """

    def ask(api: str, version: str) -> Any:
        settings = get_runtime_settings()
        return build(
            api, version, http=_build_authorized_http(credentials, settings, api), cache_discovery=False
        )

    lookups: tuple[tuple[str, Any], ...] = (
        ("gmail", lambda: ask("gmail", "v1").users().getProfile(userId="me").execute()["emailAddress"]),
        ("calendar", lambda: ask("calendar", "v3").calendars().get(calendarId="primary").execute()["id"]),
        ("drive", lambda: ask("drive", "v3").about().get(fields="user").execute()["user"]["emailAddress"]),
    )
    for capability, lookup in lookups:
        if not credentials.has_scopes(CAPABILITY_SCOPES[capability]):
            continue
        try:
            return str(lookup())
        except Exception as exc:  # noqa: BLE001 - e.g. an API the user did not enable; the next one may answer
            LOGGER.info("Could not read the account address from %s (%s).", capability, type(exc).__name__)
    return None


def consent_options(principal: Principal, account: GoogleAccount | None) -> dict[str, str]:
    """Extra Google consent parameters that steer the browser to the right account."""
    options: dict[str, str] = {}
    if principal.account is not None:
        # The browser is already signed in to another account: let the user choose.
        options["prompt"] = "select_account consent"
    if account is not None and account.email:
        options["login_hint"] = account.email
    return options


def _same_address(first: str | None, second: str | None) -> bool:
    return first is not None and second is not None and first.casefold() == second.casefold()


def with_known_addresses(principal: Principal, accounts: AccountSet, store: TokenStore) -> AccountSet:
    """Look up the addresses of accounts connected before addresses were recorded."""
    for account in accounts.accounts:
        if account.email is not None:
            continue
        raw = store.load_credentials_json(replace(principal, account=account.id))
        if raw is None:
            continue
        email = google_account_email(Credentials.from_authorized_user_info(json.loads(raw)))
        accounts = accounts.with_account(replace(account, email=email))
    return accounts


def store_consent(
    principal: Principal,
    credentials: Credentials,
    credentials_json: str,
    *,
    label: str | None = None,
    store: TokenStore,
) -> Principal:
    """Store a finished consent under the account it belongs to, and record that account.

    ``principal`` names the account the consent was started for and ``label``
    the name of an account being added. The browser decides which Google
    account actually signs in, so with several accounts the address is checked
    before anything is stored: a grant never lands under another account's label.
    Returns the storage identity used.
    """
    with registry_lock(principal, store):
        accounts = load_accounts(principal, store=store)
        if not accounts.registered and principal.account is None and label is None:
            # One unnamed account: nothing to tell apart.
            store.save_credentials_json(principal, credentials_json)
            return principal
        if label is not None and accounts.registered and principal.account is None:
            # Two first consents were open at once; the other one finished first.
            principal = replace(principal, account=new_account_id())
        email = google_account_email(credentials)
        if label is not None and principal.account is not None:
            accounts = with_known_addresses(principal, accounts, store)
        known = accounts.by_id(principal.account)
        twin = next(
            (a for a in accounts.accounts if a.id != principal.account and _same_address(a.email, email)), None
        )
        if twin is not None:
            if known is not None or twin.label is not None:
                raise RecoverableToolError(
                    "account_already_connected",
                    f"The browser signed in to {twin.describe()}, which is already connected. Nothing was changed. "
                    "To connect another one, connect again and choose it in the browser. "
                    "To rename this one, call update_google_account.",
                    required_action={"action": "connect_again_and_choose_another_google_account"},
                )
            # The user named the account they had connected before it had a label.
            principal, known = replace(principal, account=twin.id), twin
        elif known is not None and accounts.multiple and known.email and email and not _same_address(known.email, email):
            raise RecoverableToolError(
                "wrong_google_account",
                f"The browser signed in to {email}, but {known.name} is {known.email}. Nothing was changed. "
                "Connect again and choose that account in the browser.",
                required_action={"tool": "connect_google_workspace", "arguments": {"account": known.name}},
            )
        holder = accounts.find(label) if label is not None else None
        if holder is not None and holder.id != principal.account:
            raise RecoverableToolError(
                "label_in_use",
                f"{holder.describe()} already has the label {label!r}. Nothing was changed.",
                required_action={"action": "choose_another_label"},
            )
        known = known or GoogleAccount(principal.account)
        updated = replace(known, label=label or known.label, email=email or known.email)
        store.save_credentials_json(principal, credentials_json)
        save_accounts(principal, with_default_labels(accounts.with_account(updated)), store=store)
        return principal


def run_local_consent(principal: Principal, *, label: str) -> None:
    """Connect a new, labelled account through the browser on this machine."""
    credentials_path = resolve_client_credentials_path()
    if not credentials_path.exists():
        raise GoogleClientNotConfigured()
    _run_local_oauth(principal, credentials_path, get_google_scopes(), label=label)


def _run_local_oauth(
    principal: Principal, credentials_path: Path, scopes: list[str], *, label: str | None = None
) -> Credentials:
    """Connect the local stdio principal without weakening the remote security model."""
    settings = get_runtime_settings()
    timeout_seconds = int(os.getenv("MCP_LOCAL_OAUTH_TIMEOUT_SECONDS", "180"))
    if not 30 <= timeout_seconds <= 900:
        raise ValueError("MCP_LOCAL_OAUTH_TIMEOUT_SECONDS must be between 30 and 900.")
    bound = bound_account()
    flow = InstalledAppFlow.from_client_secrets_file(str(credentials_path), scopes)
    credentials = flow.run_local_server(
        port=settings.oauth_port,
        open_browser=settings.oauth_open_browser,
        timeout_seconds=timeout_seconds,
        **consent_options(principal, bound.account if bound is not None else None),
    )
    store_consent(principal, credentials, credentials.to_json(), label=label, store=get_token_store())
    return credentials


def _env_truthy(value: str | None) -> bool:
    if value is None:
        return False
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _integration_flag(name: str, *, prerequisite: bool = True) -> bool:
    """An optional integration's ENABLE_* flag; unset means on in the complete tier."""
    value = os.getenv(name)
    if value is not None and value.strip():
        return _env_truthy(value)
    return prerequisite and optional_namespaces_default_on()


def is_keep_enabled() -> bool:
    """Feature flag for Keep integration."""
    return _integration_flag("ENABLE_KEEP")


def is_chat_enabled() -> bool:
    """Feature flag for Chat integration."""
    return _integration_flag("ENABLE_CHAT")


def is_apps_dashboard_enabled() -> bool:
    """Feature flag for MCP app-layer dashboard namespace."""
    return _integration_flag("ENABLE_APPS_DASHBOARD")


def is_meet_enabled() -> bool:
    """Feature flag for Google Meet integration."""
    return _integration_flag("ENABLE_MEET")


def is_gemini_enabled() -> bool:
    """Feature flag for Gemini media integration (complete tier: only with an API key)."""
    return _integration_flag("ENABLE_GEMINI", prerequisite=bool(os.getenv("GEMINI_API_KEY", "").strip()))


def get_google_scopes(capabilities: list[str] | None = None) -> list[str]:
    if capabilities is not None:
        unknown = sorted(set(capabilities) - set(CAPABILITY_SCOPES))
        if unknown:
            raise ValueError(
                f"Unknown Google capabilities: {', '.join(unknown)}. "
                f"Choose from: {', '.join(sorted(CAPABILITY_SCOPES))}."
            )
        capability_scopes = {
            scope
            for capability in capabilities
            for scope in CAPABILITY_SCOPES[capability]
        }
        if set(capabilities) & TIMEZONE_DEPENDENT_CAPABILITIES:
            capability_scopes.update(ACCOUNT_TIMEZONE_SCOPES)
        return sorted(capability_scopes)
    scopes = [
        *GMAIL_SCOPES,
        *CALENDAR_SCOPES,
        *DRIVE_SCOPES,
        *SHEETS_SCOPES,
        *DOCS_SCOPES,
        *TASKS_SCOPES,
        *PEOPLE_SCOPES,
        *FORMS_SCOPES,
        *SLIDES_SCOPES,
        *ACCOUNT_TIMEZONE_SCOPES,
    ]
    if is_chat_enabled():
        scopes.extend(CHAT_SCOPES)
    if is_keep_enabled():
        scopes.extend(KEEP_SCOPES)
    if is_meet_enabled():
        scopes.extend(MEET_SCOPES)
    return sorted(set(scopes))


def _downloaded_client_file(directory: Path) -> Path | None:
    """The OAuth client under Google's download name, ``client_secret_<client id>.json``.

    Used only when there is exactly one, and only in folders dedicated to this
    server (never the working directory).
    """
    downloads = sorted(directory.glob("client_secret*.json"))
    return downloads[0] if len(downloads) == 1 else None


def resolve_client_credentials_path() -> Path:
    """Locate the server-owned Google OAuth client configuration, never a user token."""
    package_dir = Path(__file__).resolve().parent.parent.parent / "credentials"
    env_dir = os.environ.get("MCP_CREDENTIALS_DIR")
    configured = [Path(env_dir)] if env_dir else []
    home = [local_home_dir()] if is_local_runtime() else []
    for directory in (*configured, package_dir, Path.cwd(), *home):
        credentials = directory / "credentials.json"
        if credentials.exists():
            return credentials
    for directory in (*configured, *home):
        downloaded = _downloaded_client_file(directory)
        if downloaded is not None:
            return downloaded
    return (local_home_dir() if is_local_runtime() else package_dir) / "credentials.json"


#: Google Cloud API IDs behind the core services, for the setup instructions.
_CORE_API_IDS = (
    "gmail", "calendar-json", "drive", "sheets", "docs", "tasks", "people", "forms", "slides",
)


class GoogleClientNotConfigured(FileNotFoundError):
    """No Google OAuth client file: the one setup step only the user can do."""

    error_code = "setup_required"
    retryable = False

    def __init__(self) -> None:
        if is_remote_oauth_mode():
            message = "Google OAuth client credentials.json not found. Configure MCP_CREDENTIALS_DIR on the server."
            action: dict[str, Any] = {"action": "configure_google_oauth_client"}
        else:
            folder = Path(os.environ.get("MCP_CREDENTIALS_DIR") or local_home_dir())
            message = (
                "Google is not set up yet: no OAuth client file (credentials.json) was found. The user needs to "
                f"create one in Google Cloud and save it in {folder}. Show them the steps in required_action, then "
                "call connect_google_workspace."
            )
            action = {
                "action": "ask_user_to_create_google_oauth_client",
                "steps": [
                    "Enable the APIs: gcloud services enable "
                    + " ".join(f"{api}.googleapis.com" for api in _CORE_API_IDS)
                    + " (or one at a time at https://console.cloud.google.com/apis/library).",
                    "Set up the consent screen at https://console.cloud.google.com/auth/overview. For an External "
                    "audience, add your address as a test user, or publish the app so the sign-in does not "
                    "expire every 7 days.",
                    "Create a client of type Desktop app, marked as used by an AI-powered agent, at "
                    "https://console.cloud.google.com/auth/clients and download its JSON.",
                    f"Save the downloaded file in {folder}; it does not need to be renamed.",
                ],
                "then": {"tool": "connect_google_workspace", "arguments": {}},
            }
        super().__init__(message)
        self.required_action = action


def get_token_store() -> TokenStore:
    settings = get_token_storage_settings()
    redis_url = os.getenv("MCP_TOKEN_REDIS_URL", "").strip()
    if not redis_url and is_remote_oauth_mode():
        redis_url = os.getenv("MCP_REDIS_URL", "").strip()
    if redis_url:
        return RedisEncryptedTokenStore(redis_url, settings.keyring)
    return EncryptedTokenStore(settings.user_token_dir, settings.keyring)


def delete_cached_token(
    principal: Principal | None = None,
    *,
    expected_fingerprint: str | None = None,
) -> bool:
    """Delete credentials only for the authenticated user that owns the token."""
    principal = principal or google_principal()
    try:
        if expected_fingerprint is None:
            get_token_store().delete_credentials(principal)
        else:
            deleted = get_token_store().delete_credentials_if_fingerprint(
                principal, expected_fingerprint
            )
            if not deleted:
                LOGGER.info(
                    "Preserved newer Google OAuth token for principal %s.",
                    principal.storage_key,
                )
                return False
        LOGGER.info("Deleted invalid Google OAuth token for principal %s.", principal.storage_key)
    except TokenStoreError as exc:
        LOGGER.warning("Failed to delete invalid Google OAuth token for principal %s: %s", principal.storage_key, exc)
        return False
    return True


def current_grant_key() -> str | None:
    """Opaque key of the Google grant the current call uses, for in-memory caches (blocking).

    Read from the token store, so it changes when an account is reconnected,
    disconnected or replaced, also by another process that shares the store. A
    refreshed access token keeps it. ``None`` when no grant can be read.
    """
    try:
        principal = google_principal()
        raw = get_token_store().load_credentials_json(principal)
        if raw is None:
            return None
        info = json.loads(raw)
        secret = info.get("refresh_token") or info["token"]
        return sha256(f"{principal.storage_key}\x00{secret}".encode("utf-8")).hexdigest()
    except Exception as exc:  # noqa: BLE001 - only a cache key; the Google call itself reports the problem
        LOGGER.debug("No grant key for this call (%s).", type(exc).__name__)
        return None


def _get_credentials_unlocked(required_scopes: list[str] | None = None) -> Credentials:
    """Load and refresh credentials isolated to the authenticated MCP user."""
    principal = google_principal()
    credentials_path = resolve_client_credentials_path()
    remote_mode = is_remote_oauth_mode()
    # A local MCPB has one trusted user and one stored grant. Request the complete
    # enabled catalog once so cross-service helpers (for example Calendar timezone
    # normalization inside Gmail) do not replace each other's narrower grants and
    # launch multiple browser consent flows on every tool call. Remote HTTP remains
    # capability-incremental because each principal has an isolated grant/catalog.
    scopes = (
        required_scopes or get_google_scopes()
        if remote_mode
        else get_google_scopes()
    )
    if not credentials_path.exists():
        raise GoogleClientNotConfigured()

    token_json = get_token_store().load_credentials_json(principal)
    if token_json is None:
        if not remote_mode:
            return _run_local_oauth(principal, credentials_path, scopes)
        raise GoogleAccountConnectionRequired(
            "Google Workspace is not connected for this user. Call connect_google_workspace and complete consent."
        )
    creds = Credentials.from_authorized_user_info(json.loads(token_json))
    setattr(creds, "_mcp_token_fingerprint", sha256(token_json.encode("utf-8")).hexdigest())
    if creds and not creds.has_scopes(scopes):
        if not remote_mode:
            return _run_local_oauth(principal, credentials_path, scopes)
        raise GoogleAccountConnectionRequired(
            "The Google connection is missing scopes for this capability. "
            "Call connect_google_workspace with the required capability to grant it incrementally."
        )

    if creds.valid:
        return creds

    if creds and creds.expired and creds.refresh_token:
        LOGGER.info("Refreshing Google OAuth token.")
        try:
            creds.refresh(Request())
            from ..common.production import OAUTH_REFRESHES

            OAUTH_REFRESHES.labels("ok").inc()
        except RefreshError as exc:
            from ..common.production import OAUTH_REFRESHES

            OAUTH_REFRESHES.labels("error").inc()
            LOGGER.warning(
                "Refresh failed for principal %s (%s); deleting that user's stale token.",
                principal.storage_key,
                exc,
            )
            delete_cached_token(principal)
            if not remote_mode:
                return _run_local_oauth(principal, credentials_path, scopes)
            raise GoogleAccountReauthenticationRequired(
                "Google authorization expired for this user. Call connect_google_workspace to reconnect."
            ) from exc

    if not creds or not creds.valid:
        raise GoogleAccountConnectionRequired(
            "Google Workspace is not connected for this user. Call connect_google_workspace and complete consent."
        )

    refreshed_json = creds.to_json()
    get_token_store().save_credentials_json(principal, refreshed_json)
    setattr(
        creds,
        "_mcp_token_fingerprint",
        sha256(refreshed_json.encode("utf-8")).hexdigest(),
    )
    return creds


def get_credentials(required_scopes: list[str] | None = None) -> Credentials:
    """Load/refresh credentials under local and cross-replica critical sections."""
    principal = google_principal()
    store = get_token_store()
    with _credential_lock(principal.storage_key), store.credential_lock(principal):
        return _get_credentials_unlocked(required_scopes)


def _build_authorized_http(
    credentials: Credentials, settings: RuntimeSettings, api_name: str
) -> AuthorizedHttp:
    return InstrumentedAuthorizedHttp(
        credentials,
        api_name=api_name,
        http=ReusingHttp(timeout=settings.http_timeout_seconds),
    )


class InstrumentedAuthorizedHttp(AuthorizedHttp):
    def __init__(self, credentials: Credentials, *, api_name: str, http: Any) -> None:
        super().__init__(credentials, http=http)
        self.api_name = api_name
        # Google answers 308 to each chunk of a resumable upload but the last; it is not a redirect.
        http.redirect_codes = http.redirect_codes - {308}

    def request(self, *args: Any, **kwargs: Any) -> Any:
        from ..common.production import GOOGLE_HTTP_ATTEMPTS

        GOOGLE_HTTP_ATTEMPTS.labels(self.api_name).inc()
        return super().request(*args, **kwargs)


class RetryingHttpRequest(HttpRequest):
    """Apply the configured retry budget to every Google API request."""

    def execute(self, http: Any = None, num_retries: int = 0) -> Any:
        from ..common.repeat_safety import http_request_params, http_retry_budget

        # Transport retries resend the identical request: only for calls whose
        # repeat is safe (common/repeat_safety.py). A resent messages.send
        # after a socket timeout could deliver the email twice.
        retries = http_retry_budget(
            getattr(self, "methodId", None),
            http_request_params(getattr(self, "uri", None), getattr(self, "body", None)),
            max(num_retries, get_runtime_settings().http_retries),
        )
        try:
            return super().execute(http=http, num_retries=retries)
        except Exception as exc:
            _conditionally_invalidate_failed_credentials(self, exc)
            raise


def _conditionally_invalidate_failed_credentials(request: Any, exc: Exception) -> None:
    status = getattr(getattr(exc, "resp", None), "status", None)
    message = str(exc).lower()
    if status != 401 and not any(
        marker in message
        for marker in ("invalid_grant", "invalid_token", "unauthenticated", "token has been expired")
    ):
        return
    authorized_http = getattr(request, "http", None)
    credentials = getattr(authorized_http, "credentials", None)
    fingerprint = getattr(credentials, "_mcp_token_fingerprint", None)
    if isinstance(fingerprint, str):
        delete_cached_token(expected_fingerprint=fingerprint)
    setattr(exc, "_mcp_credentials_checked", True)


class LazyGoogleRequest:
    """Record client calls and materialize them only where execution occurs."""

    def __init__(
        self,
        api_name: str,
        version: str,
        operations: tuple[tuple[str, Any], ...] = (),
    ) -> None:
        self._api_name = api_name
        self._version = version
        self._operations = operations

    def __getattr__(self, name: str) -> "LazyGoogleRequest":
        return LazyGoogleRequest(
            self._api_name,
            self._version,
            (*self._operations, ("attribute", name)),
        )

    def __call__(self, *args: Any, **kwargs: Any) -> "LazyGoogleRequest":
        return LazyGoogleRequest(
            self._api_name,
            self._version,
            (*self._operations, ("call", (args, kwargs))),
        )

    def materialize(self) -> Any:
        value = _build_service_now(self._api_name, self._version)
        for operation, payload in self._operations:
            if operation == "attribute":
                value = getattr(value, payload)
            else:
                args, kwargs = payload
                value = value(*args, **kwargs)
        return value

    def method_id(self) -> str:
        """Discovery ``methodId`` of the recorded call (``gmail.users.messages.send``)."""
        names = [payload for operation, payload in self._operations if operation == "attribute"]
        return ".".join([self._api_name, *names])

    def call_params(self) -> dict[str, Any]:
        """Keyword arguments of the final method call (``body`` and query parameters)."""
        for operation, payload in reversed(self._operations):
            if operation == "call":
                return dict(payload[1])
        return {}

    def execute(self, http: Any = None, num_retries: int = 0) -> Any:
        from ..common.repeat_safety import track_provider_call

        # Record the call on the tool call's mutation tracker so a timeout,
        # disconnect or cancellation after a non-repeatable call started is
        # reported as outcome_unknown (common/operations.py).
        # Credentials and the client are built first: a failure there never
        # reached Google.
        request = self.materialize()
        configured_retries = get_runtime_settings().http_retries
        with track_provider_call(self.method_id(), self.call_params()):
            return request.execute(
                http=http,
                num_retries=max(num_retries, configured_retries),
            )


def materialize_google_request(request: Any) -> Any:
    """Materialize a lazy request for chunked downloader consumers."""
    if isinstance(request, LazyGoogleRequest):
        return request.materialize()
    return request


def _build_service_now(api_name: str, version: str) -> Any:
    settings = get_runtime_settings()
    capability = API_CAPABILITY.get(api_name)
    required_scopes = get_google_scopes([capability]) if capability else get_google_scopes()
    credentials = get_credentials(required_scopes)
    LOGGER.debug(
        "Building Google API client for %s %s with timeout=%ss retries=%s.",
        api_name,
        version,
        settings.http_timeout_seconds,
        settings.http_retries,
    )
    return build(
        api_name,
        version,
        http=_build_authorized_http(credentials, settings, api_name),
        cache_discovery=False,
        num_retries=settings.http_retries,
        requestBuilder=RetryingHttpRequest,
    )


def _build_service(api_name: str, version: str) -> LazyGoogleRequest:
    return LazyGoogleRequest(api_name, version)


def build_gmail_service() -> Any:
    return _build_service("gmail", "v1")


def build_calendar_service() -> Any:
    return _build_service("calendar", "v3")


def build_drive_service() -> Any:
    return _build_service("drive", "v3")


def build_sheets_service() -> Any:
    return _build_service("sheets", "v4")


def build_docs_service() -> Any:
    return _build_service("docs", "v1")


def build_tasks_service() -> Any:
    return _build_service("tasks", "v1")


def build_people_service() -> Any:
    return _build_service("people", "v1")


def build_forms_service() -> Any:
    return _build_service("forms", "v1")


def build_slides_service() -> Any:
    return _build_service("slides", "v1")


def build_keep_service() -> Any:
    return _build_service("keep", "v1")


def build_chat_service() -> Any:
    return _build_service("chat", "v1")


def build_meet_service() -> Any:
    return _build_service("meet", "v2")
