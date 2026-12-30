import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def pytest_terminal_summary(terminalreporter):
    """On GitHub, show why a test failed on the run's own page, where nobody has to sign in to read it."""
    if not os.environ.get("GITHUB_ACTIONS"):
        return
    for r in terminalreporter.stats.get("failed", []) + terminalreporter.stats.get("error", []):
        why = [line[2:] for line in str(r.longrepr).splitlines() if line.startswith("E ")]
        text = "\n".join(why or [str(r.longrepr)])[:1500]
        for a, b in (("%", "%25"), ("\r", ""), ("\n", "%0A")):
            text = text.replace(a, b)
        terminalreporter.write_line(f"::error::{r.nodeid.split('::')[-1]}: {text}")
