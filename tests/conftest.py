"""Suite-wide configuration for the FastMCP 4 / MCP SDK 2 test run.

1. Disable FastMCP's camelCase read shims *before* FastMCP is imported, so any
   remaining SDK 1 style attribute read (``tool.inputSchema``,
   ``annotations.readOnlyHint``) fails the suite instead of passing with a
   deprecation warning. CI exports the same variable.
2. Register the Tasks extension on every namespace subserver that declares
   ``task=True`` tools. Production registers exactly one extension, on the
   root ``workspace_mcp`` (see ``common/task_backend.py``); mounted children
   defer to it. Tests that connect a client directly to a subserver make that
   subserver the runtime root, and FastMCP 4 refuses to serve task tools
   without an extension, so those runnable test roots need their own
   (in-memory) one.
3. Point ``keyring`` at its refusing backend for this process and every
   subprocess it starts, so no test can read or write the developer's real OS
   keychain. Tests of the keychain path install an in-memory backend.
4. Start every test with empty per-principal rate windows. The server's
   per-principal rate limit (120 calls a minute by default) is a sliding
   window held by each admission controller (one per server instance, and
   tests reload the server), so without this the calls of earlier tests count
   against later ones and the outcome depends on how many tool calls the
   suite happens to make within a minute.
5. Start every test outside the local stdio runtime. Importing ``bundle_entry``
   sets ``MCP_RUNTIME_MODE`` for the process, which would otherwise change what
   later tests see; tests of that runtime set it themselves.
6. Start every test with an empty account-timezone cache.
"""

from __future__ import annotations

import os
import weakref

os.environ["FASTMCP_MCP_CAMELCASE_COMPAT"] = "false"
os.environ["PYTHON_KEYRING_BACKEND"] = "keyring.backends.fail.Keyring"

import fastmcp  # noqa: E402
import pytest  # noqa: E402

# Before any server module builds its admission controller (item 4).
from mcp_google_workspace.common.admission import AdmissionController  # noqa: E402

_CONTROLLERS: weakref.WeakSet[AdmissionController] = weakref.WeakSet()
_controller_init = AdmissionController.__init__


def _tracked_init(self: AdmissionController, *args: object, **kwargs: object) -> None:
    _controller_init(self, *args, **kwargs)  # type: ignore[arg-type]
    _CONTROLLERS.add(self)


AdmissionController.__init__ = _tracked_init  # type: ignore[method-assign]


from mcp_google_workspace.apps import apps_mcp  # noqa: E402
from mcp_google_workspace.calendar import calendar_mcp  # noqa: E402
from mcp_google_workspace.chat import chat_mcp  # noqa: E402
from mcp_google_workspace.common import timezone as timezone_module  # noqa: E402
from mcp_google_workspace.common.fastmcp_compat import local_tools  # noqa: E402
from mcp_google_workspace.common.task_backend import install_tasks_extension  # noqa: E402
from mcp_google_workspace.docs import docs_mcp  # noqa: E402
from mcp_google_workspace.drive import drive_mcp  # noqa: E402
from mcp_google_workspace.forms import forms_mcp  # noqa: E402
from mcp_google_workspace.gemini import gemini_mcp  # noqa: E402
from mcp_google_workspace.gmail import gmail_mcp  # noqa: E402
from mcp_google_workspace.keep import keep_mcp  # noqa: E402
from mcp_google_workspace.meet import meet_mcp  # noqa: E402
from mcp_google_workspace.people import people_mcp  # noqa: E402
from mcp_google_workspace.sheets import sheets_mcp  # noqa: E402
from mcp_google_workspace.slides import slides_mcp  # noqa: E402
from mcp_google_workspace.tasks import tasks_mcp  # noqa: E402

assert fastmcp.settings.mcp_camelcase_compat is False

SUBSERVERS = (
    apps_mcp,
    calendar_mcp,
    chat_mcp,
    docs_mcp,
    drive_mcp,
    forms_mcp,
    gemini_mcp,
    gmail_mcp,
    keep_mcp,
    meet_mcp,
    people_mcp,
    sheets_mcp,
    slides_mcp,
    tasks_mcp,
)

for _subserver in SUBSERVERS:
    if any(tool.task_config.supports_tasks() for tool in local_tools(_subserver)):
        install_tasks_extension(_subserver)




@pytest.fixture(autouse=True)
def _empty_rate_windows() -> None:
    for controller in list(_CONTROLLERS):
        controller._principal_states.clear()


@pytest.fixture(autouse=True)
def _empty_timezone_cache() -> None:
    timezone_module._CACHE.clear()


@pytest.fixture(autouse=True)
def _not_the_local_runtime(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MCP_RUNTIME_MODE", raising=False)


def pytest_configure(config) -> None:  # type: ignore[no-untyped-def]
    config.addinivalue_line(
        "markers",
        "fleet: Docker fleet qualification (deploy/fleet-test); skipped unless MCP_FLEET_TEST=1",
    )


@pytest.fixture
def ask_about_everything(monkeypatch: pytest.MonkeyPatch) -> None:
    """``MCP_CONSENT=required``: tests of the consent machinery use every row of the table."""
    monkeypatch.setenv("MCP_CONSENT", "required")
