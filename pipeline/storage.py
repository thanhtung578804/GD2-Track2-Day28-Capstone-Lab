"""Delta Lake & MinIO S3 storage + OpenLineage helpers for the pipeline service."""

from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from typing import Any

import boto3
import pyarrow as pa
from botocore.exceptions import ClientError
from deltalake import DeltaTable, write_deltalake
from deltalake.exceptions import TableNotFoundError

LAKE_BUCKET = os.environ.get("LAKE_BUCKET", "lake")
MINIO_ENDPOINT = os.environ.get("MINIO_ENDPOINT", "http://minio:9000")
MINIO_ACCESS_KEY = os.environ.get("MINIO_ROOT_USER", "minioadmin")
MINIO_SECRET_KEY = os.environ.get("MINIO_ROOT_PASSWORD", "")

NAMESPACE = "vin-day28"


def storage_options() -> dict[str, str]:
    return {
        "AWS_ENDPOINT_URL": MINIO_ENDPOINT,
        "AWS_ACCESS_KEY_ID": MINIO_ACCESS_KEY,
        "AWS_SECRET_ACCESS_KEY": MINIO_SECRET_KEY,
        "AWS_REGION": "us-east-1",
        "AWS_ALLOW_HTTP": "true",
        "AWS_S3_ALLOW_UNSAFE_RENAME": "true",
    }


def delta_uri(table_path: str) -> str:
    return f"s3://{LAKE_BUCKET}/{table_path.lstrip('/')}"


def s3_client():
    return boto3.client(
        "s3",
        endpoint_url=MINIO_ENDPOINT,
        aws_access_key_id=MINIO_ACCESS_KEY,
        aws_secret_access_key=MINIO_SECRET_KEY,
        region_name="us-east-1",
    )


def table_exists(table_path: str) -> bool:
    try:
        DeltaTable(delta_uri(table_path), storage_options=storage_options())
        return True
    except TableNotFoundError:
        return False


def read_delta(table_path: str, version: int | None = None) -> tuple[pa.Table | None, int | None]:
    try:
        dt = DeltaTable(
            delta_uri(table_path),
            version=version,
            storage_options=storage_options(),
        )
        return dt.to_pyarrow_table(), dt.version()
    except TableNotFoundError:
        return None, None


def write_delta(table_path: str, arrow_table: pa.Table, mode: str = "overwrite") -> int:
    uri = delta_uri(table_path)
    opts = storage_options()
    if mode == "overwrite":
        write_deltalake(uri, arrow_table, mode="overwrite", schema_mode="overwrite", storage_options=opts)
    else:
        write_deltalake(uri, arrow_table, mode=mode, storage_options=opts)
    dt = DeltaTable(uri, storage_options=opts)
    return int(dt.version())


def table_info(table_path: str) -> dict[str, Any]:
    try:
        dt = DeltaTable(delta_uri(table_path), storage_options=storage_options())
        return {"table": table_path, "exists": True, "version": int(dt.version()), "rows": dt.to_pyarrow_table().num_rows}
    except TableNotFoundError:
        return {"table": table_path, "exists": False, "version": None, "rows": 0}


def put_json(key: str, payload: Any) -> str:
    body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    s3_client().put_object(
        Bucket=LAKE_BUCKET,
        Key=key.lstrip("/"),
        Body=body,
        ContentType="application/json; charset=utf-8",
    )
    return key.lstrip("/")


def get_json(key: str) -> Any | None:
    try:
        resp = s3_client().get_object(Bucket=LAKE_BUCKET, Key=key.lstrip("/"))
        return json.loads(resp["Body"].read().decode("utf-8"))
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "")
        if code in ("NoSuchKey", "404", "NotFound"):
            return None
        raise


def list_json_events(prefix: str, limit: int = 20) -> list[Any]:
    client = s3_client()
    paginator = client.get_paginator("list_objects_v2")
    keys: list[str] = []
    for page in paginator.paginate(Bucket=LAKE_BUCKET, Prefix=prefix.lstrip("/")):
        for obj in page.get("Contents", []):
            if obj["Key"].endswith(".json"):
                keys.append(obj["Key"])
    keys.sort(reverse=True)
    events: list[Any] = []
    for k in keys[:limit]:
        data = get_json(k)
        if data is not None:
            events.append(data)
    return events


def emit_lineage(
    *,
    job_name: str,
    airflow_run_id: str,
    event_type: str,
    inputs: list[str] | None = None,
    outputs: list[tuple[str, int | None]] | None = None,
    run_uuid: str | None = None,
    error_message: str | None = None,
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    rid = run_uuid or str(uuid.uuid5(uuid.NAMESPACE_URL, f"{job_name}:{airflow_run_id}"))
    event: dict[str, Any] = {
        "eventType": event_type,
        "eventTime": now.isoformat(),
        "run": {
            "runId": rid,
            "facets": {
                "airflow_run": {"airflow_run_id": airflow_run_id},
            },
        },
        "job": {"namespace": NAMESPACE, "name": job_name},
        "inputs": [{"namespace": NAMESPACE, "name": name} for name in (inputs or [])],
        "outputs": [
            {
                "namespace": NAMESPACE,
                "name": name,
                **(
                    {"facets": {"outputStatistics": {"rowCount": rows}}}
                    if rows is not None
                    else {}
                ),
            }
            for name, rows in (outputs or [])
        ],
        "producer": "https://vin-day28.local/pipeline",
        "schemaURL": "https://openlineage.io/spec/1-0-5/OpenLineage.json",
    }
    if error_message:
        event["run"]["facets"]["errorMessage"] = {
            "message": error_message,
            "programmingLanguage": "PYTHON",
        }
    stamp = now.strftime("%Y%m%d")
    ts_key = now.strftime("%Y%m%dT%H%M%S%fZ")
    key = f"lineage/{stamp}/{ts_key}_{job_name}_{event_type.lower()}_{rid[:8]}.json"
    put_json(key, event)
    return event
