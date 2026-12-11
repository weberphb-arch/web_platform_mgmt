"""Demo-Backend mit erfundenen Daten (--demo): zum Ausprobieren der Oberflaeche ohne vCenter."""
from __future__ import annotations

import random

from core import Matrix, short_name


class AuthError(Exception):
    pass


class ConnError(Exception):
    pass


_DEMO_VCS = {
    "vc01.demo.local": {
        "version": "8.0.3", "build": "24022515",
        "clusters": [  # name, hosts, cores/host, threads/host, ram GB/host, vms
            ("PROD-STD-01", 4, 32, 64, 512, 60),
            ("PROD-PERF-01", 3, 48, 96, 1024, 22),
            ("HANA-MAX-01", 3, 56, 112, 1024, 6),
            ("TEST-01", 2, 24, 48, 256, 14),
            ("PROD-WIN-STD-01", 4, 32, 64, 512, 30),
            ("PROD-UNIX-STD-01", 4, 32, 64, 512, 25),
        ],
    },
    "vc02.demo.local": {
        "version": "8.0.2", "build": "22617221",
        "clusters": [
            ("DEV-STD-02", 1, 32, 64, 384, 9),
            ("PROD-STD-02", 5, 40, 80, 768, 85),
            ("VDI-STD-01", 3, 32, 64, 512, 20),
            ("PROD-WIN-MIR-STD-02", 6, 32, 64, 512, 24),
        ],
    },
}
_DOWN = "vc03.demo.local"   # in der Demo bewusst nicht erreichbar


def _build_raw(vc: str, spec: dict, kind: str = "vcenter") -> tuple[list[dict], list[dict]]:
    rnd = random.Random(vc)
    raws, vms = [], []
    for ci, (name, nh, cores, thr, ram, nvm) in enumerate(spec["clusters"]):
        cpu_all = cpu_on = vms_on = 0
        ram_all = ram_on = 0.0
        for i in range(nvm):
            cpu = rnd.choice([1, 2, 2, 4, 4, 8, 8, 16])
            gb = cpu * rnd.choice([4, 4, 8, 8, 8, 32 if cpu <= 4 else 8])
            on = rnd.random() < 0.88
            vm = {"id": f"{vc}:vm-{ci}{i:03d}", "name": f"{name.split('-')[0].lower()}-app{ci}{i:02d}", "vc": vc,
                  "cpu": cpu, "ram_gb": float(gb), "power": "poweredOn" if on else "poweredOff", "cluster": name,
                  "hotadd_cpu": i % 2 == 0 and kind != "hv", "hotadd_ram": kind != "hv", "tools": i % 7 != 3, "type": kind,
                  "guest_os": ("Microsoft Windows 11 (64-bit)" if ("VDI" in name or i % 5 == 4) else
                               "Microsoft Windows Server 2022 (64-bit)" if i % 2 else "Red Hat Enterprise Linux 9 (64-bit)")}
            vms.append(vm)
            cpu_all += cpu; ram_all += gb
            if on:
                cpu_on += cpu; ram_on += gb; vms_on += 1
        rz = []
        if "MIR" in name.upper().split("-") and nh >= 2:
            half = nh // 2
            for gi, cnt in enumerate((half, nh - half)):
                rz.append({"name": f"RZ{gi + 1}_" + ("LEV", "DUS")[gi], "act": cnt, "cores_tot": cores * cnt, "cores_max": cores,
                           "thr_tot": thr * cnt, "thr_max": thr, "ram_tot": float(ram * cnt),
                           "ram_max": float(ram), "host_rams": [float(ram)] * cnt})
        site = {"PROD-STD-01": "LEV", "PROD-PERF-01": "DUS", "HANA-MAX-01": "LPZ", "PROD-STD-02": "TAU"}.get(name)
        raws.append({
            "grp_names": [f"{site}_Hosts"] if site else [],
            "type": kind, "rz": rz, "vc": vc, "cluster": name, "hosts": nh, "act": nh,
            "cores_tot": cores * nh, "cores_max": cores, "thr_tot": thr * nh, "thr_max": thr,
            "ram_tot": float(ram * nh), "ram_max": float(ram), "host_rams": [float(ram)] * nh,
            "cpu_on": cpu_on, "ram_on": ram_on, "cpu_all": cpu_all, "ram_all": ram_all,
            "vms_on": vms_on, "vms_all": nvm,
        })
    return raws, vms


# ---------------------------------------------------------------- Demo: Update-Uebersicht
DEMO_CVE_SCORES = {"CVE-2099-1001": 9.8, "CVE-2099-1002": 8.8, "CVE-2099-1003": 7.5, "CVE-2099-1004": 7.2, "CVE-2099-1005": 6.5,
                   "CVE-2099-1006": 5.9, "CVE-2099-1007": 5.3, "CVE-2099-1008": 4.3, "CVE-2099-1009": 3.7, "CVE-2099-1010": 2.1,
                   "CVE-2099-1011": 9.1, "CVE-2099-1012": 7.8}   # CVE-2099-1013 bewusst ohne Score
