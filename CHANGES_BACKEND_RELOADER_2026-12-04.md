# Fix - "Unexpected end of JSON input" on Run Engine (4 Dec 2026)

Cause: the backend ran with Flask's auto-reloader (debug=True). New .pyc files written while the engine
runs made it restart the server in the middle of the request, so the page received an empty reply.

Fix (`backend/app.py`): debug mode and the reloader are OFF by default (BACKEND_DEBUG=1 turns them on for
development). This file also contains the startup environment check ("[BACKEND] Python: ...").

After unzipping: stop the backend (Ctrl+C), then from the backend folder run `python app.py`
(use `python`, not `py`). The window should show "Debug mode: off" and no "Restarting with watchdog".
