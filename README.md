# TDL Console

**English** | [Español](README.es.md)

A Spanish-language web console for downloading Telegram media with `tdl`. Next.js renders
the interface and acts as a BFF; FastAPI exposes `/api/v1` and holds the application logic;
Redis/RQ runs the jobs. PostgreSQL stores jobs, files, templates, users, sessions and
settings, while the Telegram session, exports, logs and downloads live on the filesystem.

The app has replaced the Jinja/HTMX UI with a Next.js 16 frontend, a FastAPI API,
local username/password authentication, optional Authentik single sign-on, an RQ worker
and two deployment paths (native LXC and Docker Compose). Local login and the optional
Authentik flow were verified in the local Docker environment. The LXC installation and
public tunnel are running; downloads against real Telegram are still pending validation.

## Architecture

```mermaid
flowchart LR
  U[User] -->|HTTPS| N[Nginx / Next.js]
  N --> W[Next.js + Auth.js]
  W -.->|optional OIDC + PKCE| A[Authentik]
  W -->|BFF: Bearer| API[FastAPI /api/v1]
  API --> DB[(PostgreSQL)]
  API --> R[(Redis)]
  R --> WK[RQ worker]
  WK --> T[tdl]
  WK --> DB
  T --> TG[Telegram]
  API --> FS[(sessions / exports / downloads / logs)]
  WK --> FS
```

| Component | Responsibility | Does not |
|---|---|---|
| Next.js | Screens, forms, theme, polling, OIDC session and BFF | Run commands or read server files |
| FastAPI | API, validation, auth, persistence and process control | Render application HTML |
| RQ worker | Range exports, filtering, batched downloads and deletion | Serve HTTP |
| Redis | Job queue and execution tokens | Store business state |
| PostgreSQL 16 | Jobs, files, templates, users, sessions, audit and settings | Store large files |
| Filesystem | Telegram session, exports, filters, batches, logs and downloads | Replace the database |
| `tdl` | Telegram access and file transfer | Be called from the browser |
| Authentik | Optional single sign-on and access policy | Store application data |
| Nginx (Docker) | TLS, rate limiting and same-origin proxy | Business logic |

## Features

- Local username/password login with no public registration; the installer creates the first
  administrator and only administrators manage other accounts. Authentik single sign-on is
  optional (`AUTHENTIK_ENABLED`).
- System status: Telegram session, `tdl` binary, Redis, worker, storage and installed version.
- Chats with cache, search, type, order, profile, jobs and download cleanup.
- New download with chat, text, hashtag, dates, file type, templates and output subfolder.
- Resumable range exports, filtering and batched downloads with per-file tracking.
- Honest progress: an indeterminate bar until the total is known; ETA and speed only when
  reliable data exists.
- Cancel, retry pending files, retry failed files only, and delete with `wipe`.
- File gallery and list, safe preview and download.
- Per-job events and logs, global search, overview and activity log.
- Editable settings: downloads folder, timeouts and batch sizes. If the folder changes, files
  are moved with SHA-256 verification and a transactional route update.
- Optional webhook on job completion or failure, with HMAC-SHA256 signing.
- Light/dark theme, responsive navigation, visible focus and loading, empty, error and
  reconnection states.

## Security

Without a session, `/` redirects to `/login` on the same TDL origin. This page
shows the Authentik sign-in button; the provider opens only after clicking it.
`AUTH_URL` is the public TDL origin; `AUTHENTIK_ISSUER` identifies the provider.

- **Identity:** Authentik issues RS256 JWTs with PKCE. FastAPI validates signature, issuer,
  audience, expiry and, when configured, the `tdl-admin` group.
- **Web session:** Auth.js stores the session in an encrypted HttpOnly cookie. Access and
  refresh tokens stay inside that cookie: JavaScript cannot read them and they are never
  saved to `localStorage`.
- **BFF:** the browser only talks to Next.js. The BFF reads the session and injects the Bearer
  token toward FastAPI; the API is not published directly in Docker.
- **CSRF:** writes require `X-Requested-With` and validate origin/referer. Job creation accepts
  and preserves `Idempotency-Key`.
- **Files:** HTML, SVG and XML are served as `attachment`, with `CSP: sandbox` and
  `X-Content-Type-Options: nosniff`. Only images, video, audio and PDF are shown inline.
- **Destructive actions:** deleting a job, clearing downloads, deleting a template and reset
  require server-validated confirmation, not just a browser dialog.
- **Permissions:** `umask 0077`; database, cache, logs and session files use `600`; directories
  use `700`.