_DEMO_CVES = sorted(DEMO_CVE_SCORES) + ["CVE-2099-1013"]


def demo_nvd_fetch(url: str, hdr: dict):
    """Erfundene NVD-Antworten fuer --demo (CVE-2099-xxxx gibt es nicht wirklich)."""
    import re as _re
    m = _re.search(r"cveId=(CVE-\d{4}-\d+)", url)
    sc = DEMO_CVE_SCORES.get(m.group(1)) if m else None
    if sc is None:
        return {"vulnerabilities": []}
    return {"vulnerabilities": [{"cve": {"metrics": {"cvssMetricV31": [{"cvssData": {"baseScore": sc}}]}}}]}


def demo_hosts_of(kind: str, name: str) -> list[tuple[str, str]]:
    """[(Host, Cluster)] der Demo-Verbindung."""
    if kind == "hv":
        spec = _DEMO_HV[name]
        return [(n, spec["clusters"][0][0]) for n in spec["nodes"]]
    spec = _DEMO_VCS[name] if kind == "vcenter" else _DEMO_SCVMM[name]
    pre = "esx" if kind == "vcenter" else "hvh"
    return [(f"{pre}-{short_name(name)}-{ci + 1:02d}{i + 1:02d}", c[0]) for ci, c in enumerate(spec["clusters"]) for i in range(c[1])]


def demo_all_hosts() -> list[str]:
    return [h for k, d in (("vcenter", _DEMO_VCS), ("scvmm", _DEMO_SCVMM), ("hv", _DEMO_HV)) for n in d for h, _ in demo_hosts_of(k, n)]


def demo_ome_fetch(url: str, token: str):
    if url.split("?")[0].endswith("/Baselines"):
        return {"value": [{"Id": 1}]}
    if "DeviceComplianceReports" in url:
        rnd = random.Random("ome")
        devs = []
        for h in demo_all_hosts():
            if rnd.random() < 0.45:
                continue
            comps = [{"Id": rnd.randint(100, 999), "Name": nm, "CurrentVersion": cur, "Version": new, "UpdateAction": "UPGRADE",
                      "Criticality": cr, "RebootRequired": True, "ImpactAssessment": imp}
                     for nm, cur, new, cr, imp in rnd.sample([
                         ("BIOS", "2.14.1", "2.17.0", "Urgent", "Fixes " + _DEMO_CVES[rnd.randrange(12)]),
                         ("iDRAC with Lifecycle Controller", "7.00.00.171", "7.10.50.00", "Recommended", ""),
                         ("PERC H755 Firmware", "52.22.0", "52.26.0", "Recommended", "Fixes " + _DEMO_CVES[rnd.randrange(12)]),
                         ("Broadcom NetXtreme Driver", "22.5", "22.8", "Optional", ""),
                         ("Intel E810 Firmware", "4.20", "4.40", "Urgent", "Fixes " + _DEMO_CVES[rnd.randrange(12)] + " and " + _DEMO_CVES[12])], rnd.randint(1, 3))]
            devs.append({"DeviceName": h + ".demo.local", "ServiceTag": "DM" + "".join(rnd.choices("ABCDEFGH", k=5)), "DeviceModel": "PowerEdge R760",
                         "ComponentComplianceReports": comps})
        return {"value": devs}
    return {"value": []}


def demo_update_items(host: str, cluster: str, platform: str, vms: list[dict] | None = None) -> list[dict]:
    rnd = random.Random("upd" + host)
    items: list[dict] = []
    if host != "-":
        for i in range(rnd.choice((0, 1, 1, 2, 3))):
            kb = f"KB50{rnd.randint(30000, 39999)}"
            items.append({"category": "os", "system": host, "sys_kind": "host", "platform": platform, "cluster": cluster,
                          "title": f"2026-0{rnd.randint(1, 9)} Cumulative Update for Windows Server 2022 ({kb})", "id": kb,
                          "installed": "10.0.20348." + str(2000 + rnd.randint(0, 400)), "available": "", "source": "Windows Update",
                          "vendor_sev": rnd.choice(("Critical", "Important", "Moderate", "")), "reboot": True,
                          "cves": rnd.sample(_DEMO_CVES, rnd.choice((0, 1, 2, 4)))})
        if rnd.random() < 0.4:
            items.append({"category": "driver", "system": host, "sys_kind": "host", "platform": platform, "cluster": cluster,
                          "title": "Intel - Net - 1.2.3.4 (Intel E810 Network Adapter)", "id": "drv" + host[-3:], "installed": "", "available": "2026-02-11",
                          "source": "Windows Update", "vendor_sev": "", "reboot": False, "cves": []})
    for v in vms or []:
        r2 = random.Random("vm" + v["name"])
        if r2.random() < 0.5:
            kb = f"KB50{r2.randint(30000, 39999)}"
            items.append({"category": "os", "system": v["name"], "sys_kind": "vm", "platform": platform, "cluster": cluster,
                          "title": f"Security Update for Windows ({kb})", "id": kb, "installed": "10.0.20348.2000", "available": "",
                          "source": "Windows Update", "vendor_sev": "Important", "reboot": True,
                          "cves": r2.sample(_DEMO_CVES, r2.choice((1, 2)))})
    return items


