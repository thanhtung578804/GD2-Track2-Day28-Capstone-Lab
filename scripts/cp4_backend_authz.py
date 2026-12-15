"""Kiểm CP4 x CP5: ma trận quyền ở backend agent-api (POST /tools/call). Không in bí mật.

Chạy từ host sau `make up` (đọc VIEWER_PASSWORD/ANALYST_PASSWORD từ .env):
    python -X utf8 -B scripts/cp4_backend_authz.py
Chỉ gọi công cụ đọc; create_credit_request với viewer bị chặn trước khi ghi. Thoát 1 nếu có ca FAIL.
"""
import json
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent.parent
ENV = dict(l.split("=", 1) for l in (ROOT / ".env").read_text(encoding="utf-8").splitlines()
           if "=" in l and not l.lstrip().startswith("#"))
BASE = "http://127.0.0.1:28101"
results = []


def post(path, body, token=None):
    h = {"Content-Type": "application/json"}
    if token:
        h["Authorization"] = "Bearer " + token
    try:
        with urlopen(Request(BASE + path, json.dumps(body).encode(), h), timeout=60) as r:
            return r.status, json.loads(r.read())
    except HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")[:160]


def login(role):
    return post("/auth/login", {"username": role, "password": ENV[f"{role.upper()}_PASSWORD"].strip()})[1]["access_token"]


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(("PASS " if ok else "FAIL ") + name + (f"  -> {detail}" if detail != "" else ""))


viewer, analyst = login("viewer"), login("analyst")
cases = [
    ("viewer", viewer, "read_erp", {"account_id": "C-1001", "kind": "orders"}, 403),
    ("viewer", viewer, "read_crm", {"account_id": "C-1001"}, 200),
    ("viewer", viewer, "search_documents", {"query": "trần hạn mức"}, 200),
    ("viewer", viewer, "create_credit_request", {"account_id": "C-1001", "requested_vnd": 1,
                                                  "reason": "x", "idempotency_key": "cp4-authz-check"}, 403),
    ("analyst", analyst, "read_erp", {"account_id": "C-1001", "kind": "orders", "limit": 2}, 200),
    ("analyst", analyst, "query_gold", {"view": "account_facts", "account_id": "C-1002"}, 200),
    ("analyst", analyst, "tool_khong_ton_tai", {}, 404),
]
for role, tok, tool, args, want in cases:
    status, _ = post("/tools/call", {"tool": tool, "args": args}, tok)
    check(f"{role:7} /tools/call {tool} -> {want}", status == want, status)
status, _ = post("/tools/call", {"tool": "read_crm", "args": {}})
check("không token /tools/call -> 401", status == 401, status)

print(f"\n{sum(results)}/{len(results)} PASS")
raise SystemExit(0 if results and all(results) else 1)
