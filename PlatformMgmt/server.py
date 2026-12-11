#!/usr/bin/env python3
"""Virtualisierungs-Toolbox (Web) - vCenter, SCVMM und Hyper-V in einer Oberflaeche
(Kapazitaet, Deployment, VM-Anpassung, Rollen, Affinitaet, NetBox-Netzwerke, Node Setup).

Start (Demo):                python server.py --demo
Start (produktiv, HTTPS):    python server.py --connections connections.txt --cert server.crt --key server.key --port 8443

Jeder Admin meldet sich im Browser mit seinem AD-Konto an; der Server verbindet sich damit zu allen Eintraegen der Liste
(vCenter per pyvmomi, SCVMM/Hyper-V per Remote-PowerShell). Das Kennwort wird nicht gespeichert. Siehe README.md.
"""
from __future__ import annotations

import argparse
import json
import logging
import mimetypes
import os
import secrets
import re
import ssl
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import core
from demo import DEMO_CONNECTIONS, AuthError, ConnError, DemoBackend

APP_VERSION = "2.4.0"
HERE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(HERE, "static")
HELP = os.path.join(HERE, "help")
LANGS = ("de", "en", "fr", "pt")
HELP_DOCS = ("main", "cap", "deploy", "resize", "roles", "affinity", "netbox", "nodesetup", "updates", "hostupdate", "readme", "legal", "security", "changelog")

log = logging.getLogger("toolbox")


def load_json(path: str | None, default_name: str) -> dict:
    path = path or os.path.join(HERE, default_name)
    with open(path, encoding="utf-8-sig") as f:
        return json.load(f)


def load_menu(path: str | None) -> dict:
    path = path or os.path.join(HERE, "menu.json")
    if not os.path.isfile(path):
        return {"show_placeholders": False, "tree": [{"id": k, "page": k} for k in PAGE_KEYS]}
    with open(path, encoding="utf-8-sig") as f:
        return json.load(f)


PAGE_KEYS = ("cap", "resize", "deploy", "roles", "aff", "nb", "ns", "upd", "hu")
PAGE_OF_PATH = (("/api/capacity", "cap"), ("/api/ratio", "cap"), ("/api/vms", "resize"), ("/api/vm/", "resize"), ("/api/deploy/", "deploy"),
                ("/api/roles", "roles"), ("/api/ad/", "roles"), ("/api/aff/", "aff"), ("/api/nb/", "nb"), ("/api/nodesetup", "ns"),
                ("/api/updates/", "upd"), ("/api/hostupdate", "hu"))


def page_of(path: str) -> str | None:
    return next((pg for pre, pg in PAGE_OF_PATH if path.startswith(pre)), None)


def kind_of(conn) -> str:
    return getattr(conn, "kind", "vcenter")


def clamp_reserve(v) -> float:
    try:
        return min(256.0, max(0.0, float(v)))
    except (TypeError, ValueError):
        return 0.0


# ---------------------------------------------------------------- Sitzungen
class Session:
    def __init__(self, user: str, conns: dict, status: list[dict]):
        self.user = user
        self.conns = conns            # vCenter-Name -> Verbindung
        self.status = status          # fuer die Anzeige
        self.created = self.last = time.time()
        self.cache: dict = {}
        self.groups: list[str] = []
        self.caps: set[str] = set()
        self.menu: list[dict] = []
        self.pages: set[str] = set()
        self.lock = threading.Lock()  # eine Abfrage je Sitzung gleichzeitig (pyvmomi-Verbindungen sind nicht reentrant)

    def close(self) -> None:
        for c in self.conns.values():
            try:
                c.close()
            except Exception:  # noqa: BLE001
                pass
        self.conns.clear()


