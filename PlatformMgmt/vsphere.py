"""vSphere-Anbindung ueber pyvmomi (lesend; schreibend nur fuer Rollen/Berechtigungen und VM-Deployment).

Jeder Admin meldet sich mit SEINEM Konto an - es gelten also seine vCenter-Berechtigungen.
Das Kennwort wird nicht gespeichert; gehalten wird nur die vCenter-Sitzung.
"""
from __future__ import annotations

import ssl
from typing import Any

from demo import AuthError, ConnError  # gemeinsame Ausnahmen


def _import():
    try:
        from pyVim.connect import Disconnect, SmartConnect
        from pyVmomi import vim, vmodl
    except ImportError as e:  # pragma: no cover
        raise SystemExit("pyvmomi fehlt - bitte 'pip install pyvmomi' ausfuehren (oder --demo verwenden).") from e
    return SmartConnect, Disconnect, vim, vmodl


def _collect(si, vim, vmodl, obj_type, props: list[str]) -> list[dict]:
    """Bulk-Abfrage ueber den PropertyCollector (schnell, ein Roundtrip je Seite)."""
    content = si.RetrieveContent()
    view = content.viewManager.CreateContainerView(content.rootFolder, [obj_type], True)
    try:
        tspec = vmodl.query.PropertyCollector.TraversalSpec(name="traverseEntities", path="view", skip=False, type=view.__class__)
        ospec = vmodl.query.PropertyCollector.ObjectSpec(obj=view, skip=True, selectSet=[tspec])
        pspec = vmodl.query.PropertyCollector.PropertySpec(type=obj_type, all=False, pathSet=props)
        fspec = vmodl.query.PropertyCollector.FilterSpec(objectSet=[ospec], propSet=[pspec])
        pc = content.propertyCollector
        res = pc.RetrievePropertiesEx([fspec], vmodl.query.PropertyCollector.RetrieveOptions())
        out: list[dict] = []
        while res:
            for o in res.objects:
                d = {p.name: p.val for p in (o.propSet or [])}
                d["_obj"] = o.obj
                d["_moid"] = o.obj._moId
                out.append(d)
            res = pc.ContinueRetrievePropertiesEx(res.token) if res.token else None
        return out
    finally:
        view.Destroy()


