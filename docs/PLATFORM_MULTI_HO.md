# Multi-Tenant, Multi-HO Platform — One MediQ for Every HO and Store

Status: **Built and tested on the dev test bed; not yet deployed to .80 / .73 / .32.**
Last updated: 2026-11-30.
Code: `backend/modules/platform_hub/`, `backend/modules/ho_federation/`,
`desktop/nextech-mediq/src/services/hoRouting.js`, `desktop/nextech-mediq/src/modules/platform-hub/`.

## 1. What this is

Nexora runs several Head Offices (HOs). Each HO is its own backend + its own
SQL Server database + its own users, and may host more than one tenant:

| HO | Role | Tenants |
|---|---|---|
| **.80** (`192.168.10.80`) | **Platform HO** — platform manager | none of its own in production (dev copy holds test tenants) |
| **.73** (`192.168.10.73`) | Tenant HO | Nathan |
| **.32** (`192.168.10.32`) | Tenant HO | SMS, Success |

Goal (owner decision, 2026-11-29): **one MediQ Electron app connects to .80 and
reaches every HO, tenant and store from one UI.**

- .80 holds the **registry**: every HO's links (LAN + public URL) and every
  tenant's HO and database settings.
- A **super admin** signs in once at .80, then switches tenant/store in the top
  bar; each screen is served by the HO that owns that tenant.
- **Everyone else** (tenant admin, purchase manager, salesman, …) also signs in
  through .80, but is **pinned to their own HO and tenant** and can never cross.
- **User management** and **Device Control** for any HO are done from the same
  MediQ, routed to that HO.

The HOs' databases are **not merged**. .80 routes requests; each HO keeps
serving and enforcing access over its own data.

```
                          MediQ (Electron)  — always connects to .80
                                   │  X-Nexora-HO: <ho_id of selected tenant>
                                   ▼
        ┌──────────────── .80  Platform HO (NEXORA_PLATFORM_MODE=1) ────────────────┐
        │  /api/platform-hub/*  registry, sign-in, directory      (served by .80)   │
        │  gateway middleware: header names another HO → forward the request there │
        └──────────────┬───────────────────────────────────────────┬────────────────┘
                       │ super admin: 60 s signed peer token        │ pinned user: their own
                       │ (NEXORA_HO_PEER_SECRET)                    │ HO token, untouched
                       ▼                                            ▼
              .73  Nathan HO                               .32  SMS + Success HO
              own DB, own users, own devices               own DB, own users, own devices
```

## 2. Access rules

| Who | Can sign in via .80 | Tenants they see | Can switch HO/tenant | Platform screens |
|---|---|---|---|---|
| Super admin (account on .80) | Yes | All registered tenants, grouped by HO | Yes (top bar) | Yes |
| Tenant admin / purchase manager / salesman (account on their own HO) | Yes — pinned to their HO | Only their own tenant | **No** | No |
| A non-super-admin account that lives on .80 itself | Yes | .80's own tenants, still scoped by tenant | **No** (gateway answers 403) | No |

Enforced server-side, not just hidden in the UI:

- The gateway refuses (403) to forward a request carrying a .80 token unless
  that user is a super admin.
- A pinned user's token is signed by their own HO, so it is valid **only**
  there; naming any other HO gets 401 from that HO. Inside their HO,
  `assert_tenant_access` (e.g. on .32 between SMS and Success) keeps them in
  their tenant.
- All `/api/platform-hub/*` endpoints except `login` and `status` are super
  admin only.
- `/api/tenants` create / update / status are super admin only;
  `GET /api/tenants/{id}` enforces tenant scope (before this change any login
  could create or rename tenants, or read any tenant by id).

### Where the HO link is configured

**Per tenant**, in *Platform HOs & Tenants → Tenants*. Users never carry a
link of their own: a user belongs to a tenant, the tenant is served by one HO,
and sign-in finds that HO and pins the session to it. Roles decide only *who
may cross* (SUPER_ADMIN). Which stores a user sees inside their tenant stays
with their role/store assignments on their HO. A per-user override is possible
but deliberately not built (it would bypass "the tenant decides").

## 3. How it works

### 3.1 Registry (on .80)

