# Host over HTTP

For one person on one computer, use the plugin or the `.mcpb` instead: see [Install and connect](INSTALL.md).

## Run (Streamable HTTP)

The remote server speaks MCP Streamable HTTP for protocol **2026-07-28** and keeps FastMCP's built-in compatibility path for every handshake-era (legacy) client version: **2024-11-05, 2025-03-26, 2025-06-18, and 2025-11-25**. `/version` reports both the full supported set and the pair this repository's suite actively tests (2025-11-25 and 2026-07-28). Modern requests are self-contained POSTs with no session: a response is JSON unless the tool reports progress or runs long, in which case it becomes a request-scoped SSE stream, and closing that stream cancels the tool. Legacy requests keep the `initialize` handshake and an `Mcp-Session-Id` session. Durable long-running work runs as MCP Tasks on the Redis queue. It requires an OIDC bearer-token issuer and refuses to start without this configuration:

```powershell
$env:MCP_HOST="0.0.0.0"
$env:MCP_PORT="8000"
$env:MCP_HTTP_BASE_URL="https://mcp.example.com"
$env:MCP_HTTP_JWT_ISSUER="https://issuer.example.com"
$env:MCP_HTTP_JWT_AUDIENCE="google-workspace-mcp"
$env:MCP_HTTP_JWKS_URI="https://issuer.example.com/.well-known/jwks.json"
$env:MCP_GOOGLE_OAUTH_REDIRECT_URL="https://mcp.example.com/google/oauth/callback"
$env:MCP_USER_TOKEN_DIR="/srv/mcp-google-workspace/tokens"
$env:MCP_SECRET_FILE="/run/secrets/mcp-google-workspace.json"
uv run python -m mcp_google_workspace.server_http
```

Clients connect with an OIDC bearer JWT. The server validates its signature (JWKS), issuer, audience and expiry, and requires `iss`, `sub` and `exp`; the verified `iss` + `sub` selects an isolated encrypted Google token. MCP bearer tokens are never forwarded to Google. A request without a valid token gets `401` with a `WWW-Authenticate` challenge whose `resource_metadata` points to the RFC 9728 document served at `/.well-known/oauth-protected-resource<base path>/mcp`, which names the issuer as the authorization server (the server does not implement an authorization server or dynamic client registration). Each user calls `connect_google_workspace`, opens its returned URL and completes Google consent; `tools/list` reflects the caller's current grants on every request (`get_google_connection_status` reports them). The callback is PKCE-protected, one-time, checks the RFC 9207 `iss` parameter when present, and cannot connect Google credentials to a different MCP principal.

## Docker / GHCR

Every GitHub release publishes a signed multi-architecture image for
`linux/amd64` and `linux/arm64`:

```bash
docker pull ghcr.io/guinacio/mcp-google-workspace:latest
docker pull ghcr.io/guinacio/mcp-google-workspace:3.0.0
```

The image runs the authenticated Streamable HTTP entrypoint on port 8000. It
does not replace the local stdio/MCPB installation. To run it locally:

```bash
cp .env.example .env
# Configure the OIDC, Google OAuth redirect, and encryption values in .env.
# Place the Google OAuth client at ./credentials.json.
docker compose up -d
curl http://localhost:8000/health/live
```

