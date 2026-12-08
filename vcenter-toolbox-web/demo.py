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


def _build_raw(vc: str, spec: dict) -> tuple[list[dict], list[dict]]:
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
                  "hotadd_cpu": i % 2 == 0, "hotadd_ram": True, "tools": i % 7 != 3}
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
            "rz": rz, "vc": vc, "cluster": name, "hosts": nh, "act": nh,
            "cores_tot": cores * nh, "cores_max": cores, "thr_tot": thr * nh, "thr_max": thr,
            "ram_tot": float(ram * nh), "ram_max": float(ram), "host_rams": [float(ram)] * nh,
            "cpu_on": cpu_on, "ram_on": ram_on, "cpu_all": cpu_all, "ram_all": ram_all,
            "vms_on": vms_on, "vms_all": nvm,
        })
    return raws, vms


class DemoConn:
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

    def read_capacity(self) -> list[dict]:
        return [dict(r) for r in self._raws]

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


class DemoBackend:
    def login(self, host: str, user: str, pwd: str) -> DemoConn:
        if host == _DOWN:
            raise ConnError("Connection timed out (demo)")
        if host not in _DEMO_VCS:
            raise ConnError("Unknown host (demo)")
        if not user or not pwd or user.lower() == "bad":
            raise AuthError("Cannot complete login due to an incorrect user name or password.")
        return DemoConn(host, user)


DEMO_VCENTERS = list(_DEMO_VCS) + [_DOWN]
