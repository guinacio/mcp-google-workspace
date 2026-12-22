# Development

## Set up

```powershell
uv sync --all-extras --dev
```

If you are working on MCP Apps UI, install frontend dependencies and build the bundle:

```powershell
cd src/mcp_google_workspace/apps/ui
npm ci
npm run build
```

## Tests

```powershell
uv run pytest -q
```

This includes the golden wire-contract fixtures (`tests/wire/`, raw JSON-RPC over HTTP and the
in-memory stdio-equivalent transport, modern and legacy) and the feature-flag matrix
(`tests/test_feature_flag_matrix.py`, startup + list + one safe call per optional integration,
independently and together). Regenerate the wire fixtures deliberately after a reviewed
protocol/behavior change with `UPDATE_WIRE_FIXTURES=1 uv run pytest tests/wire`.

Verify the packaged MCPB bundle actually runs standalone (build, extract, stdio lifecycle: start,
list, a safe call, picker store/list/read/delete, close, reconnect):

```powershell
uv run python scripts/verify_mcpb_bundle.py
```

Dashboard browser regression tests (from `src/mcp_google_workspace/apps/ui`):

```powershell
npm ci
npx playwright install chromium
npm run build
npm test
```

These tests embed the generated UI bundle in an AppBridge host with fixture data;
Google credentials are not required.

Apps smoke test:

```powershell
# in-process mode (auto-enables apps namespace)
uv run python scripts/qa_apps_smoke.py

# or against a running Streamable HTTP server
uv run python scripts/qa_apps_smoke.py --http-url http://127.0.0.1:8001/mcp
```