class App:
    def __init__(self, args, entries: list[dict], backend, netbox=None, upd=None):
        self.args = args
        self.upd = upd or {}          # Update-Quellen: nvd, ome, esxi_builds, fw_cves, ome_map
        self.entries = entries
        self.vcenters = [e["name"] for e in entries]       # Name (vCenter, SCVMM oder Hyper-V)
        self.backend = backend
        self.netbox = netbox
        self.matrix = core.Matrix()
        self.roledefs = core.RoleDefs()
        self.menu = load_menu(args.menu)
        self.rights = load_json(args.rights, "rights.json")
        self.ratios = core.RatioStore(os.path.join(args.data, "ClusterRatios.json"))
        self.sessions: dict[str, Session] = {}
        self.sess_lock = threading.Lock()
        self.fails: dict[str, list[float]] = {}
        self.fail_lock = threading.Lock()
        self.https = bool(args.cert)
        self.jobs: dict[str, dict] = {}
        self.hu_cfg = load_json(getattr(args, "hostupdate_config", None), "hostupdate.json") if getattr(args, "hostupdate_config", None) else {}
        self.poll = 0.05 if isinstance(backend, DemoBackend) else 3.0

    # ---- Update-Uebersicht
    def update_scan(self, s: "Session", include_vms: bool, job: dict) -> None:
        """Sammelt fehlende Updates ueber alle Verbindungen der Sitzung, ergaenzt Dell-OME-Firmware und NVD-Scores. Nur lesend."""
        import updates as U
        t0 = time.time()
        log_ = job["lines"].append
        items: list[dict] = []
        errors: list[dict] = []
        failed: list[str] = []
        skipped = 0
        hostmap: dict[str, dict] = {}
        try:
            def one(nc):
                n, c = nc
                k = kind_of(c)
                if k == "vcenter":
                    if not hasattr(c, "esxi_hosts"):
                        return n, k, None, "no_esxi"
                    with s.lock:
                        hosts = c.esxi_hosts()
                    return n, k, {"hosts": hosts}, ""
                try:
                    return n, k, c.update_scan(include_vms, self.args.updates_max_vms), ""
                except Exception as e:  # noqa: BLE001
                    return n, k, None, str(e)

            with ThreadPoolExecutor(max_workers=max(1, min(6, len(s.conns)))) as ex:
                results = list(ex.map(one, list(s.conns.items())))
            builds = self.upd.get("esxi_builds") or {}
            for n, k, r, err in results:
                if err and err != "no_esxi":
                    errors.append({"vcenter": n, "error": err})
                    log_(f"{n}: {err}")
                    continue
                if not r:
                    continue
                if k == "vcenter":
                    hs = [dict(h, name=h["name"].split(".")[0].lower()) for h in r["hosts"]]
                    for h in hs:
                        hostmap[h["name"]] = {"system": h["name"], "platform": n, "cluster": h.get("cluster", "")}
                    items += U.esxi_items(hs, builds, n)
                    log_(f"{n}: {len(hs)} ESXi-Hosts")
                else:
                    for h in r["hosts"]:
                        hostmap[h["system"]] = {"system": h["system"], "platform": n, "cluster": h["cluster"]}
                    items += r["items"]
                    failed += [f"{n}: {x}" for x in r["failed"]]
                    skipped += int(r.get("skipped", 0))
                    log_(f"{n}: {len(r['hosts'])} Hosts, {len(r['items'])} Eintraege")
            # Dell OME (Firmware, ggf. Treiber)
            ome = self.upd.get("ome")
            ome_state, unmatched = "not_configured", []
            if ome and ome.configured:
                try:
                    log_("Dell OME ...")
                    for k, v in (self.upd.get("ome_map") or {}).items():          # abweichende OME-Namen / Service-Tags
                        t = hostmap.get(str(v).split(".")[0].lower())
                        if t:
                            hostmap[str(k).split(".")[0].lower()] = t
                    om, unmatched = U.ome_items(ome.compliance(), hostmap, self.upd.get("fw_cves"))
                    items += om
                    ome_state = "ok"
                    log_(f"Dell OME: {len(om)} Eintraege, {len(unmatched)} Geraete ohne Zuordnung")
                except U.UpdateError as e:
                    ome_state = "error"
                    errors.append({"vcenter": "Dell OME", "error": str(e)})
                    log_(f"Dell OME: {e}")
            seen: set = set()
            uniq = []
            for it in items:
                k = (it["category"], it["system"].lower(), it["id"] or it["title"])
                if k not in seen:
                    seen.add(k)
                    uniq.append(it)
            items = uniq
            # NVD
            cves = sorted({c for it in items for c in it["cves"]})
            nvd = self.upd.get("nvd")
            nvd_err = ""
            scores: dict = {}
            if cves and nvd:
                log_(f"NVD: {len(cves)} CVEs ...")
                last = [0.0]

                def prog(i, n_):
                    if time.time() - last[0] > 2 or i == n_:
                        last[0] = time.time()
                        log_(f"NVD {i}/{n_}")
                scores, nvd_err = nvd.scores(cves, prog)
                if nvd_err:
                    log_(f"NVD: {nvd_err}")
            U.enrich(items, scores)
            items.sort(key=lambda i: (-(i["score"] if i["score"] is not None else -1), -U.SEV_ORDER.get(i["sev"], 0), i["system"]))
            job["result"] = {"ts": time.time(), "items": items, "summary": U.summarize(items), "errors": errors, "failed": sorted(set(failed)),
                             "skipped": skipped, "ome": ome_state, "ome_unmatched": unmatched, "nvd_error": nvd_err,
                             "nvd": bool(nvd), "cve_total": len(cves), "cve_scored": sum(1 for v in scores.values() if v is not None),
                             "include_vms": include_vms, "seconds": round(time.time() - t0, 1)}
            s.cache["upd_last"] = job["result"]
            job["state"] = "done"
            log.info("UPDATES scan ok user=%s items=%d errors=%d", s.user, len(items), len(errors))
        except Exception as e:  # noqa: BLE001
            job["state"], job["error"] = "failed", str(e)
            log.warning("UPDATES scan failed user=%s: %s", s.user, e)

    # ---- Anmeldung
    def blocked(self, ip: str) -> bool:
        now = time.time()
        with self.fail_lock:
            self.fails[ip] = [t for t in self.fails.get(ip, []) if now - t < 600]
            return len(self.fails[ip]) >= 5

    def note_fail(self, ip: str) -> None:
        with self.fail_lock:
            self.fails.setdefault(ip, []).append(time.time())

    def login(self, user: str, pwd: str, ip: str) -> tuple[str | None, dict]:
        """Rueckgabe (token, info). Der erste Eintrag (vCenter zuerst) entscheidet ueber Benutzername/Kennwort - bei falschem
        Kennwort wird NICHT bei allen Servern probiert (schuetzt vor AD-Kontosperrung)."""
        conns: dict = {}
        status: dict[str, dict] = {e["name"]: {"name": e["name"], "type": e["type"], "status": "failed", "error": ""} for e in self.entries}
        rest = sorted(self.entries, key=lambda e: e["type"] != "vcenter")
        while rest and not conns:
            e = rest.pop(0)
            try:
                conns[e["name"]] = self.backend.login(e, user, pwd)
            except AuthError:
                self.note_fail(ip)
                log.warning("Login fehlgeschlagen (Kennwort/Benutzer) user=%s ip=%s server=%s", user, ip, e["name"])
                return None, {"error": "invalid_login"}
            except ConnError as ex:
                status[e["name"]]["error"] = str(ex)
        if not conns:
            return None, {"error": "no_vcenter", "status": list(status.values())}

        def one(e: dict):
            try:
                return e["name"], self.backend.login(e, user, pwd), ""
            except AuthError as ex:
                return e["name"], None, f"auth: {ex}"
            except ConnError as ex:
                return e["name"], None, str(ex)

        if rest:
            with ThreadPoolExecutor(max_workers=min(8, len(rest))) as ex:
                for n, c, err in ex.map(one, rest):
                    if c:
                        conns[n] = c
                    else:
                        status[n]["error"] = err
        for n, c in conns.items():
            info = c.info()
            status[n].update(status="connected", version=info["version"], build=info["build"], error="",
                             affinity=bool(getattr(c, "can_affinity", False)), netbox=bool(getattr(c, "can_netbox", False)))
        token = secrets.token_urlsafe(32)
        sess = Session(user, conns, [status[e["name"]] for e in self.entries])
        sess.groups = self.resolve_groups(conns, user)
        for n, c in conns.items():
            try:
                c.caps = set(c.capabilities(user, sess.groups, self.rights)) if hasattr(c, "capabilities") else {"view"}
            except Exception as e:  # noqa: BLE001
                log.warning("Rechte auf %s nicht ermittelbar (user=%s): %s", n, user, e)
                c.caps = {"view"}
            status[n]["caps"] = sorted(c.caps)
            sess.caps |= c.caps
        log.info("Rechte user=%s: %s", user, {n: sorted(c.caps) for n, c in conns.items()})
        sess.menu, sess.pages = core.menu_filter(self.menu, sess.groups, sess.caps)
        with self.sess_lock:
            self.sessions[token] = sess
        log.info("Login ok user=%s ip=%s verbunden=%d/%d", user, ip, len(conns), len(self.entries))
        return token, {}

    def resolve_groups(self, conns: dict, user: str) -> list[str]:
        """AD-Gruppen des Benutzers (nur noetig, wenn der Menuebaum Gruppen verlangt). Ohne Ergebnis: leere Liste = nur offene Knoten."""
        for n, c in conns.items():
            if hasattr(c, "user_groups"):
                try:
                    g = c.user_groups(user)
                    log.info("Gruppen user=%s via=%s: %d", user, n, len(g))
                    return g
                except Exception as e:  # noqa: BLE001
                    log.warning("Gruppen von %s ueber %s nicht ermittelbar: %s", user, n, e)
        log.warning("Gruppen von %s nicht ermittelbar (kein SCVMM/Hyper-V-Zugang) - nur Menuepunkte ohne Gruppenbeschraenkung.", user)
        return []

    def get(self, token: str | None) -> Session | None:
        if not token:
            return None
        with self.sess_lock:
            s = self.sessions.get(token)
            if s and time.time() - s.last > self.args.session_timeout * 60:
                self.sessions.pop(token, None)
                threading.Thread(target=s.close, daemon=True).start()
                return None
            if s:
                s.last = time.time()
            return s

    def logout(self, token: str | None) -> None:
        with self.sess_lock:
            s = self.sessions.pop(token, None) if token else None
        if s:
            log.info("Logout user=%s", s.user)
            s.close()

    def reaper(self) -> None:
        while True:
            time.sleep(60)
            now = time.time()
            with self.sess_lock:
                dead = [t for t, s in self.sessions.items() if now - s.last > self.args.session_timeout * 60]
                victims = [self.sessions.pop(t) for t in dead]
            for s in victims:
                log.info("Sitzung abgelaufen user=%s", s.user)
                s.close()

    # ---- Daten
    def capacity_raw(self, s: Session, refresh: bool) -> tuple[list[dict], list[dict], float]:
        c = s.cache.get("cap")
        if c and not refresh and time.time() - c[0] < self.args.cache_seconds:
            return c[1], c[2], c[0]
        with s.lock:
            raws: list[dict] = []
            errors: list[dict] = []

            def one(item):
                n, conn = item
                try:
                    rr = conn.read_capacity()
                    for r in rr:
                        r.setdefault("type", kind_of(conn))
                    return n, rr, None
                except Exception as e:  # noqa: BLE001
                    return n, [], str(e)

            with ThreadPoolExecutor(max_workers=max(1, min(8, len(s.conns)))) as ex:
                for n, r, err in ex.map(one, list(s.conns.items())):
                    raws += r
                    if err:
                        errors.append({"vcenter": n, "error": err})
            ts = time.time()
            s.cache["cap"] = (ts, raws, errors)
            return raws, errors, ts


