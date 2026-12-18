"""Read today's Sri Saradha portal offers and save the raw pull as JSON.

Login: OrderSMS.dbo.OrderSuppliers (supplier 107) PortalUserName + PortalPasswordEnc,
decrypted with store_agent/config/fernet.key. The password is never printed.

usage: python pull_saradha.py <out_dir> [--threads 3]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from cryptography.fernet import Fernet

sys.path.insert(0, str(Path(__file__).resolve().parent))
from db import FERNET_KEY, connect  # noqa: E402
from saradha_portal import PortalError, SaradhaPortal, _offer  # noqa: E402


def credentials():
    conn = connect("OrderSMS")
    try:
        cur = conn.cursor()
        cur.execute("""SELECT TOP 1 PortalUserName, PortalPasswordEnc FROM dbo.OrderSuppliers
                       WHERE RTRIM(suppliercode) = '107' AND ISNULL(PortalUserName, '') <> '' AND PortalPasswordEnc IS NOT NULL
                       ORDER BY StoreName""")
        row = cur.fetchone()
    finally:
        conn.close()
    if not row:
        raise SystemExit("No portal login saved for supplier 107")
    enc = row[1] if isinstance(row[1], (bytes, bytearray)) else str(row[1]).encode()
    return row[0], Fernet(FERNET_KEY.read_bytes().strip()).decrypt(bytes(enc)).decode("utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out_dir")
    ap.add_argument("--threads", type=int, default=3)
    ap.add_argument("--limit", type=int, default=0, help="test: only the first N in-stock lines")
    a = ap.parse_args()
    out = Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    user, pwd = credentials()
    portal = SaradhaPortal(user, pwd)
    del pwd
    print("login ok", flush=True)
    lines = portal.list()
    instock = [x for x in lines if x["in_stock"]]
    print(f"lines {len(lines)}  in stock {len(instock)}", flush=True)
    keys = list(dict.fromkeys((x["name"], x["packing"]) for x in instock))
    if a.limit:
        keys = keys[: a.limit]

    lock = threading.Lock()
    done = {"n": 0}
    t0 = time.time()

    def one(k):
        try:
            _, j = portal.s.get(portal.BASE + "json-data.php", {"pname": f"{k[0]} _ In Stock _ {k[1]}"}, retries=5)
        except PortalError as exc:
            return k, {"error": str(exc)}
        try:
            d = json.loads(j)
        except ValueError:
            return k, {"error": "not json", "text": j[:200]}
        with lock:
            done["n"] += 1
            if done["n"] % 500 == 0:
                print(f"  {done['n']}/{len(keys)}  {time.time() - t0:.0f}s", flush=True)
        return k, d

    res = {}
    for rnd in range(3):  # first pass, then two retry passes for dropped lines
        todo = [k for k in keys if k not in res or "error" in res[k]]
        if not todo:
            break
        if rnd:
            print(f"retry pass {rnd}: {len(todo)} lines", flush=True)
            time.sleep(20)
        with ThreadPoolExecutor(a.threads) as ex:
            for f in as_completed([ex.submit(one, k) for k in todo]):
                k, d = f.result()
                res[k] = d

    rows = []
    for x in lines:
        d = res.get((x["name"], x["packing"])) if x["in_stock"] else None
        r = dict(x)
        if d is not None:
            sch, free = _offer(d.get("offers")) if "error" not in d else (None, 0)
            r.update(raw=d, offers=d.get("offers"), ptr=d.get("price"), available=d.get("available"),
                     buy=int(sch) if sch else None, free=free, error=d.get("error"))
        rows.append(r)
    today = dt.date.today()
    fn = out / f"saradha_portal_{today:%Y-%m-%d}.json"
    fn.write_text(json.dumps({"pulled_at": dt.datetime.now().isoformat(timespec="seconds"), "site": "www.srisaradha.in",
                              "lines": len(lines), "in_stock": len(instock), "rows": rows}, ensure_ascii=False, indent=1),
                  encoding="utf-8")
    n_off = sum(1 for r in rows if r.get("buy") and r.get("free"))
    n_err = sum(1 for r in rows if r.get("error"))
    print(f"saved {fn}  offers {n_off}  errors {n_err}  {time.time() - t0:.0f}s", flush=True)


if __name__ == "__main__":
    main()