class DemoConn:
    kind = "vcenter"
    can_affinity = False
    can_netbox = False

    def __init__(self, name: str, user: str):
        self.name = name
        self.user = user
        spec = _DEMO_VCS[name]
        self.version, self.build = spec["version"], spec["build"]
        self._raws, self._vms = _build_raw(name, spec)
        self._roles = None
        self._templates = ["tpl-rhel9", "tpl-win2022", "tpl-ubuntu2404"]

    def info(self) -> dict:
        return {"version": self.version, "build": self.build}

    def capabilities(self, user: str, groups: list[str], rights: dict) -> set[str]:
        """Demo: 'ro' darf nur lesen, 'dep' lesen/anpassen/deployen, alle anderen alles (was die Plattform kennt)."""
        allc = {"view", "resize", "deploy", "roles", "billing"} | ({"affinity", "network", "hostsetup", "hostupdate"} if self.kind == "scvmm" else {"hostsetup", "hostupdate", "roles"} if self.kind == "hv" else set())
        u = user.lower()
        return {"view"} if u == "ro" else ({"view", "resize", "deploy"} if u == "dep" else allc)

    def read_capacity(self) -> list[dict]:
        return [dict(r) for r in self._raws]

    def esxi_hosts(self) -> list[dict]:
        out = []
        for h, cl in demo_hosts_of("vcenter", self.name):
            rnd = random.Random(h)
            out.append({"name": h + ".demo.local", "cluster": cl, "version": "8.0.3", "build": rnd.choice(("24022515", "24022515", "23305546", "22348816"))})
        return out

    def list_vms(self, query: str, limit: int = 50) -> list[dict]:
        q = query.lower()
        return [dict(v) for v in self._vms if q in v["name"].lower()][:limit]

    def get_vm(self, vm_id: str) -> dict | None:
        for v in self._vms:
            if v["id"] == vm_id:
                return dict(v)
        return None

    def roles(self) -> dict:
        if self._roles is None:
            self._roles = self._gen_roles()
        r = self._roles
        return {"roles": [dict(x, privileges=list(x["privileges"])) for x in r["roles"]], "valid": set(r["valid"]),
                "perms": [dict(p) for p in r["perms"]], "root_ref": "Folder:root"}

    def _gen_roles(self) -> dict:
        matrix = Matrix()
        prefix = f"{short_name(self.name)}_Role_"
        rnd = random.Random(self.name + "roles")
        valid: set[str] = set()
        for r in matrix.rows:
            valid.update(r["privileges"])
        valid.update(["System.Anonymous", "System.View", "System.Read"])
        roles = []
        rid = 100
        for i, rn in enumerate(matrix.roles):
            name = prefix + rn.replace(" ", "")
            want = sorted(matrix.target_ids(i, False) & valid)
            k = rnd.random()
            rid += 1
            if k < 0.15:
                continue                                  # Rolle fehlt
            privs = list(want)
            if k < 0.35 and privs:
                privs.remove(privs[0])                    # Privilege fehlt
                privs.append("Extra.Demo.Privilege")      # und eins zuviel
            roles.append({"name": name, "id": rid, "system": False, "privileges": privs})
        roles.append({"name": "Admin", "id": -1, "system": True, "privileges": sorted(valid)})
        roles.append({"name": "ReadOnly", "id": -2, "system": True, "privileges": ["System.Anonymous", "System.View", "System.Read"]})
        roles.append({"name": "Team-Spezial", "id": 900, "system": False, "privileges": ["VirtualMachine.Interact.PowerOn"]})
        by = {r["name"]: r for r in roles}
        perms = []
        for rn, grp in (("PlatformAdmin", "DEMO\\vc-platform-admins"), ("ReadOnly", "DEMO\\vc-readonly"), ("LinuxAdmin", "DEMO\\vc-linux")):
            role = by.get(prefix + rn) or by.get(rn)
            if role:
                perms.append({"principal": grp, "group": True, "role_id": role["id"], "propagate": True, "entity": "Root", "entity_ref": "Folder:root"})
        perms.append({"principal": "DEMO\\svc-backup", "group": False, "role_id": 900, "propagate": False, "entity": "Root", "entity_ref": "Folder:root"})
        return {"roles": roles, "valid": valid, "perms": perms}

    # ---- Rollen aendern
    def create_role(self, name: str, privs: list[str]) -> int:
        self.roles()
        r = self._roles
        rid = max([x["id"] for x in r["roles"]] + [100]) + 1
        r["roles"].append({"name": name, "id": rid, "system": False, "privileges": list(privs)})
        return rid

    def update_role(self, role_id, name: str, privs: list[str]) -> None:
        self.roles()
        for x in self._roles["roles"]:
            if x["id"] == role_id:
                x["name"], x["privileges"] = name, list(privs)
                return
        raise RuntimeError("role not found")

    def set_permission(self, principal: str, role_id, propagate: bool) -> None:
        self.roles()
        perms = self._roles["perms"]
        perms[:] = [p for p in perms if not (p["principal"] == principal and p["entity_ref"] == "Folder:root")]
        perms.append({"principal": principal, "group": True, "role_id": role_id, "propagate": propagate,
                      "entity": "Root", "entity_ref": "Folder:root"})

    def remove_permission(self, principal: str, group: bool, entity_ref: str) -> None:
        self.roles()
        perms = self._roles["perms"]
        n = len(perms)
        perms[:] = [p for p in perms if not (p["principal"] == principal and p["group"] == group and p["entity_ref"] == entity_ref)]
        if len(perms) == n:
            raise RuntimeError("permission not found")

    def domains(self) -> list[str]:
        return ["DEMO", "vsphere.local"]

    def search_groups(self, domain: str, query: str) -> list[dict]:
        groups = ["vc-platform-admins", "vc-readonly", "vc-linux", "vc-windows", "vc-network", "vc-backup", "vc-sap", "dba-team"]
        q = query.lower()
        return [{"principal": f"{domain}\\{g}", "full_name": g.replace("-", " ").title()} for g in groups if q in g]

    def resize_vm(self, vm_id: str, cpu: int, ram_gb: int) -> None:
        vm = next((v for v in self._vms if v["id"] == vm_id), None)
        if vm is None:
            raise RuntimeError("VM not found")
        raw = next((r for r in self._raws if r["cluster"] == vm["cluster"]), None)
        d_cpu, d_ram = cpu - vm["cpu"], ram_gb - vm["ram_gb"]
        if raw is not None:
            raw["cpu_all"] += d_cpu; raw["ram_all"] += d_ram
            if vm["power"] == "poweredOn":
                raw["cpu_on"] += d_cpu; raw["ram_on"] += d_ram
        vm["cpu"], vm["ram_gb"] = cpu, float(ram_gb)

    def _vmx(self, vm_id: str) -> dict:
        vm = next((v for v in self._vms if v["id"] == vm_id), None)
        if vm is None:
            raise RuntimeError("VM not found")
        return vm

    def _on_counters(self, vm: dict, sign: int) -> None:
        raw = next((r for r in self._raws if r["cluster"] == vm["cluster"]), None)
        if raw is not None:
            raw["cpu_on"] += sign * vm["cpu"]; raw["ram_on"] += sign * vm["ram_gb"]; raw["vms_on"] += sign

    def shutdown_guest(self, vm_id: str) -> None:
        vm = self._vmx(vm_id)
        if not vm.get("tools"):
            raise RuntimeError("VMware Tools are not running")
        if vm["power"] == "poweredOn":
            vm["power"] = "poweredOff"
            self._on_counters(vm, -1)

    def power_state(self, vm_id: str) -> str:
        return self._vmx(vm_id)["power"]

    def power_on(self, vm_id: str) -> None:
        vm = self._vmx(vm_id)
        if vm["power"] != "poweredOn":
            vm["power"] = "poweredOn"
            self._on_counters(vm, 1)

    # ---- Deployment
    def deploy_overview(self) -> dict:
        return {"clusters": sorted(r["cluster"] for r in self._raws), "specs": ["Win-Domain", "Linux-Basic"]}

    def deploy_options(self, cluster: str) -> dict:
        if not any(r["cluster"] == cluster for r in self._raws):
            raise RuntimeError("cluster not found")
        return {
            "datastores": [{"name": f"ds-{cluster.lower()}-{i}", "free_gb": 4000 - i * 1300, "cap_gb": 8000} for i in range(3)],
            "networks": ["VLAN-100-Server", "VLAN-200-DMZ", "VLAN-300-Backup"],
            "templates": list(self._templates),
            "folders": [{"id": "vm", "path": "vm"}, {"id": "vm/Prod", "path": "vm/Prod"}, {"id": "vm/Test", "path": "vm/Test"}],
        }

    def deploy_info(self, cluster: str, template: str, datastore: str, names: list[str]) -> dict:
        have = {v["name"].lower() for v in self._vms}
        ds = next((d for d in self.deploy_options(cluster)["datastores"] if d["name"] == datastore), None)
        return {"existing": [n for n in names if n.lower() in have], "ds_free_gb": ds["free_gb"] if ds else None,
                "tpl_gb": 60.0, "drs": cluster != "TEST-01", "host": "esx-demo-01.local"}

    def deploy_vm(self, p: dict) -> None:
        raw = next((r for r in self._raws if r["cluster"] == p["cluster"]), None)
        if raw is None:
            raise RuntimeError("cluster not found")
        if any(v["name"].lower() == p["name"].lower() for v in self._vms):
            raise RuntimeError(f"VM {p['name']} already exists")
        if p["name"].lower().endswith("fail"):
            raise RuntimeError("Demo: simulated clone failure")
        on = bool(p.get("power"))
        self._vms.append({"id": f"{self.name}:vm-new{len(self._vms)}", "name": p["name"], "vc": self.name, "cpu": p["cpu"],
                          "ram_gb": float(p["ram"]), "power": "poweredOn" if on else "poweredOff", "cluster": p["cluster"]})
        raw["cpu_all"] += p["cpu"]; raw["ram_all"] += p["ram"]; raw["vms_all"] += 1
        if on:
            raw["cpu_on"] += p["cpu"]; raw["ram_on"] += p["ram"]; raw["vms_on"] += 1

    def close(self) -> None:
        pass


