"""Single bootstrap for the MCP Tasks extension (``io.modelcontextprotocol/tasks``).

FastMCP 4 moved background tasks out of the core server into the
``fastmcp-tasks`` package. A ``task=True`` tool only runs as a task when a
``TasksExtension`` is registered on the server that serves the wire, and a
server that declares task tools without one refuses to start. Every runnable
composition (the root ``workspace_mcp`` served over HTTP or stdio, and an
out-of-process ``fastmcp_tasks.worker_cli`` worker that imports it) therefore
goes through :func:`install_tasks_extension` so the queue configuration is
decided in exactly one place.

Queue selection, highest precedence first:

1. ``FASTMCP_DOCKET_URL`` (environment or the FastMCP ``.env`` file) — the
   framework's own documented override, honored unchanged from FastMCP 3.
2. ``MCP_REDIS_URL`` — the application's shared Redis, except in the local
   stdio bundle (``MCP_RUNTIME_MODE=bundle``). The bundle never joined a shared
   queue under FastMCP 3 and must not start consuming a remote fleet's tasks
   merely because the variable is present in the desktop environment.
3. ``memory://`` — the in-process backend used by stdio and tests; it needs no
   Redis and is single-process only.

The queue name defaults to :data:`DEFAULT_TASK_QUEUE_NAME` unless
``FASTMCP_DOCKET_NAME`` is set. It intentionally differs from FastMCP's generic
``"fastmcp"`` default so FastMCP 4 workers never consume a FastMCP 3 queue that
shares the same Redis during a rollout. Worker concurrency and timing use the
documented ``FASTMCP_DOCKET_*`` settings.

``FASTMCP_TASKS_ENCRYPTION_KEY`` is read by ``fastmcp-tasks`` itself and
encrypts the caller-context snapshot (access token and HTTP headers) that is
written to the queue. It does not encrypt tool arguments or results. Every
server and worker sharing a queue must use the same value.

Which tools are tasks: once a client declares the extension, every call of a
``task=True`` tool becomes a task whose result the client has to poll for, even
a call that takes a second. Only work that is really slow is therefore a task:
Drive transfers and the Gemini media tools. A finished task's result is kept for
:data:`TASK_RESULT_TTL` unless ``FASTMCP_DOCKET_EXECUTION_TTL`` is set.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from functools import wraps
import logging
import os
from typing import Any

from docket import Worker
from fastmcp.utilities.tasks import TaskConfig
from fastmcp_tasks import TasksExtension
from fastmcp_tasks.settings import DocketSettings, TasksSettings

LOGGER = logging.getLogger("mcp_google_workspace.tasks")

TASKS_EXTENSION_ID = TasksExtension.identifier
DEFAULT_TASK_QUEUE_NAME = "mcp-google-workspace"
MEMORY_BACKEND_URL = "memory://"

#: How long a finished task's result stays readable. Claude asks servers for at
#: least an hour; Docket's default is 15 minutes.
TASK_RESULT_TTL = timedelta(hours=1)

#: Drive uploads and downloads: many finish in seconds, so clients are told to
#: check sooner than FastMCP's 5-second default.
TRANSFER_TASK = TaskConfig(mode="optional", poll_interval=timedelta(seconds=2))


@dataclass(frozen=True, slots=True)
class TaskBackendConfig:
    """Resolved queue configuration for the Tasks extension."""

    url: str
    name: str
    url_source: str
    snapshot_encryption: bool

    @property
    def distributed(self) -> bool:
        return not self.url.startswith(MEMORY_BACKEND_URL)

    def diagnostics(self) -> dict[str, Any]:
        """Secret-free description suitable for logs and diagnostics."""
        return {
            "backend": "redis" if self.distributed else "memory",
            "queue_name": self.name,
            "url_source": self.url_source,
            "snapshot_encryption": self.snapshot_encryption,
        }


def resolve_task_backend_config(
    environ: Mapping[str, str] | None = None,
) -> TaskBackendConfig:
    """Resolve the Tasks queue from framework and application settings."""
    env = os.environ if environ is None else environ
    framework = DocketSettings()
    explicit = framework.model_fields_set

    if "url" in explicit:
        url, source = framework.url, "FASTMCP_DOCKET_URL"
    else:
        redis_url = env.get("MCP_REDIS_URL", "").strip()
        bundle = env.get("MCP_RUNTIME_MODE", "").strip().lower() == "bundle"
        if redis_url and not bundle:
            url, source = redis_url, "MCP_REDIS_URL"
        else:
            url, source = MEMORY_BACKEND_URL, "default"

    name = framework.name if "name" in explicit else DEFAULT_TASK_QUEUE_NAME
    # Set-but-empty (an unpopulated secret interpolated as "") is not a key:
    # fastmcp-tasks refuses it on the first submission, so readiness must
    # not report the queue as snapshot-encrypted.
    key = TasksSettings().encryption_key
    return TaskBackendConfig(
        url=url,
        name=name,
        url_source=source,
        snapshot_encryption=key is not None and bool(key.get_secret_value().strip()),
    )


def build_tasks_extension(config: TaskBackendConfig | None = None) -> TasksExtension:
    """Construct the Tasks extension for one runnable server composition."""
    resolved = config or resolve_task_backend_config()
    if resolved.distributed and not resolved.snapshot_encryption:
        LOGGER.warning(
            "Background tasks use a shared queue without FASTMCP_TASKS_ENCRYPTION_KEY; "
            "caller credential snapshots are stored unencrypted in the task backend."
        )
    # Concurrency, worker name, and timing intentionally fall through to the
    # documented FASTMCP_DOCKET_* environment defaults.
    ttl = None if "execution_ttl" in DocketSettings().model_fields_set else TASK_RESULT_TTL
    return TasksExtension(url=resolved.url, name=resolved.name, execution_ttl=ttl)


def idle_workers_without_slots() -> None:
    """Make a Docket worker with no task slots wait instead of consuming the queue.

    ``FASTMCP_DOCKET_CONCURRENCY=0`` is how an HTTP replica leaves tasks to the
    dedicated workers (``docs/DEPLOYMENT_FLEET.md``). FastMCP starts its
    in-process worker regardless, and pydocket 0.31 to 0.36.3 crash one that has
    no slots by waiting on an empty set of tasks. Such a worker has nothing to
    do, so it only waits to be cancelled at shutdown.
    """
    run_forever = Worker.run_forever
    if getattr(run_forever, "_idles_without_slots", False):
        return

    @wraps(run_forever)
    async def run_or_idle(self: Worker) -> None:
        if self.concurrency > 0:
            await run_forever(self)
        else:
            await asyncio.Event().wait()

    setattr(run_or_idle, "_idles_without_slots", True)
    setattr(Worker, "run_forever", run_or_idle)


def install_tasks_extension(
    server: Any, config: TaskBackendConfig | None = None
) -> TasksExtension:
    """Register the Tasks extension on *server* once and return it.

    Registration must happen before the server's lifespan starts. A server that
    already has a tasks extension keeps it, which makes repeated imports and
    test fixtures idempotent.
    """
    existing = server_tasks_extension(server)
    if existing is not None:
        return existing
    idle_workers_without_slots()
    extension = build_tasks_extension(config)
    server.add_extension(extension)
    return extension


def server_tasks_extension(server: Any) -> TasksExtension | None:
    """Return the Tasks extension registered on *server*, if any."""
    from .fastmcp_compat import registered_extensions

    extension = registered_extensions(server).get(TASKS_EXTENSION_ID)
    return extension if isinstance(extension, TasksExtension) else None
