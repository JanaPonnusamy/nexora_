"""Send a WhatsApp alert using the same profile/phone the sync health monitor uses.

    echo text | backend\\.venv\\Scripts\\python.exe ops\\ho_watch\\send_alert.py
Exit 0 only when WhatsApp reports "sent".

The live :8000 backend already holds the WhatsApp Firefox profile open. A second
Firefox on that profile cannot start (profile lock), so the alert goes through the
backend's own /api/whatsapp/send/text. Only when the backend is down (and so its
Firefox is gone) does this process drive WhatsApp itself.
"""
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2] / "backend"
sys.path.insert(0, str(BACKEND))
os.chdir(BACKEND)

import config.database  # noqa: E402,F401  (loads backend/.env before the JWT secret is read)
from config.security import create_access_token  # noqa: E402
from modules.sync import health_monitor  # noqa: E402  (reuses its profile/phone lookup)

API = os.getenv("NEXORA_WATCH_API", "http://127.0.0.1:8000").rstrip("/")


def _send_via_backend(profile_id, phone, text):
    """The backend's reply dict, or None when the backend is not reachable."""
    token = create_access_token({"sub": "ho-watch", "is_platform_user": True})
    req = urllib.request.Request(
        f"{API}/api/whatsapp/send/text",
        data=json.dumps({"profile_id": profile_id, "phone": phone, "message": text}).encode(),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=300) as resp:
            return json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as exc:
        return {"status": "failed", "message": f"backend HTTP {exc.code}: {exc.read()[:500]!r}"}
    except (urllib.error.URLError, ConnectionError, TimeoutError) as exc:
        print(f"backend not reachable ({exc}); sending directly", file=sys.stderr)
        return None


def main():
    text = sys.stdin.read().strip()
    if not text:
        return 2
    profile_id, phone = health_monitor._alert_phone()
    if not profile_id or not phone:
        print("no WhatsApp profile/phone configured", file=sys.stderr)
        return 3
    result = _send_via_backend(profile_id, phone, text[:3500])
    if result is None:
        from modules.whatsapp import service as wa

        result = wa.send_message(profile_id, phone, text[:3500])
    print(result)
    return 0 if (result or {}).get("status") == "sent" else 1


if __name__ == "__main__":
    sys.exit(main())
