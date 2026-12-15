"""Shared HTTP helper for calling the pipeline service from Airflow DAGs."""

from __future__ import annotations

import os
from typing import Any

import requests
from airflow.exceptions import AirflowFailException

PIPELINE_URL = os.environ.get("PIPELINE_URL", "http://pipeline:8000").rstrip("/")
PIPELINE_TOKEN = os.environ.get("PIPELINE_TOKEN", "")


def call_pipeline_step(step: str, run_id: str, timeout: int = 120) -> dict[str, Any]:
    if not PIPELINE_TOKEN:
        raise AirflowFailException("PIPELINE_TOKEN is not configured")

    resp = requests.post(
        f"{PIPELINE_URL}/steps/{step}",
        headers={
            "Authorization": f"Bearer {PIPELINE_TOKEN}",
            "Content-Type": "application/json",
        },
        json={"airflow_run_id": run_id},
        timeout=timeout,
    )
    if resp.status_code == 422:
        # Contract violation must fail immediately with NO retries
        raise AirflowFailException(f"Step '{step}' rejected with HTTP 422: {resp.text}")
    if resp.status_code >= 400:
        raise RuntimeError(f"Step '{step}' failed with HTTP {resp.status_code}: {resp.text}")
    return resp.json()
