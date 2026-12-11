"""Update-Uebersicht: NVD-Client, OME-/WU-/ESXi-Umsetzung, Anreicherung, Hyper-V-Anbindung (Fake) und API im Demo-Modus."""
import json
import threading
import time

import pytest

import hyperv
import psremote
import updates as U
from tests.test_api import Cli, srv  # noqa: F401  (Fixture)
from tests.test_hyperv import FakeRemote


def nvd_doc(score, key="cvssMetricV31"):
    return {"vulnerabilities": [{"cve": {"metrics": {key: [{"cvssData": {"baseScore": score}}]}}}]}


def test_sev_thresholds():
    assert [U.sev_of(x) for x in (None, 0, 0.1, 3.9, 4.0, 6.9, 7.0, 8.9, 9.0, 10)] == \
        ["none", "none", "low", "low", "medium", "medium", "high", "high", "critical", "critical"]
    assert U.vendor_sev("Important") == "high" and U.vendor_sev("Urgent") == "high" and U.vendor_sev("x") == "none"


def test_nvd_parse_order_and_cache(tmp_path):
    calls = []

    def fetch(url, hdr):
        calls.append(url)
        return {"CVE-2024-0001": nvd_doc(9.8), "CVE-2024-0002": nvd_doc(5.0, "cvssMetricV2"), "CVE-2024-0003": {"vulnerabilities": []}}[url.split("cveId=")[1]]

    sleeps = []
    path = str(tmp_path / "c.json")
    n = U.NvdClient("", path, fetch=fetch, sleep=sleeps.append)
    sc, err = n.scores(["cve-2024-0001", "CVE-2024-0002", "CVE-2024-0003", "CVE-2024-0001"])
    assert sc == {"CVE-2024-0001": 9.8, "CVE-2024-0002": 5.0, "CVE-2024-0003": None} and not err
    assert len(calls) == 3                       # Dublette nur einmal
    assert n.interval == 6.5                     # ohne Key gedrosselt
    n2 = U.NvdClient("key", path, fetch=lambda u, h: 1 / 0)       # aus der Datei: kein Netzwerk noetig
    assert n2.scores(["CVE-2024-0001"])[0] == {"CVE-2024-0001": 9.8} and n2.interval == 0.7


def test_nvd_network_error_keeps_partial(tmp_path):
    def fetch(url, hdr):
        if "0002" in url:
            raise U.UpdateError("timeout")
        return nvd_doc(7.5)

    n = U.NvdClient("k", None, fetch=fetch, interval=0)
    sc, err = n.scores(["CVE-2024-0001", "CVE-2024-0002", "CVE-2024-0003"])
    assert sc == {"CVE-2024-0001": 7.5} and "timeout" in err
    assert "CVE-2024-0002" not in n.cache        # Fehler werden nicht gemerkt


def test_wu_items_categories():
    res = {"results": [{"node": "hvn01", "build": "10.0.20348.2461", "updates": [
        {"id": "g1", "title": "CU 2026-01", "type": 1, "kb": ["5034000"], "cves": ["CVE-2026-0001", "cve-2026-0001"], "msrc": "Critical", "reboot": True},
        {"id": "g2", "title": "Intel NIC (Intel X)", "type": 2, "kb": [], "cves": [], "driver_date": "2026-01-02"}]}], "failed": []}
    it = U.wu_items(res, "vmm1", {"hvn01": "CL1"}, "host")
    assert [i["category"] for i in it] == ["os", "driver"]
    assert it[0]["id"] == "KB5034000" and it[0]["cves"] == ["CVE-2026-0001"] and it[0]["cluster"] == "CL1" and it[0]["installed"] == "10.0.20348.2461"
    assert it[1]["available"] == "2026-01-02"