# ---------------------------------------------------------------- HTTP
class Handler(BaseHTTPRequestHandler):
    server_version = "ToolboxWeb"
    sys_version = ""
    app: App

    def log_message(self, fmt, *a):  # noqa: D401
        log.debug("%s - %s", self.address_string(), fmt % a)

    # ---- Helfer
    def _token(self) -> str | None:
        for part in (self.headers.get("Cookie") or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == "tb_session":
                return v
        return None

    def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
        if self.app.https:
            self.send_header("Strict-Transport-Security", "max-age=31536000")
        if ctype.startswith("application/json"):
            self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code: int = 200, extra: dict | None = None) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8", extra)

    def _err(self, code: int, key: str, **kw) -> None:
        self._json({"error": key, **kw}, code)

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n > 65536:
            raise ValueError("body too large")
        raw = self.rfile.read(n) if n else b"{}"
        data = json.loads(raw.decode("utf-8") or "{}")
        if not isinstance(data, dict):
            raise ValueError("json object expected")
        return data

    def _session(self) -> Session | None:
        s = self.app.get(self._token())
        if not s:
            self._err(401, "not_logged_in")
        return s

    def _page_ok(self, s: Session, p: str) -> bool:
        pg = page_of(p)
        if pg and pg not in s.pages:
            log.warning("Zugriff verweigert user=%s path=%s (kein Menuepunkt mit Berechtigung)", s.user, p)
            self._err(403, "forbidden_page")
            return False
        return True

    def _cap(self, conn, cap: str) -> bool:
        """Schreibende Aktion nur mit dem passenden Plattform-Recht auf DIESEM Server."""
        if cap in getattr(conn, "caps", {"view"}):
            return True
        self._err(403, "no_platform_right", cap=cap, server=getattr(conn, "name", ""))
        return False

    def _ip(self) -> str:
        return self.client_address[0]

    # ---- GET
    def do_GET(self):  # noqa: N802
        url = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        p = url.path
        try:
            if p.startswith("/api/"):
                return self._api_get(p, q)
            return self._static(p)
        except Exception as e:  # noqa: BLE001
            log.exception("GET %s", p)
            self._err(500, "server_error", message=str(e))

    def _static(self, p: str) -> None:
        if p in ("", "/"):
            p = "/index.html"
        rel = os.path.normpath(p.lstrip("/"))
        full = os.path.abspath(os.path.join(STATIC, rel))
        if not full.startswith(STATIC + os.sep) or not os.path.isfile(full):
            return self._send(404, b"not found", "text/plain; charset=utf-8")
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype += "; charset=utf-8"
        with open(full, "rb") as f:
            body = f.read()
        if full.endswith("index.html"):
            body = body.replace(b"__V__", APP_VERSION.encode())
        self._send(200, body, ctype, {"Cache-Control": "no-store"})

    def _api_get(self, p: str, q: dict) -> None:
        app = self.app
        if p == "/api/health":
            return self._json({"ok": True, "version": APP_VERSION})
        if p == "/api/meta":     # vor dem Login: Version/Demo-Hinweis/Login-Hinweis
            return self._json({"version": APP_VERSION, "demo": isinstance(app.backend, DemoBackend),
                               "vcenters": len(app.vcenters), "timeout_min": app.args.session_timeout,
                               "write": not app.args.read_only,
                               "types": sorted({e["type"] for e in app.entries})})
        if p == "/api/help":
            doc, lang = q.get("doc", "main"), q.get("lang", "en")
            if doc not in HELP_DOCS:
                return self._err(404, "no_such_doc")
            for lg in (lang if lang in LANGS else "en", "en"):
                f = os.path.join(HELP, lg, f"{doc}.txt")
                if os.path.isfile(f):
                    with open(f, encoding="utf-8") as fh:
                        return self._json({"doc": doc, "lang": lg, "text": fh.read()})
            return self._err(404, "no_such_doc")

        s = self._session()
        if not s:
            return
        if not self._page_ok(s, p):
            return
        if p == "/api/session":
            return self._json({"user": s.user, "vcenters": s.status, "tshirts": core.TSHIRTS,
                               "demo": isinstance(app.backend, DemoBackend), "timeout_min": app.args.session_timeout,
                               "write": not app.args.read_only, "matrix_roles": app.matrix.roles, "menu": s.menu, "groups": s.groups, "caps": sorted(s.caps),
                               "netbox": bool(app.netbox and app.netbox.configured), "reserve": app.args.reserve,
                               "tpl_folder": app.args.tpl_folder, "ns_source": app.args.ns_source,
                               "ns_features": app.args.ns_features, "uplinks": app.args.uplinks,
                               "role_defs": [re.sub(r"\s", "", r["name"]) for r in app.roledefs.roles]})
        if p == "/api/capacity":
            ht, off = q.get("ht") == "1", q.get("off", "1") == "1"
            oc = min(5.0, max(0.1, float(q.get("oc", "1"))))
            cpu, ram, count = int(q.get("cpu", "4")), float(q.get("ram", "16")), max(1, int(q.get("count", "1")))
            reserve = clamp_reserve(q.get("reserve", app.args.reserve))
            raws, errors, ts = app.capacity_raw(s, q.get("refresh") == "1")
            wl = q.get("wl", "other")
            wl = wl if wl in core.WORKLOADS else "other"
            rows = core.cap_rows(raws, app.ratios.load(), ht, off, oc, cpu, ram, count, wl, reserve)
            sh = core.size_hint(cpu, ram)
            reco = core.recommend(rows) if wl != "other" else []
            return self._json({"rows": rows, "errors": errors, "ts": ts, "size": sh, "wl": wl, "recommend": reco})
        if p == "/api/vms":
            qq = (q.get("q") or "").strip()
            if len(qq) < 2:
                return self._err(400, "query_too_short")
            vms, errors = [], []

            def one(item):
                n, conn = item
                try:
                    vv = conn.list_vms(qq, 50)
                    for v in vv:
                        v.setdefault("type", kind_of(conn))
                    return vv, None, n
                except Exception as e:  # noqa: BLE001
                    return [], str(e), n

            with s.lock, ThreadPoolExecutor(max_workers=max(1, min(8, len(s.conns)))) as ex:
                for r, err, n in ex.map(one, list(s.conns.items())):
                    vms += r
                    if err:
                        errors.append({"vcenter": n, "error": err})
            for v in vms:
                v["os_kind"] = core.os_kind(v, app.rights)
            want = {"desktop": "client", "server": "server"}.get(q.get("scope", ""))
            if want:
                vms = [v for v in vms if v["os_kind"] == want]
            vms.sort(key=lambda v: (v["name"].lower(), v["vc"]))
            return self._json({"vms": vms, "errors": errors})
        if p == "/api/roles":
            cond = q.get("cond") == "1"
            c = s.cache.get("roles")
            if not c or q.get("refresh") == "1" or c[0] != cond or time.time() - c[1] > app.args.cache_seconds:
                rows, details, errors = [], {}, []
                with s.lock:
                    for n, conn in s.conns.items():
                        try:
                            k = kind_of(conn)
                            if k == "scvmm":
                                r, d = core.scvmm_role_rows(n, conn.roles(), app.roledefs)
                            elif k == "hv":
                                r, d = core.hv_role_rows(n, conn.roles())
                            else:
                                r, d = core.role_rows(n, conn.roles(), app.matrix, cond)
                                for x in r:                       # vCenter-Zeilen: "type" = Matrix/System/Other -> "kind"
                                    x["kind"], x["type"] = x.get("type", ""), "vcenter"
                            rows += r
                            details.update(d)
                        except Exception as e:  # noqa: BLE001
                            errors.append({"vcenter": n, "error": str(e)})
                c = (cond, time.time(), rows, details, errors)
                s.cache["roles"] = c
            return self._json({"rows": c[2], "errors": c[4], "ts": c[1]})
        if p == "/api/roles/detail":
            c = s.cache.get("roles")
            d = c[3].get(f"{q.get('vc', '')}|{q.get('role', '')}") if c else None
            return self._json({k: v for k, v in d.items() if not k.startswith("_")}) if d else self._err(404, "no_such_role")
        if p == "/api/jobs":
            job = app.jobs.get(q.get("id", ""))
            if not job or job["user"] != s.user:
                return self._err(404, "no_such_job")
            frm = max(0, int(q.get("from", "0") or 0))
            return self._json({"state": job["state"], "steps": job["steps"], "error": job["error"], "vm": job["vm"],
                               "lines": job.get("lines", [])[frm:], "next": len(job.get("lines", [])), "failed": job.get("failed", 0)})
        if p == "/api/deploy/overview":
            out, errors = [], []
            with s.lock:
                for n, conn in s.conns.items():
                    try:
                        o = conn.deploy_overview()
                        out.append({"vc": n, "type": kind_of(conn), "clusters": o["clusters"], "specs": o["specs"]})
                    except Exception as e:  # noqa: BLE001
                        errors.append({"vcenter": n, "error": str(e)})
            return self._json({"vcenters": out, "errors": errors})
        if p == "/api/deploy/options":
            conn = s.conns.get(q.get("vc", ""))
            if not conn:
                return self._err(404, "no_such_vcenter")
            with s.lock:
                if kind_of(conn) == "vcenter":
                    return self._json(conn.deploy_options(q.get("cluster", "")))
                return self._json(conn.deploy_options(q.get("cluster", ""), (q.get("tpl_folder") or "").strip() or None))
        if p == "/api/ad/domains":
            conn = s.conns.get(q.get("vc", "")) or next(iter(s.conns.values()), None)
            if not conn:
                return self._err(404, "no_such_vcenter")
            with s.lock:
                return self._json({"domains": conn.domains(), "vc": next(n for n, c in s.conns.items() if c is conn)})
        if p == "/api/ad/groups":
            conn = s.conns.get(q.get("vc", "")) or next(iter(s.conns.values()), None)
            qq = (q.get("q") or "").strip()
            if not conn:
                return self._err(404, "no_such_vcenter")
            if len(qq) < 2:
                return self._err(400, "query_too_short")
            with s.lock:
                return self._json({"groups": conn.search_groups(q.get("domain", ""), qq)})
        if p == "/api/aff/clusters":
            out, errors = [], []
            with s.lock:
                for n, conn in s.conns.items():
                    if getattr(conn, "can_affinity", False):
                        try:
                            out.append({"vc": n, "clusters": conn.aff_clusters()})
                        except Exception as e:  # noqa: BLE001
                            errors.append({"vcenter": n, "error": str(e)})
            return self._json({"vcenters": out, "errors": errors})
        if p == "/api/aff/state":
            conn = s.conns.get(q.get("vc", ""))
            if not conn or not getattr(conn, "can_affinity", False):
                return self._err(404, "no_such_vcenter")
            with s.lock:
                return self._json(conn.aff_state(q.get("cluster", "")))
        if p == "/api/hostupdate/clusters":
            out = []
            for n, c in s.conns.items():
                if hasattr(c, "hu_clusters") and "hostupdate" in getattr(c, "caps", set()):
                    try:
                        with s.lock:
                            cls = c.hu_clusters()
                    except Exception as e:  # noqa: BLE001
                        log.warning("hostupdate clusters %s: %s", n, e)
                        continue
                    out += [{"vc": n, "type": kind_of(c), "cluster": x["cluster"], "nodes": x["nodes"]} for x in cls]
            return self._json({"clusters": out, "defaults": {"wait_min": app.hu_cfg.get("wait_min", 10)}})
        if p == "/api/updates/status":
            u = app.upd
            run = app.jobs.get(s.cache.get("upd_job", ""))
            return self._json({"ome": bool(u.get("ome") and u["ome"].configured), "nvd": bool(u.get("nvd")), "nvd_key": bool(getattr(u.get("nvd"), "api_key", "")),
                               "esxi_builds": bool(u.get("esxi_builds")), "last": s.cache.get("upd_last"),
                               "running": run["state"] == "running" if run else False, "job": s.cache.get("upd_job") if run and run["state"] == "running" else ""})
        if p == "/api/updates/result":
            job = app.jobs.get(q.get("id", ""))
            if not job or job["user"] != s.user or "result" not in job:
                return self._err(404, "no_such_job")
            return self._json(job["result"] or {})
        if p == "/api/nb/status":
            return self._json({"configured": bool(app.netbox and app.netbox.configured),
                               "url": app.netbox.base if app.netbox else "", "tenants": app.netbox.tenant_map if app.netbox else {}})
        self._err(404, "no_such_endpoint")

    # ---- POST
    def do_POST(self):  # noqa: N802
        p = urlparse(self.path).path
        try:
            if self.headers.get("X-Requested-With") != "toolbox":     # einfacher CSRF-Schutz (zusaetzlich SameSite=Strict)
                return self._err(403, "csrf")
            data = self._body()
            return self._api_post(p, data)
        except (ValueError, KeyError, TypeError) as e:
            self._err(400, "bad_request", message=str(e))
        except Exception as e:  # noqa: BLE001
            log.exception("POST %s", p)
            self._err(500, "server_error", message=str(e))

    def _api_post(self, p: str, d: dict) -> None:
        app = self.app
        if p == "/api/login":
            ip = self._ip()
            if app.blocked(ip):
                return self._err(429, "too_many_attempts")
            user, pwd = str(d.get("username", "")).strip(), str(d.get("password", ""))
            if not user or not pwd:
                return self._err(400, "missing_credentials")
            token, info = app.login(user, pwd, ip)
            if not token:
                return self._json(info, 401 if info.get("error") == "invalid_login" else 502)
            cookie = f"tb_session={token}; HttpOnly; SameSite=Strict; Path=/" + ("; Secure" if app.https else "")
            return self._json({"ok": True}, 200, {"Set-Cookie": cookie})
        if p == "/api/logout":
            app.logout(self._token())
            return self._json({"ok": True}, 200, {"Set-Cookie": "tb_session=; Max-Age=0; HttpOnly; SameSite=Strict; Path=/"})

        s = self._session()
        if not s:
            return
        if not self._page_ok(s, p):
            return
        if p == "/api/ratio":
            vc, cl = str(d["vc"]), str(d["cluster"])
            ratio = d.get("ratio")
            if ratio is not None:
                try:
                    f = float(ratio)
                except (TypeError, ValueError):
                    return self._err(400, "bad_ratio")
                if f != int(f) or not (1 <= f <= 50):
                    return self._err(400, "bad_ratio")
                ratio = int(f)
            app.ratios.set(vc, cl, ratio)
            log.info("Ratio user=%s %s|%s -> %s", s.user, vc, cl, ratio)
            return self._json({"ok": True})
        if p == "/api/vm/check":
            vc, vm_id = str(d["vc"]), str(d["vm_id"])
            conn = s.conns.get(vc)
            if not conn:
                return self._err(404, "no_such_vcenter")
            new_cpu, new_ram = int(d["cpu"]), int(d["ram"])
            if not (1 <= new_cpu <= 1024 and 1 <= new_ram <= 65536):
                return self._err(400, "bad_size")
            oc = min(5.0, max(0.1, float(d.get("oc", 1))))
            reserve = clamp_reserve(d.get("reserve", app.args.reserve))
            with s.lock:
                vm = conn.get_vm(vm_id)
                if not vm:
                    return self._err(404, "no_such_vm")
                if not vm.get("cluster"):
                    return self._err(422, "no_cluster", vm=vm["name"])
                raw = next((r for r in conn.read_capacity() if r["cluster"] == vm["cluster"]), None)
            if not raw:
                return self._err(404, "no_such_cluster")
            raw.setdefault("type", kind_of(conn))
            vm.setdefault("type", kind_of(conn))
            rule = core.cap_rule(vc, raw["cluster"], app.ratios.load())
            res = core.resize_check(raw, rule, vm, new_cpu, new_ram, bool(d.get("ht")), bool(d.get("off", True)), oc, reserve)
            res["vm"] = vm
            res["offline_only"] = kind_of(conn) == "hv"
            res["size"] = core.size_hint(new_cpu, float(new_ram))
            return self._json(res)
        if p == "/api/aff/check":
            conn = s.conns.get(str(d["vc"]))
            if not conn or not getattr(conn, "can_affinity", False):
                return self._err(404, "no_such_vcenter")
            with s.lock:
                st = conn.aff_state(str(d["cluster"]))
            names = [v["name"] for v in st["vms"] if v["id"] in {str(x) for x in d.get("vm_ids", [])}]
            conf = core.affinity_conflicts(st["rules"], names, d.get("mode") == "together")
            return self._json({"conflicts": conf, "vms": names, "cluster_mode": st["cluster_mode"]})
        if p.startswith("/api/hostupdate"):
            return self._api_hostupdate(p, d, s)
        if p == "/api/updates/scan":                      # lesend: keine Change-Nummer, auch mit --read-only erlaubt
            old = app.jobs.get(s.cache.get("upd_job", ""))
            if old and old["state"] == "running":
                return self._json({"ok": True, "job": s.cache["upd_job"], "running": True})
            jid = secrets.token_urlsafe(12)
            job = {"user": s.user, "state": "running", "steps": [], "error": "", "vm": "updates", "lines": [], "failed": 0, "result": None}
            app.jobs[jid] = job
            s.cache["upd_job"] = jid
            log.info("UPDATES scan start user=%s vms=%s", s.user, bool(d.get("include_vms")))
            threading.Thread(target=app.update_scan, args=(s, bool(d.get("include_vms")), job), daemon=True).start()
            return self._json({"ok": True, "job": jid})
        if p in ("/api/nb/test", "/api/nb/load", "/api/nb/check"):
            return self._api_nb(p, d, s)
        if p.startswith(("/api/roles/", "/api/deploy/", "/api/vm/resize", "/api/aff/", "/api/nb/", "/api/nodesetup")):
            if app.args.read_only:
                return self._err(403, "read_only")
            return self._api_write(p, d, s)
        self._err(404, "no_such_endpoint")

    # ---- Schreibende Endpunkte (Rollen, Deployment)
    def _resize_job(self, s: Session, conn, vm: dict, cpu: int, ram: int, change: str, job: dict) -> None:
        """VM herunterfahren (Gast-Shutdown), anpassen, wieder starten. Laeuft im Hintergrund; Stand per /api/jobs."""
        app = self.app

        def step(code: str, **a) -> None:
            job["steps"].append({"code": code, "args": a, "ts": time.time()})

        vid = vm["id"]
        try:
            step("shutdown_start")
            with s.lock:
                conn.shutdown_guest(vid)
            t0, last = time.time(), time.time()
            while True:
                with s.lock:
                    st = conn.power_state(vid)
                if st == "poweredOff":
                    break
                if time.time() - t0 > app.args.shutdown_timeout:
                    job["error_code"] = "shutdown_timeout"
                    raise RuntimeError(f"shutdown timeout after {app.args.shutdown_timeout} s - VM still running, nothing changed")
                if time.time() - last > 30:
                    step("shutdown_wait", sec=int(time.time() - t0))
                    last = time.time()
                time.sleep(app.poll)
            step("shutdown_done")
            step("reconfig", cpu=cpu, ram=ram)
            try:
                with s.lock:
                    conn.resize_vm(vid, cpu, ram)
            except Exception:
                step("restore_poweron")
                with s.lock:
                    conn.power_on(vid)
                raise
            step("poweron")
            with s.lock:
                conn.power_on(vid)
            step("done")
            job["state"] = "done"
            s.cache.pop("cap", None)
            log.info("RESIZE ok (offline) user=%s vm=%s %dvCPU/%dGB change=%s", s.user, vm["name"], cpu, ram, change)
        except Exception as e:  # noqa: BLE001
            job["state"] = "failed"
            job["error"] = str(e)
            log.warning("RESIZE failed (offline) user=%s vm=%s change=%s: %s", s.user, vm["name"], change, e)

    def _nodesetup_job(self, s: Session, conn, host: str, scvmm: str, src: str, opts: dict, job: dict, change: str) -> None:
        def on_line(line: str) -> None:
            if line.startswith("::DONE::"):
                try:
                    job["failed"] = int(line[8:])
                except ValueError:
                    job["failed"] = 1
                return
            job["lines"].append(line)

        try:
            conn.node_setup(host, scvmm, src, opts, on_line)
            job["state"] = "done" if not job["failed"] else "failed"
            if job["failed"]:
                job["error"] = f"{job['failed']} step(s) failed"
            log.info("NODESETUP end user=%s host=%s failed=%s change=%s", s.user, host, job["failed"], change)
        except Exception as e:  # noqa: BLE001
            job["state"], job["error"] = "failed", str(e)
            log.warning("NODESETUP error user=%s host=%s change=%s: %s", s.user, host, change, e)

    def _api_hostupdate(self, p: str, d: dict, s: Session) -> None:
        """Rolling Host-Update. dry_run (Vorpruefung) ist lesend; der echte Lauf braucht Change-Nummer, Recht 'hostupdate' und nicht --read-only."""
        import hostupdate as HU
        app = self.app
        if p == "/api/hostupdate/cancel":
            job = app.jobs.get(str(d.get("job", "")))
            if not job or job["user"] != s.user or job.get("kind") != "hostupdate":
                return self._err(404, "no_such_job")
            job["cancel"] = True
            log.warning("HOSTUPDATE cancel requested user=%s", s.user)
            return self._json({"ok": True})
        if p != "/api/hostupdate":
            return self._err(404, "no_such_endpoint")
        conn = s.conns.get(str(d.get("vc", "")))
        if not conn or not hasattr(conn, "hu_clusters"):
            return self._err(404, "no_such_vcenter")
        if not self._cap(conn, "hostupdate"):
            return
        dry = bool(d.get("dry_run", True))
        change = str(d.get("change", "")).strip()
        if not dry:
            if app.args.read_only:
                return self._err(403, "read_only")
            if not change:
                return self._err(422, "change_required")
            if not self.CHANGE_RE.fullmatch(change):
                return self._err(400, "change_invalid")
        cluster = str(d.get("cluster", ""))
        with s.lock:
            cl = next((x for x in conn.hu_clusters() if x["cluster"] == cluster), None)
        if not cl:
            return self._err(404, "no_such_cluster")
        known = {HU.short(n): n for n in cl["nodes"]}
        hosts = [str(h) for h in d.get("hosts", [])]
        if not hosts or len(set(HU.short(h) for h in hosts)) != len(hosts) or any(HU.short(h) not in known for h in hosts):
            return self._err(400, "hu_bad_hosts")
        hosts = [known[HU.short(h)] for h in hosts]
        dummy, ping = str(d.get("dummy_vm", "")).strip(), str(d.get("dummy_ping", "")).strip()
        if not re.fullmatch(r"[A-Za-z0-9._\- ]{1,64}", dummy):
            return self._err(400, "hu_bad_dummy")
        ping = ping or dummy
        if not re.fullmatch(r"[A-Za-z0-9.\-:]{1,253}", ping):
            return self._err(400, "hu_bad_ping")
        try:
            wait = int(d.get("wait_min", app.hu_cfg.get("wait_min", 10)))
        except (TypeError, ValueError):
            wait = 10
        if not 1 <= wait <= 240:
            return self._err(400, "hu_bad_wait")
        prm = HU.Params(hosts=hosts, dummy_vm=dummy, dummy_ping=ping, wait_min=wait, dry_run=dry)
        running = [j for j in app.jobs.values() if j.get("kind") == "hostupdate" and j["state"] == "running" and j.get("cluster") == (conn.name, cluster)]
        if running:
            return self._err(409, "hu_running")
        jid = secrets.token_urlsafe(12)
        job = {"user": s.user, "state": "running", "steps": [], "error": "", "vm": cluster, "lines": [], "failed": 0, "kind": "hostupdate",
               "cluster": (conn.name, cluster), "cancel": False}
        app.jobs[jid] = job
        log.warning("HOSTUPDATE %s user=%s via=%s cluster=%s hosts=%s dummy=%s wait=%d change=%s", "dry-run" if dry else "START", s.user, conn.name, cluster,
                    hosts, dummy, wait, change)

        def work():
            vt = HU.VirtualTime() if isinstance(app.backend, DemoBackend) else None
            up = HU.HostUpdater(conn, cluster, cl["nodes"], prm, job["lines"].append, app.hu_cfg, sleep=vt.sleep if vt else None,
                                clock=vt.clock if vt else None, cancelled=lambda: bool(job["cancel"]))
            try:
                rc = up.run()
            except Exception as e:  # noqa: BLE001
                job["lines"].append(f"FEHLER: {e}")
                rc = 1
            job["failed"] = rc
            job["state"] = "done" if rc == 0 else "failed"
            if rc:
                job["error"] = "hostupdate failed"
            log.warning("HOSTUPDATE end user=%s cluster=%s rc=%d change=%s", s.user, cluster, rc, change)
        threading.Thread(target=work, daemon=True).start()
        return self._json({"ok": True, "job": jid})

    def _api_nb(self, p: str, d: dict, s: Session, change: str = "") -> None:
        app = self.app
        nb = app.netbox
        if not nb or not nb.configured:
            return self._err(422, "netbox_not_configured")
        from netbox import NetboxError, plan_networks
        try:
            if p == "/api/nb/test":
                return self._json({"ok": True, "version": nb.status()})
            if p == "/api/nb/load":
                raw = str(d.get("input", "")).strip()
                mode = d.get("mode") if d.get("mode") in ("vid", "id", "name") else "vid"
                if not raw:
                    return self._err(400, "nb_enter")
                rows, msgs = nb.load_vlans(raw, mode)
                return self._json({"rows": rows, "messages": msgs})
            conn = s.conns.get(str(d["vc"]))
            if not conn or not getattr(conn, "can_netbox", False):
                return self._err(404, "no_such_vcenter")
            nets = plan_networks(d.get("rows", []))
            if not nets or len(nets) > 100:
                return self._err(400, "bad_request")
            if p == "/api/nb/create" and not self._cap(conn, "network"):
                return
            if p == "/api/nb/check":
                with s.lock:
                    ex = conn.net_check(nets)
                return self._json({"networks": nets, "existing": ex})
            if p == "/api/nb/create":
                uplinks = [str(u).strip() for u in d.get("uplinks", []) if str(u).strip()]
                if not all(re.fullmatch(r"[A-Za-z0-9 _.\-]{1,64}", u) for u in uplinks):
                    return self._err(400, "bad_request")
                with s.lock:
                    lg = conn.net_create(nets, uplinks)
                log.info("NETBOX create user=%s scvmm=%s networks=%s change=%s", s.user, d["vc"], [n["suffix"] for n in nets], change)
                return self._json({"ok": True, "log": lg, "networks": nets})
        except NetboxError as e:
            return self._json({"ok": False, "error": "netbox_failed", "message": str(e)}, 502)
        except ValueError as e:
            return self._err(400, "bad_request", message=str(e))
        except Exception as e:  # noqa: BLE001
            log.warning("NETBOX failed user=%s %s: %s", s.user, p, e)
            return self._json({"ok": False, "error": "netbox_failed", "message": str(e)}, 502)
        self._err(404, "no_such_endpoint")

    def _deploy_req(self, d: dict) -> dict:
        names = d.get("names") or ([d["name"]] if d.get("name") else [])
        return {"names": [str(n).strip() for n in names], "cluster": str(d.get("cluster", "")), "template": str(d.get("template", "")),
                "datastore": str(d.get("datastore", "")), "folder": str(d.get("folder", "")), "network": str(d.get("network", "")),
                "spec": str(d.get("spec", "")), "cpu": int(d["cpu"]), "ram": int(d["ram"]), "thin": bool(d.get("thin")),
                "power": bool(d.get("power")), "notes": str(d.get("notes", ""))[:1000], "ht": bool(d.get("ht")),
                "off": bool(d.get("off", True)), "oc": min(5.0, max(0.1, float(d.get("oc", 1)))),
                "wl": d.get("wl") if d.get("wl") in core.WORKLOADS else "other",
                "ha": bool(d.get("ha")), "generation": 1 if str(d.get("generation")) == "1" else 2,
                "reserve": clamp_reserve(d.get("reserve", self.app.args.reserve))}

    CHANGE_RE = re.compile(r"[A-Za-z0-9._\-/# ]{1,64}")

    def _api_write(self, p: str, d: dict, s: Session) -> None:
        app = self.app
        needs = p in ("/api/vm/resize", "/api/deploy/vm", "/api/roles/apply", "/api/roles/remove", "/api/aff/apply", "/api/aff/remove",
                      "/api/aff/delete_rule", "/api/nb/create", "/api/nodesetup") or \
            (p == "/api/roles/assign" and not d.get("preview")) or (p == "/api/roles/assign_all" and d.get("execute"))
        change = str(d.get("change", "")).strip()
        if needs:
            if not change:
                return self._err(422, "change_required")
            if not self.CHANGE_RE.fullmatch(change):
                return self._err(400, "change_invalid")
        if p == "/api/vm/resize":
            vc, vm_id = str(d["vc"]), str(d["vm_id"])
            conn = s.conns.get(vc)
            if not conn:
                return self._err(404, "no_such_vcenter")
            if not self._cap(conn, "resize"):
                return
            cpu, ram = int(d["cpu"]), int(d["ram"])
            if not (1 <= cpu <= 1024 and 1 <= ram <= 65536):
                return self._err(400, "bad_size")
            offline = d.get("mode") == "offline" or kind_of(conn) == "hv"      # Hyper-V: kein Hot-Add -> immer offline
            oc = min(5.0, max(0.1, float(d.get("oc", 1))))
            reserve = clamp_reserve(d.get("reserve", app.args.reserve))
            with s.lock:
                vm = conn.get_vm(vm_id)
                if not vm:
                    return self._err(404, "no_such_vm")
                if not vm.get("cluster"):
                    return self._err(422, "no_cluster", vm=vm["name"])
                running = vm["power"] == "poweredOn"
                ram0 = round(vm["ram_gb"])
                if running and not offline:
                    if cpu != vm["cpu"] and not vm.get("hotadd_cpu"):
                        return self._err(409, "hotadd_cpu_off")
                    if ram != ram0 and not vm.get("hotadd_ram"):
                        return self._err(409, "hotadd_ram_off")
                    if cpu < vm["cpu"] or ram < ram0:
                        return self._err(409, "running_decrease")
                if running and offline and not vm.get("tools"):
                    return self._err(409, "tools_unavailable")
                raw = next((r for r in conn.read_capacity() if r["cluster"] == vm["cluster"]), None)
                if not raw:
                    return self._err(404, "no_such_cluster")
                raw.setdefault("type", kind_of(conn))
                vm.setdefault("type", kind_of(conn))
                rule = core.cap_rule(vc, raw["cluster"], app.ratios.load())
                chk = core.resize_check(raw, rule, vm, cpu, ram, bool(d.get("ht")), bool(d.get("off", True)), oc, reserve)
                if not chk["fits"]:
                    return self._err(409, "not_fit")
                log.info("RESIZE start user=%s vc=%s vm=%s %s mode=%s: %dvCPU/%sGB -> %dvCPU/%dGB change=%s", s.user, vc, vm["name"], vm["power"],
                         "offline" if (offline and running) else "online", vm["cpu"], ram0, cpu, ram, change)
                if offline and running:
                    jid = secrets.token_urlsafe(12)
                    job = {"user": s.user, "state": "running", "steps": [], "error": "", "vm": vm["name"]}
                    app.jobs[jid] = job
                    threading.Thread(target=self._resize_job, args=(s, conn, vm, cpu, ram, change, job), daemon=True).start()
                    return self._json({"ok": True, "job": jid})
                try:
                    conn.resize_vm(vm_id, cpu, ram)
                except Exception as e:  # noqa: BLE001
                    log.warning("RESIZE failed user=%s vc=%s vm=%s change=%s: %s", s.user, vc, vm["name"], change, e)
                    return self._json({"ok": False, "error": "resize_failed", "message": str(e)}, 502)
            s.cache.pop("cap", None)
            log.info("RESIZE ok user=%s vc=%s vm=%s change=%s", s.user, vc, vm["name"], change)
            return self._json({"ok": True, "vm": vm["name"]})
        if p == "/api/deploy/check":
            vc, req = str(d["vc"]), self._deploy_req(d)
            conn = s.conns.get(vc)
            if not conn:
                return self._err(404, "no_such_vcenter")
            req["type"] = kind_of(conn)
            if not (1 <= req["cpu"] <= 1024 and 1 <= req["ram"] <= 65536) or len(req["names"]) > 200:
                return self._err(400, "bad_size")
            ctx: dict = {"existing": []}
            with s.lock:
                if req["cluster"] and req["template"] and req["datastore"] and req["names"]:
                    ctx.update(conn.deploy_info(req["cluster"], req["template"], req["datastore"], req["names"]))
                ctx["raw"] = next((r for r in conn.read_capacity() if r["cluster"] == req["cluster"]), None)
                if ctx["raw"]:
                    ctx["raw"].setdefault("type", kind_of(conn))
            if core.placement(req["cluster"], req["wl"]) == "avoid":
                try:
                    raws, _e, _t = app.capacity_raw(s, False)
                    ctx["suggest"] = core.recommend(core.cap_rows(
                        raws, app.ratios.load(), req["ht"], req["off"], req["oc"], req["cpu"], float(req["ram"]),
                        max(1, len(req["names"])), req["wl"], req["reserve"]), 3)
                except Exception:  # noqa: BLE001
                    ctx["suggest"] = []
            res = core.deploy_check(req, ctx, app.ratios.load())
            return self._json(res)
        if p == "/api/deploy/vm":
            vc, req = str(d["vc"]), self._deploy_req(d)
            conn = s.conns.get(vc)
            if not conn or len(req["names"]) != 1:
                return self._err(400, "bad_request")
            if not self._cap(conn, "deploy"):
                return
            req["type"] = kind_of(conn)
            if kind_of(conn) != "vcenter" and d.get("tpl_folder"):
                conn.tpl_folder = str(d["tpl_folder"]).strip()
            name = req["names"][0]
            if not name or len(name) > 80 or any(c in name for c in "/\\%"):
                return self._err(400, "bad_request")
            if not (1 <= req["cpu"] <= 1024 and 1 <= req["ram"] <= 65536):
                return self._err(400, "bad_size")
            req["name"] = name
            log.info("DEPLOY start user=%s vc=%s vm=%s cluster=%s template=%s %dvCPU/%dGB change=%s", s.user, vc, name, req["cluster"], req["template"], req["cpu"], req["ram"], change)
            try:
                with s.lock:
                    info = conn.deploy_info(req["cluster"], req["template"], req["datastore"], [name])
                    if info["existing"]:
                        return self._err(409, "vm_exists", name=name)
                    conn.deploy_vm(req)
            except Exception as e:  # noqa: BLE001
                log.warning("DEPLOY failed user=%s vc=%s vm=%s change=%s: %s", s.user, vc, name, change, e)
                return self._json({"ok": False, "error": "deploy_failed", "message": str(e)}, 502)
            s.cache.pop("cap", None)
            log.info("DEPLOY ok user=%s vc=%s vm=%s change=%s", s.user, vc, name, change)
            return self._json({"ok": True})

        if p == "/api/roles/apply":
            c = s.cache.get("roles")
            if not c:
                return self._err(409, "load_roles_first")
            results = []
            for it in d.get("items", []):
                vc, role = str(it["vc"]), str(it["role"])
                det = c[3].get(f"{vc}|{role}")
                conn = s.conns.get(vc)
                if not det or not conn:
                    results.append({"vc": vc, "role": role, "ok": False, "message": "not a matrix role"})
                    continue
                k = kind_of(conn)
                if "roles" not in getattr(conn, "caps", {"view"}):
                    results.append({"vc": vc, "role": role, "ok": False, "message": "no_platform_right"})
                    continue
                try:
                    if k == "scvmm":
                        act = core.role_action(det)
                        if act == "profile_mismatch":
                            results.append({"vc": vc, "role": role, "ok": False, "message": "profile_mismatch"})
                            continue
                        if act not in ("create", "scope"):
                            results.append({"vc": vc, "role": role, "ok": False, "message": "nothing to do"})
                            continue
                        with s.lock:
                            if act == "create":
                                conn.create_role(role, det["_profile"], "Created by Toolbox")
                            else:
                                conn.fix_scope(role)
                        log.info("ROLE %s user=%s scvmm=%s role=%s change=%s", act, s.user, vc, role, change)
                        results.append({"vc": vc, "role": role, "ok": True, "action": act})
                        continue
                    if k == "hv" or "_want" not in det:
                        results.append({"vc": vc, "role": role, "ok": False, "message": "not a matrix role"})
                        continue
                    kind, privs = core.role_target(det)
                    with s.lock:
                        if kind == "create":
                            conn.create_role(role, privs)
                        else:
                            conn.update_role(det["_role_id"], role, privs)
                    log.info("ROLE %s user=%s vc=%s role=%s privs=%d change=%s", kind, s.user, vc, role, len(privs), change)
                    results.append({"vc": vc, "role": role, "ok": True, "action": kind})
                except Exception as e:  # noqa: BLE001
                    log.warning("ROLE failed user=%s vc=%s role=%s change=%s: %s", s.user, vc, role, change, e)
                    results.append({"vc": vc, "role": role, "ok": False, "message": str(e)})
            s.cache.pop("roles", None)
            return self._json({"results": results})
        if p == "/api/roles/assign":
            vc, role, principal = str(d["vc"]), str(d["role"]), str(d["principal"]).strip()
            conn = s.conns.get(vc)
            if not conn or not principal:
                return self._err(400, "bad_request")
            k = kind_of(conn)
            if not d.get("preview") and not self._cap(conn, "roles"):
                return
            if k != "vcenter":
                with s.lock:
                    data = conn.roles()
                    _r, dets = core.scvmm_role_rows(vc, data, app.roledefs) if k == "scvmm" else core.hv_role_rows(vc, data)
                det = dets.get(f"{vc}|{role}")
                if not det:
                    return self._err(404, "no_such_role")
                plan = core.assign_plan_members(vc, role, bool(det.get("_exists")), list(det["assignments"]), principal)
                if plan["action"] == "skip":
                    return self._err(404, "no_such_role")
                if d.get("preview"):
                    return self._json({"ok": True, "plan": plan})
                if plan["action"] != "same":
                    with s.lock:
                        if k == "scvmm":
                            conn.role_member(role, principal, True)
                        else:
                            conn.group_member(det["_sid"], principal, True)
                log.info("ASSIGN user=%s %s=%s role=%s principal=%s action=%s change=%s", s.user, k, vc, role, principal, plan["action"], change)
                s.cache.pop("roles", None)
                return self._json({"ok": True, "plan": plan})
            with s.lock:
                plan = core.assign_plan(vc, conn.roles(), role, principal, bool(d.get("propagate")))
                if plan["action"] == "skip":
                    return self._err(404, "no_such_role")
                if d.get("preview"):
                    return self._json({"ok": True, "plan": plan})
                if plan["action"] != "same":
                    conn.set_permission(principal, plan["role_id"], bool(d.get("propagate")))
            log.info("ASSIGN user=%s vc=%s role=%s principal=%s propagate=%s action=%s change=%s", s.user, vc, role, principal, d.get("propagate"), plan["action"], change)
            s.cache.pop("roles", None)
            return self._json({"ok": True, "plan": plan})
        if p == "/api/roles/assign_all":
            principal, short = str(d["principal"]).strip(), str(d["role"])
            names = {re.sub(r"\s", "", r) for r in app.matrix.roles} | {re.sub(r"\s", "", r["name"]) for r in app.roledefs.roles}
            if not principal or short not in names:
                return self._err(400, "bad_request")
            prop, execute = bool(d.get("propagate")), bool(d.get("execute"))
            plans = []
            with s.lock:
                for vc, conn in s.conns.items():
                    k = kind_of(conn)
                    if execute and "roles" not in getattr(conn, "caps", {"view"}):
                        plans.append({"vc": vc, "role": "", "action": "skip", "ok": False, "message": "no_platform_right"})
                        continue
                    if k == "hv":
                        continue                       # Hyper-V: lokale Gruppen, keine Matrix-Rollen
                    if k == "scvmm":
                        rl = next((r for r in conn.roles()["roles"] if r["name"] == f"{core.short_name(vc)}_Role_{short}"), None)
                        pl = core.assign_plan_members(vc, f"{core.short_name(vc)}_Role_{short}", bool(rl), list(rl["members"]) if rl else [], principal)
                        pl["type"] = "scvmm"
                        if execute and pl["action"] == "new":
                            try:
                                conn.role_member(pl["role"], principal, True)
                                pl["ok"] = True
                                log.info("ASSIGN user=%s scvmm=%s role=%s principal=%s change=%s", s.user, vc, pl["role"], principal, change)
                            except Exception as e:  # noqa: BLE001
                                pl["ok"], pl["message"] = False, str(e)
                                log.warning("ASSIGN failed user=%s scvmm=%s: %s", s.user, vc, e)
                        plans.append(pl)
                        continue
                    am = conn.roles()
                    pl = core.assign_plan(vc, am, f"{core.short_name(vc)}_Role_{short}", principal, prop)
                    pl["type"] = "vcenter"
                    if execute and pl["action"] in ("new", "replace"):
                        try:
                            conn.set_permission(principal, pl["role_id"], prop)
                            pl["ok"] = True
                            log.info("ASSIGN user=%s vc=%s role=%s principal=%s action=%s change=%s", s.user, vc, pl["role"], principal, pl["action"], change)
                        except Exception as e:  # noqa: BLE001
                            pl["ok"] = False
                            pl["message"] = str(e)
                            log.warning("ASSIGN failed user=%s vc=%s: %s", s.user, vc, e)
                    plans.append(pl)
            if execute:
                s.cache.pop("roles", None)
            return self._json({"plans": plans})
        if p == "/api/roles/remove":
            vc = str(d["vc"])
            conn = s.conns.get(vc)
            if not conn:
                return self._err(404, "no_such_vcenter")
            k = kind_of(conn)
            if not self._cap(conn, "roles"):
                return
            with s.lock:
                if k == "scvmm":
                    conn.role_member(str(d["role"]), str(d["principal"]), False)
                elif k == "hv":
                    sid = str(d["entity_ref"]).removeprefix("hv:")
                    if not re.fullmatch(r"S-1-5-32-\d+", sid):
                        return self._err(400, "bad_request")
                    conn.group_member(sid, str(d["principal"]), False)
                else:
                    conn.remove_permission(str(d["principal"]), bool(d.get("group", True)), str(d["entity_ref"]))
            log.info("UNASSIGN user=%s %s=%s principal=%s role=%s entity=%s change=%s", s.user, k, vc, d["principal"], d.get("role"), d.get("entity_ref"), change)
            s.cache.pop("roles", None)
            return self._json({"ok": True})

        # ---- Affinitaet (SCVMM)
        if p.startswith("/api/aff/"):
            conn = s.conns.get(str(d["vc"]))
            if not conn or not getattr(conn, "can_affinity", False):
                return self._err(404, "no_such_vcenter")
            cl = str(d["cluster"])
            if not self._cap(conn, "affinity"):
                return
            try:
                with s.lock:
                    if p == "/api/aff/apply":
                        mode, name = d.get("mode"), str(d.get("name", "")).strip()
                        ids = [str(x) for x in d.get("vm_ids", [])]
                        if mode not in ("together", "separate") or not re.fullmatch(r"[A-Za-z0-9._\- ]{1,64}", name) or len(ids) < 2 or len(ids) > 100:
                            return self._err(400, "bad_request")
                        st = conn.aff_state(cl)
                        names = [v["name"] for v in st["vms"] if v["id"] in set(ids)]
                        conf = core.affinity_conflicts(st["rules"], names, mode == "together")
                        if conf and not d.get("force"):
                            return self._err(409, "aff_conflict", conflicts=conf)
                        lg = conn.aff_apply(cl, ids, mode, name)
                        log.info("AFFINITY apply user=%s scvmm=%s cluster=%s mode=%s name=%s vms=%d change=%s", s.user, d["vc"], cl, mode, name, len(ids), change)
                        return self._json({"ok": True, "log": lg})
                    if p == "/api/aff/remove":
                        kind = "AS" if d.get("kind") == "AS" else "CL"
                        conn.aff_remove(cl, kind, str(d["name"]), str(d.get("vm", "")), str(d.get("vm_id", "")))
                        log.info("AFFINITY remove user=%s scvmm=%s cluster=%s %s=%s vm=%s change=%s", s.user, d["vc"], cl, kind, d["name"], d.get("vm"), change)
                        return self._json({"ok": True})
                    if p == "/api/aff/delete_rule":
                        conn.aff_delete_rule(cl, str(d["name"]))
                        log.info("AFFINITY delete user=%s scvmm=%s cluster=%s rule=%s change=%s", s.user, d["vc"], cl, d["name"], change)
                        return self._json({"ok": True})
            except Exception as e:  # noqa: BLE001
                log.warning("AFFINITY failed user=%s %s: %s", s.user, p, e)
                return self._json({"ok": False, "error": "aff_failed", "message": str(e)}, 502)

        # ---- NetBox -> SCVMM
        if p == "/api/nb/create":
            return self._api_nb(p, d, s, change)

        # ---- Node Setup (Hyper-V-Host einrichten)
        if p == "/api/nodesetup":
            conn = s.conns.get(str(d["vc"]))
            if not conn or kind_of(conn) == "vcenter":
                return self._err(404, "no_such_vcenter")
            if not self._cap(conn, "hostsetup"):
                return
            host = str(d.get("host", "")).strip()
            scvmm = str(d.get("scvmm", "")).strip()
            src = str(d.get("source", "")).strip()
            o = d.get("options") or {}
            feats = [x.strip() for x in str(o.get("features", "")).split(",") if x.strip()]
            if not re.fullmatch(r"[A-Za-z0-9.\-]{1,253}", host) or (scvmm and not re.fullmatch(r"[A-Za-z0-9.\-]{1,253}", scvmm)):
                return self._err(400, "bad_host")
            if not all(re.fullmatch(r"[A-Za-z0-9\-]{1,64}", f) for f in feats) or len(feats) > 20:
                return self._err(400, "bad_features")
            if src and not re.fullmatch(r"[A-Za-z0-9 _.\-\\:$]{1,260}", src):
                return self._err(400, "bad_source")
            opts = {k: bool(o.get(k)) for k in ("hv_install", "fw_logging", "fw_scvmm", "copy", "cwa", "networker", "hosts", "restart")}
            opts["features"] = feats
            if not any(v for k, v in opts.items() if k != "features"):
                return self._err(400, "nothing_selected")
            jid = secrets.token_urlsafe(12)
            job = {"user": s.user, "state": "running", "steps": [], "error": "", "vm": host, "lines": [], "failed": 0}
            app.jobs[jid] = job
            log.info("NODESETUP start user=%s via=%s host=%s opts=%s change=%s", s.user, d["vc"], host, [k for k, v in opts.items() if v is True], change)
            threading.Thread(target=self._nodesetup_job, args=(s, conn, host, scvmm, src, opts, job, change), daemon=True).start()
            return self._json({"ok": True, "job": jid})
        self._err(404, "no_such_endpoint")


