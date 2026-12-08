#!/usr/bin/env python3
"""vCenter Toolbox (Web) - zentraler Server fuer mehrere Admins (Kapazitaet, Deployment, VM-Anpassung, Rollen).

Start (Demo ohne vCenter):   python server.py --demo
Start (produktiv, HTTPS):    python server.py --vcenters vcenters.txt --cert server.crt --key server.key --port 8443

Jeder Admin meldet sich im Browser mit seinem AD-/vCenter-Konto an; der Server verbindet sich damit zu allen vCenters
aus der Liste. Das Kennwort wird nicht gespeichert. Siehe README.md.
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
from demo import DEMO_VCENTERS, AuthError, ConnError, DemoBackend

APP_VERSION = "1.4.1"
HERE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(HERE, "static")
HELP = os.path.join(HERE, "help")
LANGS = ("de", "en", "fr", "pt")
HELP_DOCS = ("main", "cap", "deploy", "resize", "roles", "readme", "legal", "security", "changelog")

log = logging.getLogger("toolbox")


# ---------------------------------------------------------------- Sitzungen
class Session:
    def __init__(self, user: str, conns: dict, status: list[dict]):
        self.user = user
        self.conns = conns            # vCenter-Name -> Verbindung
        self.status = status          # fuer die Anzeige
        self.created = self.last = time.time()
        self.cache: dict = {}
        self.lock = threading.Lock()  # eine Abfrage je Sitzung gleichzeitig (pyvmomi-Verbindungen sind nicht reentrant)

    def close(self) -> None:
        for c in self.conns.values():
            try:
                c.close()
            except Exception:  # noqa: BLE001
                pass
        self.conns.clear()


class App:
    def __init__(self, args, vcenters: list[str], backend):
        self.args = args
        self.vcenters = vcenters
        self.backend = backend
        self.matrix = core.Matrix()
        self.ratios = core.RatioStore(os.path.join(args.data, "ClusterRatios.json"))
        self.sessions: dict[str, Session] = {}
        self.sess_lock = threading.Lock()
        self.fails: dict[str, list[float]] = {}
        self.fail_lock = threading.Lock()
        self.https = bool(args.cert)
        self.jobs: dict[str, dict] = {}
        self.poll = 0.05 if isinstance(backend, DemoBackend) else 3.0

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
        """Rueckgabe (token, info). Das erste vCenter entscheidet ueber Benutzername/Kennwort - bei falschem Kennwort wird
        NICHT bei allen vCentern probiert (schuetzt vor AD-Kontosperrung)."""
        conns: dict = {}
        status: dict[str, dict] = {n: {"name": n, "status": "failed", "error": ""} for n in self.vcenters}
        rest = list(self.vcenters)
        while rest and not conns:
            n = rest.pop(0)
            try:
                conns[n] = self.backend.login(n, user, pwd)
            except AuthError:
                self.note_fail(ip)
                log.warning("Login fehlgeschlagen (Kennwort/Benutzer) user=%s ip=%s vcenter=%s", user, ip, n)
                return None, {"error": "invalid_login"}
            except ConnError as e:
                status[n]["error"] = str(e)
        if not conns:
            return None, {"error": "no_vcenter", "status": list(status.values())}

        def one(n: str):
            try:
                return n, self.backend.login(n, user, pwd), ""
            except AuthError as e:
                return n, None, f"auth: {e}"
            except ConnError as e:
                return n, None, str(e)

        if rest:
            with ThreadPoolExecutor(max_workers=min(8, len(rest))) as ex:
                for n, c, err in ex.map(one, rest):
                    if c:
                        conns[n] = c
                    else:
                        status[n]["error"] = err
        for n, c in conns.items():
            info = c.info()
            status[n].update(status="connected", version=info["version"], build=info["build"], error="")
        token = secrets.token_urlsafe(32)
        sess = Session(user, conns, [status[n] for n in self.vcenters])
        with self.sess_lock:
            self.sessions[token] = sess
        log.info("Login ok user=%s ip=%s vcenter=%d/%d", user, ip, len(conns), len(self.vcenters))
        return token, {}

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
                    return n, conn.read_capacity(), None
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
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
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
                               "write": not app.args.read_only})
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
        if p == "/api/session":
            return self._json({"user": s.user, "vcenters": s.status, "tshirts": core.TSHIRTS,
                               "demo": isinstance(app.backend, DemoBackend), "timeout_min": app.args.session_timeout,
                               "write": not app.args.read_only, "matrix_roles": app.matrix.roles})
        if p == "/api/capacity":
            ht, off = q.get("ht") == "1", q.get("off", "1") == "1"
            oc = min(5.0, max(0.1, float(q.get("oc", "1"))))
            cpu, ram, count = int(q.get("cpu", "4")), float(q.get("ram", "16")), max(1, int(q.get("count", "1")))
            raws, errors, ts = app.capacity_raw(s, q.get("refresh") == "1")
            wl = q.get("wl", "other")
            wl = wl if wl in core.WORKLOADS else "other"
            rows = core.cap_rows(raws, app.ratios.load(), ht, off, oc, cpu, ram, count, wl)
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
                    return conn.list_vms(qq, 50), None, n
                except Exception as e:  # noqa: BLE001
                    return [], str(e), n

            with s.lock, ThreadPoolExecutor(max_workers=max(1, min(8, len(s.conns)))) as ex:
                for r, err, n in ex.map(one, list(s.conns.items())):
                    vms += r
                    if err:
                        errors.append({"vcenter": n, "error": err})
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
                            r, d = core.role_rows(n, conn.roles(), app.matrix, cond)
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
            return self._json({"state": job["state"], "steps": job["steps"], "error": job["error"], "vm": job["vm"]})
        if p == "/api/deploy/overview":
            out, errors = [], []
            with s.lock:
                for n, conn in s.conns.items():
                    try:
                        o = conn.deploy_overview()
                        out.append({"vc": n, "clusters": o["clusters"], "specs": o["specs"]})
                    except Exception as e:  # noqa: BLE001
                        errors.append({"vcenter": n, "error": str(e)})
            return self._json({"vcenters": out, "errors": errors})
        if p == "/api/deploy/options":
            conn = s.conns.get(q.get("vc", ""))
            if not conn:
                return self._err(404, "no_such_vcenter")
            with s.lock:
                return self._json(conn.deploy_options(q.get("cluster", "")))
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
            with s.lock:
                vm = conn.get_vm(vm_id)
                if not vm:
                    return self._err(404, "no_such_vm")
                if not vm.get("cluster"):
                    return self._err(422, "no_cluster", vm=vm["name"])
                raw = next((r for r in conn.read_capacity() if r["cluster"] == vm["cluster"]), None)
            if not raw:
                return self._err(404, "no_such_cluster")
            rule = core.cap_rule(vc, raw["cluster"], app.ratios.load())
            res = core.resize_check(raw, rule, vm, new_cpu, new_ram, bool(d.get("ht")), bool(d.get("off", True)), oc)
            res["vm"] = vm
            res["size"] = core.size_hint(new_cpu, float(new_ram))
            return self._json(res)
        if p.startswith(("/api/roles/", "/api/deploy/", "/api/vm/resize")):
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

    def _deploy_req(self, d: dict) -> dict:
        names = d.get("names") or ([d["name"]] if d.get("name") else [])
        return {"names": [str(n).strip() for n in names], "cluster": str(d.get("cluster", "")), "template": str(d.get("template", "")),
                "datastore": str(d.get("datastore", "")), "folder": str(d.get("folder", "")), "network": str(d.get("network", "")),
                "spec": str(d.get("spec", "")), "cpu": int(d["cpu"]), "ram": int(d["ram"]), "thin": bool(d.get("thin")),
                "power": bool(d.get("power")), "notes": str(d.get("notes", ""))[:1000], "ht": bool(d.get("ht")),
                "off": bool(d.get("off", True)), "oc": min(5.0, max(0.1, float(d.get("oc", 1)))),
                "wl": d.get("wl") if d.get("wl") in core.WORKLOADS else "other"}

    CHANGE_RE = re.compile(r"[A-Za-z0-9._\-/# ]{1,64}")

    def _api_write(self, p: str, d: dict, s: Session) -> None:
        app = self.app
        needs = p in ("/api/vm/resize", "/api/deploy/vm", "/api/roles/apply", "/api/roles/remove") or \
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
            cpu, ram = int(d["cpu"]), int(d["ram"])
            if not (1 <= cpu <= 1024 and 1 <= ram <= 65536):
                return self._err(400, "bad_size")
            offline = d.get("mode") == "offline"
            oc = min(5.0, max(0.1, float(d.get("oc", 1))))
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
                rule = core.cap_rule(vc, raw["cluster"], app.ratios.load())
                chk = core.resize_check(raw, rule, vm, cpu, ram, bool(d.get("ht")), bool(d.get("off", True)), oc)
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
            if not (1 <= req["cpu"] <= 1024 and 1 <= req["ram"] <= 65536) or len(req["names"]) > 200:
                return self._err(400, "bad_size")
            ctx: dict = {"existing": []}
            with s.lock:
                if req["cluster"] and req["template"] and req["datastore"] and req["names"]:
                    ctx.update(conn.deploy_info(req["cluster"], req["template"], req["datastore"], req["names"]))
                ctx["raw"] = next((r for r in conn.read_capacity() if r["cluster"] == req["cluster"]), None)
            if core.placement(req["cluster"], req["wl"]) == "avoid":
                try:
                    raws, _e, _t = app.capacity_raw(s, False)
                    ctx["suggest"] = core.recommend(core.cap_rows(
                        raws, app.ratios.load(), req["ht"], req["off"], req["oc"], req["cpu"], float(req["ram"]),
                        max(1, len(req["names"])), req["wl"]), 3)
                except Exception:  # noqa: BLE001
                    ctx["suggest"] = []
            res = core.deploy_check(req, ctx, app.ratios.load())
            return self._json(res)
        if p == "/api/deploy/vm":
            vc, req = str(d["vc"]), self._deploy_req(d)
            conn = s.conns.get(vc)
            if not conn or len(req["names"]) != 1:
                return self._err(400, "bad_request")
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
                if not det or not conn or "_want" not in det:
                    results.append({"vc": vc, "role": role, "ok": False, "message": "not a matrix role"})
                    continue
                kind, privs = core.role_target(det)
                try:
                    with s.lock:
                        if kind == "create":
                            conn.create_role(role, privs)
                        else:
                            conn.update_role(det["_role_id"], role, privs)
                    log.info("ROLE %s user=%s vc=%s role=%s privs=%d change=%s", kind, s.user, vc, role, len(privs), change)
                    results.append({"vc": vc, "role": role, "ok": True, "action": kind})
                except Exception as e:  # noqa: BLE001
                    log.warning("ROLE %s failed user=%s vc=%s role=%s change=%s: %s", kind, s.user, vc, role, change, e)
                    results.append({"vc": vc, "role": role, "ok": False, "message": str(e)})
            s.cache.pop("roles", None)
            return self._json({"results": results})
        if p == "/api/roles/assign":
            vc, role, principal = str(d["vc"]), str(d["role"]), str(d["principal"]).strip()
            conn = s.conns.get(vc)
            if not conn or not principal:
                return self._err(400, "bad_request")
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
            if not principal or short not in [re.sub(r"\s", "", r) for r in app.matrix.roles]:
                return self._err(400, "bad_request")
            prop, execute = bool(d.get("propagate")), bool(d.get("execute"))
            plans = []
            with s.lock:
                for vc, conn in s.conns.items():
                    am = conn.roles()
                    pl = core.assign_plan(vc, am, f"{core.short_name(vc)}_Role_{short}", principal, prop)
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
            with s.lock:
                conn.remove_permission(str(d["principal"]), bool(d.get("group", True)), str(d["entity_ref"]))
            log.info("UNASSIGN user=%s vc=%s principal=%s entity=%s change=%s", s.user, vc, d["principal"], d["entity_ref"], change)
            s.cache.pop("roles", None)
            return self._json({"ok": True})
        self._err(404, "no_such_endpoint")


# ---------------------------------------------------------------- Start
def read_vcenters(path: str) -> list[str]:
    out: list[str] = []
    with open(path, encoding="utf-8-sig") as f:
        for line in f:
            line = line.split("#", 1)[0].strip()
            if line:
                host = line.replace("https://", "").replace("http://", "").split("/")[0].split(":")[0]
                if host and host not in out:
                    out.append(host)
    return out


def build_app(argv: list[str] | None = None) -> tuple[App, argparse.Namespace]:
    ap = argparse.ArgumentParser(description="vCenter Toolbox (Web)")
    ap.add_argument("--vcenters", default=os.path.join(HERE, "vcenters.txt"), help="Textdatei, ein vCenter pro Zeile (# = Kommentar)")
    ap.add_argument("--host", default="0.0.0.0", help="Bind-Adresse (Standard 0.0.0.0)")
    ap.add_argument("--port", type=int, default=8443)
    ap.add_argument("--cert", help="TLS-Zertifikat (PEM) - aktiviert HTTPS")
    ap.add_argument("--key", help="privater Schluessel (PEM)")
    ap.add_argument("--data", default=os.path.join(HERE, "data"), help="Ordner fuer ClusterRatios.json")
    ap.add_argument("--session-timeout", type=int, default=30, help="Inaktivitaets-Timeout in Minuten")
    ap.add_argument("--cache-seconds", type=int, default=60, help="Wie lange Kapazitaets-/Rollendaten je Sitzung gecacht werden")
    ap.add_argument("--verify-ssl", action="store_true", help="vCenter-Zertifikate pruefen (empfohlen)")
    ap.add_argument("--ca-file", help="CA-Bundle (PEM) fuer die vCenter-Zertifikate")
    ap.add_argument("--read-only", action="store_true", help="Schreibfunktionen (Deployment, Rollen/Berechtigungen aendern) sperren")
    ap.add_argument("--shutdown-timeout", type=int, default=300, help="Sekunden, die auf das Herunterfahren einer VM gewartet wird (VM-Anpassung offline)")
    ap.add_argument("--demo", action="store_true", help="Demo-Daten statt echter vCenter (Login: beliebiger Benutzer, beliebiges Kennwort)")
    ap.add_argument("--log-file", help="Audit-/Protokolldatei")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)

    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stdout)]
    if args.log_file:
        handlers.append(logging.FileHandler(args.log_file, encoding="utf-8"))
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, handlers=handlers,
                        format="%(asctime)s %(levelname)s %(message)s")
    os.makedirs(args.data, exist_ok=True)
    if args.demo:
        backend, vcs = DemoBackend(), list(DEMO_VCENTERS)
    else:
        from vsphere import VsphereBackend
        if not os.path.isfile(args.vcenters):
            raise SystemExit(f"vCenter-Liste nicht gefunden: {args.vcenters} (siehe vcenters.txt.example)")
        vcs = read_vcenters(args.vcenters)
        if not vcs:
            raise SystemExit("Die vCenter-Liste ist leer.")
        backend = VsphereBackend(verify_ssl=args.verify_ssl, ca_file=args.ca_file)
        if not args.verify_ssl:
            log.warning("vCenter-Zertifikate werden NICHT geprueft (--verify-ssl empfohlen).")
    if bool(args.cert) != bool(args.key):
        raise SystemExit("--cert und --key muessen zusammen angegeben werden.")
    return App(args, vcs, backend), args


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
    log.info("vCenter Toolbox Web %s - %s://%s:%d  (%d vCenter%s)", APP_VERSION, proto, args.host, args.port,
             len(app.vcenters), ", DEMO" if args.demo else "")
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
