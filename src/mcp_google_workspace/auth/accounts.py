"""Several Google accounts for one caller, each under a label such as "Work".

A caller (:func:`~.identity.current_principal`) starts with one Google account,
stored exactly as before this module existed. Connecting another one, or naming
the first, creates a small encrypted registry next to the caller's tokens: an
ordered list of accounts with an opaque id, the user's label and the address,
plus which one is the default. The first account has no id and keeps the
caller's own storage key, so an existing grant is never moved.

Which account a call uses is decided per call and never remembered: the
``account`` argument names it by label or address. :func:`bind_account` holds
the choice in a context variable for the duration of the call, and
:func:`google_principal` turns it into the storage identity that credentials,
grants and per-account caches are keyed by. Everything about the *caller*
(rate limits, revocation, uploads, operation records) stays keyed by the
caller's own principal.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
import json
import re
import secrets
from typing import TYPE_CHECKING, Any, Final

from ..common.errors import RecoverableToolError
from .identity import Principal, current_principal

if TYPE_CHECKING:  # pragma: no cover
    from .token_store import TokenStore

LABEL_MAX_LENGTH: Final[int] = 40
_LABEL_PATTERN: Final = re.compile(r"[^\x00-\x1f\x7f@]+")
#: Pseudo account id whose lock serializes registry updates; real ids are hex.
_REGISTRY_LOCK_ID: Final[str] = "registry"


@dataclass(frozen=True, slots=True)
class GoogleAccount:
    """One connected Google account of a caller."""

    #: ``None`` for the caller's first account, else a random opaque id.
    id: str | None = None
    label: str | None = None
    email: str | None = None

    @property
    def name(self) -> str:
        """What the ``account`` argument calls it: its label, else its address."""
        return self.label or self.email or "unnamed account"

    def describe(self) -> str:
        return f"{self.label} ({self.email})" if self.label and self.email else self.name

    def answers_to(self, name: str) -> bool:
        wanted = name.strip().casefold()
        return any(value is not None and value.casefold() == wanted for value in (self.label, self.email))


@dataclass(frozen=True, slots=True)
class AccountSet:
    """A caller's accounts in the order they were connected."""

    accounts: tuple[GoogleAccount, ...] = (GoogleAccount(),)
    default_id: str | None = None
    #: Whether a registry exists; without one there is just the first account.
    registered: bool = False

    @property
    def multiple(self) -> bool:
        return len(self.accounts) > 1

    @property
    def default(self) -> GoogleAccount:
        return next((item for item in self.accounts if item.id == self.default_id), self.accounts[0])

    def find(self, name: str) -> GoogleAccount | None:
        return next((item for item in self.accounts if item.answers_to(name)), None)

    def by_id(self, account_id: str | None) -> GoogleAccount | None:
        return next((item for item in self.accounts if item.id == account_id), None)

    def resolve(self, name: str | None) -> GoogleAccount:
        """The account ``name`` calls, or the default one when it is omitted."""
        if name is None or not name.strip():
            return self.default
        found = self.find(name)
        if found is None:
            raise unknown_account(name, self)
        return found

    def with_account(self, account: GoogleAccount) -> AccountSet:
        """This set with ``account`` added, or replacing the entry with its id."""
        if self.by_id(account.id) is None:
            accounts = (*self.accounts, account)
        else:
            accounts = tuple(account if item.id == account.id else item for item in self.accounts)
        return replace(self, accounts=accounts, registered=True)

    def without(self, account: GoogleAccount) -> AccountSet | None:
        accounts = tuple(item for item in self.accounts if item.id != account.id)
        if not accounts:
            return None
        default_id = self.default_id if self.default_id != account.id else accounts[0].id
        return AccountSet(accounts, default_id, registered=True)


def _choices(accounts: Iterable[GoogleAccount]) -> list[dict[str, Any]]:
    return [{"account": item.name, "label": item.label, "email": item.email} for item in accounts]


def unknown_account(name: str, accounts: AccountSet) -> RecoverableToolError:
    known = ", ".join(item.describe() for item in accounts.accounts if item.label or item.email)
    return RecoverableToolError(
        "unknown_account",
        f"No connected Google account is called {name.strip()!r}. "
        + (f"Connected: {known}." if known else "The connected account has no label; omit account."),
        required_action={"action": "retry_with_connected_account", "accounts": _choices(accounts.accounts)},
    )