The Compose service persists encrypted Google tokens and upload metadata in a
named volume. For production, terminate TLS in front of the container, use a
versioned image tag, mount a versioned `MCP_SECRET_FILE`, and configure the
distributed Redis/S3 contract described under [Deployment](#deployment) when
running multiple replicas.

Release images include signed GitHub build provenance. Verify a tag with:

```bash
gh attestation verify \
  oci://ghcr.io/guinacio/mcp-google-workspace:3.0.0 \
  -R guinacio/mcp-google-workspace
```

## Prefect Horizon (FastMCP Cloud)

Horizon imports a server object with `fastmcp run` semantics. Package modules
use relative imports, so do **not** point it at `src/mcp_google_workspace/server.py`
(that fails with "attempted relative import with no known parent package").

- **Entrypoint:** `horizon_server.py` (FastMCP finds the `mcp` object; Horizon's
  settings form rejects the `file:object` form as "not found in repository").
  Settings apply to the next deployment built from a new commit, not to *Redeploy*.
- **Authentication:** keep Horizon's Authentication **enabled**. Horizon forwards
  no verifiable caller identity, so this entrypoint serves a single owner
  (`MCP_TRUSTED_GATEWAY_AUTH=true`): anyone who can reach `/mcp` acts with the
  owner's Google grant.
- **Environment variables (Production):**
  - `MCP_HTTP_BASE_URL` = `https://<name>.fastmcp.app`
  - `GOOGLE_OAUTH_CLIENT_JSON` = contents of the Google OAuth client JSON
    (client type *Web application*, with authorized redirect URI
    `https://<name>.fastmcp.app/google/oauth/callback`)
  - `MCP_TOKEN_ENCRYPTION_KEY` = a Fernet key
    (`python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`)
  - optional `MCP_REDIS_URL` to keep the Google grant across redeploys; without it
    the grant is stored on the instance's disk and you reconnect after a redeploy.
- optional `MCP_PREFAB_RENDERER=cdn`: Horizon's gateway fails on the ~6.6 MB bundled
  upload-picker renderer (`resources/read` returns -32603). `cdn` serves prefab-ui's
  0.5 KB loader for the same pinned version instead, at the cost of allowing
  `https://cdn.jsdelivr.net` in the view's CSP. The default stays `bundled`.
- Then call `connect_google_workspace`, open the returned URL and finish consent.
  Horizon's gateway also guards `/google/oauth/callback`, so after consent the browser
  shows `Bearer token required`. Copy that page's full URL from the address bar and call
  `connect_google_workspace` with `authorization_response` set to it. The state in the
  URL is one-time and bound to the caller, and the code only works with the server's
  PKCE verifier.

## Server Card (discovery)

Every HTTP deployment serves an [MCP Server Card](https://modelcontextprotocol.io/seps/2127-mcp-server-cards) (experimental `ext-server-card` v1) at `GET /mcp/server-card`: public, read-only identity (name, version, title, description, icon, repository) and the Streamable HTTP endpoint with its supported protocol versions, as `application/mcp-server-card+json` with open CORS, `Cache-Control: public, max-age=3600` and an ETag for `If-None-Match` revalidation. The endpoint URL comes from `MCP_HTTP_BASE_URL`. It contains no tools, user data or secrets. Behind an authenticating gateway that guards every path (Prefect Horizon), the card is not publicly reachable.

## Production operations

The remote runtime exposes unauthenticated minimal operational endpoints:

- `/health/live` — event-loop/process liveness
- `/health/ready` — draining, encryption, token storage, Redis, S3, app state, task queue, operation records, operation lease and (for a fleet) continuation keys and shared storage; advisory checks are listed under `warnings`
- `/version` — package/build/MCP protocol versions without secrets
- `/metrics` — Prometheus/OpenTelemetry-compatible low-cardinality metrics

Admission control is principal- and tool-cost-aware. Per-principal limits are fleet-wide (enforced in Redis) whenever `MCP_REDIS_URL` is set, and process-local otherwise (`MCP_ADMISSION_BACKEND=auto|local|redis`); process limits always apply per process. Background-task executions take the same concurrency slots as foreground calls and count toward draining; the request rate is charged once, at submission. Rejections are JSON-RPC errors (`-32005` rate limited, `-32006` draining/unavailable); the deadline and every Google or validation failure are `isError` tool results with a stable error envelope.

| Variable | Default | Scope | Purpose |
| --- | ---: | --- | --- |
| `MCP_RATE_LIMIT_PER_MINUTE` | `120` | principal (fleet) | Sliding one-minute request rate |
| `MCP_PRINCIPAL_CONCURRENCY` | `8` | principal (fleet) | Active calls and task executions per principal |
| `MCP_PRINCIPAL_QUEUE_SECONDS` | `10` | principal (fleet) | Wait for a fleet concurrency slot before refusing |
| `MCP_GLOBAL_CONCURRENCY` | `64` | process | Active tool calls and task executions in this process |
| `MCP_PRINCIPAL_STATE_LIMIT` | `10000` | process | Maximum retained process-local admission identities |
| `MCP_PRINCIPAL_STATE_TTL_SECONDS` | `900` | process | Idle admission-state retention |
| `MCP_EXPENSIVE_CONCURRENCY` | `4` | process | Gemini/download/export/batch calls |
| `MCP_TOOL_DEADLINE_SECONDS` | `120` | call | Standard deadline (also bounds a task's runtime) |
| `MCP_EXPENSIVE_DEADLINE_SECONDS` | `600` | call | Expensive-tool deadline; must stay below `MCP_OPERATION_LEASE_SECONDS` |
| `MCP_SHUTDOWN_GRACE_SECONDS` | `30` | process | In-flight request and task drain interval |

Google provider calls have a failure-window circuit breaker and expose logical-call versus HTTP-attempt metrics so retries are measurable. Logs include hashed principals and correlation IDs, never tokens, message bodies, prompts, filenames, recipient lists or continuation state. A valid W3C `traceparent`/`tracestate` in the request `_meta` parents the tool span; malformed values are ignored and baggage is never accepted. A multi-round-trip question is recorded as outcome `input_required` (a round, span attribute `mcp.tool.round`), separately from completed logical operations (`mcp_workspace_logical_operations_total`).

The HTTP boundary validates `Host` and `Origin` (defaults derived from `MCP_HTTP_BASE_URL`; `MCP_ALLOWED_HOSTS`, `MCP_ALLOWED_ORIGINS`), bounds request bodies while they stream (`MCP_MAX_REQUEST_BYTES`, 36 MiB, enough for one 25 MiB picker upload after base64 encoding; chunked bodies are refused with `413` before being buffered) and lets the SDK reject `MCP-Protocol-Version` / `Mcp-Method` / `Mcp-Name` mismatches (`-32020`) and unsupported versions (`-32022`) before any tool runs. `MCP_HTTP_RESPONSE_MODE=json` disables request-scoped SSE for intermediaries that cannot pass it (no progress, and disconnects no longer cancel tools). Change subscriptions (`subscriptions/listen`) are not advertised.

## Deployment

A single stdio (MCPB) process or a single-process Streamable HTTP deployment needs none of the distributed infrastructure below: app state, uploads, operation records and the task queue all use in-memory backends, and Redis is not required. Redis (and S3-compatible object storage for uploads) becomes required only when you run more than one HTTP process or replica behind a load balancer, as described next. For a dedicated walkthrough of that fleet topology (Redis/S3 contract, reverse proxy, and running workers), see the [multi-replica runbook](DEPLOYMENT_FLEET.md).

For more than one HTTP process or replica, declare the fleet (`MCP_WORKERS` for processes per replica, `MCP_REPLICAS` for single-worker replicas; setting `MCP_REDIS_URL` implies a fleet too) and set `MCP_REDIS_URL`, `MCP_UPLOAD_S3_BUCKET`, `MCP_REQUEST_STATE_KEYS` and `FASTMCP_TASKS_ENCRYPTION_KEY` identically on every replica and worker. Redis then stores encrypted Google credentials, one-time PKCE state, distributed refresh locks, operation records, upload metadata, dashboard view state (encrypted with the same key ring), fleet admission counters and the task queue. Modern (2026-07-28) clients need **no session affinity**: every request is independent, and views, uploads, confirmations and tasks are addressed by server-issued handles or sealed continuations that any replica can verify. Only handshake-era (legacy) clients hold an `Mcp-Session-Id` session in one process; if you serve them behind several replicas, pin them to one replica at the load balancer (a hash of that header does not work; see the [multi-replica runbook](DEPLOYMENT_FLEET.md)) and set `MCP_SESSION_AFFINITY=true` (readiness reports it as an advisory `legacy_session_affinity` check). Set `MCP_TOKEN_REDIS_URL` only when OAuth state must use a separate Redis deployment. Readiness fails unless OAuth state is Redis-backed and the complete distributed contract is reachable. Task-enabled tools run through the MCP Tasks extension (`io.modelcontextprotocol/tasks`), registered once on the root server by one shared factory for HTTP, stdio, and workers: the queue is `FASTMCP_DOCKET_URL` when set, otherwise `MCP_REDIS_URL` (except in the local stdio bundle), otherwise an in-process `memory://` queue; the queue name defaults to `mcp-google-workspace` (`FASTMCP_DOCKET_NAME` overrides it). Set the same `FASTMCP_TASKS_ENCRYPTION_KEY` on every server and worker so queued caller-credential snapshots are encrypted (tool arguments and results are not). Additional workers run with `uv run mcp-google-workspace-worker` against the same Redis queue.

Clients without elicitation complete consequential calls with `prepare_workspace_action` and `commit_workspace_action` (see [Consent](CONFIGURATION.md#consent)). The one-time token is principal-bound and bound to the validated arguments, expires after `MCP_CONFIRMATION_TTL_SECONDS` (10 minutes by default), and comes with the same preview the elicitation would show. The bound action runs at most once: repeating a commit that already ran returns its saved result, and a call whose outcome is uncertain after a timeout or disconnect returns `outcome_unknown` with verification steps instead of being retried (see `docs/migration/W4_CONFIRMATION_POLICY.md`). Stable `resource` handles (`gdrive:///...`, `gmail-message:///...`, and related schemes) are included where applicable and can be refreshed through `resolve_workspace_resource`.

Emergency principal invalidation accepts hashed principal storage keys through `MCP_REVOKED_PRINCIPALS` or the Redis set `mcp:revoked_principals`. Redis-backed validation fails closed if revocation state cannot be checked.
