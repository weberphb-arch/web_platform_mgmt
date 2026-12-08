# vCenter Toolbox (Web) 1.4.0

Browser-Oberfläche im CGI-Look für mehrere Admins mit **zentralem Server**:

- Verbindungen (Status je vCenter, grün/rot)
- Kapazität / VM-Placement (N+1, Ratios, T-Shirt-Sizes, vRAM-Prüfung, Host-RAM-Limit)
- VM-Anpassung (Kapazitätscheck, ändert nichts)
- **Änderungsnummer (Change) ist bei jeder Änderung Pflicht** (Deployment, VM-Anpassung, Rollen, Zuweisungen); sie wird im Bestätigungsdialog jeder Änderung abgefragt (Pflichtfeld, nicht vorbelegt) und im Server-Log festgehalten (`change=…`).
- **VM-Anpassung durchführen:** nach dem Check lässt sich die neue vCPU/RAM-Größe direkt umsetzen. Läuft die VM, erscheint eine Warnung; Hot-Add und Verkleinern werden vorab geprüft. Geht die Änderung nicht online, bietet der Button **"VM herunterfahren, anpassen und starten"** den Weg Gast-Shutdown (VMware Tools) -> Anpassen -> Einschalten an, nach Bestätigung und mit Fortschritt im Protokoll (`--shutdown-timeout`, Standard 300 s). Eine Hardware-Änderung "beim nächsten Reboot" gibt es in vSphere nicht - dafür ein Wartungsfenster nutzen.
- **VM-Deployment** aus Template (Prüfen -> Bestätigen -> Erstellen; Host-RAM-Regel, Datastore, DRS, Kapazität, Namensgenerator)
- **Rollen:** Ansicht (Matrix-Vergleich mit Details), Anlegen/Angleichen, AD-Gruppe zuweisen (einzeln oder auf allen vCentern mit Vorschau), Zuweisung entfernen, AD-Gruppensuche

Sprachen DE/EN/FR/PT (Dropdown), Hilfe je Bereich (`?` / F1), sortierbare Tabellen, kopierbares Protokoll.

## Schnellstart
```bash
pip install -r requirements.txt
python3 server.py --demo                      # Demo ohne vCenter -> http://localhost:8443
```
Produktiv:
```bash
cp vcenters.txt.example vcenters.txt          # vCenter eintragen
python3 server.py --vcenters vcenters.txt --cert server.crt --key server.key --verify-ssl --log-file toolbox.log
```
Wichtige Optionen: `--port 8443`, `--session-timeout 30` (Min.), `--cache-seconds 60`, `--ca-file ca.pem`, `--data ./data`.

## Schreibfunktionen
Deployment und Rollen-/Berechtigungsänderungen laufen mit den **eigenen vCenter-Rechten des angemeldeten Admins**, werden vorher bestätigt und stehen im Server-Log (`DEPLOY …`, `RESIZE …`, `ROLE …`, `ASSIGN …`, `UNASSIGN …`).
Mit `--read-only` startet der Server ohne Schreibfunktionen (Reiter/Buttons verschwinden, die API lehnt Änderungen mit 403 ab).

## Betrieb
- **Anmeldung:** jeder Admin mit eigenem AD-Konto; kein Dienstaccount, Kennwort nur im Speicher der Sitzung.
- **HTTPS** verwenden (`--cert/--key` oder Reverse Proxy wie nginx/IIS ARR). Ohne HTTPS: Klartext-Kennwörter!
- **Lockout-Schutz:** nur das erste vCenter bekommt einen Login-Versuch bei falschem Kennwort; 5 Fehlversuche je IP = 10 Min. Sperre.
- **Cluster-Ratios** (manuell gesetzt) liegen in `data/ClusterRatios.json` und gelten für alle Admins.
- **Dienst:** Linux per systemd (`ExecStart=/usr/bin/python3 /opt/toolbox/server.py ...`), Windows z. B. per NSSM oder Aufgabenplanung.
- **Logo:** Das CGI-Logo ist nicht enthalten. Aus dem offiziellen Logo-Paket als `static/logo.svg` ablegen - es erscheint dann automatisch im Kopf und auf der Anmeldeseite.
- Design: CGI-Rot `#E31937` (Primär), Violett `#5236ab` (Akzent); Anpassung in `static/style.css` (`:root`).

## Tests
```bash
python3 -m unittest tests.test_core
```
Getestet im Demo-Modus (Fachlogik, API inkl. Schreibfunktionen, Oberfläche per Browser). **Nicht getestet:** Anbindung an echte vCenter (`vsphere.py`/pyvmomi), insbesondere VM-Anpassung (Reconfigure), Klonen (Netzwerk/Anpassungsspezifikation), Rollen und Berechtigungen schreiben, AD-Gruppensuche - bitte zuerst mit einem Test-vCenter und Testrollen prüfen.

## Struktur
`server.py` (HTTP/API) · `core.py` (Fachlogik) · `vsphere.py` (pyvmomi) · `demo.py` · `matrix.json` · `static/` (UI) · `help/<sprache>/` (Hilfetexte)


## Neu in 1.4.0: Platzierung und gespiegelte Cluster
Workload (Windows/Linux/VDI/Sonstige) wählen; Cluster mit WIN/UNIX/VDI im Namen sind bevorzugt, ohne Kennung ist alles möglich. MIR im Namen = gespiegelt, N+1 je RZ (DRS-Hostgruppen `<RZ>_Hosts`), der kleinere RZ zählt.
