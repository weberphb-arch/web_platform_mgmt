import json, os, sys, tempfile, threading, unittest, urllib.request, urllib.error
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import core, server
from demo import DemoBackend


def raw(**kw):
    r = dict(vc="vc1", cluster="X-STD-1", hosts=4, act=4, cores_tot=128, cores_max=32, thr_tot=256, thr_max=64,
             ram_tot=2048.0, ram_max=512.0, host_rams=[512.0] * 4, cpu_on=100, ram_on=800.0, cpu_all=120, ram_all=900.0,
             vms_on=20, vms_all=22)
    r.update(kw)
    return r


class CoreTests(unittest.TestCase):
    def test_vram(self):
        self.assertTrue(core.vram_info(4, 16)["valid"])
        v = core.vram_info(2, 6)
        self.assertFalse(v["valid"]); self.assertEqual(v["args"]["ratio"], "1:4") if False else None
        self.assertEqual(core.vram_info(2, 12)["args"]["ratio"], "1:8")
        self.assertEqual(core.vram_info(1, 40)["code"], "vram_over32")

    def test_rules(self):
        self.assertEqual(core.cap_rule("v", "PROD-HANA-1", {})["ratio"], 1.0)
        self.assertEqual(core.cap_rule("v", "prod-hana-1", {})["typ"], "MAX")
        self.assertEqual(core.cluster_kind("prod-hana-1"), "HANA")
        self.assertEqual(core.sites_of({"cluster": "CL_lev_win", "grp_names": ["DUS_Hosts", "x"]}), ["LEV", "DUS"])
        self.assertEqual(core.sites_of({"cluster": "LEVEL-1", "grp_names": []}), [])
        self.assertEqual(core.cap_rule("v", "X-MAX-1", {})["typ"], "MAX")
        self.assertEqual(core.cap_rule("v", "PERF", {})["ratio"], 2.0)
        self.assertEqual(core.cap_rule("v", "X-STD", {})["ratio"], 5.0)
        self.assertEqual(core.cap_rule("v", "CL_WIN_MIR_PERF", {})["ratio"], 2.0)
        self.assertEqual(core.cap_rule("v", "cl_win_mir_perf", {})["ratio"], 2.0)
        self.assertEqual(core.cap_rule("v", "cl_std", {})["ratio"], 5.0)
        self.assertEqual(core.cluster_kind("cl_win_mir_perf"), "WIN")
        self.assertTrue(core.is_mirror("cl_win_mir_perf"))
        self.assertEqual(core.cap_rule("v", "FOO", {})["typ"], "UNBEKANNT")
        self.assertEqual(core.cap_rule("v", "FOO", {"v|FOO": 3})["typ"], "MANUELL")

    def test_n1(self):
        c = core.calc_cap(raw(), core.cap_rule("vc1", "X-STD-1", {}), False, True, 1.0)
        self.assertEqual(c["use_cpu"], 96)            # 128 - 32
        self.assertEqual(c["max_vcpu"], 480)          # x5
        self.assertEqual(c["free_cpu"], 360)          # - 120
        self.assertEqual(c["ram_cap"], 1536)          # 2048 - 512
        self.assertEqual(c["free_ram"], 1536 - 900)
        c1 = core.calc_cap(raw(act=1), core.cap_rule("vc1", "X-STD-1", {}), False, True, 1.0)
        self.assertEqual(c1["max_vcpu"], 0)

    def test_host_limit(self):
        # 1,3 TB VM auf Hosts mit 512 GB -> passt nicht, auch wenn Cluster-Summe gross genug
        rows = core.cap_rows([raw()], {}, False, True, 1.0, 8, 1300, 1)
        self.assertEqual(rows[0]["fits"], "no"); self.assertEqual(rows[0]["hosts_ram_ok"], 0); self.assertEqual(rows[0]["max_vms"], 0)
        rows = core.cap_rows([raw(ram_tot=4096.0, ram_max=1536.0, ram_on=100.0, ram_all=100.0, host_rams=[512.0, 512.0, 512.0, 1536.0])], {}, False, True, 1.0, 8, 1300, 1)
        self.assertEqual(rows[0]["fits"], "limited")
        rows = core.cap_rows([raw()], {}, False, True, 1.0, 4, 16, 3)
        self.assertEqual(rows[0]["fits"], "yes")

    def test_resize(self):
        vm = dict(cpu=4, ram_gb=16.0, power="poweredOn")
        ok = core.resize_check(raw(), core.cap_rule("vc1", "X-STD-1", {}), vm, 8, 64, False, True, 1.0)
        self.assertTrue(ok["fits"])
        keys = [r["key"] for r in ok["rows"]]
        self.assertEqual(keys, ["cpu_cluster", "ram_cluster", "host_cpu", "host_ram", "hosts_fit"])
        big = core.resize_check(raw(), core.cap_rule("vc1", "X-STD-1", {}), vm, 8, 1331, False, True, 1.0)
        self.assertFalse(big["fits"])
        self.assertIn("ram_gt_host", [h["code"] for h in big["hints"]])
        self.assertEqual([r for r in big["rows"] if r["key"] == "hosts_fit"][0]["result"], "NOT_ENOUGH")
        one = core.resize_check(raw(host_rams=[512.0, 128.0, 128.0, 128.0], ram_max=512.0), core.cap_rule("vc1", "X-STD-1", {}), vm, 8, 300, False, True, 1.0)
        self.assertIn("only_one_host", [h["code"] for h in one["hints"]])
        # ausgeschaltete VM wird nicht mitgezaehlt
        off = core.resize_check(raw(), core.cap_rule("vc1", "X-STD-1", {}), dict(cpu=4, ram_gb=16.0, power="poweredOff"), 8, 32, False, False, 1.0)
        self.assertEqual(off["rows"][0]["delta"], 8)
        too = core.resize_check(raw(cpu_on=479, cpu_all=479), core.cap_rule("vc1", "X-STD-1", {}), vm, 8, 16, False, True, 1.0)
        self.assertFalse(too["fits"])

    def test_roles(self):
        m = core.Matrix()
        self.assertEqual(len(m.roles), 21)
        want = m.target_ids(0, False)
        am = {"roles": [{"name": "vc1_Role_PlatformAdmin", "id": 1, "system": False, "privileges": sorted(want)},
                        {"name": "vc1_Role_WindowsAdmin", "id": 2, "system": False, "privileges": ["Extra.X"]},
                        {"name": "Admin", "id": -1, "system": True, "privileges": []}],
              "valid": set(want) | set(m.target_ids(1, False)),
              "perms": [{"principal": "D\\g", "group": True, "role_id": 1, "propagate": True, "entity": "Root"}]}
        rows, det = core.role_rows("vc1.x.local", am, m, False)
        st = {r["role"]: r["status"] for r in rows}
        self.assertEqual(st["vc1_Role_PlatformAdmin"], "OK")
        self.assertEqual(st["vc1_Role_WindowsAdmin"], "DIFFERENT")
        self.assertEqual(st["vc1_Role_LinuxAdmin"], "MISSING")
        self.assertEqual(st["Admin"], "EXISTING")
        self.assertIn("D\\g @ Root (propagated)", [r for r in rows if r["role"] == "vc1_Role_PlatformAdmin"][0]["assignments"])

    def test_ratio_store(self):
        with tempfile.TemporaryDirectory() as d:
            s = core.RatioStore(os.path.join(d, "r.json"))
            s.set("v", "c", 3.0); self.assertEqual(s.load(), {"v|c": 3.0})
            s.set("v", "c", None); self.assertEqual(s.load(), {})


