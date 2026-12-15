#!/usr/bin/env python3
"""Idempotent Postgres seeder for Capstone Day 28.

Seeds crm.accounts, erp.orders, and erp.credit_requests automatically on blank
environments (`make up`). If crm.accounts already has rows and FORCE_RESEED!=1,
exits 0 without modifying existing data.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from data_gen.generate import generate_sql  # noqa: E402


def main() -> int:
    host = os.environ.get("POSTGRES_HOST", "postgres")
    port = int(os.environ.get("POSTGRES_PORT", "5432"))
    dbname = os.environ.get("POSTGRES_DB", "capstone")
    user = os.environ.get("POSTGRES_USER", "postgres")
    password = os.environ.get("PG_ADMIN_PASSWORD", "")
    seed = int(os.environ.get("DATA_SEED", "28"))
    force_reseed = os.environ.get("FORCE_RESEED", "0") == "1"

    if not password:
        print("[seed-data] ERROR: PG_ADMIN_PASSWORD is not set", file=sys.stderr)
        return 1

    dsn = f"host={host} port={port} dbname={dbname} user={user} password={password}"
    with psycopg.connect(dsn, autocommit=True) as conn:
        existing = conn.execute("SELECT count(*) FROM crm.accounts").fetchone()[0]
        if existing > 0 and not force_reseed:
            print(f"[seed-data] crm.accounts already has {existing} rows; skipping (idempotent)")
            return 0

        print(f"[seed-data] Seeding dataset with seed={seed} (force_reseed={force_reseed})...")
        sql = generate_sql(seed=seed, truncate=force_reseed)
        conn.execute(sql)

        counts = conn.execute(
            """
            SELECT
                (SELECT count(*) FROM crm.accounts),
                (SELECT count(*) FROM erp.orders),
                (SELECT count(*) FROM erp.credit_requests)
            """
        ).fetchone()
        print(
            f"[seed-data] Done: accounts={counts[0]}, orders={counts[1]}, credit_requests={counts[2]}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
