"""Update-Uebersicht: fehlende Updates je Kategorie (firmware, driver, os) mit CVEs und CVSS-Score.

Quellen
  - OS und Treiber der Windows-Hosts/-VMs: Windows Update (WUA-COM-API per Remote-PowerShell, siehe ps/updates.ps1)
  - Firmware (und ggf. Treiber) der Server: Dell OpenManage Enterprise (OmeClient)
  - ESXi-Hosts: Build-Vergleich gegen eine gepflegte Datei esxi-builds.json (EsxiBuilds)
  - CVSS-Score je CVE: NVD-API 2.0 (NvdClient), lokal zwischengespeichert

Alles hier ist lesend. Die Netzwerkzugriffe (NVD, OME) sind ueber 'fetch'-Funktionen austauschbar (Tests/Demo).
"""
from __future__ import annotations

import json
import os
import re
import ssl
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Callable

CVE_RE = re.compile(r"CVE-\d{4}-\d{4,7}", re.I)
CATEGORIES = ("firmware", "driver", "os")
NVD_URL = "https://services.nvd.nist.gov/rest/json/cves/2.0"
SEV_ORDER = {"critical": 4, "high": 3, "medium": 2, "low": 1, "none": 0}


class UpdateError(Exception):
    pass


def sev_of(score: float | None) -> str:
    """CVSS-Qualitaet nach FIRST: 9.0+ kritisch, 7.0+ hoch, 4.0+ mittel, >0 niedrig."""
    if score is None:
        return "none"
    return "critical" if score >= 9 else "high" if score >= 7 else "medium" if score >= 4 else "low" if score > 0 else "none"


_VENDOR_SEV = {"critical": "critical", "important": "high", "moderate": "medium", "low": "low",
               "urgent": "high", "recommended": "medium", "optional": "low"}


def vendor_sev(text: str) -> str:
    return _VENDOR_SEV.get(str(text or "").strip().lower(), "none")


def find_cves(*texts: Any) -> list[str]:
    out: list[str] = []
    for t in texts:
        for m in CVE_RE.findall(str(t or "")):
            m = m.upper()
            if m not in out:
                out.append(m)
    return out


# ---------------------------------------------------------------- NVD
def _http_json(url: str, headers: dict, timeout: int = 20, ctx=None, data: bytes | None = None):
    req = urllib.request.Request(url, headers=dict(headers), data=data)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
            raw = r.read()
            return json.loads(raw.decode("utf-8") or "{}"), dict(r.headers)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None, {}
        raise UpdateError(f"HTTP {e.code} {url.split('?')[0]}") from e
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise UpdateError(f"{url.split('?')[0]}: {e}") from e


