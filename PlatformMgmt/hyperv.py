"""SCVMM- und Hyper-V-Anbindung ueber Remote-PowerShell (siehe psremote.py, ps/*.ps1).

scvmm:<server>  -> die Skripte laufen auf dem SCVMM-Server selbst (Modul VirtualMachineManager).
hv:<cluster|host> -> die Skripte laufen auf einem Verwaltungs-Host (Gateway, Standard: erster scvmm:-Eintrag) und erreichen die
                    Hyper-V-Knoten per Invoke-Command (zweiter Hop: CredSSP/Delegierung oder hop_user/hop_password).
Die Verbindungsobjekte haben dieselbe Schnittstelle wie VsphereConn (info, read_capacity, list_vms, get_vm, ...), damit server.py
fuer alle Typen gleich arbeitet. Rollen/Affinitaet/NetBox/Node-Setup haben typspezifische Methoden (siehe server.py)."""
from __future__ import annotations

from typing import Any, Callable

from demo import AuthError, ConnError
from psremote import PsAuthError, PsError, PsRemote, PsSettings


def _raw_from(kind: str, vc: str, c: dict) -> dict:
    hosts = c["hosts"]
    act = [h for h in hosts if h.get("up")]
    cores = [int(h["cores"]) for h in act]
    thr = [int(h["threads"]) for h in act]
    ram = [float(h["ram_gb"]) for h in act]
    return {
        "type": kind, "rz": [], "grp_names": [], "vc": vc, "cluster": c["name"], "hosts": len(hosts), "act": len(act),
        "cores_tot": sum(cores), "cores_max": max(cores, default=0), "thr_tot": sum(thr), "thr_max": max(thr, default=0),
        "ram_tot": sum(ram), "ram_max": max(ram, default=0.0), "host_rams": ram,
        "cpu_on": int(c["cpu_on"]), "ram_on": float(c["ram_on"]), "cpu_all": int(c["cpu_all"]), "ram_all": float(c["ram_all"]),
        "vms_on": int(c["vms_on"]), "vms_all": int(c["vms_all"]),
    }


def _vm_out(vm: dict, vc: str, kind: str) -> dict:
    out = dict(vm)
    out["vc"] = vc
    out["type"] = kind
    out["id"] = f"{vc}:{vm['id']}"
    return out


