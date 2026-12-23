import logging
import mimetypes
import os
import re

import jwt
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from api import accept_guard
from config.database import get_connection
from config.security import decode_access_token, decode_setup_token
from starlette.concurrency import run_in_threadpool

# Before uvicorn opens :8000 - one client's failed connect must not close it.
accept_guard.install()

# Force correct static MIME types at startup. StaticFiles resolves Content-Type
# via mimetypes.guess_type, which on Windows reads the registry where .js is
# frequently mapped to text/plain - causing Chrome to refuse Vite's ES modules.
# add_type() overrides those mappings so served assets get the right type.
mimetypes.add_type('application/javascript', '.js')
mimetypes.add_type('application/javascript', '.mjs')
mimetypes.add_type('text/css', '.css')
mimetypes.add_type('image/svg+xml', '.svg')
mimetypes.add_type('font/woff', '.woff')
mimetypes.add_type('font/woff2', '.woff2')

from controllers.auth_controller import router as auth_router
from modules.login_lock import router as login_lock
from controllers.password_reset_controller import router as password_reset_router
from controllers.tenant_controller import router as tenant_router
from controllers.store_controller import router as store_router
from controllers.role_controller import router as role_router
from controllers.user_role_controller import router as user_role_router
from controllers.module_controller import router as module_router
from controllers.role_module_access_controller import router as role_module_access_router
from controllers.user_controller import router as user_router, relations_router as user_relations_router
from controllers.permission_controller import router as permission_router
from controllers.sync_admin_controller import router as sync_admin_router
from modules.sync.router import router as sync_router
from modules.sync.table_registry_router import (
    router as table_registry_router
)
from modules.sync.table_master_router import (
    router as table_master_router
)

from modules.sync.catalog_router import (
    router as catalog_router
)
from modules.store_agent.config_router import (
    router as store_agent_config_router
)
from modules.sync.runtime_router import (
    router as sync_runtime_router,
    agent_router as sync_agent_router,
)
from modules.sync.shared_table_builder_router import (
    router as sync_shared_table_router,
)
from controllers.file_transfer_admin_controller import (
    router as file_transfer_admin_router,
)
from modules.agent_ops.router import (
    router as agent_ops_router,
    agent_router as agent_ops_agent_router,
)
from modules.device_controller.router import (
    router as device_controller_router,
    agent_router as device_controller_agent_router,
    enroll_router as device_controller_enroll_router,
    peer_router as device_controller_peer_router,
)
from modules.setup_kit.router import router as setup_kit_router
from modules.stock_client_ops.router import (
    router as stock_client_ops_router,
    agent_router as stock_client_ops_agent_router,
)
from modules.licensing.router import (
    router as licensing_router,
    agent_router as licensing_agent_router,
)
from modules.stock_availability.router import (
    router as stock_availability_router
)
from modules.quick_stock.router import (
    router as quick_stock_router
)
from modules.stock_check_report.router import (
    router as stock_check_report_router
)
from modules.label_exporter.router import (
    router as label_exporter_router
)
from modules.nmw_sales_report.router import (
    router as nmw_sales_report_router
)
from modules.stock_integrity.router import (
    router as stock_integrity_router
)
from modules.supplier_stock_analysis.router import (
    router as supplier_stock_analysis_router
)
from modules.supplier_mail_import.router import (
    router as supplier_mail_import_router
)
from modules.procurement.router import (
    router as procurement_router
)
from modules.reports.router import (
    router as reports_router
)
from modules.expiry_report.router import (
    router as expiry_report_router
)
from modules.expiry_stock.router import (
    router as expiry_stock_router
)
from modules.nonmoving_report.router import (
    router as nonmoving_report_router
)
from modules.nonmoving_analysis.router import (
    router as nonmoving_analysis_router
)
from modules.supplier_purchase_analysis.router import router as supplier_purchase_analysis_router
from modules.rate_analysis.router import (
    router as rate_analysis_router
)
from modules.tenant_analysis.router import (
    router as tenant_analysis_router
)
from modules.supplier_rate_engine.router import (
    router as supplier_rate_engine_router
)
from modules.sale_analysis.router import (
    router as sale_analysis_router
)
from modules.time_report.router import (
    router as time_report_router
)
from modules.product_mapping.router import (
    router as product_mapping_router
)
try:
    from modules.document_extraction.router import (
        router as document_extraction_router
    )
except ImportError:
    # Not bundled in lite HO builds (excludes cv2/paddleocr/torch to keep the
    # installer under Inno Setup's single-file size limit) -- the module's own
    # OCR engine is already designed to degrade gracefully; this extends that
    # to preprocessing.py's top-level `import cv2` so the app still starts.
    document_extraction_router = None