class NvdClient:
    """CVSS-Basiswerte aus der NVD (API 2.0). Reihenfolge: v4.0, v3.1, v3.0, v2. Cache auf Platte, gedrosselt
    (ohne API-Key 5 Abfragen/30 s, mit Key 50/30 s). 404/unbekannte CVE wird einen Tag gemerkt (score None)."""

    def __init__(self, api_key: str = "", cache_path: str | None = None, base_url: str = NVD_URL,
                 fetch: Callable[[str, dict], Any] | None = None, ttl: float = 7 * 86400, neg_ttl: float = 86400,
                 interval: float | None = None, sleep: Callable[[float], None] = time.sleep):
        self.api_key, self.cache_path, self.base_url = api_key, cache_path, base_url
        self.ttl, self.neg_ttl = ttl, neg_ttl
        self.interval = interval if interval is not None else (0.7 if api_key else 6.5)
        self._fetch = fetch or (lambda url, hdr: _http_json(url, hdr)[0])
        self._sleep = sleep
        self._lock = threading.Lock()
        self._last = 0.0
        self.cache: dict[str, dict] = {}
        if cache_path and os.path.exists(cache_path):
            try:
                with open(cache_path, encoding="utf-8") as f:
                    self.cache = json.load(f)
            except (OSError, ValueError):
                self.cache = {}

    @staticmethod
    def parse(doc: dict | None) -> float | None:
        try:
            m = doc["vulnerabilities"][0]["cve"]["metrics"]
        except (TypeError, KeyError, IndexError):
            return None
        for key in ("cvssMetricV40", "cvssMetricV31", "cvssMetricV30", "cvssMetricV2"):
            for e in m.get(key) or []:
                try:
                    return float(e["cvssData"]["baseScore"])
                except (KeyError, TypeError, ValueError):
                    continue
        return None

    def _save(self) -> None:
        if not self.cache_path:
            return
        try:
            tmp = self.cache_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.cache, f)
            os.replace(tmp, self.cache_path)
        except OSError:
            pass

    def _fresh(self, e: dict | None) -> bool:
        return bool(e) and time.time() - e.get("ts", 0) < (self.ttl if e.get("score") is not None else self.neg_ttl)

    def score(self, cve: str) -> float | None:
        """Wirft UpdateError bei Netzwerk-/HTTP-Fehlern (dann nichts cachen)."""
        cve = cve.upper()
        with self._lock:
            e = self.cache.get(cve)
            if self._fresh(e):
                return e["score"]
            wait = self._last + self.interval - time.time()
            if wait > 0:
                self._sleep(wait)
            self._last = time.time()
            hdr = {"Accept": "application/json", "User-Agent": "virtualisierungs-toolbox"}
            if self.api_key:
                hdr["apiKey"] = self.api_key
            doc = self._fetch(f"{self.base_url}?cveId={cve}", hdr)
            sc = self.parse(doc)
            self.cache[cve] = {"score": sc, "ts": time.time()}
            return sc

    def scores(self, ids: list[str], progress: Callable[[int, int], None] | None = None) -> tuple[dict[str, float | None], str]:
        """Rueckgabe ({cve: score|None}, fehler). Bei einem Netzwerkfehler wird abgebrochen; was bis dahin bekannt ist, bleibt."""
        out: dict[str, float | None] = {}
        err = ""
        ids = sorted({i.upper() for i in ids})
        try:
            for n, c in enumerate(ids, 1):
                out[c] = self.score(c)
                if progress:
                    progress(n, len(ids))
        except UpdateError as e:
            err = str(e)
        finally:
            with self._lock:
                self._save()
        return out, err


# ---------------------------------------------------------------- Dell OME
class OmeClient:
    """Dell OpenManage Enterprise (REST). Liest die Compliance-Berichte aller Baselines (Menue Firmware/Treiber in OME).
    Feldnamen nach der OME-REST-Dokumentation; UNGETESTET gegen eine echte OME - bei Abweichungen _ome_item() anpassen."""

    def __init__(self, url: str, user: str, password: str, verify: bool | str = True, fetch=None, post=None):
        self.url = url.rstrip("/")
        self.user, self.password = user, password
        self.ctx = ssl.create_default_context(cafile=verify) if isinstance(verify, str) else (ssl.create_default_context() if verify else ssl._create_unverified_context())  # noqa: S323
        self._fetch, self._post = fetch, post

    @property
    def configured(self) -> bool:
        return bool(self.url and self.user and self.password)

    def _token(self) -> str:
        body = json.dumps({"UserName": self.user, "Password": self.password, "SessionType": "API"}).encode()
        if self._post:
            return self._post(self.url + "/api/SessionService/Sessions", body)
        req = urllib.request.Request(self.url + "/api/SessionService/Sessions", data=body, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30, context=self.ctx) as r:
                tok = r.headers.get("X-Auth-Token")
        except (urllib.error.URLError, OSError) as e:
            raise UpdateError(f"OME-Anmeldung: {e}") from e
        if not tok:
            raise UpdateError("OME: kein X-Auth-Token erhalten")
        return tok

    def _get(self, path: str, token: str):
        if self._fetch:
            return self._fetch(self.url + path, token)
        doc, _ = _http_json(self.url + path, {"X-Auth-Token": token, "Accept": "application/json"}, timeout=60, ctx=self.ctx)
        return doc

    def _paged(self, path: str, token: str) -> list[dict]:
        out: list[dict] = []
        nxt: str | None = path + ("&" if "?" in path else "?") + "$top=200"
        guard = 0
        while nxt and guard < 200:
            d = self._get(nxt, token) or {}
            out += d.get("value", [])
            nxt = d.get("@odata.nextLink")
            guard += 1
        return out

    def compliance(self) -> list[dict]:
        """Rohdaten: je Geraet {name, tag, model, components:[...]} aus allen Baselines."""
        tok = self._token()
        devs: dict[str, dict] = {}
        for b in self._paged("/api/UpdateService/Baselines", tok):
            bid = b.get("Id")
            for r in self._paged(f"/api/UpdateService/Baselines({bid})/DeviceComplianceReports", tok):
                key = str(r.get("ServiceTag") or r.get("DeviceName") or r.get("DeviceId"))
                d = devs.setdefault(key, {"name": str(r.get("DeviceName") or ""), "tag": str(r.get("ServiceTag") or ""),
                                          "model": str(r.get("DeviceModel") or ""), "components": []})
                d["components"] += r.get("ComponentComplianceReports") or []
        return list(devs.values())


