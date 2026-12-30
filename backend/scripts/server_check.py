
import json
import sys
import urllib.error
import urllib.request

from app.version import current_version


def require_fresh_server(base: str) -> None:
    try:
        with urllib.request.urlopen(base + "/health", timeout=10) as response:
            health = json.loads(response.read())
    except (urllib.error.URLError, OSError, ValueError) as exc:
        sys.exit(f"Server not reachable at {base} ({exc}). Start it first.")
    disk = current_version()
    running = health.get("fingerprint")
    if running is None or disk["fingerprint"] == "unknown" or running != disk["fingerprint"]:
        sys.exit(f"STALE SERVER: it reports code '{running}', the files on disk are '{disk['fingerprint']}'. "
                 f"Stop that server (only one you started) and start a new one, then run this again. Nothing was spent.")
    print(f"server code check OK: {running}")