from modules.pass_gen.router import (
    router as pass_gen_router
)
from modules.nmw_hsn.router import (
    router as nmw_hsn_router
)
from modules.legacy_order.router import (
    router as legacy_order_router
)
from modules.db_monitor.router import (
    router as db_monitor_router
)
from modules.nmv_integration.router import (
    router as nmv_integration_router,
    admin_router as nmv_integration_admin_router,
)
from modules.remote_order_agent.router import router as remote_order_agent_router
from modules.grid_settings.router import (
    router as grid_settings_router
)
from modules.desktop_client.router import (
    router as desktop_client_router
)
from modules.automation_settings.router import (
    router as automation_settings_router
)
from modules.whatsapp.router import (
    router as whatsapp_router
)
from modules.schema_sync.router import router as schema_sync_router
from modules.audit.router import router as audit_router
from modules.audit.middleware import AuditFailureMiddleware
from modules.audit.repository import ensure_schema as ensure_audit_schema
from modules.mobile_bff.router import router as mobile_bff_router
from modules.mobile_bff.repository import ensure_schema as ensure_mobile_bff_schema
from repositories.tenant_repository import TenantRepository
from modules.ho_ops.router import router as ho_ops_router
from modules.ho_federation.router import router as ho_federation_router
from modules.platform_hub.router import router as platform_hub_router
from modules.platform_users.router import router as platform_users_router
from modules.platform_hub import gateway as platform_gateway
from modules.platform_hub.repository import ensure_schema as ensure_platform_hub_schema
from modules.bootstrap.router import (
    router as bootstrap_router,
    admin_router as ho_routes_admin_router,
)
from modules.device_identity.router import (
    auth_router as device_auth_router,
    agent_router as device_agent_router,
    admin_router as device_admin_router,
)
from modules.ordernmc_mirror.router import (
    agent_router as ordernmc_mirror_agent_router,
    admin_router as ordernmc_mirror_admin_router,
)

try:
    ensure_audit_schema()
except Exception:
    pass

try:
    ensure_mobile_bff_schema()
except Exception:
    pass

try:
    TenantRepository().ensure_schema()
except Exception:
    pass

try:
    ensure_platform_hub_schema()
except Exception:
    pass

app = FastAPI(title='NEXORA API')

# Allowed CORS origins are configurable for production (UNINEX_CORS_ORIGINS,
# comma separated) so the SPA can be reached over several routes at once — a
# local LAN IP, a public domain (tunnel), a static IP, etc. The dev defaults are
# kept when the variable is unset. When the SPA is served from this same service
# (UNINEX_FRONTEND_DIR) requests are same-origin and CORS is not exercised at all.
#
# For a whole subnet (any LAN host) set a pattern instead, e.g.
#   UNINEX_CORS_ORIGIN_REGEX=http://(localhost|127\.0\.0\.1|192\.168\.\d+\.\d+)(:\d+)?
# "null" is always included: a packaged Electron app (e.g. supplier-stock-client)
# loads its UI via file://, and Chromium sends "Origin: null" on every fetch from
# a file:// page. Auth is still enforced per-request via JWT bearer token
# regardless of origin, so allowing it here only affects which origins the
# browser lets read the response.
_cors_env = os.getenv('UNINEX_CORS_ORIGINS')
_allowed_origins = (
    [o.strip() for o in _cors_env.split(',') if o.strip()] + ['null']
    if _cors_env else
    ['http://localhost:5173', 'http://127.0.0.1:5173', 'null']
)
_cors_regex = os.getenv('UNINEX_CORS_ORIGIN_REGEX') or r'http://(localhost|127\.0\.0\.1)(:\d+)?'
_cors_regex_compiled = re.compile(_cors_regex)

# Every /api/* route requires a valid JWT except /api/auth/login itself.
# Previously nothing enforced auth at all past the login screen - any client
# that could reach the port could call every endpoint. This is the gate that
# has to exist before the API is reachable from outside the LAN.
_PUBLIC_API_PATHS = {
    '/api/auth/login',
    # MediQ's sign-in on the platform HO (modules/platform_hub/router.py):
    # credentials in the body, same as /api/auth/login.
    '/api/platform-hub/login',
    '/api/auth/setup-login',
    # Forgot Password: a locked-out user has no JWT yet, by definition.
    # Both endpoints are self-contained-safe without auth -- /request never
    # reveals account existence and is rate-limited server-side; /confirm
    # requires possession of a cryptographically random, single-use,
    # short-lived token mailed only to the account's own registered
    # address (see modules/password_reset/service.py).
    '/api/auth/password-reset/request',
    '/api/auth/password-reset/confirm',
    # HO discovery: a store agent / desktop client calls this BEFORE it has any
    # credential, precisely to learn where HO currently lives. Returns only
    # public routing info (URLs + ordering), no secrets.
    '/api/bootstrap/routes',
    # Device token issuance is authenticated by an Ed25519 signature in the body
    # (verified against the device's registered public key), not by a bearer
    # token - the device has none yet, that's the whole point of this call.
    '/api/auth/device/token',
    # Device Controller first-time enrollment: authenticated by a one-time,
    # HO-issued enrollment code in the body (the controller has no token yet).
    '/api/auth/device-controller/enroll',
    # Mobile BFF. /handshake must answer before a client has any credential, and
    # /auth/refresh authenticates with the refresh token in its body precisely
    # because the bearer token has expired by the time it is called.
    '/api/mobile/v1/handshake',
    '/api/mobile/v1/auth/login',
    '/api/mobile/v1/auth/refresh',
}