def ome_items(devices: list[dict], hostmap: dict[str, dict], fw_cves: list[dict] | None = None) -> tuple[list[dict], list[str]]:
    """OME-Compliance -> Update-Eintraege. hostmap: kleingeschriebener Kurzname -> {system, platform, cluster}.
    Rueckgabe (Eintraege, nicht zugeordnete OME-Geraete)."""
    items: list[dict] = []
    unmatched: list[str] = []
    for dv in devices:
        short = (dv.get("name") or "").split(".")[0].lower()
        h = hostmap.get(short) or hostmap.get((dv.get("tag") or "").lower())
        if not h:
            unmatched.append(dv.get("name") or dv.get("tag") or "?")
        for c in dv.get("components", []):
            act = str(c.get("UpdateAction") or "").upper()
            if act != "UPGRADE" and not (not act and str(c.get("ComplianceStatus") or "").upper() in ("CRITICAL", "WARNING")):
                continue
            name = str(c.get("Name") or c.get("SourceName") or "?")
            kind = "driver" if re.search(r"driver|treiber|DRVR", f"{c.get('Path', '')} {c.get('ComponentType', '')} {name}", re.I) else "firmware"
            cves = find_cves(c.get("ImpactAssessment"), c.get("Description"), name)
            for fc in fw_cves or []:
                try:
                    if re.search(fc["match"], name, re.I):
                        cves += [x for x in find_cves(*fc.get("cves", [])) if x not in cves]
                except re.error:
                    continue
            items.append({"category": kind, "system": h["system"] if h else (dv.get("name") or dv.get("tag")), "sys_kind": "host",
                          "platform": h["platform"] if h else "", "cluster": h["cluster"] if h else "",
                          "title": name, "id": str(c.get("Id") or ""), "installed": str(c.get("CurrentVersion") or ""),
                          "available": str(c.get("Version") or c.get("TargetVersion") or ""), "source": "Dell OME",
                          "vendor_sev": str(c.get("Criticality") or ""), "reboot": bool(c.get("RebootRequired")), "cves": cves})
    return items, unmatched


