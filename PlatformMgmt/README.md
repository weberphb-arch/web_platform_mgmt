# Virtualisierungs-Toolbox (Web) 2.4.0

Browser-Oberfläche im CGI-Look für mehrere Admins mit **zentralem Server**. Aus der *vCenter Toolbox (Web)* ist eine gemeinsame Oberfläche für **vCenter, SCVMM und Hyper-V** geworden:

| Bereich | vCenter | SCVMM | Hyper-V (Cluster/Host) |
|---|---|---|---|
| Verbindungen (Status je Server) | ✔ | ✔ | ✔ |
| Kapazität / VM-Placement (N+1, Ratios, T-Shirt-Sizes, vRAM, Host-RAM-Limit, Workload-Platzierung, gespiegelte Cluster) | ✔ | ✔ | ✔ |
| Host-Reserve (GB RAM je Host) | – | ✔ | ✔ |
| VM anpassen (Prüfung + Durchführung) | online (Hot-Add) oder Herunterfahren → ändern → starten | wie vCenter | **immer** Herunterfahren → ändern → starten |
| Deployment | Template-Klon | VHDX-Vorlage | VHDX-Vorlage |
| Rollen | Matrix-Rollen, Privilegien, Berechtigungen | Benutzerrollen (Profil, Scope), Mitglieder | lokale Gruppen auf allen Cluster-Knoten |
| AD-Gruppensuche / Zuweisen auch auf allen Servern | ✔ | ✔ | (je Gruppe) |
| Affinität (Availability Set / Cluster-Regel) | – | ✔ | – |
| NetBox → Netzwerke | – | ✔ | – |
| Node Setup (Hyper-V-Host einrichten) | – | ✔ (läuft über den SCVMM-Server) | ✔ (läuft über den Verwaltungs-Host) |

Dazu: Sprachen DE/EN/FR/PT (Dropdown), Hilfe-Seite (Hilfetexte in **DE und EN**, bei FR/PT erscheint die englische Hilfe), sortierbare Tabellen, CSV-Export, Demo-Modus. **Bei jeder Änderung ist eine Change-Nummer Pflicht** (Server-Log: `change=…`, mit Benutzername).

> ## Wichtig: Teststand
> Getestet wurde im **Demo-Modus** und gegen **simulierte PowerShell-Antworten** (FakeRemote): Fachlogik (`tests/test_core.py`), PSRP-Aufbau/Parser und Backend-Klassen (`tests/test_hyperv.py`), die komplette HTTP-API inkl. Schreibfunktionen (`tests/test_api.py`) und die Oberfläche per Browser (`tests/e2e_smoke.py`).
>
> **Nicht getestet** (es standen weder vCenter, SCVMM noch Hyper-V zur Verfügung):
> - die **PowerShell-Skripte** `ps/*.ps1` – sie wurden **nicht ausgeführt und auch nicht per PowerShell-Parser auf Syntax geprüft** (kein PowerShell in der Entwicklungsumgebung). Bitte vor dem ersten Einsatz auf dem SCVMM-Server einmal laden (`[scriptblock]::Create((Get-Content ps\scvmm.ps1 -Raw))` bzw. mit PSScriptAnalyzer) und mit Testobjekten ausprobieren. Einzelne SCVMM-Eigenschaften sind aus der Dokumentation abgeleitet (z. B. Hot-Add/`VMAddition`, `UserRoleProfile`, `Scope`) und können je nach UR/Version abweichen.
> - die **PSRP-Verbindung** (`psremote.py`/pypsrp, WinRM, Streaming beim Node Setup) und der **zweite Hop** zu den Hyper-V-Knoten,
> - die LDAP-Gruppensuche über den Verwaltungs-Host, das Anlegen von Benutzerrollen/Netzwerken/Affinitätsregeln, VM-Anpassung und Klonen/VHDX-Deployment auf echten Systemen,
> - `vsphere.py` (pyvmomi) ist unverändert aus der vCenter Toolbox übernommen.
>
> Bitte zuerst mit Testobjekten und im `--read-only`-Modus beginnen (Lesefunktionen: Kapazität, Rollen anzeigen, Affinität anzeigen, NetBox laden).