def test_ome_items():
    dev = [{"name": "HVN01.corp.local", "tag": "ABC123", "components": [
        {"Id": 1, "Name": "BIOS", "CurrentVersion": "1.0", "Version": "2.0", "UpdateAction": "UPGRADE", "Criticality": "Urgent", "ImpactAssessment": "fixes CVE-2025-1111, CVE-2025-2222"},
        {"Id": 2, "Name": "NIC Driver", "CurrentVersion": "1", "Version": "2", "UpdateAction": "UPGRADE"},
        {"Id": 3, "Name": "iDRAC", "CurrentVersion": "7", "Version": "7", "UpdateAction": "NONE"}]},
        {"name": "unknown01", "tag": "ZZZ", "components": [{"Id": 4, "Name": "RAID Firmware", "UpdateAction": "UPGRADE", "Version": "9"}]}]
    hm = {"hvn01": {"system": "hvn01", "platform": "vmm1", "cluster": "CL1"}}
    items, unm = U.ome_items(dev, hm, [{"match": "^RAID", "cves": ["CVE-2025-3333"]}])
    assert unm == ["unknown01"]
    assert [(i["category"], i["system"]) for i in items] == [("firmware", "hvn01"), ("driver", "hvn01"), ("firmware", "unknown01")]
    assert items[0]["cves"] == ["CVE-2025-1111", "CVE-2025-2222"] and items[2]["cves"] == ["CVE-2025-3333"]
    assert items[0]["cluster"] == "CL1" and items[2]["platform"] == ""


def test_ome_client_pagination():
    pages = {"/api/UpdateService/Baselines?$top=200": {"value": [{"Id": 7}]},
             "/api/UpdateService/Baselines(7)/DeviceComplianceReports?$top=200": {"value": [{"DeviceName": "a", "ServiceTag": "T1", "ComponentComplianceReports": [{"Id": 1}]}],
                                                                                 "@odata.nextLink": "/next"},
             "/next": {"value": [{"DeviceName": "a", "ServiceTag": "T1", "ComponentComplianceReports": [{"Id": 2}]}]}}
    c = U.OmeClient("https://ome/", "u", "p", fetch=lambda url, tok: pages[url.replace("https://ome", "")], post=lambda u, b: "tok")
    d = c.compliance()
    assert len(d) == 1 and [x["Id"] for x in d[0]["components"]] == [1, 2]


def test_esxi_items():
    b = {"8.0": {"releases": [{"build": 100, "name": "U1", "fixes": ["CVE-2025-0001"]}, {"build": 200, "name": "U2", "fixes": ["CVE-2025-0002", "CVE-2025-0001"]}]}}
    hs = [{"name": "e1", "cluster": "C", "version": "8.0.1", "build": "50"}, {"name": "e2", "cluster": "C", "version": "8.0.1", "build": "100"},
          {"name": "e3", "cluster": "C", "version": "8.0.1", "build": "200"}, {"name": "e4", "cluster": "C", "version": "7.0.3", "build": "1"}]
    it = U.esxi_items(hs, b, "vc1")
    assert [i["system"] for i in it] == ["e1", "e2"]
    assert it[0]["cves"] == ["CVE-2025-0001", "CVE-2025-0002"] and set(it[1]["cves"]) == {"CVE-2025-0001", "CVE-2025-0002"} and it[0]["available"] == "build 200"


def test_enrich_and_summary():
    items = [{"category": "os", "platform": "p", "system": "a", "cves": ["CVE-2025-0001", "CVE-2025-0002"], "vendor_sev": ""},
             {"category": "os", "platform": "p", "system": "b", "cves": ["CVE-2025-0003"], "vendor_sev": "Important"},
             {"category": "driver", "platform": "p", "system": "a", "cves": [], "vendor_sev": ""}]
    U.enrich(items, {"CVE-2025-0001": 4.0, "CVE-2025-0002": 9.1, "CVE-2025-0003": None})
    assert items[0]["score"] == 9.1 and items[0]["sev"] == "critical" and items[0]["cves"][0]["id"] == "CVE-2025-0002"
    assert items[1]["score"] is None and items[1]["sev"] == "high" and items[1]["sev_src"] == "vendor"
    assert items[2]["sev"] == "none" and items[2]["sev_src"] == ""
    s = U.summarize(items)
    assert s["os"]["total"] == 2 and s["os"]["critical"] == 1 and s["os"]["systems"] == 2 and s["driver"]["none"] == 1 and s["firmware"]["total"] == 0