# Read-only provisioning lookups used by the store-agent setup/settings tool,
# which runs unattended on store PCs with no user session to hold a JWT.
# Scoped to GET only and to these exact patterns so tenant/store CRUD
# (POST/PUT/PATCH on the same routers) stays behind auth.
_SETUP_READ_PATTERNS = (
    re.compile(r'^/api/tenants$'),
    re.compile(r'^/api/stores$'),
    re.compile(r'^/api/stores/tenant/[^/]+$'),
    re.compile(r'^/api/stores/[^/]+/agent-config$'),
)

def _is_setup_read(request: Request) -> bool:
    return request.method == 'GET' and any(
        p.match(request.url.path) for p in _SETUP_READ_PATTERNS
    )

# The store-agent sync protocol (unattended service on each store PC - no
# user, no JWT) predates this auth gate and still talks to these /api/sync
# and /api/desktop-client paths (only /tasks/poll, /register and /heartbeat
# were ever moved under the already-exempt /agent/* prefix). Without this
# exemption every store agent's task polling, chunk upload and first-contact
# device activation started failing with 401 the moment the gate went in -
# sync silently stopped making progress on every pending task, network-wide.
_PUBLIC_AGENT_PATTERNS = (
    re.compile(r'^/api/sync/tasks/pending/[^/]+$'),
    re.compile(r'^/api/sync/tasks/[^/]+/(start|complete|fail)$'),
    re.compile(r'^/api/sync/configuration/[^/]+$'),
    re.compile(r'^/api/sync/schema/register$'),
    re.compile(r'^/api/sync/chunks/(upload|ack)$'),
    re.compile(r'^/api/sync/chunks/status/[^/]+$'),
    re.compile(r'^/api/sync/tables/report$'),
    re.compile(r'^/api/desktop-client/activate/request$'),
    # A fresh, un-activated PC has no user session: it polls /config (by its own
    # client_id) to learn when HO has approved it and which store it was bound
    # to, and /heartbeat to report liveness. Both are keyed by an opaque
    # client_id UUID and return only that device's own binding.
    re.compile(r'^/api/desktop-client/config$'),
    re.compile(r'^/api/desktop-client/heartbeat$'),
    re.compile(r'^/api/stores/[^/]+/agent-config$'),
    # NMV device enrollment: a not-yet-registered device has no bearer token and
    # authenticates with its one-time enrollment code in the body (verified
    # against a store-bound hash). Same rationale as /api/auth/device/token.
    # The admin code-GENERATION route (/api/nmv-integration/v1/admin/...) is
    # deliberately NOT here -- it stays behind the bearer + super-admin gate.
    re.compile(r'^/api/nmv-integration/v1/stores/[^/]+/enroll$'),
    # Remote Order Agent contract (/api/nmv/v1, docs 02): the device presents an
    # OPAQUE device token (not a JWT), so the JWT require_auth middleware can't
    # gate it. The whole surface is allow-listed here and authenticated instead
    # by the module's own HMAC dependency (authenticate_device); agent/register
    # is intentionally unauthenticated (the one-time code authorises it).
    re.compile(r'^/api/nmv/v1/.+$'),
    # HO node <-> HO node package mirror: no user session; authenticated by the
    # shared NEXORA_PACKAGE_PEER_KEY header inside the route (403 without it).
    re.compile(r'^/api/device-controller/peer/.+$'),
    # Quick Stock: deliberately no login (kiosk-style, opens and searches
    # instantly on any store PC). Authenticated by its own shared-passcode
    # header (x-quick-stock-pin) inside each route, not a JWT.
    re.compile(r'^/api/quick-stock/.+$'),
)

def _is_public_agent_call(request: Request) -> bool:
    return any(p.match(request.url.path) for p in _PUBLIC_AGENT_PATTERNS)

def _with_cors(response, request: Request):
    # require_auth's early returns bypass CORSMiddleware (regardless of
    # registration order they can end up wrapping outside it), so a rejected
    # request would reach the browser with no Access-Control-Allow-Origin
    # header - which browsers report as a misleading CORS error instead of
    # surfacing the real 401. Stamp the same headers CORSMiddleware would.
    origin = request.headers.get('origin')
    if origin and (origin in _allowed_origins or _cors_regex_compiled.fullmatch(origin)):
        response.headers['Access-Control-Allow-Origin'] = origin
        response.headers['Access-Control-Allow-Credentials'] = 'true'
        response.headers['Vary'] = 'Origin'
    return response

_error_logger = logging.getLogger('nexora.unhandled')

from modules.whatsapp.home_proxy import Forwarded as _WaForwarded

@app.exception_handler(_WaForwarded)
async def _wa_forwarded(request: Request, exc: _WaForwarded):
    return _with_cors(exc.response, request)