## Schnellstart
```bash
pip install -r requirements.txt
python3 server.py --demo                       # Demo (vCenter + SCVMM + Hyper-V erfunden) -> http://localhost:8443
```
Produktiv:
```bash
cp connections.txt.example connections.txt     # Server eintragen
python3 server.py --connections connections.txt --cert server.crt --key server.key --verify-ssl \
        --ps-auth credssp --ps-ca-file ca.pem --log-file toolbox.log
```
Allgemeine Optionen: `--port 8443`, `--session-timeout 30` (Min.), `--cache-seconds 60`, `--ca-file ca.pem` (vCenter), `--data ./data`, `--read-only`, `--shutdown-timeout 300`, `--reserve 32` (Standard-Host-Reserve in GB RAM).

### Verbindungsliste
```
vcenter01.example.local            # ohne Präfix = vCenter (alte vcenters.txt funktioniert weiter, --vcenters ist ein Alias)
scvmm:vmm01.example.local          # SCVMM-Server (PowerShell läuft direkt dort)
hv:hvcluster01.example.local       # Hyper-V-Cluster oder einzelner Host
```
Das **erste vCenter** entscheidet über Benutzername/Kennwort (wird vor allen anderen Einträgen versucht). Nur dieser eine Server bekommt bei falschem Kennwort einen Login-Versuch (Schutz vor AD-Kontosperrung).

## Menü (Seitenleiste) und Plattform-Rechte
Links steht ein einklappbarer Menübaum aus `menu.json`. Sichtbar ist nur, wofür der angemeldete Benutzer **auf den Plattformen selbst** Rechte hat:
- **Fähigkeiten** (`view`, `resize`, `deploy`, `roles`, `affinity`, `network`, `hostsetup`, `hostupdate`, `billing`) werden beim Login je Server ermittelt und in `rights.json` zugeordnet:
  - **vCenter:** der Benutzer muss alle genannten Privilegien am Root-Objekt haben (`HasPrivilegeOnEntity` mit der eigenen Sitzung), z. B. `resize` = `VirtualMachine.Config.CPUCount` + `…Memory`.
  - **SCVMM:** Mitgliedschaft des Benutzers (oder einer seiner AD-Gruppen) in einer Benutzerrolle; das Rollenprofil (Administrator, FabricAdmin, DelegatedAdmin, ReadOnlyAdmin …) bestimmt die Fähigkeiten.
  - **Hyper-V:** Mitglied (direkt oder über Gruppe) in der lokalen Gruppe Administratoren bzw. Hyper-V-Administratoren auf den Knoten.