def test_hyperv_update_scan_fake():
    scan = {"hosts": {"results": [{"node": "n1", "build": "10.0.1", "updates": [{"id": "x", "title": "T", "type": 1, "kb": ["1"], "cves": ["CVE-2025-0001"]}]}], "failed": ["n2"]},
            "vms": {"results": [{"node": "vm1", "build": "10.0.2", "updates": [{"id": "y", "title": "V", "type": 1, "kb": [], "cves": []}]}], "failed": []}}
    vmq = {"vms": [{"name": "vm1", "power": "poweredOn", "guest_os": "Windows Server 2022", "cluster": "C"},
                   {"name": "lin1", "power": "poweredOn", "guest_os": "Red Hat", "cluster": "C"},
                   {"name": "off1", "power": "poweredOff", "guest_os": "Windows Server 2022", "cluster": "C"}]}
    s = psremote.PsSettings()
    b = hyperv.HyperVBackend(s, remote=FakeRemote({"info": {"version": "10", "nodes": ["n1", "n2"], "is_cluster": True}, "scan": scan, "list_vms": vmq}))
    c = b.login({"type": "hv", "name": "cl1"}, "u", "p")
    r = c.update_scan(True)
    assert [i["system"] for i in r["items"]] == ["n1", "vm1"] and r["items"][1]["sys_kind"] == "vm" and r["skipped"] == 2 and r["failed"] == ["n2"]
    call = [x for x in b.remote.calls if x[3]["op"] == "scan"][0]
    assert call[2] == "updates" and call[3]["hosts"] == ["n1", "n2"] and call[3]["vms"] == ["vm1"]
    assert c.update_scan(False)["skipped"] == 0


# ---------------------------------------------------------------- API (Demo)
def login(port, user="admin"):
    c = Cli(port)
    assert c.call("POST", "/api/login", {"username": user, "password": "x"})[0] == 200
    return c


def run_scan(c, vms=False):
    st, d = c.call("POST", "/api/updates/scan", {"include_vms": vms})
    assert st == 200
    for _ in range(300):
        st, j = c.call("GET", "/api/jobs?id=" + d["job"])
        if j["state"] != "running":
            break
        time.sleep(0.05)
    assert j["state"] == "done", j
    st, res = c.call("GET", "/api/updates/result?id=" + d["job"])
    assert st == 200
    return res


def test_api_scan_demo(srv):  # noqa: F811
    c = login(srv)
    st, s0 = c.call("GET", "/api/updates/status")
    assert st == 200 and s0["nvd"] and s0["ome"] and s0["last"] is None
    res = run_scan(c)
    assert {i["category"] for i in res["items"]} == {"firmware", "driver", "os"}
    assert res["ome"] == "ok" and res["summary"]["os"]["total"] > 0 and not res["nvd_error"]
    scored = [i for i in res["items"] if i["score"] is not None]
    assert scored and all(i["sev"] == U.sev_of(i["score"]) for i in scored)
    sc = [i["score"] for i in res["items"] if i["score"] is not None]
    assert res["items"][0]["score"] == max(sc)                        # absteigend nach Score
    assert any(i["system"].startswith("esx-") and i["category"] == "os" for i in res["items"])   # ESXi aus esxi_builds
    assert any(i["sev_src"] == "vendor" for i in res["items"])        # CVE ohne Score -> Herstellerstufe
    assert not any(i["sys_kind"] == "vm" for i in res["items"])
    res2 = run_scan(c, True)
    assert any(i["sys_kind"] == "vm" for i in res2["items"]) and res2["failed"] and res2["include_vms"]
    st, s1 = c.call("GET", "/api/updates/status")
    assert s1["last"]["ts"] == res2["ts"]


def test_api_updates_menu_and_access(srv):  # noqa: F811
    c = login(srv, "ro")                                              # nur 'view' reicht (lesend)
    st, s = c.call("GET", "/api/session")
    ids = []

    def walk(ns):
        for n in ns:
            ids.append((n["id"], n.get("page"), n.get("category")))
            walk(n.get("children", []))
    walk(s["menu"])
    assert ("Firmware", "upd", "firmware") in ids and ("Driver", "upd", "driver") in ids and ("OS", "upd", "os") in ids and ("HypervisorHostUpdates", "upd", None) in ids
    assert c.call("POST", "/api/updates/scan", {})[0] == 200
    st, d = Cli(srv).call("POST", "/api/updates/scan", {})
    assert st == 401                                                  # ohne Anmeldung
    st, d = c.call("GET", "/api/updates/result?id=nope")
    assert st == 404
