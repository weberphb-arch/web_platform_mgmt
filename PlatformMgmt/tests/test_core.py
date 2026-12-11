import core


def test_parse_connections():
    t = """# Kommentar
vc01.example.local
vcenter: vc02.example.local:443  # inline
scvmm:vmm01.example.local
HV: hvcl01
hyperv:hvcl01
https://vc03.example.local/ui
"""
    r = core.parse_connections(t)
    assert r == [{"type": "vcenter", "name": "vc01.example.local"}, {"type": "vcenter", "name": "vc02.example.local"},
                 {"type": "scvmm", "name": "vmm01.example.local"}, {"type": "hv", "name": "hvcl01"},
                 {"type": "vcenter", "name": "vc03.example.local"}]


def test_reserve_reduces_free_ram():
    raw = {"type": "hv", "vc": "v", "cluster": "C-STD", "hosts": 4, "act": 4, "cores_tot": 128, "cores_max": 32, "thr_tot": 256, "thr_max": 64,
           "ram_tot": 2048.0, "ram_max": 512.0, "host_rams": [512.0] * 4, "cpu_on": 0, "ram_on": 0.0, "cpu_all": 0, "ram_all": 0.0,
           "vms_on": 0, "vms_all": 0, "rz": [], "grp_names": []}
    a = core.calc_cap(raw, core.cap_rule("v", "C-STD", {}), False, True, 1.0, 0.0)
    b = core.calc_cap(raw, core.cap_rule("v", "C-STD", {}), False, True, 1.0, 32.0)
    assert a["free_ram"] - b["free_ram"] > 0


def test_subnet_range_and_names():
    assert core.subnet_range("10.0.0.0/24") == {"first": "10.0.0.1", "last": "10.0.0.254"}
    assert core.subnet_range("10.0.0.0/31") == {"first": "10.0.0.0", "last": "10.0.0.1"}
    assert core.nb_names("MW", "App", 120)["vmnet"] == "VMNET_MW_App_120"
    assert core.valid_prefix("10.1.2.0/24") and not core.valid_prefix("10.1.2.0/24; x")


def test_affinity_conflicts():
    rules = [{"kind": "AS", "name": "A", "rule_type": "DifferentNode", "members": ["a", "b", "c"]},
             {"kind": "CL", "name": "R", "rule_type": "SameNode", "members": ["x", "y"]}]
    assert core.affinity_conflicts(rules, ["a", "b"], True)[0]["name"] == "A"
    assert core.affinity_conflicts(rules, ["x", "y"], False)[0]["name"] == "R"
    assert core.affinity_conflicts(rules, ["a", "x"], True) == []


def test_scvmm_role_rows():
    defs = core.RoleDefs()
    d0 = defs.roles[0]
    pre = "Vmm_Role_"
    data = {"roles": [{"name": pre + d0["name"].replace(" ", ""), "profile": "ReadOnlyAdmin", "members": [], "scoped": True}]}
    rows, det = core.scvmm_role_rows("vmm.x", data, defs, pre)
    assert rows[0]["status"] == "DIFFERENT" and det[f"vmm.x|{pre}{d0['name'].replace(' ', '')}"]["_action"] == "profile_mismatch"
    assert any(r["status"] == "MISSING" for r in rows)