- Jeder Menüknoten hat optional `needs` (Fähigkeit). Das gilt für die **Seite** des Knotens; Unterknoten bleiben unabhängig sichtbar. Ohne `needs` ist er frei. Optional zusätzlich `groups` (AD-Gruppen, gilt auch für alle Kinder).
- **Server-seitig erzwungen:** API-Aufrufe werden gegen die erlaubten Seiten geprüft (403 `forbidden_page`), und jede Änderung gegen die Fähigkeit **auf dem betroffenen Server** (403 `no_platform_right`).
- **Zuordnung:** `HypervisorPlatform`→Rollen, `HypervisorCluster`→Affinität, `HypervisorRessources`→Kapazität, `HypervisorNetworking`→NetBox, `HypervisorHosts`→Node Setup, `VirtualServerDeployment`/`VirtualCompute`→Deployment/VM anpassen für **Server-VMs**, `VirtualDesktopDeployment`/`VirtualDesktopHardware`→dieselben Seiten für **Windows-Client-VMs**. Alle anderen Knoten sind Platzhalter ohne Funktion (`show_placeholders: false` blendet sie aus); `Billing` verlangt `billing`.
- **Server oder Desktop:** VMs mit Windows-Client-Gast-OS (Windows 7/8/10/11) gelten als Desktop, alle anderen als Server (`rights.json` → `os`). Gast-OS: vCenter `guestFullName`, SCVMM `OperatingSystem.Name`; **Hyper-V liefert kein Gast-OS** – dort greift ein Namensmuster (`client_name_regex`, Standard `^(vdi|w10|w11|win10|win11|desk)`), sonst „Server“. Vorlagen werden über `template_regex`/`template_exclude` im Menüknoten getrennt.
- **Ungetestet:** die Rechteabfragen (`HasPrivilegeOnEntity`, Rollenmitgliedschaft über `Get-UserGroups` per PowerShell) wurden nur gegen Demo-/Fake-Daten geprüft. Gelingt die Abfrage nicht, hat der Benutzer nur `view` (Kapazität) – Option `--menu`, `--rights` für eigene Dateien. Das Menü regelt die Sichtbarkeit; die Rechte auf den Plattformen selbst bleiben maßgeblich.

## Update-Übersicht (Firmware, Treiber, Betriebssystem, CVEs)
Menü `HypervisorHostUpdates` (alle drei Tabellen) bzw. `Firmware`, `Driver`, `OS` (je eine Tabelle). Rein lesend, Recht `view`, keine Change-Nummer. Zeigt je Kategorie die Systeme mit fehlenden Updates, die CVEs und einen **CVSS-Score in Farbe** (kritisch ≥ 9,0 · hoch ≥ 7,0 · mittel ≥ 4,0 · niedrig, grau = kein Score). Zahl **und** Text stehen im Badge, die Farbe ist nie das einzige Merkmal.

| Kategorie | Quelle |
|---|---|
| OS und Treiber (Hyper-V/SCVMM-Hosts, optional Windows-VMs) | Windows Update Agent auf dem System per Remote-PowerShell (`ps/updates.ps1`), es zählt die Konfiguration des Systems (Microsoft Update/WSUS) |
| Firmware (und Treiber) der Server | Dell OpenManage Enterprise: `--ome-url`, Zugang über `OME_USER`/`OME_PASSWORD`, Zuordnung über Hostnamen oder `--ome-map` |
| ESXi-Hosts (OS) | Build-Vergleich mit `esxi-builds.json` (`--esxi-builds`), die ihr aus den VMware-Advisories pflegt (siehe `esxi-builds.json.example`) |
| CVSS-Score | NVD-API 2.0 (v4.0 → v3.1 → v3.0 → v2), Zwischenspeicher `data/nvd-cache.json`; `NVD_API_KEY` empfohlen (50 statt 5 Abfragen je 30 s); `--no-nvd` schaltet ab |

Hinweise: Der Server braucht Zugriff auf `services.nvd.nist.gov` (Proxy/Firewall). Scheitert die NVD, bleiben die CVEs ohne Score (grau bzw. Herstellerstufe mit `*`), ein erneuter Scan setzt fort. Windows Update nennt CVEs nur, wenn Microsoft sie im Update hinterlegt hat; Dell OME liefert keine CVEs (sie werden aus Beschreibungstexten gelesen bzw. über `--fw-cves` zugeordnet). Der Score bewertet die Schwachstelle, nicht die Ausnutzbarkeit in eurer Umgebung. Der VM-Scan (Checkbox) braucht WinRM in den Gästen, ist auf `--updates-max-vms` je Verbindung begrenzt und meldet nicht erreichbare VMs.

**Ungetestet:** `ps/updates.ps1` (WUA-Suche per Invoke-Command), die Dell-OME-REST-Feldnamen (`UpdateAction`, `CurrentVersion`, `Criticality` … nach Dokumentation, bei Abweichung `ome_items()` in `updates.py` anpassen), `esxi_hosts()` und die echte NVD-Abfrage. Getestet sind nur die Auswertung und die Oberfläche mit erfundenen Demo-Daten (CVE-2099-xxxx).

