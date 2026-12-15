import sys

# Windows consoles are often cp1252 and crash on characters such as the arrow in log messages.
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
