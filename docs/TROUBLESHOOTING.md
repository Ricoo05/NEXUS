# NEXUS Troubleshooting

## `dispatch_ready` is `false` (`isolation_unavailable`)
Expected fail-closed state until official in-container authentication is verified inside an isolated AppContainer profile. Run:

```powershell
python -m nexus.isolation --check-outbound
python -m nexus.auth_setup codex
python -m nexus.auth_setup antigravity
```

## `hostedtoolcache` Python fails with `0xC0000135` (`3221225781`) inside AppContainer
On GitHub Actions `windows-latest`, `C:\hostedtoolcache\...\python311.dll` does not grant `ALL APPLICATION PACKAGES` `(RX)`. `verify_appcontainer_boundary()` automatically falls back to `System32` PowerShell with bounded async TCP checks and reports `"child_runtime": "powershell"`. No host ACLs are modified.

## `pnpm install` warns about ignored build scripts (`esbuild`)
`frontend/pnpm-workspace.yaml` already enables `allowBuilds: { esbuild: true }`. Run `pnpm install` inside `frontend/`.

## `codex exec` hangs in subprocess calls
Always pass `stdin=subprocess.DEVNULL` — `codex exec` waits for stdin EOF when stdin is an open pipe.

## `PUT /api/v1/settings` returns HTTP `403` for `paid_api_fallback: true`
Intentional safety gate: paid API fallback is disabled by default and creates a pending approval record in the Approval Queue instead of silently activating billed APIs.

## `SSE STREAM` shows `ERROR` in the dashboard
Ensure the loopback FastAPI backend is running on `http://127.0.0.1:8765` (use `.\start-nexus.ps1` to launch both services together).

## `Cannot bind argument to parameter 'File' because it is an empty string` / `pnpm` not found
Fixed in the launcher: `Start-NEXUS.ps1` and `scripts\Verify-NEXUS-Windows.ps1` now look for `pnpm` on PATH and in the usual
Windows folders (`%PNPM_HOME%`, `%LOCALAPPDATA%\pnpm`, `%APPDATA%\npm`, `Program Files\nodejs`, `%LOCALAPPDATA%\Programs\nodejs`,
nvm, Volta, Scoop, Chocolatey). If it is missing they try `corepack enable pnpm`. Node 25+ no longer ships corepack, so the next
fallback is pnpm 11 through npm (`npm exec --package=pnpm@11 -- pnpm`), which still uses `pnpm-lock.yaml`. The last resort is plain
`npm` (it installs without writing `package-lock.json`). Only Node.js itself is required: https://nodejs.org. Build output is in
`.nexus\logs\frontend-build.log`.

## Backend tests fail on Windows with `No module named pytest` / `requires the httpx package`
Install the test-only dependencies into the same interpreter: `python -m pip install -r requirements-dev.txt`. The verify script
uses `unittest` when pytest is absent.
