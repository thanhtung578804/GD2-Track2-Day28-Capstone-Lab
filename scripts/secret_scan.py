"""Scan the submission files without printing secret values or scanning ignored data."""

import re
import subprocess
from pathlib import Path

from check_cp0 import parse_env_file

ROOT = Path(__file__).resolve().parent.parent
FORBIDDEN = {".env", ".llm.env", ".openrouter.env"}
TOKEN = re.compile(
    rb"sk-(?:proj|or-v1|ant|lf)-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{20,}"
    rb"|github_pat_[A-Za-z0-9_]{20,}|-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----"
)


def main() -> int:
    tracked = subprocess.check_output(["git", "ls-files", "--cached", "-z"], cwd=ROOT).split(b"\0")[:-1]
    files = subprocess.check_output(["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
                                    cwd=ROOT).split(b"\0")[:-1]
    secrets = {
        value.encode() for name in FORBIDDEN for key, value in parse_env_file(ROOT / name).items()
        if key != "LLM_MODEL" and len(value) >= 24
    }
    findings = {Path(path.decode()) for path in tracked if Path(path.decode()).name in FORBIDDEN}
    scanned = 0
    for file in {Path(path.decode()) for path in files}:
        path = ROOT / file
        if not path.is_file() or path.is_symlink() or path.name in FORBIDDEN:
            continue
        contents = path.read_bytes()
        if b"\0" in contents:
            continue
        scanned += 1
        if TOKEN.search(contents) or any(value in contents for value in secrets):
            findings.add(file)

    if findings:
        print("Possible secret or tracked private env file:")
        for file in sorted(findings):
            print(f"  {file.as_posix()}")
        return 1
    print(f"PASS scanned {scanned} text files, no provider tokens, configured secrets or tracked private env files")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
