"""Tenant Analysis runs: queue, optional wait for a fresh sync of every store,
run the engine, write the PDF + Excel, keep a run log.

One run at a time per tenant. A run with wait_for_sync starts only after
every active store has finished a sync that started after the request (or
after settings.wait_timeout_minutes, then it runs with what is there and says
which stores were not fresh). Optional daily auto-run per tenant at
settings.auto_daily_time (HH:MM, HO local time), always waiting for the sync.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import re
import sys
import threading
import time
import traceback
from pathlib import Path

import pandas as pd

from config.database import get_connection
from modules.tenant_analysis import data, engine, render_pdf, render_xlsx, repository as repo

logger = logging.getLogger(__name__)

if getattr(sys, "frozen", False):
    BACKEND_DIR = Path(sys.executable).resolve().parent / "backend"
else:
    BACKEND_DIR = Path(__file__).resolve().parents[2]
OUT_DIR = Path(os.getenv("TENANT_ANALYSIS_DIR") or (BACKEND_DIR / "exports" / "tenant_analysis"))

_lock = threading.Lock()
_active = set()
_loop_started = False

README = [
    ("Source", "Head-office copy of each store's billing data (sync tables), read only. Built by the Nexora Tenant Analysis engine."),
    ("Nil items", "Stock 0 or below; 3+ bills in 90 days; sold in the last 30 days. Best source: move from a branch with no 90-day sale, "
                  "then a group warehouse, then a branch that still sells it, then a supplier."),
    ("Stopped selling", "3+ bills in 90 days, stock 0, no sale in the last 30 days - check for re-coded items."),
    ("Stock ageing", "Days since the last sale at the store. Value = stock / sale unit x cost per pack (the billing software's own value)."),
    ("Rate lines", "Outside supplier bill lines of the period above the lowest outside rate for the same item and MRP in the same month; "
                   "warehouses compared with their own bills; own-warehouse and sister-store supply has its own column."),
    ("Purchase value", "Amount paid: net cost per received unit x (paid + free units)."),
    ("Supplier discount", "Bill discount: PTR x paid units minus the amount paid. Disc % = discount / (PTR x paid units)."),
    ("Margin", "Monthly: sale value and cost of sales from monthly statistics. Items: sale amount net of discount and tax minus cost of sales, 90 days."),
    ("Matching", "Product codes differ between stores, so the same item elsewhere is matched by name."),
]


def _cur():
    conn = get_connection()
    try:
        conn.autocommit = True
    except Exception:
        pass
    return conn, conn.cursor()


def _commit(conn):
    try:
        conn.commit()
    except Exception:
        pass


# ---------------------------------------------------------------- queries for the API
def status(tenant_ref):
    conn, cur = _cur()
    try:
        tid, code, name = data.tenant(cur, tenant_ref)
        sync = data.sync_status(cur, tid)
        settings = repo.get_settings(cur, tid, code)
        runs = repo.list_runs(cur, tid, 20)
        _commit(conn)
    finally:
        conn.close()
    names = settings.get("store_names") or {}
    stores = [{"store_code": r.st, "store_name": names.get(r.st) or r.store_name, "is_active": bool(r.is_active),
               "last_completed": None if r.last_completed is None else str(r.last_completed), "open_runs": int(r.open_runs)}
              for r in sync.itertuples()]
    fields = {k: [{"name": n, "label": l, "kind": kd, "default": engine.sopt(settings, k, n, d),
                   "group": engine.FIELD_GROUPS.get(k, {}).get(n)} for n, l, kd, d in v]
              for k, v in engine.SECTION_FIELDS.items()}
    return {"tenant_id": tid, "tenant_code": code, "tenant_name": name, "stores": stores, "settings": settings, "runs": runs,
            "sections": [{"key": k, "label": v} for k, v in engine.SECTIONS], "default_sections": engine.DEFAULT_SECTIONS,
            "section_fields": fields, "presets": [{"key": k, "label": v} for k, v in engine.PRESETS.items()],
            "settings_version": 2}


def profiles(tenant_ref, user):
    conn, cur = _cur()
    try:
        tid, code, _ = data.tenant(cur, tenant_ref)
        settings = repo.get_settings(cur, tid, code)
        if int(settings.get("profiles_seeded") or 0) < repo.SEED_VERSION:
            # the starting saved settings, once per seed version (a deleted one stays deleted; one the tenant edited is kept)
            have = repo.list_profiles(cur, tid, user)
            has_default = any(p["is_default"] and p["scope"] == "tenant" and p.get("updated_by") != "Nexora" for p in have)
            names = {n for n, _b, _d in repo.SEED_PROFILES}
            for p in have:              # an earlier starting setting no longer offered (never edited by the tenant)
                if p["scope"] == "tenant" and p.get("updated_by") == "Nexora" and p["name"] not in names:
                    repo.delete_profile(cur, p["profile_id"], tid, user)
            for pname, body, default in repo.SEED_PROFILES:
                old = next((p for p in have if p["name"] == pname and p["scope"] == "tenant"), None)
                if old and old.get("updated_by") != "Nexora":
                    continue
                repo.save_profile(cur, tid, "Nexora", pname, "tenant", {"sections": engine.pick_sections(body["sections"]),
                                  "section_opts": clean_section_opts(body["section_opts"])}, default and not has_default,
                                  old["profile_id"] if old else None)
            settings["profiles_seeded"] = repo.SEED_VERSION
            repo.save_settings(cur, tid, settings, "Nexora")
        out = repo.list_profiles(cur, tid, user)
        _commit(conn)
        return out
    finally:
        conn.close()


def save_profile(tenant_ref, user, name, scope, body, is_default=False, profile_id=None):
    body = {"sections": engine.pick_sections((body or {}).get("sections")),
            "section_opts": clean_section_opts((body or {}).get("section_opts"))}
    conn, cur = _cur()
    try:
        tid, _, _ = data.tenant(cur, tenant_ref)
        pid = repo.save_profile(cur, tid, user, (name or "").strip()[:100] or "My report", "tenant" if scope == "tenant" else "user",
                                body, is_default, profile_id)
        _commit(conn)
        return pid
    finally:
        conn.close()


def delete_profile(tenant_ref, user, profile_id):
    conn, cur = _cur()
    try:
        tid, _, _ = data.tenant(cur, tenant_ref)
        n = repo.delete_profile(cur, profile_id, tid, user)
        _commit(conn)
        return n
    finally:
        conn.close()


def clean_section_opts(so):
    """Keeps only the known options of each report, with the right types (from engine.SECTION_FIELDS)."""
    out = {}
    for key, given in (so or {}).items():
        if key not in engine.SECTION_FIELDS or not isinstance(given, dict):
            continue
        o = {}
        for n in ("title", "intro"):
            if str(given.get(n) or "").strip():
                o[n] = str(given[n]).strip()[:600]
        for n in ("in_pdf", "in_xlsx"):
            if given.get(n) is False:
                o[n] = False                      # on is the default, only "off" is kept
        for n, _l, kind, _d in engine.SECTION_FIELDS[key]:
            v = given.get(n)
            if v in (None, "", [], {}):
                continue
            try:
                if kind == "int":
                    o[n] = max(0, int(float(v)))
                elif kind == "text":
                    o[n] = str(v)[:300]
                elif kind == "bool":
                    o[n] = bool(v) and str(v).lower() not in ("0", "false")
                elif kind == "month":
                    o[n] = str(pd.Period(str(v)[:7], "M"))
                elif kind in ("month_range", "date_range") and isinstance(v, dict) and v.get("preset") in engine.PRESETS:
                    o[n] = {"preset": v["preset"]}
                elif kind == "month_range":
                    o[n] = {k: str(pd.Period(str(v[k])[:7], "M")) for k in ("from", "to") if v.get(k)}
                elif kind == "date_range":
                    o[n] = {k: pd.Timestamp(v[k]).date().isoformat() for k in ("from", "to") if v.get(k)}
                elif kind == "bands":
                    o[n] = [b[0] for b in engine.lm_bands(v)]
                elif kind == "stores":
                    o[n] = [str(x).strip().upper()[:20] for x in v if str(x).strip()][:50] if isinstance(v, list) else []
            except (ValueError, TypeError, AttributeError):
                continue
            if o.get(n) in ({}, []):
                del o[n]
        if o:
            out[key] = o
    return out


def settings_for(tenant_ref):
    conn, cur = _cur()
    try:
        tid, code, _ = data.tenant(cur, tenant_ref)
        return repo.get_settings(cur, tid, code)
    finally:
        conn.close()


def save_settings(tenant_ref, body, user):
    if body.get("own_supplier_pattern"):
        re.compile(body["own_supplier_pattern"])            # reject a broken pattern now, not at run time
    t = str(body.get("auto_daily_time") or "").strip()
    if t and not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", t):
        raise ValueError("auto_daily_time must be HH:MM")
    conn, cur = _cur()
    try:
        tid, code, _ = data.tenant(cur, tenant_ref)
        s = repo.get_settings(cur, tid, code)
        s.update({k: v for k, v in body.items() if k in repo.BASE})
        repo.save_settings(cur, tid, s, user)
        _commit(conn)
        return s
    finally:
        conn.close()


def get_run(run_id, with_paths=False):
    conn, cur = _cur()
    try:
        return repo.get_run(cur, run_id, with_paths)
    finally:
        conn.close()


# ---------------------------------------------------------------- run
RUN_OPTIONS = ("lowmargin_from", "lowmargin_to", "lowmargin_bands", "lowmargin_min_sale", "section_opts")


def clean_options(options):
    """Only the per-run choices the page sends (low-margin period, bands, minimum sale)."""
    o = {k: v for k, v in (options or {}).items() if k in RUN_OPTIONS and v not in (None, "", [])}
    for k in ("lowmargin_from", "lowmargin_to"):
        if k in o:
            o[k] = pd.Timestamp(o[k]).date().isoformat()
    if "lowmargin_bands" in o:
        o["lowmargin_bands"] = [b[0] for b in engine.lm_bands(o["lowmargin_bands"])]
    if "lowmargin_min_sale" in o:
        o["lowmargin_min_sale"] = float(o["lowmargin_min_sale"])
    if "section_opts" in o:
        o["section_opts"] = clean_section_opts(o["section_opts"])
    return o


def start(tenant_ref, user, wait_for_sync=False, trigger="MANUAL", sections=None, options=None):
    conn, cur = _cur()
    try:
        tid, code, _ = data.tenant(cur, tenant_ref)
        existing = repo.open_run(cur, tid)
        if existing:
            return repo.get_run(cur, existing), False
        if not sections:
            sections = repo.get_settings(cur, tid, code).get("sections")
        run_id = repo.create_run(cur, tid, user, wait_for_sync, trigger, engine.pick_sections(sections), clean_options(options))
        _commit(conn)
        run = repo.get_run(cur, run_id)
    finally:
        conn.close()
    _spawn(run_id)
    return run, True


def _spawn(run_id):
    with _lock:
        if run_id in _active:
            return
        _active.add(run_id)
    threading.Thread(target=_execute, args=(run_id,), name=f"tenant-analysis-{run_id[:8]}", daemon=True).start()


def _wait_for_sync(run, settings, log):
    """Sync only the tables the picked reports read (partial sync, every active store) and wait for it; if that cannot
    be queued, wait for every store's next full sync. Returns the store codes that did not finish in time."""
    try:
        from modules.sync import partial_sync
        tables = partial_sync.tables_for_sections(run.get("sections") or [])
        if tables:
            got = partial_sync.request(run["tenant_id"], tables=tables, reason="tenant analysis")
            ids = [g["execution_id"] for g in got if g.get("execution_id")]
            log(f"partial sync of {', '.join(tables)} queued for {len(ids)} stores")
            fin = {s["execution_id"]: s["status"] for s in partial_sync.wait(ids, 60 * int(settings.get("wait_timeout_minutes") or 180))}
            stale = [g["store_code"] for g in got if fin.get(g.get("execution_id")) != "COMPLETED"]
            log("partial sync finished" + (f"; not finished: {', '.join(stale)}" if stale else " on every store"))
            return stale
    except Exception as ex:          # older sync schema: fall back to waiting for the full sync
        log(f"partial sync not possible ({ex}); waiting for the next full sync")
    requested = run["requested_at"]
    deadline = time.time() + 60 * int(settings.get("wait_timeout_minutes") or 180)
    while True:
        conn, cur = _cur()
        try:
            sync = data.sync_status(cur, run["tenant_id"])
        finally:
            conn.close()
        sync = sync[sync.is_active == 1]
        stale = [r.st for r in sync.itertuples() if r.last_completed is None or r.last_completed < requested]
        if not stale:
            log("every store finished a fresh sync")
            return []
        if time.time() >= deadline:
            log(f"wait timed out; not fresh: {', '.join(stale)}")
            return stale
        time.sleep(60)


