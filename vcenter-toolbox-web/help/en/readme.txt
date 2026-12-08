VCENTER TOOLBOX (WEB)
=====================
Browser interface for several admins with a central server. Functions: capacity/VM placement, VM deployment, VM resize (check), roles (view, create/align, assign).
Each admin signs in with their own account - the server uses no service account; your own vCenter permissions apply.

Operation (short)
  pip install pyvmomi
  python server.py --vcenters vcenters.txt --cert server.crt --key server.key --verify-ssl
  Test without vCenter: python server.py --demo
Details: README.md in the project folder.
