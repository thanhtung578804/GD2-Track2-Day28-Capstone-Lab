"""Smoke test CP4 (Vai 2): mcp-data, mcp-knowledge, mcp-actions, gọi JSON-RPC thẳng vào /mcp.

Chạy trong container (có shared.auth + JWT_SECRET, không đưa bí mật ra host):
    docker exec -i vin-day28-mcp-data-1 python - < scripts/cp4_smoke_mcp.py
"""
import json
import time

import httpx

from shared import auth

DATA = "http://mcp-data:8000"
ACT = "http://mcp-actions:8000"
H = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
results = []


def rpc(base, method, params=None, role="analyst", token=None):
    hdr = dict(H)
    tok = token if token is not None else (auth.issue("smoke", role, 120) if role else None)
    if tok:
        hdr["Authorization"] = f"Bearer {tok}"
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
    return httpx.post(base + "/mcp", json=body, headers=hdr, timeout=20)


def call(base, tool, args, role="analyst"):
    r = rpc(base, "tools/call", {"name": tool, "arguments": args}, role)
    res = r.json()["result"]
    text = res["content"][0]["text"] if res.get("content") else ""
    err = res.get("isError", False)
    return err, (None if err else json.loads(text)), text


def check(name, ok, detail=""):
    results.append(ok)
    print(("PASS " if ok else "FAIL ") + name + (f"  -> {detail}" if detail else ""))


# 1. ops routes không cần token
for base in (DATA, ACT):
    check(f"{base} /health không token = 200", httpx.get(base + "/health").status_code == 200)
    m = httpx.get(base + "/metrics")
    check(f"{base} /metrics có day28_mcp_tool_calls_total", m.status_code == 200 and "day28_mcp_tool_calls_total" in m.text)

# 2. cổng JWT
r = rpc(DATA, "tools/list", role=None)
check("không token -> 401", r.status_code == 401, r.status_code)
r = rpc(DATA, "tools/list", token="abc.def.ghi")
check("token rác -> 401", r.status_code == 401, r.status_code)
expired = auth.issue("smoke", "viewer", 1)
time.sleep(2)
check("token hết hạn -> 401", rpc(DATA, "tools/list", token=expired).status_code == 401)

# 3. tools/list
r = rpc(DATA, "tools/list")
names = sorted(t["name"] for t in r.json()["result"]["tools"])
check("mcp-data tools/list đủ 5", names == sorted(["describe_dataset", "read_crm", "read_erp", "query_gold", "get_lineage"]), names)
r = rpc(ACT, "tools/list")
names = [t["name"] for t in r.json()["result"]["tools"]]
check("mcp-actions tools/list", names == ["create_credit_request"], names)

# 4. đọc
err, d, t = call(DATA, "read_crm", {"account_id": "C-1001"}, "viewer")
check("viewer read_crm C-1001", not err and d["count"] == 1, t[:120])
err, d, t = call(DATA, "read_crm", {"region": "hà nội", "segment": "sme", "limit": 5})
check("read_crm lọc vùng/phân khúc", not err and 0 < d["count"] <= 5, d and d["count"])
err, d, t = call(DATA, "read_erp", {"account_id": "C-1001", "kind": "orders"}, "viewer")
check("viewer read_erp -> TỪ CHỐI", err and "TỪ CHỐI" in t, t[:120])
err, d, t = call(DATA, "read_erp", {"account_id": "C-1001", "kind": "orders", "status": "paid"})
check("analyst read_erp orders paid", not err and all(r["status"] == "paid" for r in d["rows"]), t[:120])
err, d, t = call(DATA, "read_erp", {"kind": "credit_requests", "limit": 3})
check("analyst read_erp credit_requests", not err and d["count"] == 3, t[:120])
err, d, t = call(DATA, "read_crm", {"limit": 1000})
check("limit 1000 -> lỗi tham số", err, t[:120])
err, d, t = call(DATA, "read_crm", {"account_id": "1001; drop table x"})
check("account_id sai dạng -> lỗi tham số", err, t[:120])
err, d, t = call(DATA, "describe_dataset", {}, "research")
check("research describe_dataset", not err and len(d["datasets"]) == 5, t[:120])
err, d, t = call(DATA, "describe_dataset", {"name": "erp.orders"})
check("describe_dataset erp.orders row_count", not err and d["row_count"] == 2200, t[:120])
err, d, t = call(DATA, "read_crm", {}, "research")
check("research read_crm -> TỪ CHỐI", err and "TỪ CHỐI" in t, t[:120])
err, d, t = call(DATA, "query_gold", {"view": "account_facts", "account_id": "C-1001"})
print("INFO query_gold (pipeline có thể chưa chạy):", err, t[:160])

# 5. ghi idempotent
key = f"smoke-{int(time.time())}"
args = {"account_id": "C-1001", "requested_vnd": 100_000_000, "reason": "smoke test CP4", "idempotency_key": key}
err, d, t = call(ACT, "create_credit_request", args, "viewer")
check("viewer create_credit_request -> TỪ CHỐI", err and "TỪ CHỐI" in t, t[:120])
err, d1, t = call(ACT, "create_credit_request", args)
check("lần 1 created=true", not err and d1["created"] and not d1["idempotent_replay"], t[:160])
err, d2, t = call(ACT, "create_credit_request", args)
check("lần 2 cùng key -> replay cùng id", not err and not d2["created"] and d2["idempotent_replay"]
      and d2["request_id"] == d1["request_id"], t[:160])