class VsphereConn:
    def __init__(self, name: str, si, vim, vmodl, disconnect):
        self.name = name
        self._si, self._vim, self._vmodl, self._disconnect = si, vim, vmodl, disconnect
        about = si.RetrieveContent().about
        self.version, self.build = about.version, about.build

    def info(self) -> dict:
        return {"version": self.version, "build": self.build}

    # ---- Kapazitaet
    def _inventory(self):
        vim, vmodl, si = self._vim, self._vmodl, self._si
        clusters = _collect(si, vim, vmodl, vim.ClusterComputeResource, ["name", "configurationEx"])
        hosts = _collect(si, vim, vmodl, vim.HostSystem,
                         ["name", "parent", "runtime.connectionState", "hardware.cpuInfo.numCpuCores",
                          "hardware.cpuInfo.numCpuThreads", "hardware.memorySize"])
        vms = _collect(si, vim, vmodl, vim.VirtualMachine,
                       ["name", "runtime.host", "runtime.powerState", "config.template",
                        "config.hardware.numCPU", "config.hardware.memoryMB",
                        "config.cpuHotAddEnabled", "config.memoryHotAddEnabled", "guest.toolsRunningStatus",
                        "config.guestFullName", "config.guestId"])
        return clusters, hosts, vms

    def read_capacity(self) -> list[dict]:
        vim = self._vim
        clusters, hosts, vms = self._inventory()
        by_cl: dict[str, dict] = {c["_moid"]: {"name": c["name"], "hosts": [], "vms": [], "groups": getattr(c.get("configurationEx"), "group", None) or []}
                                  for c in clusters}
        host_cl: dict[str, str] = {}
        for h in hosts:
            p = h.get("parent")
            if isinstance(p, vim.ClusterComputeResource) and p._moId in by_cl:
                by_cl[p._moId]["hosts"].append(h)
                host_cl[h["_moid"]] = p._moId
        for v in vms:
            host = v.get("runtime.host")
            if v.get("config.template") is False or v.get("config.template") is None:
                if "config.hardware.numCPU" in v and host is not None and host._moId in host_cl:
                    by_cl[host_cl[host._moId]]["vms"].append(v)
        out = []
        for c in sorted(by_cl.values(), key=lambda x: x["name"].lower()):
            act = [h for h in c["hosts"] if str(h.get("runtime.connectionState")) == "connected"]
            cores = [int(h.get("hardware.cpuInfo.numCpuCores", 0)) for h in act]
            thr = [int(h.get("hardware.cpuInfo.numCpuThreads", 0)) for h in act]
            ram = [float(h.get("hardware.memorySize", 0)) / 1024 ** 3 for h in act]
            on = [v for v in c["vms"] if str(v.get("runtime.powerState")) == "poweredOn"]
            out.append({
                "rz": self._rz_groups(c, act),
                "grp_names": [str(getattr(g, "name", "")) for g in (c.get("groups") or [])],
                "vc": self.name, "cluster": c["name"], "hosts": len(c["hosts"]), "act": len(act),
                "cores_tot": sum(cores), "cores_max": max(cores, default=0),
                "thr_tot": sum(thr), "thr_max": max(thr, default=0),
                "ram_tot": sum(ram), "ram_max": max(ram, default=0.0), "host_rams": ram,
                "cpu_on": sum(int(v["config.hardware.numCPU"]) for v in on),
                "ram_on": sum(float(v["config.hardware.memoryMB"]) / 1024 for v in on),
                "cpu_all": sum(int(v["config.hardware.numCPU"]) for v in c["vms"]),
                "ram_all": sum(float(v["config.hardware.memoryMB"]) / 1024 for v in c["vms"]),
                "vms_on": len(on), "vms_all": len(c["vms"]),
            })
        return out

    @staticmethod
    def _rz_groups(c: dict, act: list[dict]) -> list[dict]:
        """RZ aus DRS-Hostgruppen '<RZ>_Hosts' (nur verbundene Hosts des Clusters)."""
        out = []
        for g in c.get("groups") or []:
            gname = str(getattr(g, "name", ""))
            members = getattr(g, "host", None)          # nur Host-Gruppen (ClusterHostGroup) haben .host
            if members is None or not gname.lower().endswith("_hosts") or len(gname) <= 6:
                continue
            ids = {getattr(m, "_moId", None) for m in members}
            hs = [h for h in act if h["_moid"] in ids]
            cores = [int(h.get("hardware.cpuInfo.numCpuCores", 0)) for h in hs]
            thr = [int(h.get("hardware.cpuInfo.numCpuThreads", 0)) for h in hs]
            ram = [float(h.get("hardware.memorySize", 0)) / 1024 ** 3 for h in hs]
            out.append({"name": gname[:-6], "act": len(hs), "cores_tot": sum(cores), "cores_max": max(cores, default=0),
                        "thr_tot": sum(thr), "thr_max": max(thr, default=0), "ram_tot": sum(ram),
                        "ram_max": max(ram, default=0.0), "host_rams": ram})
        return sorted(out, key=lambda x: x["name"].lower())

    # ---- Update-Uebersicht: ESXi-Version/Build je Host
    def esxi_hosts(self) -> list[dict]:
        vim, vmodl, si = self._vim, self._vmodl, self._si
        clusters = {c["_moid"]: c["name"] for c in _collect(si, vim, vmodl, vim.ClusterComputeResource, ["name"])}
        out = []
        for h in _collect(si, vim, vmodl, vim.HostSystem, ["name", "parent", "config.product.version", "config.product.build"]):
            par = h.get("parent")
            out.append({"name": h["name"], "cluster": clusters.get(getattr(par, "_moId", ""), ""),
                        "version": str(h.get("config.product.version") or ""), "build": str(h.get("config.product.build") or "")})
        return out

    # ---- VMs
    def _vm_dict(self, v: dict, host_cl: dict[str, str], cl_names: dict[str, str]) -> dict:
        host = v.get("runtime.host")
        cl = cl_names.get(host_cl.get(host._moId, "")) if host is not None else None
        return {"id": f"{self.name}:{v['_moid']}", "name": v["name"], "vc": self.name,
                "cpu": int(v.get("config.hardware.numCPU", 0)),
                "ram_gb": float(v.get("config.hardware.memoryMB", 0)) / 1024,
                "power": str(v.get("runtime.powerState")), "cluster": cl,
                "hotadd_cpu": bool(v.get("config.cpuHotAddEnabled")), "hotadd_ram": bool(v.get("config.memoryHotAddEnabled")),
                "tools": str(v.get("guest.toolsRunningStatus")) == "guestToolsRunning",
                "guest_os": str(v.get("config.guestFullName") or v.get("config.guestId") or "")}

    def _vm_context(self):
        vim = self._vim
        clusters, hosts, vms = self._inventory()
        cl_names = {c["_moid"]: c["name"] for c in clusters}
        host_cl = {h["_moid"]: h["parent"]._moId for h in hosts
                   if isinstance(h.get("parent"), vim.ClusterComputeResource)}
        return vms, host_cl, cl_names

    def list_vms(self, query: str, limit: int = 50) -> list[dict]:
        vms, host_cl, cl_names = self._vm_context()
        q = query.lower()
        res = []
        for v in vms:
            if v.get("config.template") or "config.hardware.numCPU" not in v:
                continue
            if q in str(v["name"]).lower():
                res.append(self._vm_dict(v, host_cl, cl_names))
                if len(res) >= limit:
                    break
        return res

    def get_vm(self, vm_id: str) -> dict | None:
        moid = vm_id.split(":", 1)[1] if ":" in vm_id else vm_id
        vms, host_cl, cl_names = self._vm_context()
        for v in vms:
            if v["_moid"] == moid:
                return self._vm_dict(v, host_cl, cl_names)
        return None

    # ---- Rechte des angemeldeten Benutzers (fuer das Menue)
    def capabilities(self, user: str, groups: list[str], rights: dict) -> set[str]:
        """Faehigkeit gilt, wenn der Benutzer alle zugeordneten Privilegien am Root-Objekt hat (HasPrivilegeOnEntity)."""
        si = self._si
        content = si.RetrieveContent()
        sid = content.sessionManager.currentSession.key
        caps = {"view"}
        for cap, privs in rights.get("vcenter", {}).items():
            if cap.startswith("_") or not privs:
                continue
            try:
                res = content.authorizationManager.HasPrivilegeOnEntity(content.rootFolder, sid, list(privs))
                if res and all(res):
                    caps.add(cap)
            except Exception:  # noqa: BLE001
                pass
        return caps

    # ---- Rollen
    def roles(self) -> dict:
        si = self._si
        am = si.RetrieveContent().authorizationManager
        roles = [{"name": r.name, "id": r.roleId, "system": bool(r.system), "privileges": list(r.privilege or [])}
                 for r in (am.roleList or [])]
        valid = {p.privId for p in (am.privilegeList or [])}
        root = si.RetrieveContent().rootFolder
        names: dict[Any, str] = {}
        perms = []
        for pm in (am.RetrieveAllPermissions() or []):
            ent = pm.entity
            key = (type(ent).__name__, ent._moId)
            if key not in names:
                if ent._moId == root._moId:
                    names[key] = "Root"
                else:
                    try:
                        names[key] = ent.name
                    except Exception:  # noqa: BLE001
                        names[key] = f"{key[0]}-{key[1]}"
            perms.append({"principal": pm.principal, "group": bool(pm.group), "role_id": pm.roleId,
                          "propagate": bool(pm.propagate), "entity": names[key], "entity_ref": f"{key[0]}:{key[1]}"})
        return {"roles": roles, "valid": valid, "perms": perms,
                "root_ref": f"{type(root).__name__}:{root._moId}"}

    def _vmobj(self, vm_id: str):
        moid = vm_id.split(":", 1)[1] if ":" in vm_id else vm_id
        return self._vim.VirtualMachine(moid, self._si._stub)

    def shutdown_guest(self, vm_id: str) -> None:
        vm = self._vmobj(vm_id)
        if str(vm.guest.toolsRunningStatus) != "guestToolsRunning":
            raise RuntimeError("VMware Tools are not running")
        vm.ShutdownGuest()

    def power_state(self, vm_id: str) -> str:
        return str(self._vmobj(vm_id).runtime.powerState)

    def power_on(self, vm_id: str) -> None:
        self._wait(self._vmobj(vm_id).PowerOnVM_Task())

    def resize_vm(self, vm_id: str, cpu: int, ram_gb: int) -> None:
        vim = self._vim
        moid = vm_id.split(":", 1)[1] if ":" in vm_id else vm_id
        vm = vim.VirtualMachine(moid, self._si._stub)
        spec = vim.vm.ConfigSpec(numCPUs=int(cpu), memoryMB=int(ram_gb) * 1024)
        self._wait(vm.ReconfigVM_Task(spec=spec))

    # ---- Rollen / Berechtigungen aendern
    def _am(self):
        return self._si.RetrieveContent().authorizationManager

    def create_role(self, name: str, privs: list[str]):
        return self._am().AddAuthorizationRole(name=name, privIds=list(privs))

    def update_role(self, role_id, name: str, privs: list[str]) -> None:
        self._am().UpdateAuthorizationRole(roleId=int(role_id), newName=name, privIds=list(privs))

    def _entity(self, ref: str):
        """'Typ:moid' -> verwaltetes Objekt."""
        vim = self._vim
        typ, moid = ref.split(":", 1)
        cls = getattr(vim, typ)
        return cls(moid, self._si._stub)

    def set_permission(self, principal: str, role_id, propagate: bool) -> None:
        vim = self._vim
        root = self._si.RetrieveContent().rootFolder
        perm = vim.AuthorizationManager.Permission(principal=principal, group=True, roleId=int(role_id), propagate=bool(propagate))
        self._am().SetEntityPermissions(entity=root, permission=[perm])

    def remove_permission(self, principal: str, group: bool, entity_ref: str) -> None:
        self._am().RemoveEntityPermission(entity=self._entity(entity_ref), user=principal, isGroup=bool(group))

    def domains(self) -> list[str]:
        ud = self._si.RetrieveContent().userDirectory
        return [str(d) for d in (ud.domainList or [])]

    def search_groups(self, domain: str, query: str) -> list[dict]:
        ud = self._si.RetrieveContent().userDirectory
        res = ud.RetrieveUserGroups(domain=domain, searchStr=query, belongsToGroup=None, belongsToUser=None,
                                    exactMatch=False, findUsers=False, findGroups=True) or []
        return [{"principal": f"{domain}\\{r.principal}", "full_name": getattr(r, "fullName", "") or ""}
                for r in sorted(res, key=lambda x: x.principal.lower())][:200]

    # ---- Deployment
    def _cluster_obj(self, name: str):
        for c in _collect(self._si, self._vim, self._vmodl, self._vim.ClusterComputeResource, ["name"]):
            if c["name"] == name:
                return c["_obj"]
        raise RuntimeError(f"Cluster '{name}' not found")

    def _datacenter(self, obj):
        vim = self._vim
        while obj is not None and not isinstance(obj, vim.Datacenter):
            obj = obj.parent
        if obj is None:
            raise RuntimeError("datacenter not found")
        return obj

    def _folder_paths(self, folder, prefix: str) -> list[dict]:
        vim = self._vim
        out = [{"id": f"{folder._moId}", "path": prefix}]
        for ch in (folder.childEntity or []):
            if isinstance(ch, vim.Folder):
                out += self._folder_paths(ch, f"{prefix}/{ch.name}")
        return out

    def deploy_overview(self) -> dict:
        vim = self._vim
        names = sorted(c["name"] for c in _collect(self._si, vim, self._vmodl, vim.ClusterComputeResource, ["name"]))
        specs: list[str] = []
        try:
            mgr = self._si.RetrieveContent().customizationSpecManager
            specs = sorted(i.name for i in (mgr.info or []))
        except Exception:  # noqa: BLE001
            pass
        return {"clusters": names, "specs": specs}

    def _templates(self, dc) -> list:
        vim = self._vim
        view = self._si.RetrieveContent().viewManager.CreateContainerView(dc.vmFolder, [vim.VirtualMachine], True)
        try:
            return [v for v in view.view if v.config is not None and v.config.template]
        finally:
            view.Destroy()

    def deploy_options(self, cluster: str) -> dict:
        vim = self._vim
        cl = self._cluster_obj(cluster)
        dc = self._datacenter(cl)
        dss = []
        for d in (cl.datastore or []):
            sm = d.summary
            if sm.accessible and getattr(sm, "maintenanceMode", "normal") == "normal":
                dss.append({"name": sm.name, "free_gb": round(sm.freeSpace / 1024 ** 3), "cap_gb": round(sm.capacity / 1024 ** 3)})
        dss.sort(key=lambda x: -x["free_gb"])
        nets = sorted(n.name for n in (cl.network or []))
        tpls = sorted(v.name for v in self._templates(dc))
        return {"datastores": dss, "networks": nets, "templates": tpls,
                "folders": sorted(self._folder_paths(dc.vmFolder, "vm"), key=lambda f: f["path"])}

    def deploy_info(self, cluster: str, template: str, datastore: str, names: list[str]) -> dict:
        vim = self._vim
        cl = self._cluster_obj(cluster)
        dc = self._datacenter(cl)
        low = {n.lower() for n in names}
        existing = [v["name"] for v in _collect(self._si, vim, self._vmodl, vim.VirtualMachine, ["name"])
                    if str(v["name"]).lower() in low]
        ds_free = next((round(d.summary.freeSpace / 1024 ** 3, 1) for d in (cl.datastore or []) if d.summary.name == datastore), None)
        tpl_gb = None
        for v in self._templates(dc):
            if v.name == template:
                tpl_gb = round(sum(d.capacityInKB for d in v.config.hardware.device
                                   if isinstance(d, vim.vm.device.VirtualDisk)) / 1024 ** 2, 1)
                break
        drs = bool(cl.configuration.drsConfig.enabled)
        host = None
        if not drs:
            hs = [h for h in (cl.host or []) if str(h.runtime.connectionState) == "connected"]
            host = hs[0].name if hs else None
        return {"existing": existing, "ds_free_gb": ds_free, "tpl_gb": tpl_gb, "drs": drs, "host": host}

    def deploy_vm(self, p: dict) -> None:
        """Klont ein Template. p: name, cluster, template, datastore, folder (id), network, spec, cpu, ram (GB), thin, power, notes"""
        vim = self._vim
        content = self._si.RetrieveContent()
        cl = self._cluster_obj(p["cluster"])
        dc = self._datacenter(cl)
        tpl = next((v for v in self._templates(dc) if v.name == p["template"]), None)
        if tpl is None:
            raise RuntimeError(f"Template '{p['template']}' not found")
        ds = next((d for d in (cl.datastore or []) if d.summary.name == p["datastore"]), None)
        if ds is None:
            raise RuntimeError(f"Datastore '{p['datastore']}' not found in cluster")
        folder = dc.vmFolder if p["folder"] in ("vm", "") else vim.Folder(p["folder"], self._si._stub)

        loc = vim.vm.RelocateSpec(datastore=ds, pool=cl.resourcePool)
        if not cl.configuration.drsConfig.enabled:
            hs = [h for h in (cl.host or []) if str(h.runtime.connectionState) == "connected"]
            if not hs:
                raise RuntimeError("no connected host in cluster")
            loc.host = hs[0]
        if p.get("thin"):
            loc.transform = vim.vm.RelocateSpec.Transformation.sparse
        cfg = vim.vm.ConfigSpec(numCPUs=int(p["cpu"]), memoryMB=int(p["ram"]) * 1024)
        if p.get("notes"):
            cfg.annotation = p["notes"]
        net = p.get("network")
        if net:
            nic = next((d for d in tpl.config.hardware.device if isinstance(d, vim.vm.device.VirtualEthernetCard)), None)
            target = next((n for n in (cl.network or []) if n.name == net), None)
            if nic is not None and target is not None:
                if isinstance(target, vim.dvs.DistributedVirtualPortgroup):
                    nic.backing = vim.vm.device.VirtualEthernetCard.DistributedVirtualPortBackingInfo(
                        port=vim.dvs.PortConnection(portgroupKey=target.key, switchUuid=target.config.distributedVirtualSwitch.uuid))
                else:
                    nic.backing = vim.vm.device.VirtualEthernetCard.NetworkBackingInfo(deviceName=net, network=target)
                nic.connectable = vim.vm.device.VirtualDevice.ConnectInfo(startConnected=True, connected=False, allowGuestControl=True)
                cfg.deviceChange = [vim.vm.device.VirtualDeviceSpec(operation=vim.vm.device.VirtualDeviceSpec.Operation.edit, device=nic)]
        spec = vim.vm.CloneSpec(location=loc, config=cfg, powerOn=bool(p.get("power")), template=False)
        if p.get("spec"):
            spec.customization = content.customizationSpecManager.GetCustomizationSpec(name=p["spec"]).spec
        task = tpl.Clone(folder=folder, name=p["name"], spec=spec)
        self._wait(task)

    def _wait(self, task) -> None:
        import time
        vim = self._vim
        while task.info.state in (vim.TaskInfo.State.running, vim.TaskInfo.State.queued):
            time.sleep(1)
        if task.info.state == vim.TaskInfo.State.error:
            err = task.info.error
            raise RuntimeError(getattr(err, "msg", None) or str(err))

    def close(self) -> None:
        try:
            self._disconnect(self._si)
        except Exception:  # noqa: BLE001
            pass


class VsphereBackend:
    def __init__(self, verify_ssl: bool = False, ca_file: str | None = None, timeout: int = 30):
        self.verify_ssl, self.ca_file, self.timeout = verify_ssl, ca_file, timeout

    def _ctx(self):
        if self.verify_ssl:
            # System-Zertifikatsspeicher (unter Windows der Windows-Speicher) UND zusaetzlich das CA-Bundle
            ctx = ssl.create_default_context()
            if self.ca_file:
                ctx.load_verify_locations(cafile=self.ca_file)
            return ctx
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx

    def login(self, host: str, user: str, pwd: str) -> VsphereConn:
        smart_connect, disconnect, vim, vmodl = _import()
        try:
            si = smart_connect(host=host, user=user, pwd=pwd, port=443, sslContext=self._ctx(),
                               connectionPoolTimeout=self.timeout)
        except vim.fault.InvalidLogin as e:
            raise AuthError(getattr(e, "msg", "") or "Invalid login") from e
        except Exception as e:  # noqa: BLE001
            raise ConnError(str(e)) from e
        return VsphereConn(host, si, vim, vmodl, disconnect)