def _execute(run_id):
    lines = []

    def log(msg):
        lines.append(f"{dt.datetime.now():%H:%M:%S} {msg}")
        logger.info("tenant-analysis %s: %s", run_id[:8], msg)

    try:
        conn, cur = _cur()
        try:
            run = repo.get_run(cur, run_id)
            tid, code, name = data.tenant(cur, run["tenant_id"])
            settings = repo.get_settings(cur, tid, code)
            settings.update(run.get("options") or {})
        finally:
            conn.close()
        stale = []
        if run["wait_for_sync"]:
            log("waiting for every store to finish a sync")
            stale = _wait_for_sync(run, settings, log)
        result = run_now(tid, settings, log, run_id=run_id, stale=stale, sections=run.get("sections"))
        conn, cur = _cur()
        try:
            repo.update_run(cur, run_id, status="DONE", finished_at=dt.datetime.now(), summary=result["summary"],
                            pdf_path=result["pdf"], xlsx_path=result["xlsx"], log="\n".join(lines))
            _commit(conn)
        finally:
            conn.close()
    except Exception as ex:          # the run log keeps the reason; the API shows it
        log("FAILED: " + "".join(traceback.format_exception_only(type(ex), ex)).strip())
        logger.exception("tenant analysis run %s failed", run_id)
        try:
            conn, cur = _cur()
            repo.update_run(cur, run_id, status="FAILED", finished_at=dt.datetime.now(), error=str(ex)[:2000], log="\n".join(lines))
            _commit(conn)
            conn.close()
        except Exception:
            logger.exception("could not record the failure of run %s", run_id)
    finally:
        with _lock:
            _active.discard(run_id)


