VCENTER TOOLBOX (WEB)
=====================
Browser-Oberflaeche fuer mehrere Admins mit zentralem Server. Funktionen: Kapazität/VM-Placement, VM-Deployment, VM-Anpassung (Check), Rollen (Ansicht, Anlegen/Angleichen, Zuweisen).
Jeder Admin meldet sich mit dem eigenen Konto an - der Server benutzt keinen Dienstaccount, es gelten die eigenen vCenter-Rechte.

Betrieb (Kurzfassung)
  pip install pyvmomi
  python server.py --vcenters vcenters.txt --cert server.crt --key server.key --verify-ssl
  Test ohne vCenter: python server.py --demo
Details: README.md im Projektordner.
