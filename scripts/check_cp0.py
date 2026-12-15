#!/usr/bin/env python3
"""CP0 pre-flight verification script (no secrets ever printed)."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MIN_DOCKER_MEM_GIB = 12.0
MIN_DOCKER_CPUS = 6
MIN_DISK_FREE_GIB = 40.0
MIN_SECRET_LEN = 24
LLM_KEYS = {"LLM_API_KEY", "LLM_MODEL"}


def parse_env_file(path: Path) -> dict[str, str]:
    data: dict[str, str] = {}
    if not path.exists():
        return data
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        data[k.strip()] = v.strip()
    return data


def run_cmd(cmd: list[str]) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        out = (proc.stdout or proc.stderr or "").strip()
        return proc.returncode, out
    except Exception as exc:
        return 1, str(exc)


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify CP0 laptop & repo readiness")
    parser.add_argument(
        "--write-evidence",
        action="store_true",
        help="Write sanitized CP0 check log to evidence/cp0-setup.txt",
    )
    args = parser.parse_args()

    lines: list[str] = []
    failures = 0
    warnings = 0

    def record(level: str, msg: str) -> None:
        nonlocal failures, warnings
        if level == "FAIL":
            failures += 1
        elif level == "WARN":
            warnings += 1
        line = f"[{level}] {msg}"
        lines.append(line)
        print(line)

    record("INFO", f"CP0 Check @ {datetime.now(timezone.utc).isoformat()}")
    record("INFO", f"Workspace: {ROOT}")

    # 1. CLI tools
    for tool in ["docker", "git", "make", "python3", "curl", "jq"]:
        found = shutil.which(tool)
        if tool == "python3" and not found:
            found = shutil.which("python")
        if found:
            rc, ver = run_cmd([found, "--version"])
            first_line = ver.splitlines()[0] if ver else ""
            record("PASS" if rc == 0 else "WARN", f"Tool '{tool}': {found} ({first_line})")
        else:
            lvl = "FAIL" if tool in {"docker", "git"} else "WARN"
            record(lvl, f"Tool '{tool}' not found in PATH")

    rc, comp_out = run_cmd(["docker", "compose", "version"])
    if rc == 0:
        record("PASS", f"docker compose: {comp_out}")
    else:
        record("FAIL", f"docker compose unavailable: {comp_out}")

    # 2. Docker daemon & resources
    rc, info_out = run_cmd(
        [
            "docker",
            "info",
            "--format",
            "CPUs={{.NCPU}} MemBytes={{.MemTotal}} OS={{.OSType}} Arch={{.Architecture}} Runtimes={{.Runtimes}}",
        ]
    )
    if rc != 0:
        record("FAIL", f"Docker daemon not reachable: {info_out}")
    else:
        record("PASS", f"Docker daemon reachable: {info_out}")
        kv = dict(part.split("=", 1) for part in info_out.split() if "=" in part)
        try:
            cpus = int(kv.get("CPUs", "0"))
            mem_gib = int(kv.get("MemBytes", "0")) / (1024**3)
            if cpus >= MIN_DOCKER_CPUS:
                record("PASS", f"Docker CPUs={cpus} (>= {MIN_DOCKER_CPUS})")
            else:
                record("WARN", f"Docker CPUs={cpus} (< {MIN_DOCKER_CPUS} recommended)")
            if mem_gib >= MIN_DOCKER_MEM_GIB:
                record("PASS", f"Docker RAM={mem_gib:.2f} GiB (>= {MIN_DOCKER_MEM_GIB:.0f} GiB)")
            else:
                record("WARN", f"Docker RAM={mem_gib:.2f} GiB (< {MIN_DOCKER_MEM_GIB:.0f} GiB recommended)")
        except ValueError:
            record("WARN", "Could not parse Docker CPU/RAM metrics")

        runtimes_str = kv.get("Runtimes", "")
        if "runsc" in runtimes_str:
            record("PASS", "Sandbox runtime: gVisor 'runsc' available (eligible for bonus)")
        else:
            record("INFO", "Sandbox runtime: 'runsc' not present -> use hardened 'runc' & document in REPORT.md")

    # 3. Disk space
    usage = shutil.disk_usage(ROOT)
    free_gib = usage.free / (1024**3)
    if free_gib >= MIN_DISK_FREE_GIB:
        record("PASS", f"Disk free: {free_gib:.1f} GiB (>= {MIN_DISK_FREE_GIB:.0f} GiB)")
    else:
        record("WARN", f"Disk free: {free_gib:.1f} GiB (< {MIN_DISK_FREE_GIB:.0f} GiB recommended)")

    # 4. .gitignore
    gitignore = ROOT / ".gitignore"
    if gitignore.exists():
        gi_lines = {ln.strip() for ln in gitignore.read_text(encoding="utf-8").splitlines()}
        if ".env" in gi_lines and ".llm.env" in gi_lines:
            record("PASS", ".gitignore ignores .env and .llm.env")
        else:
            record("FAIL", ".gitignore must ignore .env and .llm.env")
    else:
        record("FAIL", "Missing .gitignore")

    # 5. .env validation
    env_example = parse_env_file(ROOT / ".env.example")
    env_actual = parse_env_file(ROOT / ".env")
    if not (ROOT / ".env").exists():
        record("FAIL", ".env missing (run `make init-env` or `python scripts/init_env.py`)")
    else:
        bad_keys = [
            k
            for k in env_example
            if k not in LLM_KEYS and len(env_actual.get(k, "")) < MIN_SECRET_LEN
        ]
        if bad_keys:
            record("FAIL", f".env has missing/short (<{MIN_SECRET_LEN} chars) keys: {', '.join(bad_keys)}")
        else:
            record("PASS", f".env present with all {len(env_example) - len(LLM_KEYS)} secrets >= {MIN_SECRET_LEN} chars")

    # 6. .llm.env validation
    llm_env = parse_env_file(ROOT / ".llm.env")
    if not (ROOT / ".llm.env").exists():
        record("FAIL", ".llm.env missing (copy .llm.env.example -> .llm.env and fill LLM_API_KEY & LLM_MODEL)")
    elif not llm_env.get("LLM_API_KEY") or not llm_env.get("LLM_MODEL"):
        record("FAIL", ".llm.env exists but LLM_API_KEY or LLM_MODEL is empty")
    else:
        record("PASS", f".llm.env present (LLM_MODEL={llm_env['LLM_MODEL']}, key length={len(llm_env['LLM_API_KEY'])})")

    # 7. TEAM.md check
    team_md = ROOT / "TEAM.md"
    if team_md.exists() and "_(điền)_" in team_md.read_text(encoding="utf-8"):
        record("WARN", "TEAM.md still has placeholder _(điền)_ — fill member roles")
    else:
        record("PASS", "TEAM.md updated")

    summary = f"Summary: failures={failures}, warnings={warnings}"
    lines.append(summary)
    print(f"\n{summary}")

    if args.write_evidence:
        ev_path = ROOT / "evidence" / "cp0-setup.txt"
        ev_path.parent.mkdir(parents=True, exist_ok=True)
        ev_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"Wrote sanitized evidence to {ev_path}")

    return 1 if failures > 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
