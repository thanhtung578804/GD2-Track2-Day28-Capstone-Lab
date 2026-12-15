#!/usr/bin/env bash
set -euo pipefail

# Tạo 7 vai trò tối thiểu quyền và 4 DB bổ sung (DB `capstone` được tạo bởi POSTGRES_DB).
# Mật khẩu đọc từ biến môi trường, không bao giờ hardcode trong file SQL.

psql -v ON_ERROR_STOP=1 \
  --username "$POSTGRES_USER" \
  --dbname "$POSTGRES_DB" \
  -v cdc_pwd="$CDC_PASSWORD" \
  -v ingest_pwd="$INGEST_DB_PASSWORD" \
  -v app_pwd="$APP_DB_PASSWORD" \
  -v airflow_pwd="$AIRFLOW_DB_PASSWORD" \
  -v litellm_pwd="$LITELLM_DB_PASSWORD" \
  -v langfuse_pwd="$LANGFUSE_DB_PASSWORD" \
  -v agent_pwd="$AGENT_DB_PASSWORD" <<'EOSQL'
CREATE ROLE cdc         LOGIN REPLICATION PASSWORD :'cdc_pwd';
CREATE ROLE ingest      LOGIN PASSWORD :'ingest_pwd';
CREATE ROLE agent_app   LOGIN PASSWORD :'app_pwd';
CREATE ROLE airflow     LOGIN PASSWORD :'airflow_pwd';
CREATE ROLE litellm     LOGIN PASSWORD :'litellm_pwd';
CREATE ROLE langfuse    LOGIN PASSWORD :'langfuse_pwd';
CREATE ROLE agent_state LOGIN PASSWORD :'agent_pwd';

CREATE DATABASE airflow  OWNER airflow;
CREATE DATABASE litellm  OWNER litellm;
CREATE DATABASE langfuse OWNER langfuse;
CREATE DATABASE agent    OWNER agent_state;
EOSQL

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "agent" -c "CREATE EXTENSION IF NOT EXISTS vector;"