# ---------------------------------------------------------------- Start
def read_connections(path: str) -> list[dict]:
    with open(path, encoding="utf-8-sig") as f:
        return core.parse_connections(f.read())


def build_update_sources(args) -> dict:
    import updates as U
    cache = os.path.join(args.data, "nvd-cache.json")
    mp = U.load_json_file(args.ome_map, {})
    out: dict = {"esxi_builds": U.load_json_file(args.esxi_builds, {}), "fw_cves": U.load_json_file(args.fw_cves, []), "ome_map": mp}
    if args.demo:
        from demo import demo_nvd_fetch, demo_ome_fetch
        out["nvd"] = U.NvdClient("demo", None, fetch=demo_nvd_fetch, interval=0.0)
        out["ome"] = U.OmeClient("https://ome.demo.local", "demo", "demo", fetch=demo_ome_fetch, post=lambda url, body: "demo-token")
        out["esxi_builds"] = {"8.0": {"releases": [{"build": 23305546, "name": "ESXi 8.0 Update 3 (demo)", "fixes": ["CVE-2099-1011"]},
                                                    {"build": 24022515, "name": "ESXi 8.0 Update 3b (demo)", "fixes": ["CVE-2099-1002", "CVE-2099-1008"]},
                                                    {"build": 24585383, "name": "ESXi 8.0 Update 3c (demo)", "fixes": ["CVE-2099-1001", "CVE-2099-1013"]}]}}
        return out
    if not args.no_nvd:
        out["nvd"] = U.NvdClient(os.environ.get("NVD_API_KEY", ""), cache, base_url=args.nvd_url or U.NVD_URL)
    if args.ome_url:
        ome = U.OmeClient(args.ome_url, os.environ.get("OME_USER", ""), os.environ.get("OME_PASSWORD", ""),
                          args.ome_ca_file if args.ome_ca_file else (not args.ome_no_verify))
        if not ome.configured:
            log.warning("OME-URL gesetzt, aber OME_USER/OME_PASSWORD fehlen - Firmware-Abfrage deaktiviert.")
        out["ome"] = ome
    return out