@app.exception_handler(Exception)
async def unhandled_exception(request: Request, exc: Exception):
    # An uncaught exception is turned into a 500 by Starlette's
    # ServerErrorMiddleware, which sits OUTSIDE CORSMiddleware - so the 500
    # reached the browser with no Access-Control-Allow-Origin header and the
    # desktop/web apps could only show the browser's generic "Failed to fetch"
    # (e.g. the Procurement Workspace's Supplier Recommendation panel). Log the
    # real traceback and return a JSON 500 carrying the same CORS headers, so
    # the UI shows a server error instead of a fake network failure.
    _error_logger.exception('Unhandled error on %s %s', request.method, request.url.path)
    return _with_cors(
        JSONResponse(
            status_code=500,
            content={'detail': f'Server error ({type(exc).__name__}) - see the backend log for details.'},
        ),
        request,
    )

@app.middleware('http')
async def require_auth(request: Request, call_next):
    path = request.url.path
    if (request.method != 'OPTIONS' and path.startswith('/api/')
            and path not in _PUBLIC_API_PATHS
            and not _is_public_agent_call(request)):
        setup_token = request.headers.get('x-nexora-setup-token', '').strip()
        if setup_token:
            try:
                claims = decode_setup_token(setup_token)
            except jwt.ExpiredSignatureError:
                return _with_cors(JSONResponse(status_code=401, content={'detail': 'Setup token expired'}), request)
            except jwt.InvalidTokenError:
                return _with_cors(JSONResponse(status_code=401, content={'detail': 'Invalid setup token'}), request)
            if claims.get('scope') != 'setup_readonly' or not _is_setup_read(request):
                return _with_cors(JSONResponse(status_code=403, content={'detail': 'Setup token is not allowed for this endpoint'}), request)
        else:
            header = request.headers.get('authorization', '')
            if not header.lower().startswith('bearer '):
                return _with_cors(JSONResponse(status_code=401, content={'detail': 'Not authenticated'}), request)
            token = header[7:].strip()
            try:
                claims = decode_access_token(token)
            except jwt.ExpiredSignatureError:
                return _with_cors(JSONResponse(status_code=401, content={'detail': 'Token expired'}), request)
            except jwt.InvalidTokenError:
                return _with_cors(JSONResponse(status_code=401, content={'detail': 'Invalid token'}), request)
            # A token of a user locked on this PC (modules/login_lock) stops
            # working: the app drops back to its sign-in screen.
            locks = await run_in_threadpool(login_lock.active_locks)
            if locks and login_lock.match(claims.get('username'), request, locks):
                return _with_cors(JSONResponse(status_code=401, content={'detail': login_lock.MESSAGE}), request)
    return await call_next(request)

# AuditFailureMiddleware captures unhandled exceptions and HTTP 4xx/5xx failures
# (including 401/403 authorization denials) on audited endpoints.
app.add_middleware(AuditFailureMiddleware)

# Platform gateway (NEXORA_PLATFORM_MODE=1 on the platform HO only): forwards a
# request naming another HO in X-Nexora-HO to that HO. Registered after
# require_auth/AuditFailureMiddleware so it runs BEFORE them -- a pinned tenant
# user's token is only valid on their own HO, so require_auth here would reject
# it -- and before CORS so forwarded responses still get this HO's CORS headers.
from starlette.middleware.base import BaseHTTPMiddleware as _BaseHTTPMiddleware
app.add_middleware(_BaseHTTPMiddleware, dispatch=platform_gateway.dispatch)

# Added after require_auth so it wraps as the OUTERMOST middleware (Starlette
# builds the stack in reverse registration order) - otherwise require_auth's
# early 401 returns bypass this middleware entirely and reach the browser
# without CORS headers, which shows up as a misleading CORS error instead
# of the real 401.
app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins,
    allow_origin_regex=_cors_regex,
    allow_credentials=True,
    allow_methods=['*'],
    allow_headers=['*'],
)

app.include_router(auth_router)
app.include_router(password_reset_router)
app.include_router(audit_router)
app.include_router(tenant_router)
app.include_router(store_router)
app.include_router(role_router)
app.include_router(user_role_router)
app.include_router(module_router)
app.include_router(role_module_access_router)
app.include_router(user_router)
app.include_router(user_relations_router)
app.include_router(permission_router)
app.include_router(sync_admin_router)
app.include_router(sync_router)
app.include_router(table_registry_router)
app.include_router(catalog_router)
app.include_router(table_master_router)
app.include_router(store_agent_config_router)
app.include_router(sync_runtime_router)
app.include_router(sync_agent_router)
app.include_router(sync_shared_table_router)
app.include_router(file_transfer_admin_router)
app.include_router(stock_availability_router)
app.include_router(quick_stock_router)
app.include_router(stock_check_report_router)
app.include_router(label_exporter_router)
app.include_router(nmw_sales_report_router)
app.include_router(stock_integrity_router)
app.include_router(supplier_stock_analysis_router)
app.include_router(supplier_mail_import_router)
app.include_router(procurement_router)
app.include_router(reports_router)
from modules.user_prefs.router import router as user_prefs_router
app.include_router(user_prefs_router)
from modules.user_prefs.appearance import router as user_appearance_router
app.include_router(user_appearance_router)
from modules.wa_clients.router import router as wa_clients_router
app.include_router(wa_clients_router)
app.include_router(login_lock.router)
from modules.customer_enquiry.router import router as customer_enquiry_router
app.include_router(customer_enquiry_router)
from modules.supplier_offers.router import router as supplier_offers_router
app.include_router(supplier_offers_router)
app.include_router(expiry_report_router)
app.include_router(expiry_stock_router)
app.include_router(nonmoving_report_router)
app.include_router(nonmoving_analysis_router)
app.include_router(supplier_rate_engine_router)
app.include_router(rate_analysis_router)
app.include_router(tenant_analysis_router)
app.include_router(supplier_purchase_analysis_router)
app.include_router(sale_analysis_router)
app.include_router(time_report_router)
app.include_router(product_mapping_router)
if document_extraction_router is not None:
    app.include_router(document_extraction_router)