## ClusterUpdate (rollierendes Host-Update)
Menü `HypervisorHostUpdates` → `ClusterUpdate`, Recht `hostupdate`. Je Host nacheinander: VMs wegmigrieren und Wartung → Treiber, dann OS-Updates per Windows Update (mit Neustart, bis nichts mehr aussteht) → Prüfung (Hypervisor-Dienste, Knotenstatus, kritische Cluster-Ereignisse) → Wartung beenden → **Dummy-VM** (antwortet nur auf Ping) auf den Host zurückmigrieren → 10 min Ping-Beobachtung → nächster Host. **Bei jedem Fehler stoppt der Lauf und der Host bleibt in Wartung.** Standard ist ein Probelauf (nur Vorprüfung). Der echte Lauf braucht eine Change-Nummer, kann abgebrochen werden und läuft als Job mit Live-Protokoll. Plattformen: Hyper-V-Cluster und SCVMM-Cluster (nicht vCenter). Ablauf, Dienste und Zeiten: Hilfe „ClusterUpdate“ und `hostupdate.json.example`.

Die Ablaufsteuerung liegt im Server (`hostupdate.py`), jeder PowerShell-Aufruf (`ps/hostupdate.ps1`) ist kurz. Die Installation läuft als geplante Aufgabe unter SYSTEM auf dem Host (der Windows Update Agent erlaubt sie nicht aus einer Remote-Sitzung).

**Nicht enthalten:** Firmware (nur in der Update-Übersicht sichtbar, bitte z. B. per Dell-OME-Baseline einspielen). **Ungetestet gegen echte Cluster:** alle PowerShell-Operationen (`Disable-SCVMHost`, `Suspend-ClusterNode`, Windows-Update-Installation per geplanter Aufgabe, Neustart-Erkennung, Cluster-Ereignisprotokoll, `Move-SCVirtualMachine`/`Move-ClusterVirtualMachineRole`). Die Ablaufsteuerung selbst ist mit einer Simulation getestet (Reihenfolge, Fehler → Host bleibt in Wartung, Abbruch, Ping-Ausfall, Zeitüberschreitungen). Bitte zuerst in einem Testcluster mit Probelauf und einem unkritischen Host probieren.

## SCVMM und Hyper-V über Remote-PowerShell
Der Server verbindet sich per **PSRP/WinRM** (pypsrp) mit dem SCVMM-Server und führt dort die Skripte aus `ps/` aus: je Aufruf `$JsonText` (Argumente als ASCII-JSON-Literal) + `common.ps1` + `scvmm.ps1` bzw. `hv.ps1`/`nodesetup.ps1`. Das Skript gibt genau eine JSON-Zeile aus (oder `{"__error": …}`); es werden keine Dateien auf dem Ziel angelegt. Hyper-V-Cluster/-Hosts werden **über den Verwaltungs-Host** (`--hv-gateway`, Standard: erster `scvmm:`-Eintrag) per `Invoke-Command` erreicht.

### WinRM einrichten (SCVMM-Server)
- HTTPS-Listener (Port 5986) mit gültigem Zertifikat; auf dem Toolbox-Server `--ps-ca-file` (CA-Bundle) angeben. `--ps-no-ssl` (5985) nur für Tests.
- Der verwendete Account braucht Admin-Rechte auf dem SCVMM-Server, in SCVMM (Administrator-Rolle) und auf den Hyper-V-Knoten.
- Linux-Server, Konto mit Kennwort: `--ps-auth negotiate` fällt auf NTLM zurück; für Kerberos `pip install "pypsrp[kerberos]"` und `krb5.conf`.

