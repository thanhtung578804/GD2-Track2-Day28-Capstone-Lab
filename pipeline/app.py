"""FastAPI Lakehouse Pipeline Service (CP3 — Vai 1).

Endpoints (auth: Bearer PIPELINE_TOKEN, except /health and /metrics):
  POST /steps/{bronze|silver|contract|gold|publish|docs_bronze|docs_silver|docs_contract|docs_embed}
  GET  /publication
  GET  /facts/{account_id}
  GET  /gold/region_summary
  GET  /tables
  GET  /lineage/events?limit=20
  GET  /health
  GET  /metrics
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import duckdb
import httpx
import psycopg
import pyarrow as pa
import yaml
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Response
from fastapi.responses import JSONResponse
from kafka import KafkaConsumer, TopicPartition
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, generate_latest
from pydantic import BaseModel

from pipeline import storage
from shared import metrics as m

PIPELINE_TOKEN = os.environ.get("PIPELINE_TOKEN", "")
KAFKA_BOOTSTRAP = os.environ.get("KAFKA_BOOTSTRAP", "kafka:9092")
POSTGRES_HOST = os.environ.get("POSTGRES_HOST", "postgres")
POSTGRES_PORT = int(os.environ.get("POSTGRES_PORT", "5432"))
POSTGRES_DB = os.environ.get("POSTGRES_DB", "capstone")
INGEST_DB_USER = os.environ.get("INGEST_DB_USER", "ingest")
INGEST_DB_PASSWORD = os.environ.get("INGEST_DB_PASSWORD", "")
QDRANT_URL = os.environ.get("QDRANT_URL", "http://qdrant:6333").rstrip("/")
QDRANT_API_KEY = os.environ.get("QDRANT_API_KEY", "")
LITELLM_URL = os.environ.get("LITELLM_URL", "http://litellm:4000").rstrip("/")
LITELLM_API_KEY = os.environ.get("LITELLM_API_KEY", os.environ.get("LITELLM_MASTER_KEY", ""))

CONTRACT_PATH = Path(os.environ.get("CONTRACT_PATH", "/app/contracts/silver_contract.yaml"))
DOCS_PATH = Path(os.environ.get("DOCS_PATH", "/app/docs_corpus/documents.json"))

TOPICS_CONFIG: dict[str, tuple[str, re.Pattern[str]]] = {
    "vin.crm.accounts": ("accounts", re.compile(r"^C-[0-9]+$")),
    "vin.erp.orders": ("orders", re.compile(r"^O-[0-9]+$")),
    "vin.erp.credit_requests": ("credit_requests", re.compile(r"^R-[0-9]+$")),
}

VALID_OPS = {"c", "r", "u", "d"}
VALID_DOC_CATEGORIES = {"credit", "order", "data", "ops", "privacy", "agent", "vendor"}
VALID_DOC_ROLES = {"viewer", "analyst", "admin"}
DOC_ID_RE = re.compile(r"^DOC-[A-Z]+-\d{2}$")

# --- Prometheus Metrics (shared/metrics.py) ---
STEPS_COUNTER = Counter(
    m.PIPELINE_STEPS_TOTAL,
    "Total pipeline step executions by step and outcome",
    ["step", "outcome"],
)
GOLD_VERSION_GAUGE = Gauge(m.PIPELINE_GOLD_VERSION, "Published Gold Delta version")
PUBLISHED_SECONDS_GAUGE = Gauge(
    m.PIPELINE_PUBLISHED_SECONDS, "Unix timestamp of last successful Gold publish"
)
CDC_DELAY_GAUGE = Gauge(
    m.PIPELINE_CDC_DELAY_SECONDS, "Estimated CDC delay in seconds at last publish"
)

for _step in m.PIPELINE_STEPS:
    for _outcome in m.STEP_OUTCOMES:
        STEPS_COUNTER.labels(step=_step, outcome=_outcome).inc(0)


app = FastAPI(title="vin-day28-pipeline", version="1.0.0")


class StepRequest(BaseModel):
    airflow_run_id: str = "manual"


def _require_pipeline_token(authorization: str | None = Header(default=None)) -> None:
    if not PIPELINE_TOKEN:
        raise HTTPException(status_code=500, detail="PIPELINE_TOKEN not configured")
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing Bearer token")
    token = authorization[7:].strip()
    if not hmac.compare_digest(token, PIPELINE_TOKEN):
        raise HTTPException(status_code=401, detail="Invalid pipeline token")


@app.on_event("startup")
def _restore_published_gauges() -> None:
    try:
        manifest = storage.get_json("manifests/latest.json")
        if manifest:
            GOLD_VERSION_GAUGE.set(float(manifest.get("gold_version", 0)))
            CDC_DELAY_GAUGE.set(float(manifest.get("cdc_delay_seconds", 0)))
            pub_iso = manifest.get("published_at")
            if pub_iso:
                PUBLISHED_SECONDS_GAUGE.set(datetime.fromisoformat(pub_iso).timestamp())
    except Exception:
        pass


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/metrics")
def prometheus_metrics() -> Response:
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)


def _bronze_schema() -> pa.Schema:
    return pa.schema(
        [
            ("topic", pa.string()),
            ("offset_id", pa.int64()),
            ("key_id", pa.string()),
            ("op", pa.string()),
            ("after_json", pa.string()),
            ("source_ms", pa.int64()),
        ]
    )


def _silver_schema(kind: str) -> pa.Schema:
    if kind == "accounts":
        return pa.schema(
            [
                ("id", pa.string()),
                ("display_name", pa.string()),
                ("region", pa.string()),
                ("segment", pa.string()),
                ("status", pa.string()),
                ("credit_vnd", pa.int64()),
                ("updated_at", pa.string()),
            ]
        )
    if kind == "orders":
        return pa.schema(
            [
                ("id", pa.string()),
                ("account_id", pa.string()),
                ("amount_vnd", pa.int64()),
                ("status", pa.string()),
                ("updated_at", pa.string()),
            ]
        )
    return pa.schema(
        [
            ("id", pa.string()),
            ("account_id", pa.string()),
            ("requested_vnd", pa.int64()),
            ("reason", pa.string()),
            ("status", pa.string()),
            ("idempotency_key", pa.string()),
            ("updated_at", pa.string()),
        ]
    )


def _docs_bronze_schema() -> pa.Schema:
    return pa.schema(
        [
            ("doc_id", pa.string()),
            ("revision_hash", pa.string()),
            ("title", pa.string()),
            ("category", pa.string()),
            ("min_role", pa.string()),
            ("content", pa.string()),
            ("ingested_ms", pa.int64()),
        ]
    )


def _docs_silver_schema() -> pa.Schema:
    return pa.schema(
        [
            ("doc_id", pa.string()),
            ("revision_hash", pa.string()),
            ("title", pa.string()),
            ("category", pa.string()),
            ("min_role", pa.string()),
            ("content", pa.string()),
        ]
    )


def _extract_key_id(raw_key: bytes | None, payload: dict[str, Any] | None) -> str:
    if raw_key:
        try:
            key_obj = json.loads(raw_key.decode("utf-8"))
            if isinstance(key_obj, dict) and "id" in key_obj:
                return str(key_obj["id"])
        except Exception:
            pass
    if isinstance(payload, dict):
        for section in ("after", "before"):
            obj = payload.get(section)
            if isinstance(obj, dict) and "id" in obj:
                return str(obj["id"])
    return ""


def _qdrant_point_id(doc_id: str) -> int:
    return int(hashlib.sha256(doc_id.encode("utf-8")).hexdigest()[:15], 16)


# ==============================================================================
# CDC Pipeline Steps: bronze -> silver -> contract -> gold -> publish
# ==============================================================================


@app.post("/steps/bronze", dependencies=[Depends(_require_pipeline_token)])
def step_bronze(req: StepRequest) -> dict[str, Any]:
    run_uuid = str(uuid.uuid4())
    storage.emit_lineage(
        job_name="bronze",
        airflow_run_id=req.airflow_run_id,
        event_type="START",
        inputs=list(TOPICS_CONFIG.keys()),
        run_uuid=run_uuid,
    )
    try:
        existing_table, _ = storage.read_delta("bronze/cdc")
        max_offsets: dict[str, int] = {}
        if existing_table is not None and existing_table.num_rows > 0:
            con = duckdb.connect(":memory:")
            con.register("bronze_cdc", existing_table)
            for t_name, max_off in con.execute(
                "SELECT topic, max(offset_id) FROM bronze_cdc GROUP BY topic"
            ).fetchall():
                max_offsets[str(t_name)] = int(max_off)
            con.close()

        consumer = KafkaConsumer(
            bootstrap_servers=KAFKA_BOOTSTRAP,
            enable_auto_commit=False,
            consumer_timeout_ms=1500,
        )

        valid_rows: list[dict[str, Any]] = []
        quarantine_rows: list[dict[str, Any]] = []

        try:
            for topic, (_kind, id_re) in TOPICS_CONFIG.items():
                tp = TopicPartition(topic, 0)
                consumer.assign([tp])
                end_off = int(consumer.end_offsets([tp]).get(tp, 0))
                start_off = max_offsets[topic] + 1 if topic in max_offsets else 0
                if start_off >= end_off:
                    continue

                consumer.seek(tp, start_off)
                while True:
                    polled = consumer.poll(timeout_ms=1000, max_records=1000)
                    records = polled.get(tp, [])
                    if not records:
                        break
                    for msg in records:
                        if msg.value is None:
                            key_id = _extract_key_id(msg.key, None) or f"TOMBSTONE-{msg.offset}"
                            valid_rows.append(
                                {
                                    "topic": topic,
                                    "offset_id": int(msg.offset),
                                    "key_id": key_id,
                                    "op": "t",
                                    "after_json": "",
                                    "source_ms": int(msg.timestamp or 0),
                                }
                            )
                            continue

                        try:
                            payload = json.loads(msg.value.decode("utf-8"))
                        except Exception as exc:
                            quarantine_rows.append(
                                {"topic": topic, "offset": msg.offset, "error": f"invalid json: {exc}"}
                            )
                            continue

                        op = payload.get("op")
                        key_id = _extract_key_id(msg.key, payload)
                        after_obj = payload.get("after")
                        src_ms = int((payload.get("source") or {}).get("ts_ms") or msg.timestamp or 0)

                        if op not in VALID_OPS or not id_re.match(key_id):
                            quarantine_rows.append(
                                {"topic": topic, "offset": msg.offset, "key_id": key_id, "op": op, "error": "invalid envelope"}
                            )
                            continue
                        if op in ("c", "r", "u") and not isinstance(after_obj, dict):
                            quarantine_rows.append(
                                {"topic": topic, "offset": msg.offset, "key_id": key_id, "op": op, "error": "missing after"}
                            )
                            continue

                        valid_rows.append(
                            {
                                "topic": topic,
                                "offset_id": int(msg.offset),
                                "key_id": key_id,
                                "op": str(op),
                                "after_json": json.dumps(after_obj, ensure_ascii=False) if isinstance(after_obj, dict) else "",
                                "source_ms": src_ms,
                            }
                        )

                    if records[-1].offset >= end_off - 1:
                        break
        finally:
            consumer.close()

        if quarantine_rows:
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            storage.put_json(
                f"quarantine/bronze_{stamp}_{req.airflow_run_id}.json",
                {"airflow_run_id": req.airflow_run_id, "invalid_records": quarantine_rows},
            )

        if not valid_rows:
            total_rows = existing_table.num_rows if existing_table is not None else 0
            storage.emit_lineage(
                job_name="bronze",
                airflow_run_id=req.airflow_run_id,
                event_type="COMPLETE",
                inputs=list(TOPICS_CONFIG.keys()),
                outputs=[("bronze/cdc", total_rows)],
                run_uuid=run_uuid,
            )
            STEPS_COUNTER.labels(step="bronze", outcome="ok").inc()
            return {"changed": False, "rows": 0, "quarantined": len(quarantine_rows)}

        batch_table = pa.Table.from_pylist(valid_rows, schema=_bronze_schema())
        mode = "append" if existing_table is not None else "overwrite"
        version = storage.write_delta("bronze/cdc", batch_table, mode=mode)
        total_rows = (existing_table.num_rows if existing_table is not None else 0) + len(valid_rows)

        storage.emit_lineage(
            job_name="bronze",
            airflow_run_id=req.airflow_run_id,
            event_type="COMPLETE",
            inputs=list(TOPICS_CONFIG.keys()),
            outputs=[("bronze/cdc", total_rows)],
            run_uuid=run_uuid,
        )
        STEPS_COUNTER.labels(step="bronze", outcome="ok").inc()
        return {
            "changed": True,
            "rows": len(valid_rows),
            "total_rows": total_rows,
            "version": version,
            "quarantined": len(quarantine_rows),
        }
    except Exception as exc:
        storage.emit_lineage(
            job_name="bronze",
            airflow_run_id=req.airflow_run_id,
            event_type="FAIL",
            inputs=list(TOPICS_CONFIG.keys()),
            run_uuid=run_uuid,
            error_message=str(exc),
        )
        STEPS_COUNTER.labels(step="bronze", outcome="error").inc()
        raise HTTPException(status_code=500, detail=f"bronze failed: {exc}") from exc


@app.post("/steps/silver", dependencies=[Depends(_require_pipeline_token)])
def step_silver(req: StepRequest) -> dict[str, Any]:
    run_uuid = str(uuid.uuid4())
    storage.emit_lineage(
        job_name="silver",
        airflow_run_id=req.airflow_run_id,
        event_type="START",
        inputs=["bronze/cdc"],
        run_uuid=run_uuid,
    )
    try:
        bronze_tbl, _ = storage.read_delta("bronze/cdc")
        if bronze_tbl is None:
            raise RuntimeError("bronze/cdc does not exist yet")

        con = duckdb.connect(":memory:")
        con.register("bronze_cdc", bronze_tbl)

        counts: dict[str, int] = {}
        outputs: list[tuple[str, int]] = []

        for topic, (kind, _re) in TOPICS_CONFIG.items():
            rows = con.execute(
                """
                SELECT after_json
                FROM (
                    SELECT key_id, op, after_json,
                           ROW_NUMBER() OVER (PARTITION BY key_id ORDER BY offset_id DESC) AS rn
                    FROM bronze_cdc
                    WHERE topic = ?
                ) ranked
                WHERE rn = 1 AND op NOT IN ('d', 't') AND after_json <> ''
                ORDER BY key_id
                """,
                [topic],
            ).fetchall()

            parsed_rows: list[dict[str, Any]] = []
            for (after_raw,) in rows:
                obj = json.loads(after_raw)
                if kind == "accounts":
                    parsed_rows.append(
                        {
                            "id": str(obj["id"]),
                            "display_name": str(obj["display_name"]),
                            "region": str(obj["region"]),
                            "segment": str(obj["segment"]),
                            "status": str(obj["status"]),
                            "credit_vnd": int(obj["credit_vnd"]),
                            "updated_at": str(obj["updated_at"]),
                        }
                    )
                elif kind == "orders":
                    parsed_rows.append(
                        {
                            "id": str(obj["id"]),
                            "account_id": str(obj["account_id"]),
                            "amount_vnd": int(obj["amount_vnd"]),
                            "status": str(obj["status"]),
                            "updated_at": str(obj["updated_at"]),
                        }
                    )
                else:
                    parsed_rows.append(
                        {
                            "id": str(obj["id"]),
                            "account_id": str(obj["account_id"]),
                            "requested_vnd": int(obj["requested_vnd"]),
                            "reason": str(obj["reason"]),
                            "status": str(obj["status"]),
                            "idempotency_key": str(obj["idempotency_key"]),
                            "updated_at": str(obj["updated_at"]),
                        }
                    )

            silver_table = pa.Table.from_pylist(parsed_rows, schema=_silver_schema(kind))
            table_path = f"silver/{kind}"
            storage.write_delta(table_path, silver_table, mode="overwrite")
            counts[kind] = len(parsed_rows)
            outputs.append((table_path, len(parsed_rows)))

        con.close()
        storage.emit_lineage(
            job_name="silver",
            airflow_run_id=req.airflow_run_id,
            event_type="COMPLETE",
            inputs=["bronze/cdc"],
            outputs=outputs,
            run_uuid=run_uuid,
        )
        STEPS_COUNTER.labels(step="silver", outcome="ok").inc()
        return {"changed": True, "counts": counts}
    except Exception as exc:
        storage.emit_lineage(
            job_name="silver",
            airflow_run_id=req.airflow_run_id,
            event_type="FAIL",
            inputs=["bronze/cdc"],
            run_uuid=run_uuid,
            error_message=str(exc),
        )
        STEPS_COUNTER.labels(step="silver", outcome="error").inc()
        raise HTTPException(status_code=500, detail=f"silver failed: {exc}") from exc


@app.post("/steps/contract", dependencies=[Depends(_require_pipeline_token)])
def step_contract(req: StepRequest) -> Response:
    run_uuid = str(uuid.uuid4())
    inputs = ["silver/accounts", "silver/orders", "silver/credit_requests"]
    storage.emit_lineage(
        job_name="contract",
        airflow_run_id=req.airflow_run_id,
        event_type="START",
        inputs=inputs,
        run_uuid=run_uuid,
    )
    try:
        contract_cfg = yaml.safe_load(CONTRACT_PATH.read_text(encoding="utf-8"))
        con = duckdb.connect(":memory:")
        for view_name, path in (
            ("silver_accounts", "silver/accounts"),
            ("silver_orders", "silver/orders"),
            ("silver_credit_requests", "silver/credit_requests"),
        ):
            tbl, _ = storage.read_delta(path)
            if tbl is None:
                raise RuntimeError(f"Missing Silver table: {path}")
            con.register(view_name, tbl)

        results: list[dict[str, Any]] = []
        failed: list[dict[str, Any]] = []
        for dataset_name, ds_cfg in (contract_cfg.get("datasets") or {}).items():
            for chk in ds_cfg.get("checks", []):
                violations = int(con.execute(chk["sql"]).fetchone()[0])
                entry = {
                    "dataset": dataset_name,
                    "id": chk["id"],
                    "description": chk.get("description", ""),
                    "violations": violations,
                    "passed": violations == 0,
                }
                results.append(entry)
                if violations > 0:
                    failed.append(entry)
        con.close()

        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        report_payload = {
            "airflow_run_id": req.airflow_run_id,
            "checked_at": datetime.now(timezone.utc).isoformat(),
            "total_checks": len(results),
            "failed_count": len(failed),
            "ok": len(failed) == 0,
            "results": results,
        }
        report_key = storage.put_json(f"contracts/{stamp}_{req.airflow_run_id}.json", report_payload)

        if failed:
            quarantine_key = storage.put_json(
                f"quarantine/contract_{stamp}_{req.airflow_run_id}.json",
                {
                    "airflow_run_id": req.airflow_run_id,
                    "failed_checks": failed,
                    "report": report_key,
                },
            )
            storage.emit_lineage(
                job_name="contract",
                airflow_run_id=req.airflow_run_id,
                event_type="FAIL",
                inputs=inputs,
                run_uuid=run_uuid,
                error_message=f"{len(failed)} contract check(s) failed",
            )
            STEPS_COUNTER.labels(step="contract", outcome="failed").inc()
            return JSONResponse(
                status_code=422,
                content={
                    "ok": False,
                    "message": "Silver data contract violated; Gold publish blocked",
                    "failed": failed,
                    "report": report_key,
                    "quarantine": quarantine_key,
                },
            )

        storage.emit_lineage(
            job_name="contract",
            airflow_run_id=req.airflow_run_id,
            event_type="COMPLETE",
            inputs=inputs,
            outputs=[("contracts/latest", len(results))],
            run_uuid=run_uuid,
        )
        STEPS_COUNTER.labels(step="contract", outcome="ok").inc()
        return JSONResponse(
            status_code=200,
            content={"ok": True, "changed": True, "checks": len(results), "report": report_key},
        )
    except Exception as exc:
        storage.emit_lineage(
            job_name="contract",
            airflow_run_id=req.airflow_run_id,
            event_type="FAIL",
            inputs=inputs,
            run_uuid=run_uuid,
            error_message=str(exc),
        )
        STEPS_COUNTER.labels(step="contract", outcome="error").inc()
        raise HTTPException(status_code=500, detail=f"contract failed: {exc}") from exc


@app.post("/steps/gold", dependencies=[Depends(_require_pipeline_token)])
def step_gold(req: StepRequest) -> dict[str, Any]:
    run_uuid = str(uuid.uuid4())
    inputs = ["silver/accounts", "silver/orders", "silver/credit_requests"]
    storage.emit_lineage(
        job_name="gold",
        airflow_run_id=req.airflow_run_id,
        event_type="START",
        inputs=inputs,
        run_uuid=run_uuid,
    )
    try:
        acc_tbl, _ = storage.read_delta("silver/accounts")
        ord_tbl, _ = storage.read_delta("silver/orders")
        cr_tbl, _ = storage.read_delta("silver/credit_requests")
        if acc_tbl is None or ord_tbl is None or cr_tbl is None:
            raise RuntimeError("Missing Silver tables")

        con = duckdb.connect(":memory:")
        con.register("silver_accounts", acc_tbl)
        con.register("silver_orders", ord_tbl)
        con.register("silver_credit_requests", cr_tbl)

        # confirmed_total_vnd = SUM(amount_vnd) WHERE status IN ('confirmed', 'paid') (docs/DECISIONS.md)
        account_facts_pa = con.execute(
            """
            WITH order_agg AS (
                SELECT
                    account_id,
                    CAST(COUNT(*) FILTER (WHERE status IN ('confirmed', 'paid')) AS INTEGER) AS confirmed_order_count,
                    CAST(COALESCE(SUM(amount_vnd) FILTER (WHERE status IN ('confirmed', 'paid')), 0) AS BIGINT) AS confirmed_total_vnd
                FROM silver_orders
                GROUP BY account_id
            ),
            req_agg AS (
                SELECT
                    account_id,
                    CAST(COUNT(*) FILTER (WHERE status = 'submitted') AS INTEGER) AS open_credit_requests
                FROM silver_credit_requests
                GROUP BY account_id
            )
            SELECT
                a.id AS account_id,
                a.display_name,
                a.region,
                a.segment,
                a.status,
                CAST(a.credit_vnd AS BIGINT) AS credit_vnd,
                CAST(COALESCE(o.confirmed_order_count, 0) AS INTEGER) AS confirmed_order_count,
                CAST(COALESCE(o.confirmed_total_vnd, 0) AS BIGINT) AS confirmed_total_vnd,
                CAST(COALESCE(r.open_credit_requests, 0) AS INTEGER) AS open_credit_requests
            FROM silver_accounts a
            LEFT JOIN order_agg o ON a.id = o.account_id
            LEFT JOIN req_agg r ON a.id = r.account_id
            ORDER BY a.id
            """
        ).arrow()

        con.register("gold_facts", account_facts_pa)
        region_summary_pa = con.execute(
            """
            SELECT
                region,
                CAST(COUNT(*) AS INTEGER) AS account_count,
                CAST(COALESCE(SUM(credit_vnd), 0) AS BIGINT) AS total_credit_vnd,
                CAST(COALESCE(SUM(confirmed_order_count), 0) AS INTEGER) AS confirmed_order_count,
                CAST(COALESCE(SUM(confirmed_total_vnd), 0) AS BIGINT) AS confirmed_total_vnd,
                CAST(COALESCE(SUM(open_credit_requests), 0) AS INTEGER) AS open_credit_requests
            FROM gold_facts
            GROUP BY region
            ORDER BY region
            """
        ).arrow()
        con.close()

        facts_version = storage.write_delta("gold/account_facts", account_facts_pa, mode="overwrite")
        region_version = storage.write_delta("gold/region_summary", region_summary_pa, mode="overwrite")

        storage.emit_lineage(
            job_name="gold",
            airflow_run_id=req.airflow_run_id,
            event_type="COMPLETE",
            inputs=inputs,
            outputs=[
                ("gold/account_facts", account_facts_pa.num_rows),
                ("gold/region_summary", region_summary_pa.num_rows),
            ],
            run_uuid=run_uuid,
        )
        STEPS_COUNTER.labels(step="gold", outcome="ok").inc()
        return {
            "changed": True,
            "gold_version": facts_version,
            "region_version": region_version,
            "account_rows": account_facts_pa.num_rows,
            "region_rows": region_summary_pa.num_rows,
        }
    except Exception as exc:
        storage.emit_lineage(
            job_name="gold",
            airflow_run_id=req.airflow_run_id,
            event_type="FAIL",
            inputs=inputs,
            run_uuid=run_uuid,
            error_message=str(exc),
        )
        STEPS_COUNTER.labels(step="gold", outcome="error").inc()
        raise HTTPException(status_code=500, detail=f"gold failed: {exc}") from exc


@app.post("/steps/publish", dependencies=[Depends(_require_pipeline_token)])
def step_publish(req: StepRequest) -> dict[str, Any]:
    run_uuid = str(uuid.uuid4())
    inputs = ["gold/account_facts", "gold/region_summary"]
    storage.emit_lineage(
        job_name="publish",
        airflow_run_id=req.airflow_run_id,
        event_type="START",
        inputs=inputs,
        run_uuid=run_uuid,
    )
    try:
        facts_tbl, gold_version = storage.read_delta("gold/account_facts")
        region_tbl, region_version = storage.read_delta("gold/region_summary")
        if facts_tbl is None or gold_version is None:
            raise RuntimeError("gold/account_facts does not exist yet")

        rows = facts_tbl.to_pylist()
        now_ts = time.time()
        published_at = datetime.now(timezone.utc).isoformat()

        # Calculate CDC delay from latest bronze source_ms
        cdc_delay = 0.0
        bronze_tbl, _ = storage.read_delta("bronze/cdc")
        if bronze_tbl is not None and bronze_tbl.num_rows > 0:
            con = duckdb.connect(":memory:")
            con.register("bronze_cdc", bronze_tbl)
            max_src_ms = con.execute("SELECT max(source_ms) FROM bronze_cdc").fetchone()[0]
            con.close()
            if max_src_ms:
                cdc_delay = max(0.0, round(now_ts - (float(max_src_ms) / 1000.0), 3))

        # Single Postgres transaction using role `ingest`
        dsn = (
            f"host={POSTGRES_HOST} port={POSTGRES_PORT} dbname={POSTGRES_DB} "
            f"user={INGEST_DB_USER} password={INGEST_DB_PASSWORD}"
        )
        account_ids = [r["account_id"] for r in rows]
        with psycopg.connect(dsn) as conn:
            with conn.transaction():
                with conn.cursor() as cur:
                    if account_ids:
                        cur.execute(
                            "DELETE FROM serving.account_features WHERE NOT (account_id = ANY(%s))",
                            (account_ids,),
                        )
                    else:
                        cur.execute("DELETE FROM serving.account_features")

                    cur.executemany(
                        """
                        INSERT INTO serving.account_features (
                            account_id, display_name, region, segment, status, credit_vnd,
                            confirmed_order_count, confirmed_total_vnd, open_credit_requests,
                            gold_version, updated_at
                        ) VALUES (
                            %(account_id)s, %(display_name)s, %(region)s, %(segment)s, %(status)s, %(credit_vnd)s,
                            %(confirmed_order_count)s, %(confirmed_total_vnd)s, %(open_credit_requests)s,
                            %(gold_version)s, now()
                        )
                        ON CONFLICT (account_id) DO UPDATE SET
                            display_name = EXCLUDED.display_name,
                            region = EXCLUDED.region,
                            segment = EXCLUDED.segment,
                            status = EXCLUDED.status,
                            credit_vnd = EXCLUDED.credit_vnd,
                            confirmed_order_count = EXCLUDED.confirmed_order_count,
                            confirmed_total_vnd = EXCLUDED.confirmed_total_vnd,
                            open_credit_requests = EXCLUDED.open_credit_requests,
                            gold_version = EXCLUDED.gold_version,
                            updated_at = now()
                        """,
                        [{**r, "gold_version": int(gold_version)} for r in rows],
                    )

        manifest = {
            "gold_version": int(gold_version),
            "region_version": int(region_version) if region_version is not None else int(gold_version),
            "published_at": published_at,
            "cdc_delay_seconds": cdc_delay,
            "account_rows": len(rows),
            "region_rows": region_tbl.num_rows if region_tbl is not None else 0,
            "confirmed_total_definition": "SUM(amount_vnd) WHERE status IN ('confirmed', 'paid')",
        }
        storage.put_json("manifests/latest.json", manifest)

        GOLD_VERSION_GAUGE.set(int(gold_version))
        PUBLISHED_SECONDS_GAUGE.set(now_ts)
        CDC_DELAY_GAUGE.set(cdc_delay)

        storage.emit_lineage(
            job_name="publish",
            airflow_run_id=req.airflow_run_id,
            event_type="COMPLETE",
            inputs=inputs,
            outputs=[("serving.account_features", len(rows))],
            run_uuid=run_uuid,
        )
        STEPS_COUNTER.labels(step="publish", outcome="ok").inc()
        return {"changed": True, **manifest}
    except Exception as exc:
        storage.emit_lineage(
            job_name="publish",
            airflow_run_id=req.airflow_run_id,
            event_type="FAIL",
            inputs=inputs,
            run_uuid=run_uuid,
            error_message=str(exc),
        )
        STEPS_COUNTER.labels(step="publish", outcome="error").inc()
        raise HTTPException(status_code=500, detail=f"publish failed: {exc}") from exc


# ==============================================================================
# Document Pipeline Steps: docs_bronze -> docs_silver -> docs_contract -> docs_embed
# ==============================================================================


@app.post("/steps/docs_bronze", dependencies=[Depends(_require_pipeline_token)])
def step_docs_bronze(req: StepRequest) -> dict[str, Any]:
    run_uuid = str(uuid.uuid4())
    storage.emit_lineage(
        job_name="docs_bronze",
        airflow_run_id=req.airflow_run_id,
        event_type="START",
        inputs=["docs_corpus/documents.json"],
        run_uuid=run_uuid,
    )
    try:
        docs = json.loads(DOCS_PATH.read_text(encoding="utf-8"))
        existing_tbl, _ = storage.read_delta("bronze/documents")
        seen_revisions: set[tuple[str, str]] = set()
        if existing_tbl is not None:
            for row in existing_tbl.to_pylist():
                seen_revisions.add((str(row["doc_id"]), str(row["revision_hash"])))

        now_ms = int(time.time() * 1000)
        new_rows: list[dict[str, Any]] = []
        for d in docs:
            canonical = json.dumps(d, sort_keys=True, ensure_ascii=False).encode("utf-8")
            rev_hash = hashlib.sha256(canonical).hexdigest()
            doc_id = str(d.get("id", ""))
            if (doc_id, rev_hash) not in seen_revisions:
                new_rows.append(
                    {
                        "doc_id": doc_id,
                        "revision_hash": rev_hash,
                        "title": str(d.get("title", "")),
                        "category": str(d.get("category", "")),
                        "min_role": str(d.get("min_role", "")),
                        "content": str(d.get("content", "")),
                        "ingested_ms": now_ms,
                    }
                )

        if not new_rows:
            total = existing_tbl.num_rows if existing_tbl is not None else 0
            storage.emit_lineage(
                job_name="docs_bronze",
                airflow_run_id=req.airflow_run_id,
                event_type="COMPLETE",
                inputs=["docs_corpus/documents.json"],
                outputs=[("bronze/documents", total)],
                run_uuid=run_uuid,
            )
            STEPS_COUNTER.labels(step="docs_bronze", outcome="ok").inc()
            return {"changed": False, "rows": 0, "total_rows": total}

        batch = pa.Table.from_pylist(new_rows, schema=_docs_bronze_schema())
        mode = "append" if existing_tbl is not None else "overwrite"
        storage.write_delta("bronze/documents", batch, mode=mode)
        total = (existing_tbl.num_rows if existing_tbl is not None else 0) + len(new_rows)
        storage.emit_lineage(
            job_name="docs_bronze",
            airflow_run_id=req.airflow_run_id,
            event_type="COMPLETE",
            inputs=["docs_corpus/documents.json"],
            outputs=[("bronze/documents", total)],
            run_uuid=run_uuid,
        )
        STEPS_COUNTER.labels(step="docs_bronze", outcome="ok").inc()
        return {"changed": True, "rows": len(new_rows), "total_rows": total}
    except Exception as exc:
        storage.emit_lineage(
            job_name="docs_bronze",
            airflow_run_id=req.airflow_run_id,
            event_type="FAIL",
            inputs=["docs_corpus/documents.json"],
            run_uuid=run_uuid,
            error_message=str(exc),
        )
        STEPS_COUNTER.labels(step="docs_bronze", outcome="error").inc()
        raise HTTPException(status_code=500, detail=f"docs_bronze failed: {exc}") from exc


@app.post("/steps/docs_silver", dependencies=[Depends(_require_pipeline_token)])
def step_docs_silver(req: StepRequest) -> dict[str, Any]:
    run_uuid = str(uuid.uuid4())
    storage.emit_lineage(
        job_name="docs_silver",
        airflow_run_id=req.airflow_run_id,
        event_type="START",
        inputs=["bronze/documents"],
        run_uuid=run_uuid,
    )
    try:
        bronze_tbl, _ = storage.read_delta("bronze/documents")
        if bronze_tbl is None:
            raise RuntimeError("bronze/documents does not exist yet")

        # Keep latest revision per doc_id from current corpus
        current_ids = {str(d.get("id", "")) for d in json.loads(DOCS_PATH.read_text(encoding="utf-8"))}
        con = duckdb.connect(":memory:")
        con.register("bronze_docs", bronze_tbl)
        dedup_pa = con.execute(
            """
            SELECT doc_id, revision_hash, title, category, min_role, content
            FROM (
                SELECT *, ROW_NUMBER() OVER (PARTITION BY doc_id ORDER BY ingested_ms DESC) AS rn
                FROM bronze_docs
            ) t
            WHERE rn = 1
            ORDER BY doc_id
            """
        ).arrow()
        con.close()

        active_rows = [r for r in dedup_pa.to_pylist() if r["doc_id"] in current_ids]
        silver_pa = pa.Table.from_pylist(active_rows, schema=_docs_silver_schema())
        storage.write_delta("silver/documents", silver_pa, mode="overwrite")

        storage.emit_lineage(
            job_name="docs_silver",
            airflow_run_id=req.airflow_run_id,
            event_type="COMPLETE",
            inputs=["bronze/documents"],
            outputs=[("silver/documents", silver_pa.num_rows)],
            run_uuid=run_uuid,
        )
        STEPS_COUNTER.labels(step="docs_silver", outcome="ok").inc()
        return {"changed": True, "rows": silver_pa.num_rows}
    except Exception as exc:
        storage.emit_lineage(
            job_name="docs_silver",
            airflow_run_id=req.airflow_run_id,
            event_type="FAIL",
            inputs=["bronze/documents"],
            run_uuid=run_uuid,
            error_message=str(exc),
        )
        STEPS_COUNTER.labels(step="docs_silver", outcome="error").inc()
        raise HTTPException(status_code=500, detail=f"docs_silver failed: {exc}") from exc


@app.post("/steps/docs_contract", dependencies=[Depends(_require_pipeline_token)])
def step_docs_contract(req: StepRequest) -> Response:
    run_uuid = str(uuid.uuid4())
    storage.emit_lineage(
        job_name="docs_contract",
        airflow_run_id=req.airflow_run_id,
        event_type="START",
        inputs=["silver/documents"],
        run_uuid=run_uuid,
    )
    try:
        tbl, _ = storage.read_delta("silver/documents")
        if tbl is None or tbl.num_rows == 0:
            raise RuntimeError("silver/documents is empty or missing")

        failed: list[dict[str, Any]] = []
        for row in tbl.to_pylist():
            doc_id = str(row.get("doc_id", ""))
            if not DOC_ID_RE.match(doc_id):
                failed.append({"doc_id": doc_id, "reason": "invalid doc_id format"})
            if not str(row.get("title", "")).strip():
                failed.append({"doc_id": doc_id, "reason": "empty title"})
            if not str(row.get("content", "")).strip():
                failed.append({"doc_id": doc_id, "reason": "empty content"})
            if row.get("min_role") not in VALID_DOC_ROLES:
                failed.append({"doc_id": doc_id, "reason": f"invalid min_role={row.get('min_role')}"})
            if row.get("category") not in VALID_DOC_CATEGORIES:
                failed.append({"doc_id": doc_id, "reason": f"invalid category={row.get('category')}"})

        if failed:
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            storage.put_json(f"quarantine/docs_{stamp}_{req.airflow_run_id}.json", {"failed": failed})
            storage.emit_lineage(
                job_name="docs_contract",
                airflow_run_id=req.airflow_run_id,
                event_type="FAIL",
                inputs=["silver/documents"],
                run_uuid=run_uuid,
                error_message=f"{len(failed)} doc contract failures",
            )
            STEPS_COUNTER.labels(step="docs_contract", outcome="failed").inc()
            return JSONResponse(status_code=422, content={"ok": False, "failed": failed})

        storage.emit_lineage(
            job_name="docs_contract",
            airflow_run_id=req.airflow_run_id,
            event_type="COMPLETE",
            inputs=["silver/documents"],
            outputs=[("silver/documents", tbl.num_rows)],
            run_uuid=run_uuid,
        )
        STEPS_COUNTER.labels(step="docs_contract", outcome="ok").inc()
        return JSONResponse(status_code=200, content={"ok": True, "changed": True, "rows": tbl.num_rows})
    except Exception as exc:
        storage.emit_lineage(
            job_name="docs_contract",
            airflow_run_id=req.airflow_run_id,
            event_type="FAIL",
            inputs=["silver/documents"],
            run_uuid=run_uuid,
            error_message=str(exc),
        )
        STEPS_COUNTER.labels(step="docs_contract", outcome="error").inc()
        raise HTTPException(status_code=500, detail=f"docs_contract failed: {exc}") from exc


@app.post("/steps/docs_embed", dependencies=[Depends(_require_pipeline_token)])
def step_docs_embed(req: StepRequest) -> dict[str, Any]:
    run_uuid = str(uuid.uuid4())
    storage.emit_lineage(
        job_name="docs_embed",
        airflow_run_id=req.airflow_run_id,
        event_type="START",
        inputs=["silver/documents"],
        run_uuid=run_uuid,
    )
    try:
        tbl, _ = storage.read_delta("silver/documents")
        if tbl is None or tbl.num_rows == 0:
            raise RuntimeError("silver/documents is empty or missing")
        docs = tbl.to_pylist()

        qdrant_headers = {"api-key": QDRANT_API_KEY, "Content-Type": "application/json"}
        embed_headers = {"Content-Type": "application/json"}
        if LITELLM_API_KEY:
            embed_headers["Authorization"] = f"Bearer {LITELLM_API_KEY}"

        with httpx.Client(timeout=60.0) as client:
            # 1. Ensure Qdrant collection `docs` (384 dims, Cosine) + payload indexes
            col_resp = client.get(f"{QDRANT_URL}/collections/docs", headers=qdrant_headers)
            if col_resp.status_code == 404:
                create_resp = client.put(
                    f"{QDRANT_URL}/collections/docs",
                    headers=qdrant_headers,
                    json={"vectors": {"size": 384, "distance": "Cosine"}},
                )
                create_resp.raise_for_status()
            else:
                col_resp.raise_for_status()

            for field_name in ("doc_id", "category", "min_role"):
                idx_resp = client.put(
                    f"{QDRANT_URL}/collections/docs/index",
                    headers=qdrant_headers,
                    json={"field_name": field_name, "field_schema": "keyword"},
                )
                idx_resp.raise_for_status()

            # 2. Embed in batches of 16 via LiteLLM alias `embed` & upsert to Qdrant
            upserted = 0
            active_point_ids: set[int] = set()
            for idx in range(0, len(docs), 16):
                batch = docs[idx : idx + 16]
                texts = [f"{d['title']}\n\n{d['content']}" for d in batch]
                emb_resp = client.post(
                    f"{LITELLM_URL}/v1/embeddings",
                    headers=embed_headers,
                    json={"model": "embed", "input": texts},
                )
                emb_resp.raise_for_status()
                emb_data = sorted(emb_resp.json()["data"], key=lambda x: x["index"])

                points: list[dict[str, Any]] = []
                for doc_row, item in zip(batch, emb_data):
                    vec = item["embedding"]
                    if len(vec) != 384:
                        raise RuntimeError(f"Expected 384-dim embedding, got {len(vec)}")
                    pid = _qdrant_point_id(doc_row["doc_id"])
                    active_point_ids.add(pid)
                    points.append(
                        {
                            "id": pid,
                            "vector": vec,
                            "payload": {
                                "doc_id": doc_row["doc_id"],
                                "id": doc_row["doc_id"],
                                "title": doc_row["title"],
                                "category": doc_row["category"],
                                "min_role": doc_row["min_role"],
                                "content": doc_row["content"],
                                "revision_hash": doc_row["revision_hash"],
                            },
                        }
                    )

                up_resp = client.put(
                    f"{QDRANT_URL}/collections/docs/points?wait=true",
                    headers=qdrant_headers,
                    json={"points": points},
                )
                up_resp.raise_for_status()
                upserted += len(points)

            # 3. Delete stale Qdrant points not in silver/documents
            stale_ids: list[int] = []
            next_offset: Any = None
            while True:
                scroll_body: dict[str, Any] = {"limit": 256, "with_payload": False, "with_vector": False}
                if next_offset is not None:
                    scroll_body["offset"] = next_offset
                sc_resp = client.post(
                    f"{QDRANT_URL}/collections/docs/points/scroll",
                    headers=qdrant_headers,
                    json=scroll_body,
                )
                sc_resp.raise_for_status()
                sc_res = sc_resp.json().get("result", {})
                for pt in sc_res.get("points", []):
                    if pt["id"] not in active_point_ids:
                        stale_ids.append(pt["id"])
                next_offset = sc_res.get("next_page_offset")
                if next_offset is None:
                    break

            if stale_ids:
                del_resp = client.post(
                    f"{QDRANT_URL}/collections/docs/points/delete?wait=true",
                    headers=qdrant_headers,
                    json={"points": stale_ids},
                )
                del_resp.raise_for_status()

        storage.emit_lineage(
            job_name="docs_embed",
            airflow_run_id=req.airflow_run_id,
            event_type="COMPLETE",
            inputs=["silver/documents"],
            outputs=[("qdrant.docs", upserted)],
            run_uuid=run_uuid,
        )
        STEPS_COUNTER.labels(step="docs_embed", outcome="ok").inc()
        return {"changed": True, "upserted": upserted, "deleted_stale": len(stale_ids)}
    except Exception as exc:
        storage.emit_lineage(
            job_name="docs_embed",
            airflow_run_id=req.airflow_run_id,
            event_type="FAIL",
            inputs=["silver/documents"],
            run_uuid=run_uuid,
            error_message=str(exc),
        )
        STEPS_COUNTER.labels(step="docs_embed", outcome="error").inc()
        raise HTTPException(status_code=500, detail=f"docs_embed failed: {exc}") from exc


# ==============================================================================
# Read APIs (for mcp-data & acceptance tests)
# ==============================================================================


@app.get("/publication", dependencies=[Depends(_require_pipeline_token)])
def get_publication() -> dict[str, Any]:
    manifest = storage.get_json("manifests/latest.json")
    if not manifest:
        raise HTTPException(status_code=404, detail="No Gold version published yet")
    return manifest


@app.get("/facts/{account_id}", dependencies=[Depends(_require_pipeline_token)])
def get_account_facts(account_id: str) -> dict[str, Any]:
    manifest = storage.get_json("manifests/latest.json")
    if not manifest:
        raise HTTPException(status_code=404, detail="No Gold version published yet")
    published_version = int(manifest["gold_version"])
    tbl, _ = storage.read_delta("gold/account_facts", version=published_version)
    if tbl is None:
        raise HTTPException(status_code=404, detail="gold/account_facts missing")

    con = duckdb.connect(":memory:")
    con.register("gold_facts", tbl)
    row_tbl = con.execute("SELECT * FROM gold_facts WHERE account_id = ?", [account_id]).arrow()
    con.close()

    rows = row_tbl.to_pylist()
    if not rows:
        raise HTTPException(status_code=404, detail=f"Account {account_id} not found in Gold")
    return {**rows[0], "gold_version": published_version}


@app.get("/gold/region_summary", dependencies=[Depends(_require_pipeline_token)])
def get_region_summary() -> dict[str, Any]:
    manifest = storage.get_json("manifests/latest.json")
    if not manifest:
        raise HTTPException(status_code=404, detail="No Gold version published yet")
    published_version = int(manifest["gold_version"])
    region_version = manifest.get("region_version")
    tbl, _ = storage.read_delta(
        "gold/region_summary",
        version=int(region_version) if region_version is not None else None,
    )
    if tbl is None:
        raise HTTPException(status_code=404, detail="gold/region_summary missing")
    return {"gold_version": published_version, "rows": tbl.to_pylist()}


@app.get("/tables", dependencies=[Depends(_require_pipeline_token)])
def get_tables() -> dict[str, Any]:
    table_names = [
        "bronze/cdc",
        "silver/accounts",
        "silver/orders",
        "silver/credit_requests",
        "gold/account_facts",
        "gold/region_summary",
        "bronze/documents",
        "silver/documents",
    ]
    return {"tables": [storage.table_info(name) for name in table_names]}


@app.get("/lineage/events", dependencies=[Depends(_require_pipeline_token)])
def get_lineage_events(limit: int = Query(default=20, ge=1, le=200)) -> dict[str, Any]:
    return {"events": storage.list_json_events("lineage/", limit=limit)}