_DEMO_SCVMM = {
    "vmm01.demo.local": {"version": "10.22.1203.0", "clusters": [
        ("HV-PROD-STD-01", 6, 40, 80, 768, 70), ("HV-PROD-PERF-01", 4, 48, 96, 1024, 26),
        ("HV-TEST-01", 3, 24, 48, 384, 18), ("HV-WIN-MIR-STD-01", 6, 32, 64, 512, 30)]},
}
_DEMO_HV = {
    "hvcl01.demo.local": {"version": "10.0.20348", "nodes": ["hvn01", "hvn02", "hvn03"], "is_cluster": True,
                          "clusters": [("hvcl01-STD", 3, 32, 64, 512, 24)]},
    "hvsa01.demo.local": {"version": "10.0.20348", "nodes": ["hvsa01"], "is_cluster": False,
                          "clusters": [("hvsa01-STD", 1, 24, 48, 256, 8)]},
}
_DEMO_SCVMM_ROLES = [("Demo_Role_Team-Spezial", "Application Administrator", ["DEMO\\team-spezial"], True)]


class DemoPsConn(DemoConn):
    """Demo fuer SCVMM (kind='scvmm') und Hyper-V (kind='hv')."""
    can_netbox = False

    def __init__(self, kind: str, name: str, user: str):
        self.kind = kind
        self.can_affinity = kind == "scvmm"
        self.can_netbox = kind == "scvmm"
        self.name, self.user = name, user
        spec = (_DEMO_SCVMM if kind == "scvmm" else _DEMO_HV)[name]
        self.version, self.build = spec["version"], ""
        self.nodes = list(spec.get("nodes", []))
        self.is_cluster = spec.get("is_cluster", True)
        self._raws, self._vms = _build_raw(name, spec, kind)
        for v in self._vms:
            v["id"] = f"{name}:{v['id'].split(':', 1)[1]}"
        self._templates = ["w2022-std.vhdx", "rhel9.vhdx"]
        self._roles_data = None
        self._net: set[str] = set()
        self._rules: list[dict] = []
        self.tpl_folder = r"C:\ClusterStorage\Volume1\Templates"

    def update_hosts(self) -> list[dict]:
        return [{"name": h, "cluster": cl} for h, cl in demo_hosts_of(self.kind, self.name)]

    def update_scan(self, include_vms: bool = False, vm_limit: int = 300) -> dict:
        hosts = self.update_hosts()
        vms = [v for v in self._vms if v["power"] == "poweredOn" and "windows" in str(v.get("guest_os", "")).lower()] if include_vms else []
        vms = vms[:vm_limit]
        items: list[dict] = []
        for h in hosts:
            items += demo_update_items(h["name"], h["cluster"], self.name)
        for v in vms:
            items += demo_update_items("-", v.get("cluster") or "", self.name, [v])
        return {"items": items, "failed": ["vm-unreachable01"] if include_vms else [], "skipped": len(self._vms) - len(vms) if include_vms else 0,
                "hosts": [dict(h, system=h["name"].split(".")[0].lower()) for h in hosts]}

    # ---- Rolling Host-Update (Demo: simulierter Cluster, Hosts mit 'fail' im Namen scheitern bei der Dienstpruefung)
    def hu_clusters(self) -> list[dict]:
        by: dict[str, list[str]] = {}
        for h, cl in demo_hosts_of(self.kind, self.name):
            by.setdefault(cl, []).append(h)
        return [{"cluster": c, "nodes": n} for c, n in by.items() if len(n) >= 2]

    def hu(self, op: str, cluster: str, nodes: list[str], **kw):
        st = self.__dict__.setdefault("_hu", {})
        c = st.setdefault(cluster, {"nodes": {n.split(".")[0].lower(): {"state": "Up", "vms": 4, "polls": 0, "inst": 0, "boot": "b0", "up": 0} for n in nodes},
                                    "dummy": nodes[0].split(".")[0].lower()})
        node = str(kw.get("node", "")).split(".")[0].lower()
        n = c["nodes"].get(node)
        if op == "preflight":
            return {"nodes": [{"name": k, "state": v["state"]} for k, v in c["nodes"].items()],
                    "dummy": {"found": kw["dummy"] != "missing", "node": c["dummy"], "state": "Running"}, "ping": True,
                    "services": {h.split(".")[0].lower(): {s: "Running" for s in kw["services"]} for h in kw["hosts"]}}
        if op == "pending":
            return {"driver": 1 if n and n["inst"] == 0 else 0, "os": 2 if n and n["inst"] == 0 else 0}
        if op == "drain":
            n["state"], n["polls"] = "Paused", 0
            if c["dummy"] == node:
                c["dummy"] = next(k for k in c["nodes"] if k != node)
            return {"ok": True}
        if op == "drain_status":
            n["polls"] += 1
            return {"state": n["state"], "drain": "Completed", "vms": 0 if n["polls"] > 1 or n["state"] == "Up" else 2}
        if op == "install_start":
            n["inst"], n["polls"] = n["inst"] + 1, 0
            return {"ok": True}
        if op == "install_status":
            n["polls"] += 1
            if n["polls"] < 2:
                return {"done": False}
            return {"done": True, "installed": ["Intel NIC driver (demo)", "2026-12 Cumulative Update (demo)"] if n["inst"] == 1 else [], "failed": [],
                    "reboot": n["inst"] == 1, "pending": 0}
        if op == "boot_time":
            return {"boot": n["boot"]}
        if op == "reboot":
            n["boot"], n["up"] = n["boot"] + "x", 0
            return {"ok": True}
        if op == "node_up":
            n["up"] += 1
            return {"up": n["up"] > 1, "boot": n["boot"]}
        if op == "check":
            bad = "fail" in node
            return {"services": {s: ("Stopped" if bad and s == "vmms" else "Running") for s in kw["services"]}, "node_state": n["state"],
                    "critical": 0, "errors": 1, "samples": ["12:00:01 #1135: Cluster node was removed from the active membership (demo)"], "health": True}
        if op == "resume":
            n["state"], n["polls"] = "Up", 0
            return {"ok": True}
        if op == "move_vm":
            c["dummy"] = node
            return {"ok": True}
        if op == "vm_status":
            return {"found": True, "node": c["dummy"], "state": "Running"}
        if op == "ping":
            return {"ok": True}
        raise ValueError(op)

    def user_groups(self, user: str) -> list[str]:
        return ["Toolbox-Users"] if user.lower() == "ro" else ["Toolbox-Users", "Toolbox-Billing"]

    # ---- Rollen
    def _ensure_roles(self) -> dict:
        if self._roles_data is None:
            from core import RoleDefs
            defs = RoleDefs()
            if self.kind == "scvmm":
                pre = f"{short_name(self.name)}_Role_"
                rnd = random.Random(self.name + "r")
                roles = []
                for d in defs.roles:
                    k = rnd.random()
                    if k < 0.3:
                        continue
                    prof = d["profile"] if k > 0.4 else "ReadOnlyAdmin"
                    roles.append({"name": pre + d["name"].replace(" ", ""), "profile": prof, "members": [f"DEMO\\grp-{d['name'].lower().replace(' ', '-')}"],
                                  "scoped": d["profile"] == "Administrator" or k > 0.5})
                for n, p, m, sc in _DEMO_SCVMM_ROLES:
                    roles.append({"name": n, "profile": p, "members": list(m), "scoped": sc})
                self._roles_data = {"roles": roles}
            else:
                nodes = self.nodes or [self.name]
                groups = []
                for sid in defs.hv_sids:
                    nm = {n: ["DEMO\\hv-admins"] if sid.endswith("-544") else [] for n in nodes}
                    if sid.endswith("-578") and len(nodes) > 1:
                        nm[nodes[0]] = ["DEMO\\hv-ops"]          # bewusst abweichend: Knoten sind nicht gleich
                    groups.append({"sid": sid, "name": defs.hv_names.get(sid, sid), "nodes": nm})
                self._roles_data = {"groups": groups}
        return self._roles_data

    def roles(self) -> dict:
        import copy
        return copy.deepcopy(self._ensure_roles())

    def create_role(self, name: str, profile: str, description: str = "") -> None:
        d = self._ensure_roles()
        d["roles"].append({"name": name, "profile": profile, "members": [], "scoped": profile != "Administrator"})

    def fix_scope(self, name: str) -> None:
        for r in self._ensure_roles()["roles"]:
            if r["name"] == name:
                r["scoped"] = True
                return
        raise RuntimeError("role not found")

    def role_member(self, name: str, principal: str, add: bool) -> None:
        for r in self._ensure_roles()["roles"]:
            if r["name"] == name:
                r["members"] = [m for m in r["members"] if m.lower() != principal.lower()] + ([principal] if add else [])
                return
        raise RuntimeError("role not found")

    def group_member(self, sid: str, principal: str, add: bool) -> None:
        for g in self._ensure_roles()["groups"]:
            if g["sid"] == sid:
                for n in g["nodes"]:
                    g["nodes"][n] = [m for m in g["nodes"][n] if m.lower() != principal.lower()] + ([principal] if add else [])
                return
        raise RuntimeError("group not found")

    # ---- Anpassung: kein Hot-Add auf Hyper-V
    def list_vms(self, query: str, limit: int = 50) -> list[dict]:
        return [dict(v) for v in self._vms if query.lower() in v["name"].lower()][:limit]

    # ---- Deployment
    def deploy_overview(self) -> dict:
        return {"clusters": sorted(r["cluster"] for r in self._raws), "specs": []}

    def deploy_options(self, cluster: str, tpl_folder: str | None = None) -> dict:
        if not any(r["cluster"] == cluster for r in self._raws):
            raise RuntimeError("cluster not found")
        if tpl_folder:
            self.tpl_folder = tpl_folder
        return {"datastores": [{"name": f"C:\\ClusterStorage\\Volume{i + 1}", "free_gb": 3000 - i * 1100, "cap_gb": 6000} for i in range(2)],
                "networks": ["vSwitch-Prod", "vSwitch-DMZ"], "templates": list(self._templates), "folders": [],
                "hosts": self.nodes or [self.name], "is_cluster": self.is_cluster, "tpl_folder": self.tpl_folder}

    def deploy_info(self, cluster: str, template: str, datastore: str, names: list[str]) -> dict:
        have = {v["name"].lower() for v in self._vms}
        return {"existing": [n for n in names if n.lower() in have], "ds_free_gb": 3000.0, "tpl_gb": 40.0, "drs": True, "host": None,
                "is_cluster": self.is_cluster}

    def deploy_vm(self, p: dict) -> None:
        super().deploy_vm(p)
        self._vms[-1]["id"] = f"{self.name}:vm-new{len(self._vms)}"
        self._vms[-1]["type"] = self.kind

    def shutdown_guest(self, vm_id: str) -> None:
        vm = self._vmx(vm_id)
        if not vm.get("tools"):
            raise RuntimeError("Integration services not running")
        super().shutdown_guest(vm_id)

    # ---- Affinitaet (SCVMM)
    def aff_clusters(self) -> list[str]:
        return sorted(r["cluster"] for r in self._raws)

    def aff_state(self, cluster: str) -> dict:
        vms = [{"id": v["id"], "name": v["name"], "host": f"node{i % 3 + 1}", "availability_sets": v.get("_as", [])}
               for i, v in enumerate(self._vms) if v["cluster"] == cluster]
        rules: list[dict] = []
        by_as: dict[str, list[str]] = {}
        for v in vms:
            for a in v["availability_sets"]:
                by_as.setdefault(a, []).append(v["name"])
        for n in sorted(by_as):
            rules.append({"kind": "AS", "name": n, "rule_type": "DifferentNode", "members": sorted(by_as[n])})
        for r in self._rules:
            if r["cluster"] == cluster:
                rules.append({"kind": "CL", "name": r["name"], "rule_type": "SameNode", "members": list(r["groups"])})
        return {"vms": vms, "rules": rules, "cluster_mode": "Local", "as_names": sorted({a for v in vms for a in v["availability_sets"]})}

    def aff_apply(self, cluster: str, vm_ids: list[str], mode: str, name: str) -> list[dict]:
        log: list[dict] = []
        vms = [v for v in self._vms if v["id"] in vm_ids]
        if mode == "separate":
            for v in vms:
                if name in v.setdefault("_as", []):
                    log.append({"k": "VmAlready", "a": v["name"], "b": ""})
                else:
                    v["_as"].append(name)
                    log.append({"k": "VmAdded", "a": v["name"], "b": ""})
        else:
            r = next((x for x in self._rules if x["name"] == name and x["cluster"] == cluster), None)
            if r:
                log.append({"k": "RuleExists", "a": name, "b": ""})
            else:
                r = {"name": name, "cluster": cluster, "groups": []}
                self._rules.append(r)
                log.append({"k": "RuleCreated", "a": name, "b": ""})
            for v in vms:
                if v["name"] not in r["groups"]:
                    r["groups"].append(v["name"])
                log.append({"k": "GroupAdded", "a": v["name"], "b": ""})
        return log

    def aff_remove(self, cluster: str, kind: str, name: str, vm: str, vm_id: str) -> None:
        if kind == "AS":
            v = self._vmx(vm_id)
            v["_as"] = [a for a in v.get("_as", []) if a != name]
        else:
            for r in self._rules:
                if r["name"] == name and r["cluster"] == cluster:
                    r["groups"] = [g for g in r["groups"] if g != vm]

    def aff_delete_rule(self, cluster: str, name: str) -> None:
        self._rules = [r for r in self._rules if not (r["name"] == name and r["cluster"] == cluster)]

    # ---- NetBox -> Netzwerke
    def net_check(self, networks: list[dict]) -> list[str]:
        return [n["ln"] for n in networks if n["ln"] in self._net]

    def net_create(self, networks: list[dict], uplinks: list[str]) -> list[dict]:
        log = []
        for n in networks:
            if n["ln"] in self._net:
                log.append({"k": "exists", "a": n["ln"]})
                continue
            self._net.add(n["ln"])
            log.append({"k": "created", "a": n["suffix"]})
            for u in uplinks:
                log.append({"k": "uplinkbound", "a": u})
        return log

    # ---- Node Setup
    def node_setup(self, host: str, scvmm: str, source: str, options: dict, on_line) -> None:
        import time
        for m in (f"Connecting to {host} (WinRM) ...", "Connected.", ">>> Install Hyper-V role and features",
                  "    Installed: Hyper-V", "    Restart required: True", "    OK: Install Hyper-V role and features"):
            on_line(m)
            time.sleep(0.02)
        if host.lower().endswith("fail"):
            on_line("    ERROR in 'Install Hyper-V role': demo failure")
            on_line("::DONE::1")
        else:
            on_line("::DONE::0")