### Der zweite Hop (SCVMM-Server → Hyper-V-Knoten)
Alle Zugriffe auf die Knoten (Capacity, VMs, lokale Gruppen, Deployment, Node Setup) laufen als `Invoke-Command` **vom SCVMM-Server aus**. Dafür gibt es zwei Wege:
1. **Delegierung:** `--ps-auth credssp` (`pip install "pypsrp[credssp]"`; auf dem SCVMM-Server `Enable-WSManCredSSP -Role Server`) oder Kerberos mit eingeschränkter Delegierung. Die Anmeldedaten werden dann an den Server weitergereicht.
2. **Explizites Konto für den zweiten Hop:** `--hop-user DOMAIN\svc-hv` und Kennwort in der Umgebungsvariable `HOP_PASSWORD`.

### Konten: Admin-Konto oder Dienstkonto
- **Standard:** jeder Admin arbeitet mit **seinem eigenen** AD-Konto an allen Servern (kein Dienstkonto, Kennwort nur im Speicher der Sitzung).
- **Dienstkonto (optional):** `--hv-user svc-toolbox@domain`, Kennwort in `HV_PASSWORD`. Dann verbindet sich der Server mit diesem Konto zu SCVMM/Hyper-V; die Benutzer authentifizieren sich am (ersten) vCenter. Ohne vCenter-Eintrag verweigert der Server den Start mit Dienstkonto (sonst wäre keine Benutzerprüfung möglich). Wer was getan hat, steht im Audit-Log des Toolbox-Servers, nicht im Ereignisprotokoll von SCVMM.

### Hinweis zu PowerShell-ScriptBlock-Logging
Die Skripte werden als Text über WinRM übertragen. Ist auf dem SCVMM-Server **ScriptBlock-Logging** aktiv, landet der Skripttext einschließlich der übergebenen Argumente im Ereignisprotokoll (Microsoft-Windows-PowerShell/Operational, Ereignis 4104). Das betrifft Namen, Gruppen und – bei `--hop-user` – das **Kennwort des Hop-Kontos**. Wenn ScriptBlock-Logging nötig ist: Delegierung/CredSSP statt `--hop-user` verwenden.

### Cluster-Ratios bei Hyper-V
Das Ratio (pCPU:vCPU) wird aus dem Clusternamen abgeleitet (HANA/MAX 1:1, PERF 1:2, STD 1:5). Hyper-V-Cluster haben meist keinen Typ im Namen (→ 1:1, „UNBEKANNT“) – in der Kapazitätstabelle auf das Ratio klicken und manuell setzen (gilt für alle Admins, `data/ClusterRatios.json`). Die **Host-Reserve** (`--reserve` bzw. Feld „Reserve je Host“) zieht RAM für das Host-Betriebssystem vom N+1-RAM ab.

