"""Routes each tool call to one of the caller's Google accounts.

With one connected account nothing here is visible. With several, every tool
that works on a Google account also takes ``account``, a label or address
(``auth/accounts.py``). The rule that keeps a mail from leaving the wrong
mailbox: a read may omit ``account`` and uses the default one, a call that
changes something may not, and fails with ``account_required`` before anything
runs. The model corrects that itself; the user is not asked.

The execution guard (``common/execution.py``) adds the parameter and applies
the rule, so it holds on every path, background tasks included.
:class:`AccountMiddleware` binds the account earlier, for the grant checks and
previews that run before the tool, and publishes the parameter.
"""

from __future__ import annotations

from collections.abc import Sequence
from inspect import Parameter, Signature
import logging
from typing import Annotated, Any, Final

from fastmcp.server.middleware import CallNext, Middleware, MiddlewareContext
from fastmcp.tools import InputRequiredToolResult, Tool, ToolResult
import mcp.types as mt

from ..auth.accounts import (
    BoundAccount,
    account_required,
    bind_account,
    bound_account,
    named_account,
    resolve_account,
)
from .async_ops import run_blocking
from .consent import CONSENT_TABLE

LOGGER = logging.getLogger("mcp_google_workspace.accounts")

ACCOUNT_PARAMETER: Final[str] = "account"
_DESCRIPTION: Final[str] = "Google account to use: its label or address."

#: Tools that act on the server, on the connection itself, or on a call named
#: in their arguments. The connection tools declare their own ``account``.
_WITHOUT_ACCOUNT: Final[frozenset[str]] = frozenset(
    {
        "commit_workspace_action",
        "connect_google_workspace",
        "disconnect_google_workspace",
        "get_google_connection_status",
        "get_mcp_apps_diagnostics",
        "prepare_workspace_action",
        "update_google_account",
    }
)


def takes_account(tool: str) -> bool:
    """Whether the tool works on one Google account."""
    return tool in CONSENT_TABLE and tool not in _WITHOUT_ACCOUNT and not tool.startswith("uploads_")


def changes_account(tool: str) -> bool:
    """Whether the tool can change Google data, so its account must be named.

    Dashboard state and Gemini's local files are writes, but not to Google.
    """
    return CONSENT_TABLE[tool].base != "read" and not tool.startswith(("apps_", "gemini_"))


def with_account_parameter(signature: Signature) -> Signature:
    """``signature`` with the optional keyword-only ``account``."""
    parameter = Parameter(
        ACCOUNT_PARAMETER,
        Parameter.KEYWORD_ONLY,
        default=None,
        annotation=Annotated[str | None, _DESCRIPTION],
    )
    return signature.replace(parameters=[*signature.parameters.values(), parameter])


def _requested(value: Any) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def select_account(tool: str, value: Any) -> BoundAccount:
    """The account one call uses (blocking unless the middleware bound it)."""
    name = _requested(value)
    bound = bound_account()
    if bound is None or bound.requested != name:
        bound = resolve_account(name)
    if name is None and bound.accounts.multiple and changes_account(tool):
        raise account_required(tool, bound.accounts)
    return bound


def connect_action(action: Any) -> Any:
    """Point a ``connect_google_workspace`` recovery step at the call's account."""
    account = named_account()
    if account is None or not isinstance(action, dict) or action.get("tool") != "connect_google_workspace":
        return action
    return {**action, "arguments": {**(action.get("arguments") or {}), ACCOUNT_PARAMETER: account.name}}


class AccountMiddleware(Middleware):
    async def on_list_tools(
        self,
        context: MiddlewareContext[mt.ListToolsRequest],
        call_next: CallNext[mt.ListToolsRequest, Sequence[Tool]],
    ) -> Sequence[Tool]:
        tools = await call_next(context)
        try:
            accounts = (await run_blocking(resolve_account, None)).accounts
        except Exception:  # noqa: BLE001 - a listing never fails over the account registry
            LOGGER.warning("Google accounts could not be read; listing tools without account.")
            return tools
        if not accounts.multiple:
            return tools
        names = ", ".join(account.name for account in accounts.accounts)
        return [self._published(tool, names, accounts.default.name) for tool in tools]

    @staticmethod
    def _published(tool: Tool, names: str, default: str) -> Tool:
        if not takes_account(tool.name):
            return tool
        required = changes_account(tool.name)
        description = f"Google account: {names}." + ("" if required else f" Default: {default}.")
        parameters = dict(tool.parameters)
        parameters["properties"] = {
            **parameters.get("properties", {}),
            ACCOUNT_PARAMETER: {"type": "string", "description": description},
        }
        if required:
            parameters["required"] = sorted({*parameters.get("required", []), ACCOUNT_PARAMETER})
        return tool.model_copy(update={"parameters": parameters})

    async def on_call_tool(
        self,
        context: MiddlewareContext[mt.CallToolRequestParams],
        call_next: CallNext[mt.CallToolRequestParams, ToolResult],
    ) -> ToolResult:
        tool = context.message.name
        if not takes_account(tool):
            return await call_next(context)
        bound = await run_blocking(select_account, tool, (context.message.arguments or {}).get(ACCOUNT_PARAMETER))
        with bind_account(bound):
            result = await call_next(context)
        if (
            bound.requested is None
            and bound.accounts.multiple
            and isinstance(result, ToolResult)
            and not isinstance(result, InputRequiredToolResult)
            and not result.is_error
        ):
            others = ", ".join(a.describe() for a in bound.accounts.accounts if a.id != bound.account.id)
            note = f"From the default Google account, {bound.account.describe()}. Not included: {others}."
            result.content = [*result.content, mt.TextContent(type="text", text=note)]
        return result


__all__ = [
    "ACCOUNT_PARAMETER",
    "AccountMiddleware",
    "changes_account",
    "connect_action",
    "select_account",
    "takes_account",
    "with_account_parameter",
]
