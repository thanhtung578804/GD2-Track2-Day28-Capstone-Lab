-- Khởi tạo extension, schema, bảng nguồn, bảng serving, publication CDC và phân quyền tối thiểu trên DB `capstone`.

CREATE EXTENSION IF NOT EXISTS vector;

CREATE SCHEMA IF NOT EXISTS crm;
CREATE SCHEMA IF NOT EXISTS erp;
CREATE SCHEMA IF NOT EXISTS serving;

-- Bảng nguồn CRM & ERP (docs/DATA-SPEC.md)
CREATE TABLE crm.accounts (
    id           text PRIMARY KEY,
    display_name text NOT NULL CHECK (length(trim(display_name)) > 0),
    region       text NOT NULL CHECK (length(trim(region)) > 0),
    segment      text NOT NULL CHECK (segment IN ('sme', 'mid', 'enterprise')),
    status       text NOT NULL CHECK (status IN ('active', 'paused', 'pending')),
    credit_vnd   bigint NOT NULL CHECK (credit_vnd >= 0),
    updated_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE erp.orders (
    id           text PRIMARY KEY,
    account_id   text NOT NULL REFERENCES crm.accounts(id) ON DELETE CASCADE,
    amount_vnd   bigint NOT NULL CHECK (amount_vnd >= 0),
    status       text NOT NULL CHECK (status IN ('draft', 'confirmed', 'paid')),
    updated_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE erp.credit_requests (
    id              text PRIMARY KEY,
    account_id      text NOT NULL REFERENCES crm.accounts(id) ON DELETE CASCADE,
    requested_vnd   bigint NOT NULL CHECK (requested_vnd > 0),
    reason          text NOT NULL CHECK (length(trim(reason)) > 0),
    status          text NOT NULL CHECK (status IN ('submitted', 'approved', 'rejected')),
    idempotency_key text NOT NULL UNIQUE,
    updated_at      timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX idx_erp_orders_account_id ON erp.orders(account_id);
CREATE INDEX idx_erp_credit_requests_account_id ON erp.credit_requests(account_id);

-- Bật REPLICA IDENTITY FULL để Debezium phát đủ thông tin khi UPDATE/DELETE
ALTER TABLE crm.accounts REPLICA IDENTITY FULL;
ALTER TABLE erp.orders REPLICA IDENTITY FULL;
ALTER TABLE erp.credit_requests REPLICA IDENTITY FULL;

-- Publication cho Debezium CDC (gồm đủ 3 bảng nguồn)
CREATE PUBLICATION day28_publication FOR TABLE
    crm.accounts,
    erp.orders,
    erp.credit_requests;

-- Bảng serving được pipeline publish từ tầng Gold (trong 1 transaction)
CREATE TABLE serving.account_features (
    account_id            text PRIMARY KEY,
    display_name          text NOT NULL,
    region                text NOT NULL,
    segment               text NOT NULL,
    status                text NOT NULL,
    credit_vnd            bigint NOT NULL,
    confirmed_order_count integer NOT NULL DEFAULT 0,
    confirmed_total_vnd   bigint NOT NULL DEFAULT 0,
    open_credit_requests  integer NOT NULL DEFAULT 0,
    gold_version          bigint NOT NULL,
    updated_at            timestamptz NOT NULL DEFAULT now()
);

-- Phân quyền tối thiểu (least privilege)
REVOKE ALL ON DATABASE capstone FROM PUBLIC;
GRANT CONNECT ON DATABASE capstone TO cdc, ingest, agent_app;

-- 1. cdc: REPLICATION (đã cấp ở 01-init) + chỉ SELECT 3 bảng nguồn
GRANT USAGE ON SCHEMA crm, erp TO cdc;
GRANT SELECT ON TABLE crm.accounts, erp.orders, erp.credit_requests TO cdc;

-- 2. ingest: ghi serving.*
GRANT USAGE ON SCHEMA serving TO ingest;
GRANT SELECT, INSERT, UPDATE, DELETE, TRUNCATE ON ALL TABLES IN SCHEMA serving TO ingest;
ALTER DEFAULT PRIVILEGES IN SCHEMA serving GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO ingest;

-- 3. agent_app: đọc CRM/ERP/serving, CHỈ INSERT trên erp.credit_requests (không UPDATE/DELETE)
GRANT USAGE ON SCHEMA crm, erp, serving TO agent_app;
GRANT SELECT ON TABLE crm.accounts, erp.orders, erp.credit_requests, serving.account_features TO agent_app;
GRANT INSERT ON TABLE erp.credit_requests TO agent_app;
