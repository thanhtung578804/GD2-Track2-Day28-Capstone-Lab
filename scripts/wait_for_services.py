#!/usr/bin/env python3
"""Wait for the Compose services started by make up."""

import argparse
import json
import subprocess
import sys
import time
from collections import defaultdict
from contextlib import closing
from http.client import HTTPConnection, HTTPException


# These jobs do not necessarily have a downstream service declaring their completion.
ONE_SHOT_JOBS = {"litellm-init", "minio-init", "register-cdc"}
POLL_INTERVAL = 2


def compose_output(command, args, deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise RuntimeError(f"Timed out before docker compose {args[0]} could run.")
    try:
        result = subprocess.run(
            [*command, *args], capture_output=True, encoding="utf-8", timeout=remaining
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"Timed out running docker compose {args[0]}.") from None
    if result.returncode:
        raise RuntimeError(f"docker compose {args[0]} exited with code {result.returncode}.")
    return result.stdout


def container_status(container, expect_completion, expect_health):
    state = container["State"]
    if state == "exited":
        exit_code = container["ExitCode"]
        if expect_completion and exit_code == 0:
            return None
        raise RuntimeError(f"{container['Name']} exited with code {exit_code}.")
    if state == "dead":
        raise RuntimeError(f"{container['Name']} is dead.")
    if state != "running" or expect_completion:
        return state

    health = container.get("Health")
    if (expect_health or health) and health != "healthy":
        return health or "waiting for healthcheck"
    return None


def qdrant_status(api_key, timeout):
    try:
        with closing(HTTPConnection("127.0.0.1", 28107, timeout=timeout)) as connection:
            connection.request("GET", "/collections", headers={"api-key": api_key})
            with connection.getresponse() as response:
                status = response.status
    except (OSError, HTTPException):
        return "host API unavailable"

    if status in (401, 403):
        raise RuntimeError(f"Qdrant rejected the configured API key (HTTP {status}).")
    return None if status == 200 else f"host API returned HTTP {status}"


def wait_for_services(command, timeout):
    deadline = time.monotonic() + timeout
    config = compose_output(
        command, ["config", "--no-env-resolution", "--format", "json"], deadline
    )
    services = json.loads(config)["services"]
    if not services:
        raise RuntimeError("No Compose services are configured for the selected profiles.")

    one_shot = ONE_SHOT_JOBS | {
        name
        for service in services.values()
        for name, dependency in service.get("depends_on", {}).items()
        if dependency["condition"] == "service_completed_successfully"
    }
    if "qdrant" in services:
        api_key = services["qdrant"].get("environment", {}).get("QDRANT__SERVICE__API_KEY")
        if not api_key:
            raise RuntimeError("QDRANT_API_KEY is required to check Qdrant readiness.")
        if not api_key.isascii() or not api_key.isprintable():
            raise RuntimeError("QDRANT_API_KEY contains characters invalid in an HTTP header.")

    previous_status = None
    while time.monotonic() < deadline:
        output = compose_output(
            command, ["ps", "--all", "--orphans=false", "--format", "{{json .}}"], deadline
        )
        containers = defaultdict(list)
        for line in output.splitlines():
            if line.strip():
                container = json.loads(line)
                labels = container.get("Labels", "").lower().split(",")
                if "com.docker.compose.oneoff=true" not in labels:
                    containers[container["Service"]].append(container)

        pending = []
        for name, service in sorted(services.items()):
            if not containers[name]:
                pending.append(f"{name}: no container")
                continue
            healthcheck = service.get("healthcheck", {})
            expect_health = bool(healthcheck) and not (
                healthcheck.get("disable") or healthcheck.get("test") == ["NONE"]
            )
            states = [
                container_status(item, name in one_shot, expect_health) for item in containers[name]
            ]
            states = sorted({state for state in states if state})
            if name == "qdrant" and not states:
                remaining = deadline - time.monotonic()
                status = qdrant_status(api_key, min(remaining, 3)) if remaining > 0 else "probe pending"
                if status:
                    states.append(status)
            if states:
                pending.append(f"{name}: {', '.join(states)}")

        if not pending:
            print(f"[up] Ready: {len(services)} Compose services.", flush=True)
            return

        status = "; ".join(pending)
        if status != previous_status:
            print(f"[up] Waiting for {status}", flush=True)
            previous_status = status
        remaining = deadline - time.monotonic()
        if remaining > 0:
            time.sleep(min(POLL_INTERVAL, remaining))

    raise RuntimeError(f"Timed out after {timeout}s waiting for {previous_status or 'Compose services'}.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timeout", type=int, default=300, help="maximum seconds to wait")
    parser.add_argument("compose", nargs="+", help="Compose command and project flags after --")
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error("--timeout must be positive")

    try:
        wait_for_services(args.compose, args.timeout)
    except (RuntimeError, OSError, ValueError) as error:
        print(f"[up] ERROR: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