- **Network:** TLS in Nginx (Docker) or at the tunnel (native); Nginx rate limiting for
  `/api/` and `/api/auth/` in Docker; no CORS in production and Redis only on loopback or an
  internal network.
- **Secrets:** only in server environment variables. Nothing sensitive in `NEXT_PUBLIC_*`.

## Repository layout

```text
/
├── backend/app/            FastAPI, API v1, services, worker and models
├── backend/tests/          Backend tests
├── frontend/app/           App Router routes, login and BFF
├── frontend/components/    Domain UI and shared components
├── frontend/lib/           API client, types and utilities
├── deploy/docker/          Production and test Compose files, Dockerfiles
├── deploy/authentik/       OIDC blueprint and bootstrap
├── deploy/nginx/           Nginx templates
├── deploy/systemd/         Units inherited from the previous native deployment
├── scripts/                Tests, configuration, data and simulated `tdl`
├── install-tld.sh          Master installer for LXC
├── docker-compose.yml      Wrapper around the production Compose file
└── DESIGN.md               Visual and product guidelines
```

The Python package is still named `app` and its working directory is `backend/`, so the
`app.worker.run_download_job` import path is preserved.

## Native installation on LXC

Designed for an existing LXC with systemd, Debian 13 (or Ubuntu 24.04/26.04) and x86_64 or
arm64. It uses official Node and `tdl` binaries with SHA-256 checks, Python in a virtualenv
and the Next.js standalone build. The installer **does not create the LXC, configure
Cloudflare Tunnel or install Docker**.

```bash
curl -fsSL https://raw.githubusercontent.com/overhang1275/tdl-web-next/refs/heads/main/install-tld.sh | sudo bash
```

The command opens the wizard on the available terminal, including when piped into Bash.
It generates the basic configuration, the JWT keys and the initial administrator password
automatically. No manual `.env` copying or editing is required. Without a terminal it still
creates the file and uses supplied environment values. `--yes` accepts defaults.
An already installed application defaults to cancel unless an explicit action is supplied.
From a checkout, use `sudo bash install-tld.sh --source-dir "$PWD"`.

The installer supports install, update, repair, reconfigure and cancel. When run
interactively, Enter accepts the displayed defaults. By default it uses `/opt/tld-web`,
listens on `127.0.0.1:8080`, creates the passwordless `tld-web` service account and offers
optional local Redis. The API uses a separate loopback port (`8000`); occupied ports are
rejected.

Login uses local accounts by default. The installer creates the first administrator and
stores a one-time password in a root-only file; the app requires changing it at first login.
There is no public registration, and only administrators manage other accounts.

Authentik is optional. To enable it, set `AUTHENTIK_ENABLED=true` and configure a
confidential OIDC provider with PKCE, RS256 signing, the
`openid profile email offline_access tdl-groups` scopes and the `tdl-admin` group. The
`tdl-groups` scope must emit the `groups` claim. The callback is
`AUTH_URL/api/auth/callback/authentik`; for the default local access:
`http://localhost:8080/api/auth/callback/authentik`. Do not mix `localhost` and `127.0.0.1`
in the same flow: the cookie belongs to the host that starts the login.

`PUBLIC_URL` is an optional reference, empty by default, and does not change `AUTH_URL`. To
publish at `https://tld.opencore.dpdns.org`, point the tunnel at `http://127.0.0.1:8080`, use
that HTTPS URL as `AUTH_URL` and, if you enable Authentik, register its callback there.

Installation layout:

```text
/opt/tld-web/tools/                Versioned binaries
/opt/tld-web/releases/<version>/   Backend, virtualenv and standalone frontend
/opt/tld-web/current               Symlink to the active release
/opt/tld-web/data/                 Session, exports, downloads, logs and JWT keys
/opt/tld-web/logs/                 Logs
/opt/tld-web/tmp/                  Temporary files
/opt/tld-web/backups/              Recovery backups, root-only
```

Non-secret defaults are stored in `/etc/tld-web/install.conf` and the sensitive environment
in `/etc/tld-web/tld-web.env`, also linked at `/opt/tld-web/.env`. It is generated with
restricted permissions and preserved across retries. `.env.native.example` is an optional
reference. The one-time administrator password is root-only at
`/etc/tld-web/admin-password` (or the path in `ADMIN_PASSWORD_FILE`). Previous installations
keep their file in `/etc/telegram-downloader`, along with their user, paths, units and
existing Nginx configuration.

Services: `tld-web-api`, `tld-web-worker` and `tld-web`. Maintenance from a checkout:

```bash
sudo bash install-tld.sh --action update --source-dir "$PWD"
sudo bash install-tld.sh --action repair
sudo bash install-tld.sh --dry-run
sudo journalctl -u tld-web-api -u tld-web-worker -u tld-web -f
```