app.include_router(pass_gen_router)
app.include_router(nmw_hsn_router)
app.include_router(legacy_order_router)
app.include_router(db_monitor_router)
app.include_router(nmv_integration_router)
app.include_router(nmv_integration_admin_router)
app.include_router(remote_order_agent_router)
app.include_router(desktop_client_router)
app.include_router(automation_settings_router)
app.include_router(grid_settings_router)
app.include_router(whatsapp_router)
app.include_router(schema_sync_router)
app.include_router(agent_ops_router)
app.include_router(agent_ops_agent_router)
app.include_router(stock_client_ops_router)
app.include_router(stock_client_ops_agent_router)
app.include_router(device_controller_router)
app.include_router(device_controller_agent_router)
app.include_router(device_controller_enroll_router)
app.include_router(device_controller_peer_router)
app.include_router(setup_kit_router)
app.include_router(licensing_router)
app.include_router(licensing_agent_router)
app.include_router(mobile_bff_router)
app.include_router(bootstrap_router)
app.include_router(ho_routes_admin_router)
app.include_router(ho_ops_router)
app.include_router(ho_federation_router)
app.include_router(platform_hub_router)
app.include_router(platform_users_router)
app.include_router(device_auth_router)
app.include_router(device_agent_router)
app.include_router(device_admin_router)
app.include_router(ordernmc_mirror_agent_router)
app.include_router(ordernmc_mirror_admin_router)

@app.on_event('startup')
def _start_sync_scheduler_on_startup():
    # SYNC-SCHED-01: the Schedule Plan screen used to be pure metadata with no
    # reader anywhere in the codebase -- this is the reader. Runs as a daemon
    # thread so it survives for the life of the backend process and needs no
    # browser tab open anywhere. See modules/sync/scheduler_service.py.
    try:
        from modules.sync import scheduler_service
        scheduler_service.start_background_loop()
    except Exception:
        import traceback
        print("[SCHEDULER] failed to start:\n" + traceback.format_exc())

@app.on_event('startup')
def _start_index_maintenance_on_startup():
    # Weekly index check of the platform DB and every tenant's order DB (Monday 10-12 by default).
    # See modules/db_monitor/index_maintenance.py; INDEX_MAINTENANCE=0 turns it off.
    try:
        from modules.db_monitor import index_maintenance
        index_maintenance.start_background_loop()
    except Exception:
        import traceback
        print("[INDEX_MAINTENANCE] failed to start:\n" + traceback.format_exc())

@app.on_event('startup')
def _start_legacy_auto_sync_on_startup():
    # Keeps OrderNMC current from NEXORA_PLATFORM for the stores listed in
    # LEGACY_AUTO_SYNC_STORES (no-op when unset). See legacy_order/auto_sync.py.
    try:
        from modules.legacy_order import auto_sync
        auto_sync.start_background_loop()
    except Exception:
        import traceback
        print("[LEGACY_AUTO_SYNC] failed to start:\n" + traceback.format_exc())

@app.on_event('startup')
def _start_distribution_auto_on_startup():
    # Keeps a warehouse's own stock (e.g. SHP for SMS, NMW for Nathan) feeding
    # the other stores' procurement.supplier_stock on a timer instead of only
    # on a manual 'Update Supplier Stock Only' click (no-op when unset). See
    # modules/procurement/distribution_auto.py.
    try:
        from modules.procurement import distribution_auto
        distribution_auto.start_background_loop()
    except Exception:
        import traceback
        print("[DISTRIBUTION_AUTO] failed to start:\n" + traceback.format_exc())

@app.on_event('startup')
def _start_distribution_daily_on_startup():
    # Daily NMW stock report to every store group inside 13:00-14:00 (no-op
    # when DISTRIBUTION_DAILY_SOURCES is unset). See distribution_daily.py.
    try:
        from modules.procurement import distribution_daily
        distribution_daily.start_background_loop()
    except Exception:
        import traceback
        print("[DISTRIBUTION_DAILY] failed to start:\n" + traceback.format_exc())

@app.on_event('startup')
def _start_legacy_evening_order_on_startup():
    # Evening (second) order at the time set in Legacy Order > Settings
    # (off until enabled there). See legacy_order/evening_order.py.
    try:
        from modules.legacy_order import evening_order
        evening_order.start_background_loop()
    except Exception:
        import traceback
        print("[EVENING_ORDER] failed to start:\n" + traceback.format_exc())