Two tables, created idempotently by `platform_hub/sql/0001_platform_hub.sql`
(harmless and empty on tenant HOs):

- `dbo.platform_ho_nodes` — `ho_id`, `ho_code`, `label`, `lan_url`,
  `public_url`, `is_self` (exactly one row: the platform HO), `is_active`.
- `dbo.platform_tenant_links` — `tenant_id` (the tenant's id **on its own
  HO**), code, name, `ho_id`, the tenant's DB (`db_server`, `db_database`,
  `db_auth_mode` SQL/WINDOWS, `db_username`, `db_password_enc`),
  `legacy_db_name`, `is_active`.

The DB password is encrypted (Fernet, key from `NEXORA_PLATFORM_SECRET_KEY`,
else `UNINEX_JWT_SECRET`) and **never returned** by the API — only
`has_password`. Changing that key makes stored passwords unreadable; re-enter
them on the Tenants screen.

.80's own `dbo.tenants` rows that are not linked anywhere appear automatically
under .80, so a fresh box works before anything is registered. A local copy of
a tenant that *is* linked to another HO (e.g. a restored Nathan DB on .80) is
ignored — that tenant is always served by its own HO.

### 3.2 Sign-in — `POST /api/platform-hub/login`

1. Try .80's own users. A super admin (or a user whose tenant is served by
   .80) is signed in here: `pinned: false`.
2. A non-super-admin whose tenant is linked to **another** HO is not served
   from .80's possibly stale copy: the local session is released and the
   credentials go to that HO instead.
3. Otherwise the credentials go to each active HO's normal
   `/api/auth/login` (the HO this PC used last time first, `ho_hint`). The
   first HO that accepts wins → `pinned: true`, `ho: {...}`. A 403/409 from an
   HO (e.g. "already signed in elsewhere") is returned as is.

MediQ falls back to plain `/api/auth/login` when pointed at an HO without the
Platform Hub (old HO: 404, or 401 "Not authenticated").

### 3.3 Routing — the gateway (`platform_hub/gateway.py`)

Active only when `NEXORA_PLATFORM_MODE=1`. For a request with
`X-Nexora-HO: <ho_id or ho_code>`:

| Case | Result |
|---|---|
| No header, header = .80 itself, `OPTIONS`, non-`/api` path, `/api/platform-hub/*`, `/api/federation/*` | Served locally by .80 |
| Unknown HO / inactive HO | 404 / 503 |
| Bearer token minted by .80, user **is** super admin | Token replaced by a 60 s federation assertion; forwarded |
| Bearer token minted by .80, user is **not** super admin | **403** |
| Bearer token minted by another HO (pinned user) | Forwarded untouched; that HO validates it |
| A federation assertion presented to .80 | 403 (never re-forwarded) |
| HO unreachable | 502 `HO '<name>' is unreachable from the platform HO` |

Responses stream back (large downloads and long-polls work). Each HO's LAN URL
is tried first, then its public URL; the winner is cached for 60 s. Mutating
super-admin requests (POST/PUT/PATCH/DELETE) are recorded in .80's audit log
(`platform.gateway.forward`).

### 3.4 Super admin identity on other HOs — federation assertion

Each HO signs JWTs with its own `UNINEX_JWT_SECRET`, so a .80 token can't be
verified on .73/.32. The gateway instead sends a short-lived HS256 token signed
with a key derived from the shared `NEXORA_HO_PEER_SECRET`
(`ho_federation/assertion.py`): `typ=nexora-federation`, 60 s expiry, real
username. `config.security.decode_access_token` falls back to it, so every
existing route accepts it with no per-route change. The peer maps it to
`SUPER_ADMIN` claims with a stable GUID `sub` (uuid5 of the username), so
per-user tables (grid settings, label review, …) keep working. Only super
admins are ever asserted.

### 3.5 Directory — `GET /api/platform-hub/directory` (super admin)