def build_app(argv: list[str] | None = None) -> tuple[App, argparse.Namespace]:
    ap = argparse.ArgumentParser(description="Virtualisierungs-Toolbox (Web): vCenter, SCVMM, Hyper-V")
    ap.add_argument("--connections", "--vcenters", dest="connections", default=os.path.join(HERE, "connections.txt"),
                    help="Textdatei, ein Eintrag pro Zeile: [vcenter:|scvmm:|hv:]host (# = Kommentar; ohne Praefix = vCenter)")
    ap.add_argument("--host", default="0.0.0.0", help="Bind-Adresse (Standard 0.0.0.0)")
    ap.add_argument("--port", type=int, default=8443)
    ap.add_argument("--cert", help="TLS-Zertifikat (PEM) - aktiviert HTTPS")
    ap.add_argument("--key", help="privater Schluessel (PEM)")
    ap.add_argument("--data", default=os.path.join(HERE, "data"), help="Ordner fuer ClusterRatios.json")
    ap.add_argument("--session-timeout", type=int, default=30, help="Inaktivitaets-Timeout in Minuten")
    ap.add_argument("--cache-seconds", type=int, default=60, help="Wie lange Kapazitaets-/Rollendaten je Sitzung gecacht werden")
    ap.add_argument("--verify-ssl", action="store_true", help="vCenter-Zertifikate pruefen (empfohlen)")
    ap.add_argument("--ca-file", help="CA-Bundle (PEM) fuer die vCenter-Zertifikate")
    ap.add_argument("--read-only", action="store_true", help="Schreibfunktionen sperren")
    ap.add_argument("--shutdown-timeout", type=int, default=300, help="Sekunden, die auf das Herunterfahren einer VM gewartet wird (VM-Anpassung offline)")
    ap.add_argument("--reserve", type=float, default=0.0, help="Host-Reserve in GB RAM je Hyper-V-/SCVMM-Host (Standard fuer die Kapazitaetsrechnung)")
    g = ap.add_argument_group("SCVMM / Hyper-V (Remote-PowerShell)")
    g.add_argument("--ps-auth", default="negotiate", choices=["negotiate", "kerberos", "ntlm", "credssp", "basic"], help="WinRM-Authentifizierung")
    g.add_argument("--ps-port", type=int, help="WinRM-Port (Standard 5986 mit TLS, sonst 5985)")
    g.add_argument("--ps-no-ssl", action="store_true", help="WinRM ohne TLS (Port 5985) - nicht empfohlen")
    g.add_argument("--ps-ca-file", help="CA-Bundle (PEM) fuer das WinRM-Zertifikat")
    g.add_argument("--ps-no-verify", action="store_true", help="WinRM-Zertifikat nicht pruefen (nur Tests)")
    g.add_argument("--ps-timeout", type=int, default=180, help="Sekunden je PowerShell-Operation")
    g.add_argument("--hv-gateway", help="Verwaltungs-Host fuer hv:-Eintraege (Standard: erster scvmm:-Eintrag)")
    g.add_argument("--hv-user", help="Dienstkonto fuer SCVMM/Hyper-V (user@domain). Kennwort: Umgebungsvariable HV_PASSWORD. Ohne: Konto des Admins")
    g.add_argument("--hop-user", help="Konto fuer den zweiten Hop (Server -> Hyper-V-Knoten), Kennwort: HOP_PASSWORD. Ohne: Delegierung/CredSSP")
    g.add_argument("--tpl-folder", default="", help="Standard-Vorlagenordner (VHDX) fuer Hyper-V-Deployment")
    n = ap.add_argument_group("NetBox / Node Setup")
    n.add_argument("--netbox-url", help="NetBox-URL (oder NETBOX_URL); Token: NETBOX_TOKEN oder --netbox-token-file")
    n.add_argument("--netbox-token-file", help="Datei mit dem NetBox-API-Token")
    n.add_argument("--netbox-tenant-map", help="JSON-Datei {\"NetBox-Tenant\": \"Kuerzel\"}")
    n.add_argument("--netbox-no-verify", action="store_true", help="NetBox-Zertifikat nicht pruefen")
    n.add_argument("--ns-source", default="", help="Standard-Quellpfad der Installationsdateien (Node Setup)")
    n.add_argument("--ns-features", default="Hyper-V,Failover-Clustering,Multipath-IO,Data-Center-Bridging", help="Standard-Windows-Features (Node Setup)")
    n.add_argument("--uplinks", default="", help="Komma-getrennte Uplink-Port-Profile (Vorbelegung NetBox-Import)")
    u = ap.add_argument_group("Update-Uebersicht")
    u.add_argument("--nvd-url", default="", help="NVD-API-URL (Standard: https://services.nvd.nist.gov/rest/json/cves/2.0); Key: Umgebungsvariable NVD_API_KEY")
    u.add_argument("--no-nvd", action="store_true", help="keine NVD-Abfragen (nur Herstellerstufen, keine CVSS-Scores)")
    u.add_argument("--ome-url", help="Dell OpenManage Enterprise, z. B. https://ome.example.com; Zugang: OME_USER und OME_PASSWORD")
    u.add_argument("--ome-ca-file", help="CA-Bundle fuer OME (PEM)")
    u.add_argument("--ome-no-verify", action="store_true", help="OME-Zertifikat nicht pruefen (nur Tests)")
    u.add_argument("--ome-map", help="JSON {\"OME-Geraetename oder Service-Tag\": \"Hostname\"} fuer abweichende Namen")
    u.add_argument("--esxi-builds", help="JSON mit ESXi-Releases und den behobenen CVEs (siehe esxi-builds.json.example)")
    u.add_argument("--fw-cves", help="JSON-Liste [{\"match\": \"Regex auf Komponentenname\", \"cves\": [...]}] fuer Firmware-CVEs")
    u.add_argument("--hostupdate-config", help="JSON mit Diensten/Zeiten fuer das ClusterUpdate (siehe hostupdate.json.example)")
    u.add_argument("--updates-max-vms", type=int, default=300, help="hoechstens so viele VMs je Verbindung pro Update-Scan")
    ap.add_argument("--rights", help="Zuordnung Plattform-Rechte -> Faehigkeiten (JSON, Standard: rights.json)")
    ap.add_argument("--menu", help="Menuebaum mit Berechtigungen (JSON, Standard: menu.json neben dem Server)")
    ap.add_argument("--demo", action="store_true", help="Demo-Daten statt echter Server (Login: beliebiger Benutzer, beliebiges Kennwort)")
    ap.add_argument("--log-file", help="Audit-/Protokolldatei")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)
    args.uplinks = [u.strip() for u in args.uplinks.split(",") if u.strip()]

    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stdout)]
    if args.log_file:
        handlers.append(logging.FileHandler(args.log_file, encoding="utf-8"))
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, handlers=handlers,
                        format="%(asctime)s %(levelname)s %(message)s")
    os.makedirs(args.data, exist_ok=True)
    if bool(args.cert) != bool(args.key):
        raise SystemExit("--cert und --key muessen zusammen angegeben werden.")
    netbox = None
    if args.demo:
        from demo import demo_netbox_opener
        from netbox import Netbox
        backend, entries = DemoBackend(), [dict(e) for e in DEMO_CONNECTIONS]
        netbox = Netbox("https://netbox.demo.local", "demo-token", opener=demo_netbox_opener)
    else:
        if not os.path.isfile(args.connections):
            raise SystemExit(f"Verbindungsliste nicht gefunden: {args.connections} (siehe connections.txt.example)")
        entries = read_connections(args.connections)
        if not entries:
            raise SystemExit("Die Verbindungsliste ist leer.")
        types = {e["type"] for e in entries}
        backends: dict = {}
        if "vcenter" in types:
            from vsphere import VsphereBackend
            backends["vcenter"] = VsphereBackend(verify_ssl=args.verify_ssl, ca_file=args.ca_file)
            if not args.verify_ssl:
                log.warning("vCenter-Zertifikate werden NICHT geprueft (--verify-ssl empfohlen).")
        if types & {"scvmm", "hv"}:
            from hyperv import HyperVBackend
            from psremote import PsSettings
            if args.hv_user and "vcenter" not in types:
                raise SystemExit("--hv-user (Dienstkonto) braucht mindestens einen vCenter-Eintrag, gegen den sich die Benutzer anmelden.")
            ps = PsSettings(auth=args.ps_auth, ssl=not args.ps_no_ssl, port=args.ps_port,
                            verify=False if args.ps_no_verify else (args.ps_ca_file or True), timeout=args.ps_timeout,
                            gateway=args.hv_gateway or next((e["name"] for e in entries if e["type"] == "scvmm"), ""),
                            user=args.hv_user or "", password=os.environ.get("HV_PASSWORD", ""),
                            hop_user=args.hop_user or "", hop_password=os.environ.get("HOP_PASSWORD", ""), tpl_folder=args.tpl_folder)
            if ps.user and not ps.password:
                raise SystemExit("--hv-user gesetzt, aber HV_PASSWORD fehlt in der Umgebung.")
            if ps.hop_user and not ps.hop_password:
                raise SystemExit("--hop-user gesetzt, aber HOP_PASSWORD fehlt in der Umgebung.")
            backends["ps"] = HyperVBackend(ps, sids=core.RoleDefs().hv_sids)
        backend = Router(backends)
        from netbox import from_env
        netbox = from_env(args.netbox_url, args.netbox_token_file, args.netbox_tenant_map, not args.netbox_no_verify)
        if netbox and not netbox.configured:
            log.warning("NetBox-URL gesetzt, aber kein Token (NETBOX_TOKEN / --netbox-token-file) - NetBox-Import deaktiviert.")
    return App(args, entries, backend, netbox, build_update_sources(args)), args