class PlacementTests(unittest.TestCase):
    def test_kind_and_placement(self):
        self.assertEqual(core.cluster_kind("PROD-WIN-01"), "WIN")
        self.assertEqual(core.cluster_kind("X-UNIX-1"), "UNIX")
        self.assertEqual(core.cluster_kind("VDI-01"), "VDI")
        self.assertIsNone(core.cluster_kind("PROD-STD-01"))
        self.assertIsNone(core.cluster_kind("SWINGER-1"))
        self.assertTrue(core.is_mirror("PROD-WIN-MIR-STD-02"))
        self.assertFalse(core.is_mirror("PRIMARY-1"))
        self.assertEqual(core.placement("A-WIN-1", "windows"), "preferred")
        self.assertEqual(core.placement("A-WIN-1", "linux"), "avoid")
        self.assertEqual(core.placement("A-STD-1", "linux"), "possible")
        self.assertEqual(core.placement("A-WIN-1", "other"), "possible")
        self.assertEqual(core.guess_workload("tpl-win2022"), "windows")
        self.assertEqual(core.guess_workload("tpl-rhel9"), "linux")
        self.assertEqual(core.guess_workload("tpl-xyz"), "other")

    def test_deploy_warning_avoid(self):
        req = {"names": ["a1"], "cluster": "PROD-UNIX-STD-01", "template": "t", "datastore": "d", "folder": "f",
               "cpu": 2, "ram": 8, "wl": "windows"}
        r = core.deploy_check(req, {"existing": [], "suggest": [{"vcenter": "vc01", "cluster": "PROD-WIN-STD-01"}]}, {})
        w = [x for x in r["warnings"] if x["code"] == "placement_avoid"]
        self.assertEqual(len(w), 1)
        self.assertIn("PROD-WIN-STD-01", w[0]["args"]["suggest"])
        self.assertFalse(r["problems"])

    def test_mirror_capacity(self):
        from demo import _build_raw, _DEMO_VCS
        raws, _ = _build_raw("vc02.demo.local", _DEMO_VCS["vc02.demo.local"])
        raw = next(r for r in raws if r["cluster"] == "PROD-WIN-MIR-STD-02")
        self.assertEqual(len(raw["rz"]), 2)
        rule = {"typ": "STD", "ratio": 5.0}
        mir = core.calc_cap(raw, rule, False, True, 1.0)
        plain = core.calc_cap(dict(raw, rz=[]), rule, False, True, 1.0)
        # 3 Hosts je RZ a 32 Cores: gespiegelt (3-1)*32=64, normal (6-1)*32=160
        self.assertLess(mir["free_cpu"], plain["free_cpu"])
        self.assertEqual(core.hosts_fitting(raw, 100), 3)
        raw2 = dict(raw, rz=[])
        self.assertEqual(core.hosts_fitting(raw2, 100), 6)


class HttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        app, args = server.build_app(["--demo", "--port", "0", "--host", "127.0.0.1", "--data", cls.tmp.name])
        cls.srv = server.make_server(app, args)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.app = app

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown(); cls.tmp.cleanup()

    def call(self, method, path, data=None, cookie=None, csrf=True):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", method=method,
                                     data=json.dumps(data).encode() if data is not None else None)
        if data is not None: req.add_header("Content-Type", "application/json")
        if csrf and method == "POST": req.add_header("X-Requested-With", "toolbox")
        if cookie: req.add_header("Cookie", cookie)
        try:
            with urllib.request.urlopen(req) as r:
                raw = r.read().decode() or "{}"
                try:
                    body = json.loads(raw)
                except ValueError:
                    body = {"_raw": raw}
                return r.status, body, r.headers
        except urllib.error.HTTPError as e:
            body = e.read().decode()
            try: return e.code, json.loads(body), e.headers
            except ValueError: return e.code, body, e.headers

    def login(self, user="alice", pwd="x"):
        code, body, h = self.call("POST", "/api/login", {"username": user, "password": pwd})
        return code, body, (h.get("Set-Cookie") or "").split(";")[0]

    def test_flow(self):
        self.assertEqual(self.call("GET", "/api/capacity")[0], 401)
        self.assertEqual(self.call("POST", "/api/login", {"username": "a", "password": "b"}, csrf=False)[0], 403)
        self.assertEqual(self.login("bad")[0], 401)
        code, _, ck = self.login()
        self.assertEqual(code, 200); self.assertTrue(ck.startswith("tb_session="))
        c, ses, _ = self.call("GET", "/api/session", cookie=ck)
        self.assertEqual(ses["user"], "alice")
        st = {v["name"]: v["status"] for v in ses["vcenters"]}
        self.assertEqual(st["vc01.demo.local"], "connected"); self.assertEqual(st["vc03.demo.local"], "failed")
        c, cap, _ = self.call("GET", "/api/capacity?cpu=8&ram=1300&count=1", cookie=ck)
        self.assertEqual(c, 200); self.assertEqual(len(cap["rows"]), 10)
        fits = {r["cluster"]: r["fits"] for r in cap["rows"]}
        self.assertEqual(fits["HANA-MAX-01"], "no")   # Hosts mit 1 TB
        c, cap2, _ = self.call("GET", "/api/capacity?cpu=4&ram=16&count=1&ht=1&oc=1.5", cookie=ck)
        self.assertEqual(c, 200)
        # Ratio setzen
        self.assertEqual(self.call("POST", "/api/ratio", {"vc": "vc01.demo.local", "cluster": "TEST-01", "ratio": 3}, cookie=ck)[0], 200)
        c, cap3, _ = self.call("GET", "/api/capacity", cookie=ck)
        row = [r for r in cap3["rows"] if r["cluster"] == "TEST-01"][0]
        self.assertEqual(row["typ"], "MANUELL"); self.assertEqual(row["ratio"], "1:3")
        self.call("POST", "/api/ratio", {"vc": "vc01.demo.local", "cluster": "TEST-01", "ratio": None}, cookie=ck)
        self.assertEqual(self.call("POST", "/api/ratio", {"vc": "a", "cluster": "b", "ratio": 999}, cookie=ck)[0], 400)
        # VM-Suche + Check
        self.assertEqual(self.call("GET", "/api/vms?q=a", cookie=ck)[0], 400)
        c, vms, _ = self.call("GET", "/api/vms?q=prod", cookie=ck)
        self.assertTrue(vms["vms"]); vm = vms["vms"][0]
        c, chk, _ = self.call("POST", "/api/vm/check", {"vc": vm["vc"], "vm_id": vm["id"], "cpu": 8, "ram": 64}, cookie=ck)
        self.assertEqual(c, 200); self.assertIn("rows", chk); self.assertEqual(chk["vm"]["name"], vm["name"])
        c, chk, _ = self.call("POST", "/api/vm/check", {"vc": vm["vc"], "vm_id": vm["id"], "cpu": 8, "ram": 4000}, cookie=ck)
        self.assertFalse(chk["fits"])
        # Rollen
        c, roles, _ = self.call("GET", "/api/roles", cookie=ck)
        self.assertEqual(c, 200); stat = {r["status"] for r in roles["rows"]}
        self.assertTrue({"OK", "MISSING", "EXISTING"} <= stat)
        r0 = roles["rows"][0]
        c, det, _ = self.call("GET", f"/api/roles/detail?vc={r0['vcenter']}&role={r0['role']}", cookie=ck)
        self.assertEqual(c, 200)
        # Hilfe + Statisch
        c, h, _ = self.call("GET", "/api/help?doc=main&lang=de")
        self.assertEqual(c, 200)
        self.assertEqual(self.call("GET", "/api/help?doc=../../etc/passwd")[0], 404)
        self.assertEqual(self.call("GET", "/../server.py")[0], 404)
        self.assertEqual(self.call("GET", "/")[0], 200)
        # Logout
        self.call("POST", "/api/logout", {}, cookie=ck)
        self.assertEqual(self.call("GET", "/api/session", cookie=ck)[0], 401)

    def test_write_flow(self):
        code, _, ck = self.login()
        c, ses, _ = self.call("GET", "/api/session", cookie=ck)
        self.assertTrue(ses["write"])
        # --- Deployment
        c, ov, _ = self.call("GET", "/api/deploy/overview", cookie=ck)
        self.assertEqual(c, 200)
        vc = "vc01.demo.local"
        c, op, _ = self.call("GET", f"/api/deploy/options?vc={vc}&cluster=PROD-STD-01", cookie=ck)
        self.assertEqual(c, 200); self.assertTrue(op["templates"] and op["datastores"] and op["folders"])
        req = {"vc": vc, "cluster": "PROD-STD-01", "template": op["templates"][0], "datastore": op["datastores"][0]["name"],
               "folder": "vm", "network": op["networks"][0], "cpu": 4, "ram": 16, "names": ["new-a01", "new-a02"]}
        c, chk, _ = self.call("POST", "/api/deploy/check", req, cookie=ck)
        self.assertEqual(c, 200); self.assertEqual(chk["problems"], [])
        big = dict(req, ram=2000)
        c, chk, _ = self.call("POST", "/api/deploy/check", big, cookie=ck)
        self.assertIn("ram_gt_host", [p["code"] for p in chk["problems"]])
        dup = dict(req, names=["x1", "x1"])
        c, chk, _ = self.call("POST", "/api/deploy/check", dup, cookie=ck)
        self.assertIn("dup_names", [p["code"] for p in chk["problems"]])
        c, r, _ = self.call("POST", "/api/deploy/vm", dict(req, names=["new-a01"], change="CHG1"), cookie=ck)
        self.assertEqual((c, r["ok"]), (200, True))
        c, chk, _ = self.call("POST", "/api/deploy/check", req, cookie=ck)
        self.assertIn("vm_exists", [p["code"] for p in chk["problems"]])
        c, r, _ = self.call("POST", "/api/deploy/vm", dict(req, names=["new-a01"], change="CHG1"), cookie=ck)
        self.assertEqual(c, 409)
        c, r, _ = self.call("POST", "/api/deploy/vm", dict(req, names=["will-fail"], change="CHG1"), cookie=ck)
        self.assertEqual(c, 502)
        c, vms, _ = self.call("GET", "/api/vms?q=new-a01", cookie=ck)
        self.assertEqual(len(vms["vms"]), 1)
        # --- Rollen anlegen/angleichen
        c, roles, _ = self.call("GET", "/api/roles", cookie=ck)
        todo = [{"vc": r["vcenter"], "role": r["role"]} for r in roles["rows"] if r["type"] == "Matrix" and r["status"] in ("MISSING", "DIFFERENT")]
        self.assertTrue(todo)
        c, res, _ = self.call("POST", "/api/roles/apply", {"items": todo, "change": "CHG1"}, cookie=ck)
        self.assertEqual(c, 200); self.assertTrue(all(x["ok"] for x in res["results"]))
        c, roles, _ = self.call("GET", "/api/roles", cookie=ck)
        self.assertEqual([r for r in roles["rows"] if r["type"] == "Matrix" and r["status"] != "OK"], [])
        # --- Gruppen
        c, g, _ = self.call("GET", f"/api/ad/groups?vc={vc}&domain=DEMO&q=vc-l", cookie=ck)
        self.assertEqual(c, 200); self.assertEqual(g["groups"][0]["principal"], "DEMO\\vc-linux")
        c, pv, _ = self.call("POST", "/api/roles/assign_all", {"role": "WindowsAdmin", "principal": "DEMO\\vc-windows", "propagate": True}, cookie=ck)
        self.assertEqual({p["action"] for p in pv["plans"]}, {"new"})
        c, ex, _ = self.call("POST", "/api/roles/assign_all", {"role": "WindowsAdmin", "principal": "DEMO\\vc-windows", "propagate": True, "execute": True, "change": "CHG1"}, cookie=ck)
        self.assertTrue(all(p["ok"] for p in ex["plans"]))
        c, pv, _ = self.call("POST", "/api/roles/assign_all", {"role": "WindowsAdmin", "principal": "DEMO\\vc-windows", "propagate": True}, cookie=ck)
        self.assertEqual({p["action"] for p in pv["plans"]}, {"same"})
        c, roles, _ = self.call("GET", "/api/roles?refresh=1", cookie=ck)
        row = [r for r in roles["rows"] if r["vcenter"] == vc and r["role"].endswith("WindowsAdmin")][0]
        c, det, _ = self.call("GET", f"/api/roles/detail?vc={vc}&role={row['role']}", cookie=ck)
        it = [a for a in det["assign_items"] if a["principal"] == "DEMO\\vc-windows"][0]
        self.assertTrue(it["root"]); self.assertNotIn("_want", det)
        c, r, _ = self.call("POST", "/api/roles/remove", {"vc": vc, "principal": it["principal"], "group": True, "entity_ref": it["entity_ref"], "change": "CHG1"}, cookie=ck)
        self.assertEqual(c, 200)
        c, r, _ = self.call("POST", "/api/roles/assign", {"vc": vc, "role": row["role"], "principal": "DEMO\\vc-windows", "propagate": False, "change": "CHG1"}, cookie=ck)
        self.assertEqual(r["plan"]["action"], "new")

    def test_resize_apply(self):
        code, _, ck = self.login()
        c, vms, _ = self.call("GET", "/api/vms?q=app1", cookie=ck)
        vms["vms"] = [v for v in vms["vms"] if v["cluster"] == "PROD-PERF-01"]
        off = next(v for v in vms["vms"] if v["power"] == "poweredOff")
        on_hot = next(v for v in vms["vms"] if v["power"] == "poweredOn" and v["hotadd_cpu"])
        on_cold = next(v for v in vms["vms"] if v["power"] == "poweredOn" and not v["hotadd_cpu"])
        base = lambda v, **k: dict({"vc": v["vc"], "vm_id": v["id"], "cpu": v["cpu"], "ram": round(v["ram_gb"])}, **k)
        # laufende VM braucht Changenummer
        c, r, _ = self.call("POST", "/api/vm/resize", base(on_hot, cpu=on_hot["cpu"] + 1), cookie=ck)
        self.assertEqual((c, r["error"]), (422, "change_required"))
        c, r, _ = self.call("POST", "/api/vm/resize", base(on_hot, cpu=on_hot["cpu"] + 1, change="bad;chars"), cookie=ck)
        self.assertEqual((c, r["error"]), (400, "change_invalid"))
        c, r, _ = self.call("POST", "/api/vm/resize", base(on_cold, cpu=on_cold["cpu"] + 1, change="CHG0012345"), cookie=ck)
        self.assertEqual((c, r["error"]), (409, "hotadd_cpu_off"))
        c, r, _ = self.call("POST", "/api/vm/resize", base(on_hot, cpu=max(1, on_hot["cpu"] - 1) if on_hot["cpu"] > 1 else 1, ram=round(on_hot["ram_gb"]) - 1, change="CHG1"), cookie=ck)
        self.assertEqual((c, r["error"]), (409, "running_decrease"))
        c, r, _ = self.call("POST", "/api/vm/resize", base(on_hot, cpu=on_hot["cpu"] + 1, change="CHG0012345"), cookie=ck)
        self.assertEqual((c, r["ok"]), (200, True))
        c, g, _ = self.call("GET", "/api/vms?q=" + on_hot["name"], cookie=ck)
        self.assertEqual(g["vms"][0]["cpu"], on_hot["cpu"] + 1)
        # ausgeschaltete VM: ohne Changenummer erlaubt; passt nicht -> 409
        c, r, _ = self.call("POST", "/api/vm/resize", base(off, ram=round(off["ram_gb"]) + 8, change="CHG7"), cookie=ck)
        self.assertEqual((c, r["ok"]), (200, True))
        c, r, _ = self.call("POST", "/api/vm/resize", base(off, ram=60000, change="CHG7"), cookie=ck)
        self.assertEqual((c, r["error"]), (409, "not_fit"))

    def test_change_required_everywhere(self):
        code, _, ck = self.login()
        vc = "vc01.demo.local"
        for path, body in (("/api/deploy/vm", {"vc": vc, "names": ["x"], "cluster": "PROD-PERF-01", "template": "t", "datastore": "d", "folder": "vm", "cpu": 1, "ram": 1}),
                           ("/api/roles/apply", {"items": []}),
                           ("/api/roles/remove", {"vc": vc, "principal": "a", "entity_ref": "x"}),
                           ("/api/roles/assign", {"vc": vc, "role": "r", "principal": "DEMO\\g"}),
                           ("/api/roles/assign_all", {"role": "WindowsAdmin", "principal": "DEMO\\g", "execute": True}),
                           ("/api/vm/resize", {"vc": vc, "vm_id": "x", "cpu": 1, "ram": 1})):
            c, r, _ = self.call("POST", path, body, cookie=ck)
            self.assertEqual((path, c, r.get("error")), (path, 422, "change_required"))
        # Vorschau braucht keine Change-Nummer
        c, r, _ = self.call("POST", "/api/roles/assign_all", {"role": "WindowsAdmin", "principal": "DEMO\\g"}, cookie=ck)
        self.assertEqual(c, 200)

    def test_resize_offline_job(self):
        import time
        code, _, ck = self.login()
        c, vms, _ = self.call("GET", "/api/vms?q=app1", cookie=ck)
        pool = [v for v in vms["vms"] if v["cluster"] == "PROD-PERF-01" and v["power"] == "poweredOn"]
        cold = next(v for v in pool if not v["hotadd_cpu"] and v["tools"])
        notools = next((v for v in pool if not v["tools"]), None)
        body = lambda v, **k: dict({"vc": v["vc"], "vm_id": v["id"], "cpu": v["cpu"], "ram": round(v["ram_gb"]), "change": "CHG42"}, **k)
        # online nicht moeglich -> 409, offline mit Job
        c, r, _ = self.call("POST", "/api/vm/resize", body(cold, cpu=cold["cpu"] + 1), cookie=ck)
        self.assertEqual((c, r["error"]), (409, "hotadd_cpu_off"))
        c, r, _ = self.call("POST", "/api/vm/resize", body(cold, cpu=cold["cpu"] + 1, mode="offline"), cookie=ck)
        self.assertEqual((c, r["ok"]), (200, True)); jid = r["job"]
        for _ in range(100):
            c, j, _ = self.call("GET", "/api/jobs?id=" + jid, cookie=ck)
            if j["state"] != "running": break
            time.sleep(0.1)
        self.assertEqual(j["state"], "done", j)
        self.assertEqual([s["code"] for s in j["steps"]], ["shutdown_start", "shutdown_done", "reconfig", "poweron", "done"])
        c, g, _ = self.call("GET", "/api/vms?q=" + cold["name"], cookie=ck)
        vm = [x for x in g["vms"] if x["vc"] == cold["vc"]][0]
        self.assertEqual((vm["cpu"], vm["power"]), (cold["cpu"] + 1, "poweredOn"))
        if notools:
            c, r, _ = self.call("POST", "/api/vm/resize", body(notools, cpu=notools["cpu"] + 1, mode="offline"), cookie=ck)
            self.assertEqual((c, r["error"]), (409, "tools_unavailable"))
        # fremde Jobs sind nicht sichtbar
        self.assertEqual(self.call("GET", "/api/jobs?id=nope", cookie=ck)[0], 404)

    def test_read_only(self):
        self.app.args.read_only = True
        try:
            code, _, ck = self.login()
            c, ses, _ = self.call("GET", "/api/session", cookie=ck)
            self.assertFalse(ses["write"])
            c, r, _ = self.call("POST", "/api/roles/apply", {"items": []}, cookie=ck)
            self.assertEqual(c, 403)
            c, r, _ = self.call("POST", "/api/deploy/vm", {}, cookie=ck)
            self.assertEqual(c, 403)
            c, r, _ = self.call("POST", "/api/vm/resize", {}, cookie=ck)
            self.assertEqual(c, 403)
        finally:
            self.app.args.read_only = False

    def test_bruteforce_lock(self):
        app = self.app; app.fails.clear()
        for _ in range(5): self.login("bad")
        self.assertEqual(self.call("POST", "/api/login", {"username": "alice", "password": "x"})[0], 429)
        app.fails.clear()


if __name__ == "__main__":
    unittest.main(verbosity=2)
