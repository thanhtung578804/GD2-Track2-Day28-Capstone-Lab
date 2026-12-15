"""Airflow DAG: CDC -> Bronze -> Silver -> Contract -> Gold -> Publish (runs every 1 minute)."""

from __future__ import annotations

from datetime import datetime, timedelta

from airflow import DAG
from airflow.operators.python import PythonOperator, ShortCircuitOperator

from _pipeline_client import call_pipeline_step


def _run_bronze(**context) -> bool:
    run_id = context["run_id"]
    data = call_pipeline_step("bronze", run_id)
    return bool(data.get("changed", False))


def _run_step(step: str, **context) -> dict:
    return call_pipeline_step(step, context["run_id"])


with DAG(
    dag_id="cdc_pipeline",
    description="CDC WAL -> Bronze -> Silver -> Contract (422 no retry) -> Gold -> Publish",
    start_date=datetime(2026, 1, 1),
    schedule="* * * * *",
    catchup=False,
    max_active_runs=1,
    default_args={
        "owner": "data-team",
        "retries": 2,
        "retry_delay": timedelta(seconds=10),
    },
    tags=["day28", "cdc", "lakehouse"],
) as dag:
    cdc_to_bronze = ShortCircuitOperator(
        task_id="cdc_to_bronze",
        python_callable=_run_bronze,
    )

    bronze_to_silver = PythonOperator(
        task_id="bronze_to_silver",
        python_callable=_run_step,
        op_kwargs={"step": "silver"},
    )

    contract_check = PythonOperator(
        task_id="contract_check",
        python_callable=_run_step,
        op_kwargs={"step": "contract"},
    )

    silver_to_gold = PythonOperator(
        task_id="silver_to_gold",
        python_callable=_run_step,
        op_kwargs={"step": "gold"},
    )

    publish = PythonOperator(
        task_id="publish",
        python_callable=_run_step,
        op_kwargs={"step": "publish"},
    )

    cdc_to_bronze >> bronze_to_silver >> contract_check >> silver_to_gold >> publish