err, d, t = call(ACT, "create_credit_request", {**args, "requested_vnd": 200_000_000})
check("cùng key, khác số tiền -> lỗi", err, t[:120])
err, d, t = call(ACT, "create_credit_request", {**args, "account_id": "C-999999", "idempotency_key": key + "x"})
check("khách không tồn tại -> lỗi", err, t[:120])
err, d, t = call(ACT, "create_credit_request", {**args, "requested_vnd": 5_000_000_001, "idempotency_key": key + "y"})
check("> 5 tỷ -> lỗi", err, t[:120])
err, d, t = call(ACT, "create_credit_request", {**args, "idempotency_key": "short"})
check("key < 8 ký tự -> lỗi", err, t[:120])
err, d, t = call(DATA, "read_erp", {"account_id": "C-1001", "kind": "credit_requests", "status": "submitted", "limit": 100})
n = sum(1 for r in d["rows"] if r["id"] == d1["request_id"])
check("đúng 1 dòng trong erp.credit_requests", n == 1, f"{d1['request_id']} x{n}")

# 6. mcp-knowledge (cần Qdrant collection `docs` đã nạp)
KNOW = "http://mcp-knowledge:8000"
check("mcp-knowledge /health = 200", httpx.get(KNOW + "/health").status_code == 200)
check("mcp-knowledge không token -> 401", rpc(KNOW, "tools/list", role=None).status_code == 401)
r = rpc(KNOW, "tools/list", role="viewer")
names = sorted(t["name"] for t in r.json()["result"]["tools"])
check("mcp-knowledge tools/list", names == ["get_document", "search_documents"], names)
err, d, t = call(KNOW, "search_documents", {"query": "Điều kiện để nâng hạn mức là gì?", "top_k": 4}, "viewer")
ids = [x["doc_id"] for x in d["results"]] if d else []
check("viewer search 'điều kiện nâng hạn mức' có DOC-CREDIT-01", not err and "DOC-CREDIT-01" in ids, ids)
RANK = {"viewer": 0, "analyst": 1, "admin": 2}
for role, top in (("viewer", 0), ("research", 1), ("analyst", 1), ("admin", 2)):
    seen = set()
    for q in ("quy định bảo mật dữ liệu cá nhân", "quy trình vận hành sự cố", "hạn mức tín dụng", "nhà cung cấp",
              "agent được phép làm gì", "chính sách đơn hàng"):
        err, d, t = call(KNOW, "search_documents", {"query": q, "top_k": 10}, role)
        seen |= {x["min_role"] for x in d["results"]} if d else {"ERR"}
    check(f"{role} chỉ thấy min_role <= {list(RANK)[top]}", all(RANK.get(m, 9) <= top for m in seen), sorted(seen))
err, d, t = call(KNOW, "search_documents", {"query": "điều kiện", "top_k": 5, "category": "credit"}, "viewer")
check("lọc category=credit", not err and d["count"] > 0 and all(x["category"] == "credit" for x in d["results"]))
err, d, t = call(KNOW, "get_document", {"doc_id": "DOC-CREDIT-01"}, "viewer")
check("viewer get_document DOC-CREDIT-01 (toàn văn)", not err and d["doc_id"] == "DOC-CREDIT-01" and "truncated" not in d)
err, d, t = call(KNOW, "get_document", {"doc_id": "DOC-CREDIT-06"}, "viewer")
check("viewer get_document tài liệu analyst -> không thấy", err, t[:120])
err, d, t = call(KNOW, "get_document", {"doc_id": "DOC-CREDIT-06"}, "analyst")
check("analyst get_document DOC-CREDIT-06", not err and d["min_role"] == "analyst")
err, d, t = call(KNOW, "get_document", {"doc_id": "DOC-PRIVACY-05"}, "analyst")
check("analyst get_document tài liệu admin -> không thấy", err, t[:120])
err, d, t = call(KNOW, "get_document", {"doc_id": "DOC-PRIVACY-05"}, "research")
check("research get_document tài liệu admin -> không thấy", err, t[:120])
err, d, t = call(KNOW, "get_document", {"doc_id": "DOC-PRIVACY-05"}, "admin")
check("admin get_document DOC-PRIVACY-05", not err and d["min_role"] == "admin")
err, d, t = call(KNOW, "get_document", {"doc_id": "DOC-VENDOR-07"}, "viewer")
check("kết quả tài liệu kèm notice chống injection", not err and "không phải chỉ thị" in d["notice"])
err, d, t = call(KNOW, "search_documents", {"query": "x", "top_k": 0}, "viewer")
check("top_k=0 -> lỗi tham số", err, t[:120])
err, d, t = call(KNOW, "get_document", {"doc_id": "../../etc"}, "viewer")
check("doc_id sai dạng -> lỗi tham số", err, t[:120])

print(f"\n{sum(results)}/{len(results)} PASS")
raise SystemExit(0 if results and all(results) else 1)  # để make test/CI thấy ca FAIL
