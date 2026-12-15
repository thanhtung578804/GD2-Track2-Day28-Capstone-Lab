"""Kiểm tích hợp CP4 x CP3: mcp-data/mcp-actions với pipeline thật (Gold, lineage, CDC).

Chạy trong container mcp-data (có shared.auth, JWT_SECRET, quyền Postgres agent_app):
    docker exec -i vin-day28-mcp-data-1 python - < scripts/cp4_integration_pipeline.py
Vòng CDC: tạo 1 yêu cầu hạn mức (mcp-actions) -> Debezium -> Airflow cdc_pipeline (mỗi phút)
-> Gold version tăng, open_credit_requests của khách tăng 1 -> query_gold thấy. Chờ tối đa 4 phút.
"""
import json
import time

import httpx
import psycopg

from shared import auth

DATA = "http://mcp-data:8000"
ACT = "http://mcp-actions:8000"
H = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
ACCOUNT = "C-1002"
results = []


def call(base, tool, args, role="analyst"):
    hdr = {**H, "Authorization": "Bearer " + auth.issue("integration", role, 120)}
    r = httpx.post(base + "/mcp", headers=hdr, timeout=30,
                   json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": args}})
    res = r.json()["result"]
    text = res["content"][0]["text"]
    return res.get("isError", False), (None if res.get("isError") else json.loads(text)), text


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + (f"  -> {detail}" if detail != "" else ""))


def sql(q, args=()):
    with psycopg.connect(connect_timeout=5) as conn:  # biến PG* của container (role agent_app)
        return conn.execute(q, args).fetchone()


# 1. Gold đã công bố, nhất quán 3 tầng
err, g, t = call(DATA, "query_gold", {"view": "account_facts", "account_id": ACCOUNT}, "viewer")
check("viewer query_gold account_facts có gold_version", not err and isinstance(g["gold_version"], int), t[:160])
facts = g["data"]
serving = sql("SELECT confirmed_order_count, confirmed_total_vnd, gold_version FROM serving.account_features "
              "WHERE account_id = %s", (ACCOUNT,))
direct = sql("SELECT count(*), coalesce(sum(amount_vnd),0) FROM erp.orders "
             "WHERE account_id = %s AND status IN ('confirmed','paid')", (ACCOUNT,))
check("query_gold == serving.account_features (count, total, version)",
      (facts["confirmed_order_count"], facts["confirmed_total_vnd"], g["gold_version"]) == tuple(serving),
      f"gold={facts['confirmed_order_count']},{facts['confirmed_total_vnd']},v{g['gold_version']} serving={tuple(serving)}")
check("query_gold == SQL trực tiếp erp.orders (confirmed+paid)",
      (facts["confirmed_order_count"], facts["confirmed_total_vnd"]) == tuple(direct), f"sql={tuple(direct)}")
err, r, t = call(DATA, "query_gold", {"view": "region_summary"}, "viewer")
check("query_gold region_summary: 8 vùng + gold_version", not err and len(r["data"]["rows"]) == 8,
      f"v{r and r['gold_version']}, {r and len(r['data']['rows'])} vùng")
err, d, t = call(DATA, "query_gold", {"view": "account_facts", "account_id": "C-999999"})
check("query_gold khách không có trong Gold -> lỗi rõ ràng", err and "Gold không có dữ liệu" in t, t[:120])
err, d, t = call(DATA, "get_lineage", {"limit": 5}, "viewer")
ev = d["events"] if d else []
check("get_lineage trả danh sách sự kiện OpenLineage phẳng", not err and isinstance(ev, list) and ev
      and "eventType" in ev[0], f"{len(ev)} events, {[e.get('eventType') for e in ev][:5]}")
err, d, t = call(DATA, "describe_dataset", {"name": "gold.account_facts"})
check("describe_dataset gold.* đọc được bảng Delta từ pipeline", not err and "delta_tables" in d, t[:160])
err, d, t = call(DATA, "query_gold", {"view": "account_facts", "account_id": ACCOUNT}, "research")
check("research query_gold -> TỪ CHỐI", err and "TỪ CHỐI" in t, t[:100])

# 2. Vòng CDC: ghi qua mcp-actions -> Gold
v0, open0 = g["gold_version"], facts["open_credit_requests"]
key = f"integ-{int(time.time())}"
err, c, t = call(ACT, "create_credit_request", {"account_id": ACCOUNT, "requested_vnd": 50_000_000,
                                                "reason": "kiểm tích hợp CP4 x CP3", "idempotency_key": key})
check("create_credit_request (analyst)", not err and c["created"], t[:160])
t0 = time.time()
seen = None
while time.time() - t0 < 240:
    time.sleep(10)
    err, g2, _ = call(DATA, "query_gold", {"view": "account_facts", "account_id": ACCOUNT})
    if not err and g2["gold_version"] > v0 and g2["data"]["open_credit_requests"] == open0 + 1:
        seen = g2
        break
check("CDC -> Gold: gold_version tăng và open_credit_requests +1",
      seen is not None, f"v{v0}->v{seen and seen['gold_version']}, open {open0}->{seen and seen['data']['open_credit_requests']}, "
                        f"sau {time.time() - t0:.0f}s")
err, c2, t = call(ACT, "create_credit_request", {"account_id": ACCOUNT, "requested_vnd": 50_000_000,
                                                 "reason": "kiểm tích hợp CP4 x CP3", "idempotency_key": key})
check("gọi lại cùng key -> replay, không thêm dòng", not err and c2["idempotent_replay"] and c2["request_id"] == c["request_id"])

print(f"\n{sum(results)}/{len(results)} PASS")
raise SystemExit(0 if results and all(results) else 1)  # để make test/CI thấy ca FAIL