def _rg(tenant_id, asof, log, d_from=None, d_to=None):
    """RG Life Sciences sales (summary + products) from the Reports module: the chosen dates, else the last full month."""
    try:
        from modules.reports import rg_sales
        last = pd.Timestamp(asof).to_period("M") - 1
        a, b = last.start_time.date().isoformat(), last.end_time.date().isoformat()
        if d_from is not None:
            a, b = pd.Timestamp(d_from).date().isoformat(), pd.Timestamp(d_to).date().isoformat()
        out = {k: rg_sales.sales_report(tenant_id, a, b, view=k) for k in ("summary", "products")}
        log("RG Life sales read")
        return out
    except Exception as ex:          # tenants without a warehouse / RG supplier
        detail = getattr(ex, "detail", None) or str(ex)
        log(f"RG Life sales not available: {detail}")
        return {"error": str(detail)}


def run_now(tenant_ref, settings=None, log=print, run_id=None, stale=(), out_dir=None, asof=None, conn_factory=None, sections=None,
            options=None):
    """The whole analysis, synchronously. Used by the API thread and by cli.py."""
    conn = (conn_factory or get_connection)()
    cur = conn.cursor()
    try:
        tid, code, name = data.tenant(cur, tenant_ref)
        if settings is None:
            settings = repo.get_settings(cur, tid, code)
        if options:
            settings = {**settings, **clean_options(options)}
        if run_id:
            repo.update_run(cur, run_id, status="RUNNING", started_at=dt.datetime.now())
            _commit(conn)
        asof = asof or dt.date.today()
        sync = data.sync_status(cur, tid)
        sections = engine.pick_sections(sections or settings.get("sections"))
        firsts = [engine.month_span(settings, k, asof)[0] for k in ("month", "margin") if k in sections]
        firsts = [f for f in firsts if f is not None]
        frames = data.load(cur, tid, asof, log, sections=sections,
                           salesman_months=[engine.sopt(settings, "salesman", "month_a"), engine.sopt(settings, "salesman", "month_b")],
                           months_from=min(firsts).start_time.date() if firsts else None)
        if "nil" in sections:
            # day stock of the retail stores (nil since / nil days in the period) + the supplier stock lists
            n_from, _n_to = engine.period(settings, "nil", asof, 31)
            since = min(pd.Timestamp(n_from) - pd.Timedelta(days=60), pd.Timestamp(asof) - pd.Timedelta(days=120)).to_period("M").start_time.date()
            wh = {str(w).upper() for w in settings.get("warehouses") or []}
            retail = [st for st in frames["stores"].st if str(st).upper() not in wh]
            frames["moves"] = data.stock_moves(cur, tid, retail, since, log)
            frames["opening"] = data.stock_open(cur, tid, retail, since, log)
            frames["moves_since"] = since
            frames["portal"] = data.portal_stock(tid, log)
        if "ordercycle" in sections:
            frames["order_lines"] = data.order_cycle(tid, asof, int(engine.sopt(settings, "ordercycle", "gap_days", 2) or 2), log)
            if "portal" not in frames:
                frames["portal"] = data.portal_stock(tid, log)
    finally:
        conn.close()
    res = engine.run_all(frames, settings, asof, log, sections=sections)
    if "lowmargin" in sections:
        a = pd.Timestamp(asof)
        if engine.sopt(settings, "lowmargin", "period"):
            d_from, d_to = engine.period(settings, "lowmargin", a, int(settings.get("lowmargin_days") or 90))
        else:
            d_to = pd.Timestamp(settings.get("lowmargin_to") or a).date()
            d_from = pd.Timestamp(settings.get("lowmargin_from") or (pd.Timestamp(d_to) - pd.Timedelta(days=int(settings.get("lowmargin_days") or 90) - 1))).date()
        if d_from > d_to:
            d_from, d_to = d_to, d_from
        conn = (conn_factory or get_connection)()
        try:
            cur = conn.cursor()
            lm = data.low_margin_lines(cur, tid, d_from, d_to, log)
            res["lowmargin"] = engine.low_margin(res["ctx"], lm, engine.lm_bands(engine.sopt(settings, "lowmargin", "bands")), d_from, d_to,
                                                 float(engine.sopt(settings, "lowmargin", "min_sale", 500)))
            it = res["lowmargin"]["items"]
            pairs = list(it.head(3000)[["st", "pc"]].itertuples(index=False, name=None)) if len(it) else []
            engine.attach_changes(res["lowmargin"], data.change_events(cur, tid, pairs, d_from, d_to, log))
        finally:
            conn.close()
        log(f"low margin items {len(res['lowmargin']['items'])}")
    if "margin" in sections and len(res["margin"]["below"]):
        conn = (conn_factory or get_connection)()
        try:
            pairs = list(res["margin"]["below"].head(200)[["st", "pc"]].itertuples(index=False, name=None))
            det = data.below_cost_detail(conn.cursor(), tid, asof, pairs, log)
        finally:
            conn.close()
        res["below_cost"] = engine.below_cost_causes(res["ctx"], res["margin"]["below"].head(200), det)
    if "rulebook" in sections or "aiqty" in sections:
        conn = (conn_factory or get_connection)()
        try:
            if "rulebook" in sections:
                res["rules"] = data.order_rules(tid, list(frames["stores"].st), log)
                res["rule_example"] = engine.rulebook_example(res["ctx"], res["rules"])
            if "aiqty" in sections:
                res["ai"] = data.ai_order_info(conn.cursor(), tid, log)
        finally:
            conn.close()
    if "rg" in sections:
        rp = engine.sopt(settings, "rg", "period")
        res["rg"] = _rg(tid, asof, log, *(engine.period(settings, "rg", asof, 30) if rp else (None, None)))
    ctx = res["ctx"]
    names = {**{r.st: r.store_name for r in frames["stores"].itertuples()}, **(settings.get("store_names") or {})}
    notes = []
    for c, src, lo, hi in ctx["blocks"]:
        notes.append(f"{names.get(c, c)}: product codes {lo:,}-{hi - 1:,} are a stale copy of {names.get(src, src)}; the report reads {names.get(src, src)} for them.")
    raw = frames["dupes"].set_index("st").n
    uniq = frames["distinct"].set_index("st").n
    for st_, n in raw.items():
        extra = int(n - uniq.get(st_, n))
        if extra > 0.01 * n:
            notes.append(f"{names.get(st_, st_)}: {extra:,} of {int(n):,} sale lines of the last 90 days are duplicates in the "
                         "head-office copy (same bill line sent twice) and were counted once.")
    if ctx["wh"]:
        notes.append("Warehouses: " + ", ".join(names.get(w, w) for w in ctx["wh"]) + ".")
    if settings.get("own_supplier_pattern"):
        own = sorted(set(res["rate"][res["rate"].own].sname))[:8]
        if own:
            notes.append("Own-group supply: " + ", ".join(own) + " and transfers in (TI).")
    if stale:
        notes.append("Not freshly synced when the run started: " + ", ".join(names.get(s, s) for s in stale) + ".")
    if res["margin"]["no_amount"]:
        notes.append("No sale amounts synced for " + ", ".join(names.get(s, s) for s in res["margin"]["no_amount"]) + " (no margin figures).")
    meta = dict(tenant_name=name, tenant_code=code, asof=asof, names=names, notes=notes, readme=README,
                rate_days=settings.get("rate_days", 90), sync=sync[sync.is_active == 1])
    folder = Path(out_dir) if out_dir else OUT_DIR / re.sub(r"[^A-Za-z0-9_-]", "_", code) / (run_id or dt.datetime.now().strftime("%Y%m%d-%H%M%S"))
    folder.mkdir(parents=True, exist_ok=True)
    base = f"{code} Tenant Analysis {asof:%d-%m-%Y}"
    pdf = render_pdf.build(res, meta, str(folder / f"{base}.pdf"))
    log("PDF written")
    xlsx = render_xlsx.build(res, meta, str(folder / f"{base}.xlsx"))
    log("Excel written")
    s = res["summary"].sum(numeric_only=True)
    summary = {
        "asof": str(asof), "stores": len(res["summary"]), "warehouses": ctx["wh"], "stock_value": int(round(s.stock_value)),
        "nonmoving": int(round(s.nonmoving)), "dead": int(round(s.dead)), "expired": int(round(s.expired)), "nil_items": int(len(res["nil"])),
        "nil_move": int((res["nil"].source == engine.MOVE).sum()), "above_best": int(round(s.above_best)), "purchases": int(round(s.purchases)),
        "sales90": int(round(s.sales90)), "gp_pct": round(float(s.gp90 / s.sales90 * 100), 2) if s.sales90 else None, "notes": notes,
        "per_store": json.loads(res["summary"].round(2).to_json(orient="records")), "sections": sections,
    }
    return {"pdf": pdf, "xlsx": xlsx, "summary": summary, "result": res}


# ---------------------------------------------------------------- startup + daily auto-run
def start_background_loop():
    global _loop_started
    with _lock:
        if _loop_started:
            return
        _loop_started = True
    threading.Thread(target=_loop, name="tenant-analysis", daemon=True).start()


def _loop():
    try:
        conn, cur = _cur()
        try:
            pending = repo.recover(cur)
            _commit(conn)
        finally:
            conn.close()
        for run_id in pending:
            _spawn(run_id)
    except Exception:
        logger.exception("tenant analysis recovery failed")
    while True:
        try:
            _auto_tick()
        except Exception:
            logger.exception("tenant analysis auto-run check failed")
        time.sleep(60)


def _auto_tick():
    now = dt.datetime.now().strftime("%H:%M")
    conn, cur = _cur()
    try:
        due = []
        for tid, s in repo.all_settings(cur).items():
            t = str(s.get("auto_daily_time") or "")
            if t and now >= t and not repo.auto_run_today(cur, tid) and not repo.open_run(cur, tid):
                due.append(tid)
    finally:
        conn.close()
    for tid in due:
        start(tid, "auto", wait_for_sync=True, trigger="AUTO")