def account_required(what: str, accounts: AccountSet) -> RecoverableToolError:
    known = ", ".join(item.describe() for item in accounts.accounts)
    return RecoverableToolError(
        "account_required",
        f"{what} needs account, because several Google accounts are connected: {known}. Nothing was "
        "executed. Repeat the call with the account the user means; ask them only if the request does not say.",
        required_action={"action": "retry_with_account", "accounts": _choices(accounts.accounts)},
    )


def normalized_label(label: str) -> str:
    value = " ".join(label.split())
    if not value or len(value) > LABEL_MAX_LENGTH or not _LABEL_PATTERN.fullmatch(value):
        raise ValueError(f"An account label is 1 to {LABEL_MAX_LENGTH} characters without '@', e.g. 'Work'.")
    return value


def with_default_labels(accounts: AccountSet) -> AccountSet:
    """With several accounts, name an unlabelled one after its address: ``ana@example.com`` is ``ana``.

    An account whose name would clash with another's stays unlabelled.
    """
    if not accounts.multiple:
        return accounts
    for account in accounts.accounts:
        if account.label is not None or account.email is None:
            continue
        label = account.email.partition("@")[0][:LABEL_MAX_LENGTH]
        if label and accounts.find(label) is None:
            accounts = accounts.with_account(replace(account, label=label))
    return accounts


def new_account_id() -> str:
    return secrets.token_hex(8)


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------


def load_accounts(principal: Principal | None = None, *, store: TokenStore | None = None) -> AccountSet:
    """The caller's accounts (blocking storage I/O)."""
    from .google_auth import get_token_store

    caller = (principal or current_principal()).caller
    if store is None:
        try:
            store = get_token_store()
        except ValueError:
            # Token storage is not configured, so nothing is connected. The
            # tool reports that itself when it needs credentials.
            return AccountSet()
    raw = store.load_accounts_json(caller)
    if raw is None:
        return AccountSet()
    data = json.loads(raw)
    accounts = tuple(GoogleAccount(item["id"], item["label"], item["email"]) for item in data["accounts"])
    return AccountSet(accounts, data["default"], registered=True)


def save_accounts(principal: Principal, accounts: AccountSet | None, *, store: TokenStore) -> None:
    """Store the registry; ``None`` removes it. Call under :func:`registry_lock`."""
    raw = None
    if accounts is not None:
        raw = json.dumps(
            {
                "accounts": [{"id": a.id, "label": a.label, "email": a.email} for a in accounts.accounts],
                "default": accounts.default.id,
            }
        )
    store.save_accounts_json(principal.caller, raw)


def registry_lock(principal: Principal, store: TokenStore) -> Any:
    """Serialize registry read-modify-write (never held by a credential refresh)."""
    return store.credential_lock(replace(principal, account=_REGISTRY_LOCK_ID))


# ---------------------------------------------------------------------------
# The account of the current call
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class BoundAccount:
    account: GoogleAccount
    accounts: AccountSet
    #: The ``account`` argument as given; ``None`` when the default was used.
    requested: str | None = None


_BOUND: ContextVar[BoundAccount | None] = ContextVar("mcp_google_account", default=None)


@contextmanager
def bind_account(bound: BoundAccount) -> Iterator[BoundAccount]:
    token = _BOUND.set(bound)
    try:
        yield bound
    finally:
        _BOUND.reset(token)


def bound_account() -> BoundAccount | None:
    return _BOUND.get()


def resolve_account(name: str | None) -> BoundAccount:
    """Read the caller's accounts and pick the one ``name`` calls (blocking)."""
    accounts = load_accounts()
    return BoundAccount(accounts.resolve(name), accounts, name)


def google_principal() -> Principal:
    """Storage identity of the Google account the current call uses.

    Outside a tool call (resources, prompts) that is the default account.
    """
    bound = _BOUND.get()
    account = bound.account if bound is not None else load_accounts().default
    return replace(current_principal(), account=account.id)


def named_account() -> GoogleAccount | None:
    """The current call's account, or ``None`` when there is only one to use."""
    bound = _BOUND.get()
    return bound.account if bound is not None and bound.accounts.multiple else None


__all__ = [
    "AccountSet",
    "BoundAccount",
    "GoogleAccount",
    "account_required",
    "bind_account",
    "bound_account",
    "google_principal",
    "load_accounts",
    "named_account",
    "new_account_id",
    "normalized_label",
    "registry_lock",
    "resolve_account",
    "save_accounts",
    "unknown_account",
    "with_default_labels",
]