@app.on_event('startup')
def _start_legacy_saturday_order_on_startup():
    # Saturday 15:00-16:00 regular order, no compare. See legacy_order/saturday_order.py.
    try:
        from modules.legacy_order import saturday_order
        saturday_order.start_background_loop()
    except Exception:
        import traceback
        print("[SATURDAY_ORDER] failed to start:\n" + traceback.format_exc())

@app.on_event('startup')
def _start_legacy_stock_push_on_startup():
    # Re-pushes the warehouse's current stock to every store's SupplierStock hourly
    # so it is never the previous order's list. See legacy_order/stock_push_scheduler.py.
    try:
        from modules.legacy_order import stock_push_scheduler
        stock_push_scheduler.start_background_loop()
    except Exception:
        import traceback
        print("[STOCK_PUSH] failed to start:\n" + traceback.format_exc())

@app.on_event('startup')
def _start_portal_order_on_startup():
    # Minute check of the PMs' portal carts: a supplier's cart is ordered on its
    # web portal at its line count or before its cutoff (supplier setting). Off
    # unless PORTAL_ORDER_ENABLED=1; sending is a dry run unless PORTAL_ORDER_SUBMIT=1.
    # See legacy_order/portal_order.py.
    try:
        from modules.legacy_order import portal_order
        portal_order.start_background_loop()
    except Exception:
        import traceback
        print("[PORTAL_ORDER] failed to start:\n" + traceback.format_exc())

@app.on_event('startup')
def _start_portal_harvest_on_startup():
    # Nightly supplier-portal stock harvest into each tenant's SupplierStock, one
    # portal after another while the HO is free (off unless SUPPLIER_HARVEST_ENABLED=1).
    # See legacy_order/portal_stock_engine.py.
    try:
        from modules.legacy_order import portal_stock_engine
        portal_stock_engine.start_background_loop()
    except Exception:
        import traceback
        print("[PORTAL_HARVEST] failed to start:\n" + traceback.format_exc())

@app.on_event('startup')
def _start_supply_watch_on_startup():
    # Not-supplied watch list: items sent but not supplied are checked against
    # the supplier stock (portal harvest) and the PM is told when one has it.
    # See legacy_order/supply_watch.py (SUPPLY_WATCH_ENABLED=0 turns it off).
    try:
        from modules.legacy_order import supply_watch
        supply_watch.start_background_loop()
    except Exception:
        import traceback
        print("[SUPPLY_WATCH] failed to start:\n" + traceback.format_exc())

@app.on_event('startup')
def _start_order_notice_drain_on_startup():
    # Sends order images other HOs queued (.73 cannot send) from this HO's
    # WhatsApp; only where ORDER_NOTICE_DRAIN_TENANTS is set. See
    # legacy_order/order_notice.py.
    try:
        from modules.legacy_order import order_notice
        order_notice.start_drain_loop()
    except Exception:
        import traceback
        print("[ORDER_NOTICE] drain failed to start:\n" + traceback.format_exc())

@app.on_event('startup')
def _start_customer_enquiry_follow_on_startup():
    # Customer Enquiry: carry unordered lines into new orders, detect GRNs
    # (WhatsApp the customer) and customer sales every 10 minutes.
    try:
        from modules.customer_enquiry import order_link as customer_enquiry_order_link
        customer_enquiry_order_link.start_background_loop()
    except Exception:
        import traceback
        print("[CUSTOMER_ENQUIRY] follow-up loop failed to start:\n" + traceback.format_exc())


@app.on_event('startup')
def _start_legacy_morning_order_on_startup():
    # Morning auto order: one order per store per day once its agent is online
    # and today's bills are synced (off until enabled per tenant in Legacy
    # Order > Morning auto order). See legacy_order/morning_order.py.
    try:
        from modules.legacy_order import morning_order
        morning_order.start_background_loop()
    except Exception:
        import traceback
        print("[MORNING_ORDER] failed to start:\n" + traceback.format_exc())

@app.on_event('startup')
def _start_sync_health_monitor_on_startup():
    # Watches every store/table sync and WhatsApps an alert when one keeps
    # failing / goes stale / an agent drops (silent when all good). See
    # modules/sync/health_monitor.py.
    try:
        from modules.sync import health_monitor
        health_monitor.start_background_loop()
    except Exception:
        import traceback
        print("[SYNC_HEALTH] failed to start:\n" + traceback.format_exc())

@app.on_event('startup')
def _start_stock_at_purchase_on_startup():
    # Keeps PurchaseTrans.StockAtPurchase (stock in hand just before each
    # purchase line) filled on sync.* and the legacy order DBs, and backfills
    # older months. STOCK_AT_PURCHASE_LOOP=0 disables. See
    # modules/sync/stock_at_purchase.py.
    try:
        from modules.sync import stock_at_purchase
        stock_at_purchase.start_background_loop()
    except Exception:
        import traceback
        print("[STOCK_AT_PURCHASE] failed to start:\n" + traceback.format_exc())

