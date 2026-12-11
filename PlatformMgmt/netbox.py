"""NetBox-Client (nur lesend, REST-API) fuer den NetBox -> SCVMM-Import. Der Token kommt aus Umgebung/Datei des Servers, nie aus dem Browser."""
from __future__ import annotations

import json
import os
import re
import ssl
import urllib.error
import urllib.parse
import urllib.request

import core

DEFAULT_TENANT_MAP = {"Meyer Werft": "MW", "Hamburg Sued": "HSUD", "CDN": "CGI", "BMC Tools": "CGI", "eSupport": "CGI"}


class NetboxError(Exception):
    pass


class Netbox:
    def __init__(self, url: str, token: str, tenant_map: dict[str, str] | None = None, verify: bool | str = True, timeout: int = 30,
                 opener=None):
        self.base = url.rstrip("/")
        if not self.base.endswith("/api"):
            self.base += "/api"
        self.token = token
        self.tenant_map = dict(DEFAULT_TENANT_MAP if tenant_map is None else tenant_map)
        self.timeout = timeout
        self._opener = opener            # Tests: Callable(url, headers) -> dict
        ctx = ssl.create_default_context(cafile=verify if isinstance(verify, str) else None)
        if verify is False:
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
        self._ctx = ctx

    @property
    def configured(self) -> bool:
        return bool(self.base and self.token)

    def get(self, path: str):
        url = self.base + "/" + path.lstrip("/")
        hdr = {"Authorization": f"Token {self.token}", "Accept": "application/json"}
        if self._opener:
            return self._opener(url, hdr)
        req = urllib.request.Request(url, headers=hdr)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout, context=self._ctx) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raise NetboxError(f"HTTP {e.code} {e.reason}") from e
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise NetboxError(str(e)) from e

    def status(self) -> str:
        return str(self.get("status/").get("netbox-version", ""))

    def mapped_tenant(self, tenant: str) -> str:
        return self.tenant_map.get(tenant, tenant)

    def load_vlans(self, raw: str, mode: str) -> tuple[list[dict], list[dict]]:
        """mode: vid | id | name. Rueckgabe (Zeilen, Meldungen[{code, ...}])."""
        items = [x.strip() for x in (re.split(r"[,;]+", raw) if mode == "name" else re.split(r"[,;\s]+", raw)) if x.strip()]
        msgs: list[dict] = []
        vlans: list[dict] = []
        for i in items[:100]:
            e = urllib.parse.quote(i, safe="")
            try:
                if mode == "id":
                    vlans.append(self.get(f"ipam/vlans/{e}/"))
                elif mode == "name":
                    vlans += self.get(f"ipam/vlans/?name={e}&limit=200").get("results", [])
                else:
                    vlans += self.get(f"ipam/vlans/?vid={e}&limit=200").get("results", [])
            except NetboxError as ex:
                msgs.append({"code": "fetchfail", "a": i, "b": str(ex)})
        rows: list[dict] = []
        for v in vlans:
            prefix = None
            try:
                allp = [p["prefix"] for p in self.get(f"ipam/prefixes/?vlan_id={v['id']}").get("results", []) if p.get("prefix")]
                v4 = [p for p in allp if ":" not in p]
                if len(allp) > len(v4):
                    msgs.append({"code": "ipv6", "a": v.get("name"), "b": v["id"]})
                if len(v4) > 1:
                    msgs.append({"code": "multi", "a": v.get("name"), "b": v["id"], "c": len(v4), "d": v4[0]})
                prefix = v4[0] if v4 else None
            except NetboxError as ex:
                msgs.append({"code": "prefixfail", "a": v["id"], "b": str(ex)})
            tenant = self.mapped_tenant(str((v.get("tenant") or {}).get("name") or ""))
            if not prefix:
                msgs.append({"code": "noprefix", "a": v.get("name"), "b": v["id"]})
            if not tenant:
                msgs.append({"code": "notenant", "a": v.get("name"), "b": v["id"]})
            ok = bool(prefix and tenant and core.valid_prefix(prefix))
            rows.append({"id": v["id"], "tenant": tenant, "name": v.get("name", ""), "vid": v.get("vid"), "prefix": prefix or "",
                         "status": (v.get("status") or {}).get("value", ""), "role": (v.get("role") or {}).get("name", ""),
                         "group": (v.get("group") or {}).get("name", ""), "description": v.get("description", ""), "ok": ok})
        return rows, msgs


def plan_networks(rows: list[dict]) -> list[dict]:
    """Zeilen aus dem Browser -> SCVMM-Objektnamen/IP-Bereich (serverseitig neu berechnet, nicht vom Browser uebernommen)."""
    out = []
    for r in rows:
        prefix = str(r.get("prefix", ""))
        if not core.valid_prefix(prefix):
            raise ValueError(f"bad prefix {prefix!r}")
        vid = int(r["vid"])
        if not (1 <= vid <= 4094):
            raise ValueError("bad vlan id")
        tenant, name = str(r.get("tenant", "")), str(r.get("name", ""))
        if not re.fullmatch(r"[A-Za-z0-9._\- ]{1,64}", tenant) or not re.fullmatch(r"[A-Za-z0-9._\- ]{1,64}", name):
            raise ValueError("bad name")
        n = core.nb_names(tenant, name, vid)
        n.update(prefix=prefix, vid=vid, **core.subnet_range(prefix))
        out.append(n)
    return out


def from_env(url: str | None, token_file: str | None, tenant_map_file: str | None, verify: bool | str) -> Netbox | None:
    url = url or os.environ.get("NETBOX_URL", "")
    token = os.environ.get("NETBOX_TOKEN", "")
    if not token and token_file and os.path.isfile(token_file):
        with open(token_file, encoding="utf-8-sig") as f:
            token = f.read().strip()
    if not url:
        return None
    tmap = None
    if tenant_map_file and os.path.isfile(tenant_map_file):
        with open(tenant_map_file, encoding="utf-8") as f:
            tmap = {str(k): str(v) for k, v in json.load(f).items()}
    return Netbox(url, token, tmap, verify)
