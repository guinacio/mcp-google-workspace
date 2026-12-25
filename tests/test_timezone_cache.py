"""The account timezone is fetched once per Google grant and hour, and never for the wrong account."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import json

from cryptography.fernet import Fernet
import pytest

from mcp_google_workspace.auth import accounts, google_auth
from mcp_google_workspace.auth.accounts import AccountSet, BoundAccount, GoogleAccount, bind_account
from mcp_google_workspace.auth.identity import Principal
from mcp_google_workspace.auth.token_store import EncryptedTokenStore
from mcp_google_workspace.common import timezone as timezone_module
from mcp_google_workspace.common.timezone import resolve_user_timezone

LOCAL = Principal("local", "local-user")
WORK = GoogleAccount("a1", "Work", None)


class Google:
    """Stands in for the Calendar settings request."""

    def __init__(self) -> None:
        self.calls = 0
        self.answer: Callable[[], object] = lambda: {"value": "America/Sao_Paulo"}

    async def execute(self, _request: object) -> object:
        self.calls += 1
        return self.answer()


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch, tmp_path) -> EncryptedTokenStore:
    key = Fernet.generate_key().decode()
    monkeypatch.delenv("MCP_LOCAL_PRINCIPAL", raising=False)
    monkeypatch.delenv("MCP_GOOGLE_OAUTH_REDIRECT_URL", raising=False)
    monkeypatch.delenv("MCP_HTTP_JWT_ISSUER", raising=False)
    monkeypatch.delenv("MCP_TOKEN_REDIS_URL", raising=False)
    monkeypatch.setenv("MCP_USER_TOKEN_DIR", str(tmp_path))
    monkeypatch.setenv("MCP_TOKEN_ENCRYPTION_KEY", key)
    return EncryptedTokenStore(tmp_path, key)


@pytest.fixture
def google(monkeypatch: pytest.MonkeyPatch) -> Google:
    fake = Google()
    monkeypatch.setattr(timezone_module, "execute_google_request", fake.execute)
    return fake


def grant(refresh_token: str | None, access_token: str = "access") -> str:
    return json.dumps({"token": access_token, "refresh_token": refresh_token})


def resolve() -> str:
    return asyncio.run(resolve_user_timezone())


def test_repeated_calls_ask_google_once_even_after_a_token_refresh(store, google) -> None:
    store.save_credentials_json(LOCAL, grant("r1"))
    assert resolve() == "America/Sao_Paulo"
    store.save_credentials_json(LOCAL, grant("r1", access_token="refreshed"))
    assert resolve() == "America/Sao_Paulo"
    assert google.calls == 1


def test_the_answer_expires(store, google, monkeypatch) -> None:
    now = [1_000_000.0]
    monkeypatch.setattr(timezone_module.time, "time", lambda: now[0])
    store.save_credentials_json(LOCAL, grant("r1"))
    resolve()
    now[0] += timezone_module.CACHE_SECONDS - 1
    resolve()
    assert google.calls == 1
    now[0] += 1
    google.answer = lambda: {"value": "Europe/Lisbon"}
    assert resolve() == "Europe/Lisbon"
    now[0] -= 10  # a clock set back must not extend the lifetime
    resolve()
    assert google.calls == 3


def test_reconnecting_asks_again(store, google) -> None:
    store.save_credentials_json(LOCAL, grant("r1"))
    resolve()
    google.answer = lambda: {"value": "Europe/Lisbon"}
    store.save_credentials_json(LOCAL, grant("r2"))
    assert resolve() == "Europe/Lisbon"


def test_a_disconnected_account_gets_the_connection_error_not_the_cached_answer(store, google) -> None:
    store.save_credentials_json(LOCAL, grant("r1"))
    resolve()
    store.delete_credentials(LOCAL)

    def refuse() -> object:
        raise google_auth.GoogleAccountConnectionRequired("connect first")

    google.answer = refuse
    with pytest.raises(google_auth.GoogleAccountConnectionRequired):
        resolve()


def test_each_account_has_its_own_answer_and_the_default_can_switch(store, google) -> None:
    first = GoogleAccount(None, "Personal", None)
    both = AccountSet((first, WORK), None, registered=True)
    store.save_credentials_json(LOCAL, grant("r1"))
    store.save_credentials_json(Principal("local", "local-user", account="a1"), grant("r-work"))
    accounts.save_accounts(LOCAL, both, store=store)
    assert resolve() == "America/Sao_Paulo"

    google.answer = lambda: {"value": "Asia/Tokyo"}
    with bind_account(BoundAccount(WORK, both, "Work")):
        assert resolve() == "Asia/Tokyo"
    assert resolve() == "America/Sao_Paulo"
    accounts.save_accounts(LOCAL, AccountSet((first, WORK), "a1", registered=True), store=store)
    assert resolve() == "Asia/Tokyo"
    assert google.calls == 2


def test_two_users_never_share_an_answer(store, google, monkeypatch) -> None:
    for user in ("ana", "bob"):
        store.save_credentials_json(Principal("local", user), grant("same"))
    monkeypatch.setenv("MCP_LOCAL_PRINCIPAL", "ana")
    resolve()
    google.answer = lambda: {"value": "Asia/Tokyo"}
    monkeypatch.setenv("MCP_LOCAL_PRINCIPAL", "bob")
    assert resolve() == "Asia/Tokyo"


@pytest.mark.parametrize("bad", [{"value": "not/a-zone"}, {}])
def test_failures_are_not_kept(store, google, bad) -> None:
    store.save_credentials_json(LOCAL, grant("r1"))
    google.answer = lambda: bad
    with pytest.raises(timezone_module.AccountTimezoneUnavailableError):
        resolve()
    google.answer = lambda: {"value": "America/Sao_Paulo"}
    assert resolve() == "America/Sao_Paulo"


def test_an_answer_that_arrives_after_a_reconnect_is_not_kept(store, google) -> None:
    store.save_credentials_json(LOCAL, grant("r1"))

    def reconnected_meanwhile() -> object:
        store.save_credentials_json(LOCAL, grant("r2"))
        return {"value": "America/Sao_Paulo"}

    google.answer = reconnected_meanwhile
    resolve()
    assert timezone_module._CACHE._entries == {}


def test_without_a_readable_grant_nothing_is_cached(store, google) -> None:
    resolve()
    resolve()
    assert google.calls == 2


def test_the_cache_is_bounded(monkeypatch) -> None:
    monkeypatch.setattr(timezone_module, "_CACHE_MAX_ENTRIES", 2)
    cache = timezone_module._TimezoneCache()
    for key in ("a", "b", "c"):
        cache.put(key, "UTC")
    assert [cache.get(key) for key in ("a", "b", "c")] == [None, "UTC", "UTC"]