@app.on_event('startup')
def _start_ai_order_qty_on_startup():
    # Scores each store's current order with the active AI order-qty model
    # (idle until a model is trained and saved). AI_ORDER_QTY_LOOP=0 disables.
    # See modules/ai_order_qty/service.py.
    try:
        from modules.ai_order_qty import service as ai_order_qty_service
        ai_order_qty_service.start_background_loop()
    except Exception:
        import traceback
        print("[AI_ORDER_QTY] failed to start:\n" + traceback.format_exc())

@app.on_event('startup')
def _start_tenant_analysis_on_startup():
    # Tenant Analysis runs (MediQ): resumes runs that were waiting for a sync and
    # fires the per-tenant daily auto-run. Idle until a run or setting exists.
    try:
        from modules.tenant_analysis import service as tenant_analysis_service
        tenant_analysis_service.start_background_loop()
    except Exception:
        import traceback
        print("[TENANT_ANALYSIS] failed to start:\n" + traceback.format_exc())

@app.on_event('startup')
def _start_db_guard_on_startup():
    # Auto-repairs NEXORA_PLATFORM + every tenant's legacy DB out of
    # RECOVERY_PENDING / SUSPECT / EMERGENCY / SINGLE_USER (never a data-loss
    # repair) and feeds /health/maintenance. See modules/legacy_order/db_guard.py.
    try:
        from modules.legacy_order import db_guard
        db_guard.start_background_loop()
    except Exception:
        import traceback
        print("[DB_GUARD] failed to start:\n" + traceback.format_exc())

@app.on_event('startup')
def _start_product_mapping_mirror_sync_on_startup():
    # PRODMAP-MIRROR-01: keeps dbo.product_mapping_mirror inside each
    # tenant's OrderNMC/OrderSMS/OrderSuccess current from NEXORA_PLATFORM's
    # product_mapping, so backfill_store_product_codes() can resolve
    # StoreProductCode locally with no cross-database join. See
    # modules/supplier_stock_analysis/mirror_sync.py.
    try:
        from modules.supplier_stock_analysis import mirror_sync
        mirror_sync.start_background_loop()
    except Exception:
        import traceback
        print("[PRODUCT_MAPPING_MIRROR] failed to start:\n" + traceback.format_exc())

@app.on_event('startup')
def _start_supplier_mail_import_on_startup():
    # Polls each tenant's mailbox and imports supplier stock Excel files for
    # suppliers switched to mail import. Idle until a tenant enables it;
    # SUPPLIER_MAIL_IMPORT_LOOP=0 disables. See modules/supplier_mail_import.
    try:
        from modules.supplier_mail_import import service as supplier_mail_import
        supplier_mail_import.start_background_loop()
    except Exception:
        import traceback
        print("[SUPPLIER_MAIL_IMPORT] failed to start:\n" + traceback.format_exc())

@app.on_event('startup')
def _start_file_transfer_receiver_on_startup():
    # Additive to DIRECT_HTTP sync (objective 20): a no-op unless
    # NEXORA_FILE_TRANSFER_ENABLED=true is set. See
    # modules/sync/file_transfer_scheduler.py / file_transfer_config.py.
    try:
        from modules.sync import file_transfer_scheduler
        file_transfer_scheduler.start_background_loop()
    except Exception:
        import traceback
        print("[FILE_TRANSFER] failed to start:\n" + traceback.format_exc())

@app.on_event('startup')
def _warmup_whatsapp_on_startup():
    # The first WhatsApp send after a fresh backend start reliably fails against
    # a cold / half-loaded WhatsApp Web (login not settled + the "What's new"
    # startup modal blocking the search box); the second send then works. Warm
    # the session in the background at startup and fire one self-message so the
    # first real send of the day is already primed. Best-effort; never blocks or
    # crashes startup.
    try:
        from modules.whatsapp.service import warmup_on_startup
        warmup_on_startup()
    except Exception:
        pass

@app.on_event('startup')
def _start_ho_clock_guardian_on_startup():
    # Base rule of every HO node: keep the system clock honest from internet
    # time. A node whose clock has drifted hours off (as the NAT box did) breaks
    # the NMV agent's HMAC signature window, JWT expiry, and every DB timestamp
    # it hosts. The guardian corrects on startup + periodically. Best-effort.
    try:
        from modules.ho_ops.clock import start_clock_guardian
        start_clock_guardian()
    except Exception:
        import traceback
        print("[HO_CLOCK] failed to start:\n" + traceback.format_exc())

@app.get('/health')
async def health():
    # This endpoint does no blocking work. Keeping it on the event loop avoids
    # queuing it behind database-heavy sync calls in Starlette's shared worker
    # thread pool, which previously made desktop readiness probes stall even
    # while the API process was alive.
    return {'status':'healthy'}

@app.get('/health/maintenance')
async def health_maintenance():
    # Polled (no login) by the Stock Client and MediQ for their "under
    # maintenance" screen. In-memory only -- the DB guard thread does the
    # database work -- so it answers even while SQL Server is down.
    from modules.legacy_order import db_guard
    return db_guard.status()

@app.get('/health/db')
def health_db():
    try:
        conn = get_connection()
        conn.close()
        return {'status':'healthy','database':'connected'}
    except Exception as ex:
        return {'status':'failed','error':str(ex)}