## Funktionen im Detail
- **VM anpassen:** Check (N+1, Hot-Add, Größenregeln) → Durchführung. Läuft die VM und geht die Änderung nicht online (oder ist es Hyper-V), wird ein **Gast-Shutdown → Änderung → Start** angeboten (Fortschritt live, `--shutdown-timeout`). Schlägt die Änderung fehl, wird die VM wieder gestartet. Hyper-V kennt kein Hot-Add.
- **Deployment:** Prüfen (Namen inkl. 15-Zeichen-NetBIOS-Hinweis, Host-RAM, Speicher, DRS, Kapazität, Platzierung, Größe) → Bestätigen → je VM erstellen. SCVMM/Hyper-V: Vorlage = VHDX im Vorlagenordner (`--tpl-folder` oder Feld), Generation 1/2, optional als Cluster-Rolle (HA), Zielknoten = meisten freiem RAM.
- **Rollen:** vCenter wie bisher; SCVMM: `<Kürzel>_Role_<Funktion>` mit Profil laut `roles_hv.json`, fehlender Scope wird auf „All Hosts“ gesetzt. **Das Profil einer bestehenden SCVMM-Rolle lässt sich nicht ändern** (Meldung statt Änderung). Hyper-V: lokale Gruppen (per SID: Administratoren, Hyper-V-Administratoren, Leistungsüberwachung, Ereignisprotokoll) auf allen Knoten; „Abweichend“ = Knoten unterscheiden sich.
- **Affinität (SCVMM):** „Getrennt“ = Availability Set, „Zusammen“ = Cluster-Affinitätsregel `SameNode` (Windows Server 2022+, Cluster-Cmdlets auf dem SCVMM-Server oder über einen Cluster-Knoten). Konfliktprüfung gegen Gegenregeln, Regeln/Mitglieder entfernen.
- **NetBox → SCVMM:** liest VLANs/Prefixe (nur lesend, IPv4) und legt Logical Network, Network Site, VM-Netzwerk/Subnetz und IP-Pool an, optional Bindung an Uplink-Port-Profile. Konfiguration auf dem Server: `--netbox-url`, Token in `NETBOX_TOKEN` oder `--netbox-token-file`, Tenant-Zuordnung `--netbox-tenant-map` (siehe `netbox-tenants.json.example`), `--uplinks`. Die Objektnamen werden serverseitig neu berechnet und validiert.
- **Node Setup:** Hyper-V-Rolle/Features, Firewall-Logging, SCVMM-Firewallregeln, Installationsdateien kopieren, CWA/Flexera, Networker, Hosts-Datei, Neustart – mit Live-Protokoll. Vorbelegung über `--ns-source`, `--ns-features`.

## Betrieb
- **HTTPS** verwenden (`--cert/--key` oder Reverse Proxy). Ohne HTTPS: Klartext-Kennwörter!
- **Lockout-Schutz:** 5 Fehlversuche je IP = 10 Min. Sperre.
- **Dienst:** Linux per systemd (`toolbox.service.example`), Windows z. B. NSSM; Docker: siehe `Dockerfile`. Geheimnisse (`HV_PASSWORD`, `HOP_PASSWORD`, `NETBOX_TOKEN`) nur über Umgebung/geschützte Datei.
- **Audit-Log:** `DEPLOY`, `RESIZE`, `ROLE`, `ASSIGN`, `UNASSIGN`, `AFFINITY`, `NETBOX`, `NODESETUP` – jeweils mit Benutzer, Ziel und `change=…`.
- `--read-only`: Schreibfunktionen gesperrt (API antwortet 403). Lesende NetBox-/Affinitätsprüfungen bleiben möglich.
- Design: CGI-Rot `#E31937`, Violett `#5236ab` (`static/style.css`, `:root`). Das CGI-Logo ist nicht enthalten.

## Tests
```bash
pip install pytest
python3 -m pytest tests                  # Fachlogik, PSRP/Backends (Fake), komplette API im Demo-Modus
python3 tests/e2e_smoke.py               # optional: Browser-Rauchtest (Playwright + Chrome), Screenshots in /tmp/tb-shots
```
Die Demo (`--demo`) enthält 2 vCenter (eins „nicht erreichbar“), 1 SCVMM, 1 Hyper-V-Cluster, 1 Einzelhost, eine Demo-NetBox (VLANs 120/130 passen, 140 ohne Prefix, 150 ohne Tenant) – Benutzer „bad“ simuliert ein falsches Kennwort.

## Struktur
`server.py` (HTTP/API, Sitzungen) · `core.py` (Fachlogik) · `vsphere.py` (pyvmomi, unverändert) · `hyperv.py` (SCVMM/Hyper-V-Backends) · `psremote.py` (PSRP) · `ps/` (PowerShell-Skripte für den SCVMM-Server) · `netbox.py` · `demo.py` · `matrix.json` (vCenter-Rollen) · `roles_hv.json` (SCVMM-/Hyper-V-Rollen) · `static/` (UI, `i18n.json`) · `help/<sprache>/` · `tests/`
