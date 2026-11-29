"""Dev-only test bed for the platform HO (multi-HO routing) on ONE PC.

The real HOs (.80 platform, .73 Nathan, .32 SMS/Success) aren't reachable from
a dev box, so this simulates them with the local test DB:

    :8000  your normal dev backend   = "HO .80" platform HO
                                       (NEXORA_PLATFORM_MODE=1 in backend/.env)
    :8011  simulated peer            = "HO .73 (test)"  -> NATHAN
    :8012  simulated peer            = "HO .32 (test)"  -> TESTSMS, SUCCESS

Each simulated peer has its OWN JWT secret (so, exactly like the real boxes,
a token from one HO is useless on another) and shares NEXORA_HO_PEER_SECRET
from backend/.env. Peers start with NO startup jobs (no schedulers, order
runs or WhatsApp), so they never act on the test data by themselves.

    backend\\.venv\\Scripts\\python.exe scripts\\dev_platform_testbed.py seed
        register the 3 HOs + tenant links in the local DB (idempotent)
    backend\\.venv\\Scripts\\python.exe scripts\\dev_platform_testbed.py peers
        run the two simulated peers until Ctrl+C
    backend\\.venv\\Scripts\\python.exe scripts\\dev_platform_testbed.py unseed
        remove what `seed` registered

Refuses to run against anything but a local SQL Server, so test URLs can
never be written into a real HO's registry.
"""
from __future__ import annotations

import os
import subprocess
import sys

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)
os.chdir(BACKEND)

from dotenv import load_dotenv  # noqa: E402

load_dotenv(os.path.join(BACKEND, ".env"))

PEERS = [
    # port, ho_code, label, jwt secret (dev only), tenant codes it serves
    (8011, "TEST73", "HO .73 (test)", "dev-peer-73-jwt-secret-not-for-production-0001", ["NATHAN"]),
    (8012, "TEST32", "HO .32 (test)", "dev-peer-32-jwt-secret-not-for-production-0002", ["TESTSMS", "SUCCESS"]),
]
SELF = ("TEST80", "HO .80 (dev platform)", "http://127.0.0.1:8000")


def _guard_local_db():
    server = os.getenv("DB_SERVER", "").lower()
    if not (server.startswith("localhost") or server.startswith("127.0.0.1") or server.startswith(".\\")
            or server.startswith("(local)")):
        sys.exit(f"Refusing: DB_SERVER={server!r} is not a local SQL Server. This script is for dev test data only.")
    if not os.getenv("NEXORA_HO_PEER_SECRET"):
        sys.exit("Set NEXORA_HO_PEER_SECRET in backend/.env first (and NEXORA_PLATFORM_MODE=1).")


def _run_peer(port: int, label: str, secret: str):
    """Child process body: the real app with startup jobs cleared."""
    os.environ["UNINEX_JWT_SECRET"] = secret
    os.environ["NEXORA_PLATFORM_MODE"] = "0"
    os.environ["NEXORA_HO_LABEL"] = label
    import uvicorn

    import api.app as appmod

    appmod.app.router.on_startup.clear()
    uvicorn.run(appmod.app, host="127.0.0.1", port=port, log_level="warning")


def peers():
    _guard_local_db()
    procs = []
    for port, _code, label, secret, _tenants in PEERS:
        procs.append(subprocess.Popen([sys.executable, os.path.abspath(__file__), "_peer", str(port), label, secret]))
        print(f"started {label} on http://127.0.0.1:{port}")
    print("Ctrl+C to stop.")
    try:
        for p in procs:
            p.wait()
    except KeyboardInterrupt:
        for p in procs:
            p.terminate()


def seed():
    _guard_local_db()
    from modules.platform_hub import repository
    from services.tenant_service import TenantService

    tenants = {str(r[1]).upper(): r for r in TenantService().get_all()}
    existing = {n["ho_code"]: n for n in repository.list_nodes()}

    def node(code, label, url, is_self):
        data = {"ho_code": code, "label": label, "lan_url": url, "public_url": None,
                "is_self": is_self, "is_active": True, "notes": "dev test bed (scripts/dev_platform_testbed.py)"}
        return repository.save_node(data, "dev-testbed", existing[code]["ho_id"] if code in existing else None)

    self_node = node(SELF[0], SELF[1], SELF[2], True)
    print(f"HO {self_node['label']} -> {self_node['lan_url']} (platform)")
    for port, code, label, _secret, codes in PEERS:
        peer = node(code, label, f"http://127.0.0.1:{port}", False)
        print(f"HO {peer['label']} -> {peer['lan_url']}")
        for tcode in codes:
            row = tenants.get(tcode)
            if not row:
                print(f"   (tenant {tcode} not in the local DB, skipped)")
                continue
            current = repository.get_link(str(row[0])) or {}
            repository.save_link(str(row[0]), {
                "tenant_code": row[1], "tenant_name": (row[3] or row[1]).strip(), "ho_id": peer["ho_id"],
                "db_server": current.get("db_server") or os.getenv("DB_SERVER"),
                "db_database": current.get("db_database") or row[4],
                "db_auth_mode": current.get("db_auth_mode") or "SQL",
                "db_username": current.get("db_username") or os.getenv("DB_USERNAME"),
                "db_password": None if current.get("has_password") else os.getenv("DB_PASSWORD"),
                "legacy_db_name": row[6] if len(row) > 6 else None,
                "is_active": True, "notes": "dev test bed",
            }, "dev-testbed")
            print(f"   tenant {row[1]} -> {peer['label']}")
    print("Done. Start the peers with:  scripts\\dev_platform_testbed.py peers")


def unseed():
    _guard_local_db()
    from modules.platform_hub import repository

    codes = {SELF[0]} | {p[1] for p in PEERS}
    ids = {n["ho_id"] for n in repository.list_nodes() if n["ho_code"] in codes}
    for link in repository.list_links():
        if link["ho_id"] in ids:
            repository.delete_link(link["tenant_id"])
            print(f"removed tenant link {link['tenant_code']}")
    for ho_id in ids:
        repository.delete_node(ho_id)
    print(f"removed {len(ids)} test HO(s)")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "_peer":
        _run_peer(int(sys.argv[2]), sys.argv[3], sys.argv[4])
    elif cmd == "peers":
        peers()
    elif cmd == "seed":
        seed()
    elif cmd == "unseed":
        unseed()
    else:
        print(__doc__)