Without `--source-dir`, `auto` looks for an architecture-specific GitHub Release bundle and,
if none exists, builds from Git. You can pass `--ref latest`, a tag or a commit, and
`--method source|release|auto`. The bundle contract is `tld-web-linux-x64.tar.gz` or
`tld-web-linux-arm64.tar.gz` plus `SHA256SUMS`; it contains `backend/requirements.txt`,
configuration/backup scripts and the standalone frontend. An invalid checksum is never
skipped. Private repositories require Git credentials and, to query Releases, `GH_TOKEN` in
the environment without persisting it.

The release is built before cutover. Activation requires no pending jobs, deletions or
transfers; it backs up PostgreSQL, environment, defaults, units, session, exports and logs,
and leaves downloads in place. A failure restores the previous symlink, configuration, units
and services; the PostgreSQL schema and data are not rolled back automatically. Backups
**do not include downloaded files**: keep your own external data backup. `repair` and
`configure` reuse the installed release without downloading or building. In non-interactive
mode, an existing installation cancels unless `--action` is provided; `--yes` accepts
defaults and uses the configured local administrator; OIDC is optional.

### Tunnel on another LAN machine

Run the updated master inside the LXC:

```bash
sudo AUTH_URL=https://tld.opencore.dpdns.org bash install-tld.sh --action repair --lan --yes
```

This reuses the installed application. The frontend listens on IPv4 port8080;
a persistent nftables unit permits loopback and `192.168.100.0/24` and drops other
sources only on that port. The API stays on `127.0.0.1:8000`. The web unit requires
the firewall; unavailable nftables support stops the change before exposure.
Other firewall rules are preserved. For LXC `192.168.100.254`, set the tunnel
destination to `http://192.168.100.254:8080`, with cloudflared on the allowed subnet.
The restriction covers direct origin access; public tunnel visitors sign in with a local
account or with Authentik when it is enabled.

## Production with Docker Compose

This path includes PostgreSQL, Redis, the API, the worker, Next.js and Nginx, plus optional
Authentik. Only Nginx publishes ports 80/443, and it is independent of the native LXC
installer.

Requirements: Docker Engine with Compose v2, a domain with `app.DOMAIN` and, to enable
Authentik, `auth.DOMAIN`, with certificates for those names in `TLS_DIR`.

```bash
python3 scripts/configure-env.py --deployment docker --output .env --domain example.test
docker compose --env-file .env -f deploy/docker/compose.yml config --quiet
```

Review `.env`, prepare `DATA_DIR` and `DOWNLOADS_DIR` with the configured UID/GID
(`APP_UID`/`APP_GID`, default `10001`) and place the certificates in `TLS_DIR`. Preserve the
original absolute paths when migrating existing data. `DATABASE_DIR` must be the directory of
`DATABASE_URL`; the session, exports, logs and database each have their own mounts even when
they live outside `DATA_DIR`. Then:

```bash
docker compose --env-file .env -f deploy/docker/compose.yml up -d --build --wait
```

The `bootstrap` service creates the first administrator from `ADMIN_PASSWORD_FILE`; the app
requires changing that password at first login. Authentik single sign-on is optional: run
`bash deploy/authentik/bootstrap.sh` and set `AUTHENTIK_ENABLED=true` to enable it.

The blueprint creates the OIDC client and the `tdl-admin` group; the bootstrap adds `akadmin`
to the group. The initial Authentik password is in `AUTHENTIK_BOOTSTRAP_PASSWORD` in `.env`.
Do not publish that file.

Before updating, drain the queue, back up PostgreSQL and the volumes, run `pg_dump` for
Authentik if it is enabled, and keep the previous images for rollback. The root
`docker-compose.yml` includes the same Compose file.

## Usage

1. Sign in at `/login` with a local account, or with Authentik if it is enabled.
2. Connect Telegram in Settings using the code-based login.
3. Create a download by choosing a chat, filters and, optionally, a template.
4. Follow progress on the detail page; you can cancel, retry pending or failed files, and
   delete the job with `wipe`.
5. Browse the job's files in the gallery or list, and review events in Activity log.

In Settings you can edit the downloads folder and the limits for commands, download/export
batches and idle time. They are stored in PostgreSQL and take precedence over the initial
environment values. Save with an empty queue. Changing the folder requires confirming the
transfer: the worker copies and verifies with SHA-256, updates file paths and then empties the
source. If it fails, it shows the error and allows a retry; downloads remain blocked until it
is resolved. The destination must be empty, have room for a full copy and be writable.