def demo_netbox_opener(url: str, hdr: dict):
    """Erfundene NetBox-Antworten fuer --demo."""
    import re as _re
    if url.endswith("/status/"):
        return {"netbox-version": "4.1.0-demo"}
    vl = [{"id": 11, "name": "App", "vid": 120, "tenant": {"name": "Meyer Werft"}, "status": {"value": "active"}, "role": {"name": "Server"},
           "group": {"name": "LEV"}, "description": "Demo App"},
          {"id": 12, "name": "DMZ", "vid": 130, "tenant": {"name": "CDN"}, "status": {"value": "active"}, "role": {"name": "DMZ"},
           "group": {"name": "LEV"}, "description": ""},
          {"id": 13, "name": "NoPrefix", "vid": 140, "tenant": {"name": "eSupport"}, "status": {"value": "reserved"}, "role": None, "group": None,
           "description": ""},
          {"id": 14, "name": "NoTenant", "vid": 150, "tenant": None, "status": {"value": "active"}, "role": None, "group": None, "description": ""}]
    m = _re.search(r"ipam/prefixes/\?vlan_id=(\d+)", url)
    if m:
        pf = {11: ["10.20.120.0/24"], 12: ["10.20.130.0/25", "2001:db8::/64"], 13: [], 14: ["10.20.150.0/24"]}.get(int(m.group(1)), [])
        return {"results": [{"prefix": p} for p in pf]}
    m = _re.search(r"ipam/vlans/(\d+)/", url)
    if m:
        return next((v for v in vl if v["id"] == int(m.group(1))), {"id": 0}) if any(v["id"] == int(m.group(1)) for v in vl) else _raise()
    m = _re.search(r"vid=(\d+)", url)
    if m:
        return {"results": [v for v in vl if v["vid"] == int(m.group(1))]}
    m = _re.search(r"name=([^&]+)", url)
    if m:
        import urllib.parse
        n = urllib.parse.unquote(m.group(1)).lower()
        return {"results": [v for v in vl if n in v["name"].lower()]}
    return {"results": []}


def _raise():
    from netbox import NetboxError
    raise NetboxError("HTTP 404 Not Found")


class DemoBackend:
    def login(self, entry, user: str, pwd: str):
        host, kind = (entry["name"], entry["type"]) if isinstance(entry, dict) else (entry, "vcenter")
        if host == _DOWN:
            raise ConnError("Connection timed out (demo)")
        known = {"vcenter": _DEMO_VCS, "scvmm": _DEMO_SCVMM, "hv": _DEMO_HV}[kind]
        if host not in known:
            raise ConnError("Unknown host (demo)")
        if not user or not pwd or user.lower() == "bad":
            raise AuthError("Cannot complete login due to an incorrect user name or password.")
        return DemoConn(host, user) if kind == "vcenter" else DemoPsConn(kind, host, user)


DEMO_VCENTERS = list(_DEMO_VCS) + [_DOWN]
DEMO_CONNECTIONS = ([{"type": "vcenter", "name": n} for n in DEMO_VCENTERS] + [{"type": "scvmm", "name": n} for n in _DEMO_SCVMM] +
                    [{"type": "hv", "name": n} for n in _DEMO_HV])
