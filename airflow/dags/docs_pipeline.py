"""Airflow DAG: Policy Documents -> Bronze -> Silver -> Contract -> Embed -> Qdrant (every 10 minutes)."""

from __future__ import annotations

from datetime import datetime, timedelta

from airflow import DAG
from airflow.models import DagRun
from airflow.operators.python import PythonOperator, ShortCircuitOperator

from _pipeline_client import call_pipeline_step


def _run_docs_bronze(**context) -> bool:
    dag_run = context.get("dag_run")
    conf = (dag_run.conf if dag_run and dag_run.conf else {})
    data = call_pipeline_step("docs_bronze", context["run_id"])
    if data.get("changed", False) or conf.get("force", False):
        return True
    # Bronze can stay unchanged when a previous run wrote it but failed to publish the index.
    previous = DagRun.get_previous_dagrun(dag_run) if dag_run else None
    return previous is not None and previous.state == "failed"


def _run_step(step: str, **context) -> dict:
    return call_pipeline_step(step, context["run_id"], timeout=180)


with DAG(
    dag_id="docs_pipeline",
    description="Policy docs JSON -> Bronze -> Silver -> Contract -> Embed (LiteLLM) -> Qdrant",
    start_date=datetime(2026, 1, 1),
    schedule="*/10 * * * *",
    catchup=False,
    max_active_runs=1,
    default_args={
        "owner": "data-team",
        "retries": 2,
        "retry_delay": timedelta(seconds=15),
    },
    tags=["day28", "docs", "qdrant"],
) as dag:
    docs_bronze = ShortCircuitOperator(
        task_id="docs_bronze",
        python_callable=_run_docs_bronze,
    )

    docs_silver = PythonOperator(
        task_id="docs_silver",
        python_callable=_run_step,
        op_kwargs={"step": "docs_silver"},
    )

    docs_contract = PythonOperator(
        task_id="docs_contract",
        python_callable=_run_step,
        op_kwargs={"step": "docs_contract"},
    )

    docs_embed = PythonOperator(
        task_id="docs_embed",
        python_callable=_run_step,
        op_kwargs={"step": "docs_embed"},
    )

    docs_bronze >> docs_silver >> docs_contract >> docs_embed