You can also configure a webhook that receives a JSON POST when a job completes or fails; the
HMAC secret is optional. Delivery is best-effort, with a 5-second timeout and no retries. The
body contains `event`, `job` and `sent_at`; with a secret, `X-TDL-Signature` signs
`<X-TDL-Timestamp>.<body>` with SHA-256.

In Docker, use a subdirectory of `DATA_DIR`. For another volume, mount it at the same path in
the API and worker and declare its root in `DOWNLOADS_ALLOWED_ROOTS` (colon-separated). The web
app does not create host mounts. On LXC, use a dedicated folder writable by the service user.
Do not modify files manually during a transfer.

## API

Base: `/api/v1`. OpenAPI is available at `/api/docs` when `ENABLE_DOCS` is enabled (disabled
by default in production). Errors use `{"error": {"code", "message", "detail"}}` and paginated
lists use `{"items", "page", "per_page", "total", "page_count"}`.

| Group | Main routes |
|---|---|
| Health and status | `GET /health`, `GET /status`, `GET /auth/me` |
| Telegram | `GET /telegram/login`, `POST /telegram/login/start`, `/input`, `/cancel` |
| Chats | `GET /chats`, `GET /chats/{chat_id}`, `DELETE /chats/{chat_id}/downloads` |
| Templates | `GET/POST /templates`, `PUT/DELETE /templates/{id}` |
| Jobs | `GET/POST /jobs`, `GET /jobs/{id}`, `POST /jobs/{id}/cancel`, `/retry` |
| Files and logs | `GET /jobs/{id}/files`, `/files/{file_id}/content`, `/logs`, `/events` |
| Queries | `GET /search`, `GET /dashboard`, `GET /settings` |
| Settings | `PUT /settings`, `POST /settings/retry`, `PUT /settings/webhook`, `POST /settings/webhook/test` |
| Administration | `POST /admin/reset` |

Login, callback, session and logout live in Next.js/Auth.js (`/api/auth/*`). FastAPI issues
short-lived RS256 access tokens and rotating refresh tokens; Auth.js keeps them in its
encrypted HttpOnly cookie and the BFF forwards the access token. The Authentik flow is
optional.

## Data and persistence

| Data | Location |
|---|---|
| Jobs, files, templates, settings, users, sessions and audit | PostgreSQL 16 (Alembic migrations) |
| Queue and execution tokens | Redis (`REDIS_URL`; in Docker, RQ uses its own database) |
| Telegram session | `sessions/` |
| Full export and per-job snapshots | `exports/<chat>/` |
| Filter and batch intermediates | `exports/<chat>/filtered-job-<id>.json`, `batch-job-<id>.json` |
| Downloads | `downloads/<chat>/<subfolder>/job-<id>/<message_id>/<file>` |
| Logs | `logs/job-<id>.log`, `logs/deleted-jobs.log` |
| Chat cache | `chats.json` |

The PostgreSQL schema is managed with Alembic migrations. There is no SQLite importer: a
clean install starts with an empty database, and existing SQLite files are not deleted.

## Tests

The test stack is isolated: separate PostgreSQL and Redis instances, a test OIDC/JWKS
provider with RS256/PKCE and a fake `tdl` executable. It does not contact Telegram or mount
production data. On exit, the scripts remove only the test containers and volumes.

```bash
bash scripts/test.sh
```

On Windows:

```powershell
./scripts/test.ps1
```

The runners execute Ruff, pytest, ESLint, TypeScript, Vitest and Playwright. The integration
flow covers login → API → queue → export → filter → download → persisted deletion.

Local visual check after a build:

```powershell
$env:PLAYWRIGHT_PRODUCTION='1'
./scripts/playwright.ps1 test
```

The last recorded verification (2026-10-26) left Ruff, 89 pytest tests, ESLint, TypeScript,
the build, 18 Vitest tests and 10 Playwright tests green.

## Known limitations

- A real LXC installation, the Cloudflare tunnel and a real Telegram download have not yet
  been validated in their final environment.
- The `tdl` flags and pty login were exercised with the simulated executable on Linux/Docker,
  but they have not been validated against `tdl` or a real Telegram account.
- There is no pause: `tdl` only supports cancel and retry. Percentages, ETA and speed are
  never invented.
- One administrator, one API process and one RQ worker with concurrency 1. There is no
  multi-user support, roles or quotas.
- Polling replaces WebSocket/SSE for simplicity.
- Download/performance settings and the optional webhook are editable; the rest of `.env`
  cannot be changed from the web app.
- Full WCAG conformance has not been certified, and Safari, Firefox and screen readers have
  not been tested in every combination.
- Installer backups do not include downloads; an external backup is required.
