"""Run the lab's pytest suite using a dedicated, reusable Python environment."""

import argparse
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parent.parent
REQUIREMENTS = ROOT / "tests" / "requirements.txt"


def test_python() -> Path:
    directory = ROOT / ".work" / "acceptance-venv"
    executable = directory / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not executable.is_file():
        subprocess.run([sys.executable, "-m", "venv", str(directory)], check=True)

    installed = directory / ".acceptance-requirements"
    requirements = REQUIREMENTS.read_text(encoding="utf-8")
    if not installed.exists() or installed.read_text(encoding="utf-8") != requirements:
        subprocess.run([str(executable), "-m", "pip", "--disable-pip-version-check", "install", "-r", str(REQUIREMENTS)],
                       check=True)
        installed.write_text(requirements, encoding="utf-8")
    return executable


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", default="vin-day28", help="running Compose project")
    args = parser.parse_args()
    started = time.monotonic()
    run_id = uuid4().hex[:8]
    print(f"[acceptance] run={run_id} project={args.project} start={datetime.now().astimezone().isoformat(timespec='seconds')}",
          flush=True)
    env = {
        **os.environ,
        "DAY28_TEST_PROJECT": args.project,
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
        "PYTHONPATH": str(ROOT / "scripts"),
        "PYTHONUTF8": "1",
    }
    result = subprocess.run(
        [str(test_python()), "-m", "pytest", "-v", "--tb=short", "--durations=10", "tests/test_acceptance.py"],
        cwd=ROOT, env=env,
    )
    print(f"[acceptance] run={run_id} elapsed={time.monotonic() - started:.1f}s exit={result.returncode}", flush=True)
    return result.returncode


if __name__ == "__main__":
    sys.exit(main())