# Desktop client auto-update feed (electron-updater "generic" provider). Serves
# latest.yml + the packaged installer from UNINEX_UPDATES_DIR (default
# backend/updates) so store clients pull new versions straight from HO. Mounted
# before the SPA catch-all below so /updates/* is never swallowed by it.
from fastapi.staticfiles import StaticFiles as _UpdatesStaticFiles

_updates_dir = os.getenv(
    'UNINEX_UPDATES_DIR',
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'updates'),
)
os.makedirs(_updates_dir, exist_ok=True)
app.mount('/updates', _UpdatesStaticFiles(directory=_updates_dir), name='desktop-updates')


# Optional single-origin production serving: when the HO installer sets
# UNINEX_FRONTEND_DIR, this same service also serves the SPA build and a
# generated /config.js that points the SPA at the configured API URL. API
# routers above are registered first and therefore take precedence over the
# routes below. Unset in development, so nothing changes when running locally.
# index.html must never be cached: a phone that kept an old copy asks for hashed
# chunks a newer build deleted, and in-app links stop working.
_NO_CACHE_HEADERS = {'Cache-Control': 'no-cache, no-store, must-revalidate'}

# Multi-HO web portal: the MediQ web build (desktop/nextech-mediq `npm run
# build:web`) served at /mediq/ by the platform HO. Same origin as the API, so it
# signs in and routes to every HO exactly like the desktop app.
_mediq_web_dir = os.getenv('UNINEX_MEDIQ_WEB_DIR')
if _mediq_web_dir and os.path.isfile(os.path.join(_mediq_web_dir, 'index.html')):
    from fastapi.responses import FileResponse as _MediqFileResponse
    from fastapi.staticfiles import StaticFiles as _MediqStaticFiles

    _mediq_root = os.path.realpath(_mediq_web_dir)
    _mediq_assets = os.path.join(_mediq_root, 'assets')
    if os.path.isdir(_mediq_assets):
        app.mount('/mediq/assets', _MediqStaticFiles(directory=_mediq_assets), name='mediq-assets')

    @app.get('/mediq')
    @app.get('/mediq/{full_path:path}')
    def mediq_web(full_path: str = ''):
        candidate = os.path.realpath(os.path.join(_mediq_root, full_path))
        if full_path and candidate.startswith(_mediq_root + os.sep) and os.path.isfile(candidate):
            return _MediqFileResponse(candidate)
        return _MediqFileResponse(os.path.join(_mediq_root, 'index.html'), headers=_NO_CACHE_HEADERS)

_frontend_dir = os.getenv('UNINEX_FRONTEND_DIR')
if _frontend_dir and os.path.isdir(_frontend_dir):
    from fastapi.responses import FileResponse, Response
    from fastapi.staticfiles import StaticFiles

    # Empty (the default) = same-origin/relative: the SPA calls whichever host
    # served it, so LAN IP + domain + static IP all work from one deployment.
    # Set UNINEX_API_URL only for a cross-origin deploy (SPA and API on different
    # hosts), in which case it must be an absolute URL.
    _api_base = os.getenv('UNINEX_API_URL', '')

    @app.get('/config.js')
    def runtime_config():
        body = f'window.__UNINEX_API_BASE__ = "{_api_base}";\n'
        return Response(content=body, media_type='application/javascript')

    # Vite's hashed JS/CSS bundles live under /assets — served directly (with
    # correct caching/range support) via StaticFiles.
    _assets_dir = os.path.join(_frontend_dir, 'assets')
    if os.path.isdir(_assets_dir):
        app.mount('/assets', StaticFiles(directory=_assets_dir), name='frontend-assets')

    # Catch-all SPA fallback — MUST be the last route registered so every API
    # router above still wins on its own path. A bare StaticFiles mount at "/"
    # only serves an existing file or a directory's index.html; it does not
    # know about React Router's client-side routes (e.g. /procurement/
    # intelligence), so a direct navigation or hard refresh on one of those
    # 404s at the HTTP layer even though the route exists in the SPA. This
    # handler serves the matching file when one exists on disk (favicon,
    # manifest, etc.) and otherwise falls back to index.html so React Router
    # can resolve the path client-side.
    @app.get('/{full_path:path}')
    def spa_fallback(full_path: str):
        # An /api/* request that reaches this catch-all means no API router
        # matched it (a missing route, a typo, or - most commonly - a running
        # backend process that predates the route and was never restarted).
        # Falling back to index.html would answer the API call with a 200 +
        # HTML body, which the SPA client then reports as the misleading
        # "did not return JSON (got status 200)". Return a clean 404 JSON so a
        # missing API route is never masked as SPA HTML.
        if full_path.startswith('api/') or full_path == 'api':
            return JSONResponse(status_code=404, content={'detail': 'Not Found'})
        candidate = os.path.join(_frontend_dir, full_path)
        if full_path and os.path.isfile(candidate):
            return FileResponse(candidate)
        return FileResponse(os.path.join(_frontend_dir, 'index.html'), headers=_NO_CACHE_HEADERS)

if __name__ == '__main__':
    import uvicorn
    uvicorn.run(app, host='0.0.0.0', port=8000)