Every active tenant (registry links + .80's unlinked own tenants) and every
store, read live from each HO, each row tagged with `ho_id` / `ho_label`. An
unreachable HO is listed in `errors`; its tenants still appear, marked
`ho_reachable: false`.

### 3.6 Device Control across HOs

Store PCs stay enrolled with the HO they already use — **no re-enrollment**.

- `GET /api/federation/devices` — every Device Controller PC from every HO,
  tagged by HO (shown on each HO card in *Platform HOs & Tenants*).
- Commands, updates and remote terminals: select a tenant on that HO in the
  top bar and open *Device Control* / *Remote Terminal*; the gateway forwards
  them to that HO, which signs and delivers them as before.

The existing federation fan-out (`/api/federation/stores`, `stock-search`,
`health`) now reads its peer list from the registry (env
`NEXORA_HO_PEERS` / `NEXORA_HO_NODES` remain fallbacks) and authenticates to
peers with an assertion.

### 3.7 Tenant DB settings

Used by .80's direct-DB features. Today: the **Supplier Rate Engine** reads a
tenant's purchase data from its legacy order DB (else main DB) using the
registry, matched by tenant code; `SUPPLIER_RATE_ENGINE_TENANTS` env entries
still take precedence. Helper for new features:
`platform_hub.service.tenant_connection(tenant_id)`.

## 4. MediQ (Electron) side

| Piece | What it does |
|---|---|
| `services/hoRouting.js` | Adds `X-Nexora-HO`: pinned user → their HO always; super admin on a platform session → HO of the selected tenant; otherwise nothing |
| `api/client.js`, `bridge/webApiClient.js`, direct `fetch` sites (legacy order, label export, daily summary) | All send the routing header |
| `services/authService.js` | Signs in through `/api/platform-hub/login`; stores `platform` / `pinnedHo` in the session; remembers the HO hint |
| `contexts/AuthContext.jsx` | Super admin on .80 loads the cross-HO directory; others load their own (routed) directory |
| `services/workspaceSelection.js` | Workspace carries `hoId` of the selected tenant |
| `layouts/TenantContext.jsx` | Top-bar switcher grouped by HO, HO badge, unreachable-HO warning |
| `layouts/AppShell.jsx` | Remounts the page when the serving HO changes (no stale data) |
| `modules/platform-hub/` | **Platform HOs & Tenants** screen (`/sync/platform-hos`, super admin): add/test/remove HOs; per-HO stores and devices; Tenants section — HO + DB settings (Test connection), *Import from HO*, *New tenant* (created on its HO through the gateway, then linked), edit (optionally renames on its HO) |
| `services/settingsStore.js` | Default LAN URL is now `http://192.168.10.80:8000` |

## 5. API reference (`/api/platform-hub`)

| Method & path | Who | Purpose |
|---|---|---|
| `POST /login` | public | Sign-in through the platform (see 3.2) |
| `GET /status` | any login | `platform_mode`, `assertion_enabled`, this HO |
| `GET /directory` | super admin | All tenants + stores across HOs |
| `GET/POST /ho-nodes`, `PUT/DELETE /ho-nodes/{ho_id}` | super admin | HO registry |
| `POST /ho-nodes/{ho_id}/test` | super admin | Each URL's reachability + whether the HO accepts the platform's token |
| `GET /ho-nodes/{ho_id}/remote-tenants` | super admin | Tenants that HO holds, with link state |
| `GET /tenants`, `PUT/DELETE /tenants/{tenant_id}` | super admin | Tenant links (+ .80's unlinked tenants) |
| `POST /tenants/import` | super admin | Link tenants an HO already holds |
| `POST /tenants/test-db` | super admin | Try DB settings (stored password if none given; never echoes it) |

Plus `GET /api/federation/devices` (super admin).

## 6. Configuration

| Setting | .80 platform HO | .73 / .32 tenant HOs |
|---|---|---|
| `NEXORA_PLATFORM_MODE=1` | **required** | leave unset |
| `NEXORA_HO_PEER_SECRET` | **required** — same value everywhere | **required** — same value |
| `NEXORA_HO_LABEL` | e.g. `HO .80 (platform)` | e.g. `HO .73 (Nathan)` |
| `NEXORA_PLATFORM_SECRET_KEY` | optional (else `UNINEX_JWT_SECRET`) | — |
| `NEXORA_HO_ASSERTION_TTL_SECONDS` | — | optional, default 60 |
| `NEXORA_HO_FEDERATION_TIMEOUT` | optional, default 12 s | — |

Generate the peer secret once (`python -c "import secrets;print(secrets.token_urlsafe(36))"`)
and keep it out of git.

## 7. Rollout to the real HOs (not done yet)

1. **.73 and .32**: publish a backend release containing this code (they run
   the frozen `HO_Backend.exe`; update via Backend Update UI /
   `ho_setup/node_ops/update_ho_node.ps1`) and set `NEXORA_HO_PEER_SECRET`.
2. **.80**: set the three settings above, restart (`scratchpad\restart_80.ps1`,
   elevated — see `PROJECT.md`).
3. MediQ on .80 → *Platform HOs & Tenants*: add .80 (tick *This is the
   platform HO*), .73 and .32 with LAN + public URLs; **Test link** each —
   *Linked* means the HO accepts the platform token.
4. *Import from HO* on .73 (Nathan) and .32 (SMS, Success); add DB settings
   with *Edit → Test connection*.
5. Sign in as a super admin and switch tenants; then sign in as a Nathan and an
   SMS purchase manager and confirm each sees only their own tenant.
6. Point MediQ installs at .80 (new default; existing installs keep their saved
   URL — change it in Settings). Off-LAN users: the public URL
   (`122.252.246.181:8443`) must forward to **.80**.

## 8. Dev test bed (one PC, test data)

`backend/scripts/dev_platform_testbed.py` simulates the three HOs on a dev PC
against the **local** test DB (refuses any non-local `DB_SERVER`):

| Port | Plays | Tenants |
|---|---|---|
| 8000 | your dev backend = HO .80 platform (`NEXORA_PLATFORM_MODE=1` in `backend/.env`) | — |
| 8011 | HO .73 (test) | NATHAN |
| 8012 | HO .32 (test) | TESTSMS, SUCCESS |

Simulated HOs use their own JWT secrets (tokens don't cross, as in production)
and start **no** background jobs (no schedulers, order runs or WhatsApp).

```
backend\.venv\Scripts\python.exe backend\scripts\dev_platform_testbed.py seed     # register HOs + tenant links
backend\.venv\Scripts\python.exe backend\scripts\dev_platform_testbed.py peers    # run :8011 + :8012 (Ctrl+C stops)
backend\.venv\Scripts\python.exe backend\scripts\dev_platform_testbed.py unseed   # remove the test registry rows
```

Restart the :8000 dev backend after changing `.env`. The simulated peers stop
when their console/session ends — rerun `peers`.

## 9. Tests

- `backend/tests/test_platform_hub.py` — assertion round-trip/expiry/forgery,
  token fallback, encryption, and every gateway decision (local, swap,
  pass-through, 403 for non-super-admins, re-forward block, 401/404/502/503).
- `desktop/nextech-mediq/tests/workspaceSelection.test.js` — `hoId` follows
  the selected tenant/store.
- End-to-end on the test bed (2026-11-30): 18/18 checks — directory per HO,
  super admin routed to each HO, pinned Nathan PM sees only Nathan and is
  refused on .32, platform-local PM gets 403, PM can't create/read other
  tenants, devices from all HOs, tenant created on .32 through the gateway.

## 10. Known gaps and open points

- **Quick Stock** (PIN kiosk page, `frontend/src/pages/quick-stock`) makes its
  own unauthenticated `fetch` and is not routed; inside MediQ it reads .80.
- **`devadmin`** is blocked on frozen HOs by design
  (`dependencies/auth.py:_DEV_ONLY_USERNAMES`), so it cannot work across HOs —
  use a real super admin account (e.g. `superadmin`).
- **Users screen**: managed per HO (switch to a tenant on that HO, open
  *Administration*). On .32 the list holds both SMS and Success users; filter
  by tenant there.
- **`backend/scripts/create_nextech_platform.py`** (commit b0447748) builds a
  separate control-plane DB `Nextech_platform`, and its commit message says
  ".73", while this design makes **.80** the platform. Decide which one is
  current before deploying.
- The registry lives in .80's own `NEXORA_PLATFORM` DB; if .80 is down, MediQ
  users must point at their HO directly (MediQ falls back to plain login there).
