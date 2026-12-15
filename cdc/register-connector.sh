#!/usr/bin/env bash
set -euo pipefail

CONNECT_URL="${CONNECT_URL:-http://connect:8083}"
CONNECTOR_NAME="day28-postgres-cdc"

if [[ -z "${CDC_PASSWORD:-}" ]]; then
  echo "[register-cdc] ERROR: CDC_PASSWORD is not set" >&2
  exit 1
fi

echo "[register-cdc] Waiting for Debezium Connect at ${CONNECT_URL}..."
for i in $(seq 1 30); do
  if curl -fsS "${CONNECT_URL}/connectors" >/dev/null 2>&1; then
    break
  fi
  sleep 2
done

PAYLOAD=$(cat <<EOF
{
  "connector.class": "io.debezium.connector.postgresql.PostgresConnector",
  "tasks.max": "1",
  "database.hostname": "postgres",
  "database.port": "5432",
  "database.user": "cdc",
  "database.password": "${CDC_PASSWORD}",
  "database.dbname": "capstone",
  "topic.prefix": "vin",
  "plugin.name": "pgoutput",
  "publication.name": "day28_publication",
  "publication.autocreate.mode": "disabled",
  "slot.name": "day28_cdc_slot",
  "table.include.list": "crm.accounts,erp.orders,erp.credit_requests",
  "snapshot.mode": "initial",
  "tombstones.on.delete": "true",
  "decimal.handling.mode": "string",
  "key.converter": "org.apache.kafka.connect.json.JsonConverter",
  "key.converter.schemas.enable": "false",
  "value.converter": "org.apache.kafka.connect.json.JsonConverter",
  "value.converter.schemas.enable": "false"
}
EOF
)

echo "[register-cdc] Registering/updating connector '${CONNECTOR_NAME}'..."
curl -fsS -X PUT \
  -H "Content-Type: application/json" \
  --data "${PAYLOAD}" \
  "${CONNECT_URL}/connectors/${CONNECTOR_NAME}/config" >/dev/null

echo "[register-cdc] Waiting for connector and task 0 to enter RUNNING state..."
for i in $(seq 1 30); do
  STATUS=$(curl -fsS "${CONNECT_URL}/connectors/${CONNECTOR_NAME}/status" 2>/dev/null || true)
  if echo "${STATUS}" | grep -q '"state":"RUNNING"' && echo "${STATUS}" | grep -q '"id":0,"state":"RUNNING"'; then
    echo "[register-cdc] Connector '${CONNECTOR_NAME}' is RUNNING: ${STATUS}"
    exit 0
  fi
  sleep 2
done

echo "[register-cdc] ERROR: Connector did not become RUNNING in time. Last status: ${STATUS:-none}" >&2
exit 1
