"""A paper takes 20 to 40 minutes, and home internet can drop for a moment in that time. Wait for it instead of failing."""
from __future__ import annotations

import os
import socket
import threading
import time

HOSTS = ("openrouter.ai", "integrate.api.nvidia.com", "api.groq.com", "export.arxiv.org")
_lock = threading.Lock()
_gave_up = 0.0


def online() -> bool:
    """True when at least one of the services answers. One service being down is not an outage."""
    for host in HOSTS:
        try:
            with socket.create_connection((host, 443), timeout=5):
                return True
        except OSError:
            continue
    return False


def wait_online(log=lambda s: None, limit: int | None = None) -> bool:
    """Call after a failed connection. True means there was an outage and it is over, so the call is worth repeating.
    NET_WAIT_SEC sets how long to wait (15 minutes when empty)."""
    limit = limit or int(os.environ.get("NET_WAIT_SEC") or 900)
    global _gave_up
    if online():
        return False
    with _lock:  # agents run side by side: one of them watches, the others wait here
        if online():
            return True
        if time.time() - _gave_up < 600:
            return False  # this machine is simply offline, so do not wait again for every call
        log(f"   [net] no internet; waiting up to {limit // 60} minutes for it to come back")
        for _ in range(max(1, limit // 10)):
            time.sleep(10)
            if online():
                log("   [net] the internet is back; carrying on")
                return True
        _gave_up = time.time()
        log("   [net] still no internet")
        return False
