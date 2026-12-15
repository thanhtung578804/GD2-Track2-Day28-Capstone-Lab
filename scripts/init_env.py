#!/usr/bin/env python3
"""Idempotent .env initializer for Capstone Day 28 (CP0).

Reads `.env.example`, preserves existing non-empty values in `.env`,
generates secrets for empty internal keys, including Langfuse's key formats,
and leaves LLM_API_KEY / LLM_MODEL empty in `.env` (they belong in `.llm.env`).
Never prints secret values to stdout.
"""

from __future__ import annotations

import os
import secrets
import stat
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV_EXAMPLE = ROOT / ".env.example"
ENV_FILE = ROOT / ".env"
LLM_ENV_EXAMPLE = ROOT / ".llm.env.example"
LLM_ENV_FILE = ROOT / ".llm.env"
LLM_KEYS = {"LLM_API_KEY", "LLM_MODEL"}
SECRET_FORMATS = {
    "LANGFUSE_ENCRYPTION_KEY": ("", 32),
    "LANGFUSE_PUBLIC_KEY": ("pk-lf-", 16),
    "LANGFUSE_SECRET_KEY": ("sk-lf-", 16),
}


def parse_env_values(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        values[key.strip()] = val.strip()
    return values


def main() -> int:
    if not ENV_EXAMPLE.exists():
        print(f"ERROR: Missing {ENV_EXAMPLE}", file=sys.stderr)
        return 1

    existing = parse_env_values(ENV_FILE)
    generated_count = 0
    preserved_count = 0
    output_lines: list[str] = []

    for raw_line in ENV_EXAMPLE.read_text(encoding="utf-8").splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#") or "=" not in raw_line:
            output_lines.append(raw_line)
            continue

        key, default_val = raw_line.split("=", 1)
        key = key.strip()
        default_val = default_val.strip()

        if key in LLM_KEYS:
            # Keep LLM credentials solely in .llm.env so `.env` never holds provider keys
            output_lines.append(f"{key}=")
            continue

        current_val = existing.get(key, "")
        if current_val:
            output_lines.append(f"{key}={current_val}")
            preserved_count += 1
        elif default_val:
            output_lines.append(f"{key}={default_val}")
            preserved_count += 1
        else:
            prefix, size = SECRET_FORMATS.get(key, ("", 16))
            output_lines.append(f"{key}={prefix}{secrets.token_hex(size)}")
            generated_count += 1

    ENV_FILE.write_text("\n".join(output_lines) + "\n", encoding="utf-8")

    if os.name == "posix":
        os.chmod(ENV_FILE, stat.S_IRUSR | stat.S_IWUSR)

    print(
        f"[init-env] .env ready (generated: {generated_count}, preserved: {preserved_count})."
    )

    if not LLM_ENV_FILE.exists():
        if LLM_ENV_EXAMPLE.exists():
            LLM_ENV_FILE.write_text(
                LLM_ENV_EXAMPLE.read_text(encoding="utf-8"), encoding="utf-8"
            )
        else:
            LLM_ENV_FILE.write_text("LLM_API_KEY=\nLLM_MODEL=\n", encoding="utf-8")
        if os.name == "posix":
            os.chmod(LLM_ENV_FILE, stat.S_IRUSR | stat.S_IWUSR)
        print(
            "[init-env] Created .llm.env from .llm.env.example — fill LLM_API_KEY and LLM_MODEL before running make up."
        )
    else:
        if os.name == "posix":
            os.chmod(LLM_ENV_FILE, stat.S_IRUSR | stat.S_IWUSR)
        llm_vals = parse_env_values(LLM_ENV_FILE)
        if not llm_vals.get("LLM_API_KEY") or not llm_vals.get("LLM_MODEL"):
            print(
                "[init-env] WARNING: .llm.env exists but LLM_API_KEY or LLM_MODEL is empty."
            )
        else:
            print("[init-env] .llm.env detected with LLM_API_KEY and LLM_MODEL set.")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