class Router:
    """Waehlt je Eintragstyp das passende Backend (vCenter: pyvmomi, SCVMM/Hyper-V: Remote-PowerShell)."""

    def __init__(self, backends: dict):
        self.b = backends

    def login(self, entry: dict, user: str, pwd: str):
        if entry["type"] == "vcenter":
            return self.b["vcenter"].login(entry["name"], user, pwd)
        return self.b["ps"].login(entry, user, pwd)


def make_server(app: App, args) -> ThreadingHTTPServer:
    Handler.app = app
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    srv.daemon_threads = True
    if args.cert:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(args.cert, args.key)
        srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
    return srv


def main() -> None:
    app, args = build_app()
    srv = make_server(app, args)
    threading.Thread(target=app.reaper, daemon=True).start()
    proto = "https" if args.cert else "http"
    log.info("Virtualisierungs-Toolbox Web %s - %s://%s:%d  (%d Verbindungen%s)", APP_VERSION, proto, args.host, args.port,
             len(app.entries), ", DEMO" if args.demo else "")
    if not args.cert and args.host not in ("127.0.0.1", "localhost"):
        log.warning("Ohne HTTPS (--cert/--key) werden Kennwoerter unverschluesselt uebertragen - nur fuer Tests verwenden!")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        for s in list(app.sessions.values()):
            s.close()


if __name__ == "__main__":
    main()
