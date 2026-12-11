"""Optionaler Browser-Rauchtest (Playwright + Chrome): python tests/e2e_smoke.py  -> Screenshots in /tmp/tb-shots"""
import os
import sys
import threading

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import server  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

app, args = server.build_app(["--demo", "--port", "0", "--host", "127.0.0.1", "--data", "/tmp/tb-e2e-data"])
srv = server.make_server(app, args)
threading.Thread(target=srv.serve_forever, daemon=True).start()
url = f"http://127.0.0.1:{srv.server_address[1]}/"
os.makedirs("/tmp/tb-shots", exist_ok=True)
errors = []
with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox"])
    pg = b.new_page(locale="de-DE", viewport={"width": 1500, "height": 900})
    pg.on("console", lambda m: errors.append(m.text + " @ " + m.location.get("url", "")) if m.type == "error" and "401" not in m.text else None)
    pg.on("pageerror", lambda e: errors.append(str(e)))
    pg.on("dialog", lambda d: d.accept("" if d.type == "prompt" else None))
    pg.goto(url)
    pg.fill("#lg-user", "admin"); pg.fill("#lg-pass", "x"); pg.click("#login-form button[type=submit]")
    pg.wait_for_selector("#side .node")
    def go(i, shot=None):
        pg.click(f'#side .node[data-id="{i}"]'); pg.wait_for_timeout(700)
        if shot: pg.screenshot(path=f"/tmp/tb-shots/{shot}.png")
    go("HypervisorPlatform", "roles"); go("HypervisorCluster", "aff"); go("HypervisorRessources", "cap"); go("HypervisorNetworking", "nb")
    pg.fill("#nb-in", "120 130"); pg.click("text=VLANs laden"); pg.wait_for_timeout(600); pg.screenshot(path="/tmp/tb-shots/nb.png")
    go("HypervisorHosts", "ns")
    go("HypervisorHostUpdates", "upd0"); pg.click("text=Update-Scan starten"); pg.wait_for_selector("#page .sev", timeout=20000); pg.wait_for_timeout(400)
    assert pg.locator("#page table").count() == 3, "drei Tabellen (Firmware, Treiber, OS)"
    pg.screenshot(path="/tmp/tb-shots/upd_all.png")
    go("ClusterUpdate"); pg.fill("#hu-dummy", "dummy1"); pg.click("#page button.primary"); pg.wait_for_selector("#page .ok", timeout=20000); pg.screenshot(path="/tmp/tb-shots/hu.png")
    assert "Probelauf beendet" in pg.inner_text("#page pre.log")
    go("Firmware"); pg.wait_for_timeout(300); assert pg.locator("#page table").count() == 1; pg.screenshot(path="/tmp/tb-shots/upd_fw.png")
    go("VirtualServers"); go("VirtualHardware"); go("VirtualCompute")
    pg.fill("#r-q", "hvcl"); pg.keyboard.press("Enter"); pg.wait_for_timeout(500)
    pg.click("#page table tbody tr"); pg.wait_for_timeout(300); pg.click("text=Prüfen"); pg.wait_for_timeout(500); pg.screenshot(path="/tmp/tb-shots/resize.png")
    go("VirtualServerDeployment", "deploy"); go("ContainerServices"); go("ContainerNodes", "placeholder"); go("VirtualDesktops"); go("VirtualDesktop"); go("VirtualDesktopHardware", "desktop"); pg.fill("#r-q", "app"); pg.keyboard.press("Enter"); pg.wait_for_timeout(500); pg.screenshot(path="/tmp/tb-shots/desktop.png"); go("Billing")
    pg.click("#side .node.help"); pg.wait_for_timeout(500); pg.screenshot(path="/tmp/tb-shots/help.png")
    pg.select_option("#lang", "en"); pg.wait_for_timeout(600); pg.screenshot(path="/tmp/tb-shots/lang_en.png")
    txt = pg.inner_text("body")
    b.close()
print("console errors:", errors)
assert not errors
import re
raw = re.findall(r"\bw\.[a-z]+\.[A-Za-z_.]+", txt)
print("unaufgeloeste Schluessel:", raw)
assert not raw