class PsConn:
    kind = "scvmm"
    script = "scvmm"

    def __init__(self, name: str, remote: PsRemote, s: PsSettings, host: str, user: str, pwd: str):
        self.name = name
        self.remote, self.s = remote, s
        self.host, self._user, self._pwd = host, user, pwd
        self.version = ""
        self.build = ""
        self.is_cluster = True
        self.nodes: list[str] = []
        self.tpl_folder = s.tpl_folder

    # ---- Transport
    def _args(self, op: str, **kw) -> dict:
        a: dict[str, Any] = {"op": op, "hop_user": self.s.hop_user, "hop_pwd": self.s.hop_password}
        a.update(kw)
        return a

    def _call(self, op: str, **kw) -> Any:
        return self.remote.run(self.host, self._user, self._pwd, self.script, self._args(op, **kw))

    def _call_script(self, script: str, op: str, **kw) -> Any:
        return self.remote.run(self.host, self._user, self._pwd, script, self._args(op, **kw))

    def info(self) -> dict:
        return {"version": self.version, "build": self.build}

    def close(self) -> None:
        pass

    # ---- Kapazitaet / VMs
    def read_capacity(self) -> list[dict]:
        return [_raw_from(self.kind, self.name, c) for c in self._call("capacity")["clusters"]]

    def list_vms(self, query: str, limit: int = 50) -> list[dict]:
        return [_vm_out(v, self.name, self.kind) for v in self._call("list_vms", q=query, limit=limit)["vms"]]

    def get_vm(self, vm_id: str) -> dict | None:
        raw = vm_id.split(":", 1)[1] if ":" in vm_id else vm_id
        vm = self._call("get_vm", id=raw)["vm"]
        return _vm_out(vm, self.name, self.kind) if vm else None

    @staticmethod
    def _rid(vm_id: str) -> str:
        return vm_id.split(":", 1)[1] if ":" in vm_id else vm_id

    def resize_vm(self, vm_id: str, cpu: int, ram_gb: int) -> None:
        self._call("resize", id=self._rid(vm_id), cpu=int(cpu), ram_gb=int(ram_gb))

    def shutdown_guest(self, vm_id: str) -> None:
        self._call("shutdown", id=self._rid(vm_id))

    def power_state(self, vm_id: str) -> str:
        return self._call("power_state", id=self._rid(vm_id))["power"]

    def power_on(self, vm_id: str) -> None:
        self._call("power_on", id=self._rid(vm_id))

    def capabilities(self, user: str, groups: list[str], rights: dict) -> set[str]:
        import core
        try:
            if self.kind == "scvmm":
                return core.caps_scvmm(self.roles()["roles"], user, groups, rights)
            return core.caps_hv(self.roles()["groups"], user, groups, rights)
        except Exception:  # noqa: BLE001
            return {"view"}

    def user_groups(self, user: str) -> list[str]:
        """Gruppennamen (sAMAccountName) des Benutzers - fuer die Menue-Berechtigungen."""
        return list(self._call("user_groups", user=user)["groups"])

    # ---- AD-Gruppensuche
    def domains(self) -> list[str]:
        self._doms = self._call("ad_domains")["domains"]
        return [d["name"] for d in self._doms]

    def search_groups(self, domain: str, query: str) -> list[dict]:
        doms = getattr(self, "_doms", None) or self._call("ad_domains")["domains"]
        dns = next((d["dns"] for d in doms if d["name"].lower() == domain.lower()), domain)
        return self._call("ad_groups", domain=domain, dns=dns, q=query)["groups"]

    # ---- Deployment
    def deploy_overview(self) -> dict:
        return self._call("deploy_overview")

    def deploy_options(self, cluster: str, tpl_folder: str | None = None) -> dict:
        if tpl_folder:
            self.tpl_folder = tpl_folder
        o = self._call("deploy_options", cluster=cluster, tpl_folder=self.tpl_folder)
        if o.get("tpl_folder"):
            self.tpl_folder = o["tpl_folder"]
        return o

    def deploy_info(self, cluster: str, template: str, datastore: str, names: list[str]) -> dict:
        path = (self.tpl_folder.rstrip("\\") + "\\" + template) if (self.kind == "hv" and template) else ""
        return self._call("deploy_info", cluster=cluster, template=template, datastore=datastore, names=names, tpl_path=path)

    def deploy_vm(self, p: dict) -> None:
        self._call("deploy_vm", cluster=p["cluster"], template=p["template"], datastore=p["datastore"], name=p["name"],
                   network=p.get("network", ""), cpu=int(p["cpu"]), ram=int(p["ram"]), power=bool(p.get("power")),
                   notes=p.get("notes", ""), ha=bool(p.get("ha")), generation=int(p.get("generation") or 2),
                   tpl_folder=self.tpl_folder)

    # ---- Rolling Host-Update (siehe hostupdate.py): kurze PowerShell-Operationen
    def hu_clusters(self) -> list[dict]:
        """Cluster mit mindestens 2 Knoten: [{cluster, nodes:[FQDN/Name]}]."""
        by: dict[str, list[str]] = {}
        for h in self.update_hosts():
            by.setdefault(h["cluster"], []).append(h["name"])
        if self.kind == "hv" and not self.is_cluster:
            return []
        return [{"cluster": c, "nodes": n} for c, n in by.items() if len(n) >= 2]

    def hu(self, op: str, cluster: str, nodes: list[str], **kw) -> Any:
        return self._call_script("hostupdate", op, platform=self.kind, cluster=cluster, cl_nodes=nodes, **kw)

    # ---- Update-Uebersicht (lesend)
    def update_hosts(self) -> list[dict]:
        """[{name, cluster}] aller Hosts dieser Verbindung."""
        if self.kind == "scvmm":
            return [{"name": h["name"], "cluster": h["cluster"]} for h in self._call("hosts")["hosts"]]
        return [{"name": n, "cluster": self.name} for n in (self.nodes or [self.name])]

    def update_scan(self, include_vms: bool = False, vm_limit: int = 300) -> dict:
        """Windows-Update-Suche auf Hosts (und optional laufenden Windows-VMs). Rueckgabe {items, failed, skipped}."""
        from updates import wu_items
        hosts = self.update_hosts()
        cl = {h["name"].split(".")[0].lower(): h["cluster"] for h in hosts}
        vms: list[dict] = []
        skipped = 0
        if include_vms:
            for v in self._call("list_vms", q="", limit=5000)["vms"]:
                g = str(v.get("guest_os", "")).lower()
                if v.get("power") == "poweredOn" and (not g or "windows" in g):
                    vms.append(v)
                else:
                    skipped += 1
            if len(vms) > vm_limit:
                skipped += len(vms) - vm_limit
                vms = vms[:vm_limit]
            for v in vms:
                cl[v["name"].split(".")[0].lower()] = v.get("cluster") or ""
        r = self._call_script("updates", "scan", hosts=[h["name"] for h in hosts], vms=[v["name"] for v in vms])
        items = wu_items(r["hosts"], self.name, cl, "host") + wu_items(r["vms"], self.name, cl, "vm")
        return {"items": items, "failed": list(r["hosts"].get("failed", [])) + list(r["vms"].get("failed", [])), "skipped": skipped,
                "hosts": [dict(h, system=h["name"].split(".")[0].lower()) for h in hosts]}

    # ---- Node Setup (laeuft auf dem Verwaltungs-Host)
    def node_setup(self, host: str, scvmm: str, source: str, options: dict, on_line: Callable[[str], None]) -> None:
        args = self._args("node_setup", host=host, scvmm=scvmm, source=source, options=options)
        self.remote.stream(self.host, self._user, self._pwd, "nodesetup", args, on_line)


