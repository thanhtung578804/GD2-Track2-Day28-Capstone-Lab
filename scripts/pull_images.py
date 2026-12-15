#!/usr/bin/env python3
"""Pull pinned Docker images specified in docs/SERVICES.md by profile (CP0)."""

from __future__ import annotations

import argparse
import subprocess
import sys

IMAGES_BY_PROFILE: dict[str, list[str]] = {
    "core": [
        "pgvector/pgvector:pg16",
        "minio/minio:RELEASE.2025-02-28T09-55-16Z",
        "minio/mc:RELEASE.2025-02-21T16-00-46Z",
        "qdrant/qdrant:v1.20.3",
        "vllm/vllm-openai-cpu:v0.35.0",
        "ghcr.io/berriai/litellm:v1.111.0",
    ],
    "data": [
        "apache/kafka:3.9.1",
        "quay.io/debezium/connect:3.2.0.Final",
        "apache/airflow:2.11.1-python3.11",
        "python:3.12-slim",
    ],
    "agents": [
        "python:3.12-slim",
    ],
    "observability": [
        "clickhouse/clickhouse-server:25.8.33.6-alpine",
        "redis:7.2.11-alpine",
        "langfuse/langfuse:3.227.1",
        "langfuse/langfuse-worker:3.227.1",
        "prom/prometheus:v3.5.0",
        "grafana/grafana:12.1.1",
    ],
}


def collect_images(profile: str) -> list[str]:
    if profile == "all":
        ordered: list[str] = []
        for group in IMAGES_BY_PROFILE.values():
            for img in group:
                if img not in ordered:
                    ordered.append(img)
        return ordered
    return list(IMAGES_BY_PROFILE[profile])


def main() -> int:
    parser = argparse.ArgumentParser(description="Pull Capstone Day 28 Docker images")
    parser.add_argument(
        "--profile",
        choices=["all", "core", "data", "agents", "observability"],
        default="all",
        help="Profile to pull (default: all)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print docker pull commands without executing them",
    )
    args = parser.parse_args()

    images = collect_images(args.profile)
    pulled: list[str] = []
    failed: list[str] = []

    print(f"[pull-images] Profile '{args.profile}': {len(images)} image(s)")
    for img in images:
        print(f"-> docker pull {img}")
        if args.dry_run:
            pulled.append(img)
            continue
        res = subprocess.run(["docker", "pull", img], check=False)
        if res.returncode == 0:
            pulled.append(img)
        else:
            failed.append(img)

    print(f"\n[pull-images] Done. Pulled: {len(pulled)}, Failed: {len(failed)}")
    if failed:
        for img in failed:
            print(f"  FAILED: {img}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