# ---------------------------------------------------------------- Windows Update
def wu_items(res: dict, platform: str, cluster_of: dict[str, str], sys_kind: str) -> list[dict]:
    """Ausgabe von ps/updates.ps1 (op scan) -> Eintraege. res = {results:[{node, build, updates:[...]}], failed:[...]}"""
    items: list[dict] = []
    for r in res.get("results", []):
        node = str(r.get("node", ""))
        for u in r.get("updates", []):
            drv = int(u.get("type", 1)) == 2
            kb = ", ".join(f"KB{k}" for k in u.get("kb", []) if k)
            items.append({"category": "driver" if drv else "os", "system": node, "sys_kind": sys_kind, "platform": platform,
                          "cluster": cluster_of.get(node.lower(), ""), "title": str(u.get("title", "")),
                          "id": kb or str(u.get("id", "")), "installed": str(r.get("build", "")) if not drv else str(u.get("driver_ver", "")),
                          "available": str(u.get("driver_date", "")) if drv else "", "source": "Windows Update",
                          "vendor_sev": str(u.get("msrc", "")), "reboot": bool(u.get("reboot")),
                          "cves": find_cves(*(u.get("cves") or []))})
    return items


# ---------------------------------------------------------------- ESXi
def esxi_items(hosts: list[dict], builds: dict, platform: str) -> list[dict]:
    """hosts: [{name, cluster, version, build}], builds: {"8.0": {"releases": [{"build": N, "name": "...", "fixes": ["CVE-.."]}]}}.
    Fehlt dem Host mindestens ein Release, gibt es EINEN Eintrag mit der Summe der CVEs aller neueren Releases."""
    items: list[dict] = []
    for h in hosts:
        mm = ".".join(str(h.get("version", "")).split(".")[:2])
        rel = sorted((builds.get(mm) or {}).get("releases", []), key=lambda r: int(r["build"]))
        try:
            cur = int(h.get("build") or 0)
        except ValueError:
            cur = 0
        newer = [r for r in rel if int(r["build"]) > cur]
        if not newer:
            continue
        cves: list[str] = []
        for r in newer:
            cves += [c for c in find_cves(*r.get("fixes", [])) if c not in cves]
        items.append({"category": "os", "system": h["name"], "sys_kind": "host", "platform": platform, "cluster": h.get("cluster") or "",
                      "title": f"ESXi {h.get('version', '')} -> {newer[-1].get('name', newer[-1]['build'])}", "id": str(newer[-1]["build"]),
                      "installed": f"build {cur}", "available": f"build {newer[-1]['build']}", "source": "ESXi-Builds",
                      "vendor_sev": "", "reboot": True, "cves": cves})
    return items


# ---------------------------------------------------------------- Anreicherung / Auswertung
def enrich(items: list[dict], scores: dict[str, float | None]) -> list[dict]:
    """Haengt je CVE Score/Stufe an; Eintrag-Score = Maximum. Ohne CVSS-Wert dient die Herstellerstufe (MSRC/Dell) als Ersatz."""
    for it in items:
        cv = [{"id": c, "score": scores.get(c), "sev": sev_of(scores.get(c))} for c in it.get("cves", [])]
        known = [c["score"] for c in cv if c["score"] is not None]
        it["cves"] = sorted(cv, key=lambda c: -(c["score"] if c["score"] is not None else -1))
        if known:
            it["score"], it["sev"], it["sev_src"] = max(known), sev_of(max(known)), "cvss"
        else:
            vs = vendor_sev(it.get("vendor_sev", ""))
            it["score"], it["sev"], it["sev_src"] = None, vs, ("vendor" if vs != "none" else "")
    return items


def summarize(items: list[dict]) -> dict:
    out: dict[str, dict] = {c: {"total": 0, "critical": 0, "high": 0, "medium": 0, "low": 0, "none": 0, "systems": 0} for c in CATEGORIES}
    seen: dict[str, set] = {c: set() for c in CATEGORIES}
    for it in items:
        s = out[it["category"]]
        s["total"] += 1
        s[it.get("sev", "none")] += 1
        seen[it["category"]].add((it["platform"], it["system"]))
    for c in CATEGORIES:
        out[c]["systems"] = len(seen[c])
    return out


def load_json_file(path: str | None, default: Any) -> Any:
    if not path:
        return default
    try:
        with open(path, encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default