class ScvmmConn(PsConn):
    kind = "scvmm"
    script = "scvmm"
    can_affinity = True
    can_netbox = True

    def _args(self, op: str, **kw) -> dict:
        return super()._args(op, vmm=self.name, **kw)

    # ---- Rollen (SCVMM User Roles)
    def roles(self) -> dict:
        return self._call("roles")

    def create_role(self, name: str, profile: str, description: str) -> None:
        self._call("role_create", name=name, profile=profile, description=description)

    def fix_scope(self, name: str) -> None:
        self._call("role_scope", name=name)

    def role_member(self, name: str, principal: str, add: bool) -> None:
        self._call("role_member", name=name, principal=principal, add=bool(add))

    # ---- Affinitaet
    def aff_clusters(self) -> list[str]:
        return self._call("aff_clusters")["clusters"]

    def aff_state(self, cluster: str) -> dict:
        d = self._call("aff_vms", cluster=cluster)
        rules: list[dict] = []
        by_as: dict[str, list[str]] = {}
        for v in d["vms"]:
            for a in v.get("availability_sets", []):
                by_as.setdefault(a, []).append(v["name"])
        for n in sorted(by_as):
            rules.append({"kind": "AS", "name": n, "rule_type": "DifferentNode", "members": sorted(by_as[n])})
        for r in d["cluster_rules"]:
            rules.append({"kind": "CL", "name": r["name"], "rule_type": r["rule_type"], "members": list(r["groups"])})
        return {"vms": d["vms"], "rules": rules, "cluster_mode": d["cluster_mode"], "as_names": d["availability_set_names"]}

    def aff_apply(self, cluster: str, vm_ids: list[str], mode: str, name: str) -> list[dict]:
        return self._call("aff_apply", cluster=cluster, vm_ids=vm_ids, mode=mode, name=name)["log"]

    def aff_remove(self, cluster: str, kind: str, name: str, vm: str, vm_id: str) -> None:
        self._call("aff_remove", cluster=cluster, kind=kind, name=name, vm=vm, vm_id=vm_id)

    def aff_delete_rule(self, cluster: str, name: str) -> None:
        self._call("aff_delete_rule", cluster=cluster, name=name)

    # ---- NetBox -> Netzwerke
    def net_check(self, networks: list[dict]) -> list[str]:
        return self._call("net_check", networks=networks)["existing"]

    def net_create(self, networks: list[dict], uplinks: list[str]) -> list[dict]:
        return self._call("net_create", networks=networks, uplinks=uplinks)["log"]


class HvConn(PsConn):
    kind = "hv"
    script = "hv"
    can_affinity = False
    can_netbox = False

    def _args(self, op: str, **kw) -> dict:
        return super()._args(op, target=self.name, nodes=self.nodes, is_cluster=self.is_cluster, **kw)

    def roles(self) -> dict:
        return self._call("roles", sids=self.sids)

    sids: list[str] = []

    def group_member(self, sid: str, principal: str, add: bool) -> None:
        self._call("group_member", sid=sid, principal=principal, add=bool(add))


class HyperVBackend:
    """Fabrik fuer ScvmmConn/HvConn. login() prueft die Erreichbarkeit mit den konfigurierten bzw. den Zugangsdaten des Admins."""

    def __init__(self, settings: PsSettings, remote: PsRemote | None = None, sids: list[str] | None = None):
        self.s = settings
        self.remote = remote or PsRemote(settings)
        self.sids = sids or []
        self.gateway = settings.gateway

    def set_gateway(self, name: str) -> None:
        if not self.gateway:
            self.gateway = name

    def _creds(self, user: str, pwd: str) -> tuple[str, str]:
        return (self.s.user, self.s.password) if self.s.user else (user, pwd)

    def login(self, entry: dict, user: str, pwd: str):
        name, kind = entry["name"], entry["type"]
        u, p = self._creds(user, pwd)
        try:
            if kind == "scvmm":
                conn: PsConn = ScvmmConn(name, self.remote, self.s, name, u, p)
                conn.version = str(conn._call("info").get("version", ""))
            else:
                gw = self.gateway or name
                conn = HvConn(name, self.remote, self.s, gw, u, p)
                conn.sids = self.sids
                r = conn._call("info")
                conn.nodes, conn.is_cluster, conn.version = list(r["nodes"]), bool(r["is_cluster"]), str(r["version"])
        except PsAuthError as e:
            raise AuthError(str(e)) from e
        except PsError as e:
            raise ConnError(str(e)) from e
        return conn
