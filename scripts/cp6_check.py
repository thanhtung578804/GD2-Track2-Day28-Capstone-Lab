"""Kiểm CP6 (Vai 2): target Prometheus, rule SLO, và từng panel Grafana bằng chính truy vấn của panel.

Chạy từ host sau `make up` và khi đã có lưu lượng chat (vd. sau scripts/cp5_smoke.py):
    python -X utf8 -B scripts/cp6_check.py
Đạt khi: mọi target UP, mọi rule health=ok, >= 12 panel có dữ liệu (RUBRIC). Thoát 1 nếu không đạt.
Panel "Alert đang bắn" trống là đúng khi hệ thống khỏe.
"""
import json
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen

PROM = "http://127.0.0.1:28106"
ROOT = Path(__file__).resolve().parent.parent
DASH = json.loads((ROOT / "observability/grafana/dashboards/day28-overview.json").read_text(encoding="utf-8"))
SUBST = {"$__rate_interval": "1m", "$__interval": "1m", "${__range}": "1h", "$__range": "1h"}
MIN_PANELS = 12


def get(path, **params):
    with urlopen(PROM + path + ("?" + urlencode(params) if params else ""), timeout=20) as r:
        return json.loads(r.read())["data"]


def fmt(res):
    out = []
    for s in res[:4]:
        lab = ",".join(f"{k}={v}" for k, v in s["metric"].items() if k not in ("__name__", "instance", "job"))
        out.append(f"{lab or s['metric'].get('job', '')}:{float(s['value'][1]):.4g}")
    return " ".join(out) + (f" (+{len(res) - 4})" if len(res) > 4 else "")


targets = get("/api/v1/targets", state="active")["activeTargets"]
down = sorted(t["labels"]["job"] for t in targets if t["health"] != "up")
print(f"Target UP {len(targets) - len(down)}/{len(targets)}" + (f"  DOWN: {down}" if down else ""))

rules = [r for g in get("/api/v1/rules")["groups"] for r in g["rules"]]
bad_rules = [r["name"] for r in rules if r["health"] != "ok"]
for r in rules:
    extra = f" state={r['state']}" if r["type"] == "alerting" else ""
    print(f"  {r['type'][:5]:5} {r['name']:18} health={r['health']}{extra}")
for name in ("availability_1h", "chats_1h", "latency_p95_5m", "chats_5m"):
    print(f"  {name:18} = {fmt(get('/api/v1/query', query=name)['result']) or '(rỗng)'}")

panels = [p for p in DASH["panels"] if p.get("type") != "row"]
have = 0
for p in panels:
    res = []
    for t in p.get("targets", []):
        expr = t.get("expr", "")
        for k, v in SUBST.items():
            expr = expr.replace(k, v)
        res += get("/api/v1/query", query=expr)["result"] if expr else []
    have += bool(res)
    print(f"  {'CÓ   ' if res else 'TRỐNG'} {p['title'][:44]:44} {fmt(res)[:90]}")
print(f"\nPanel có dữ liệu {have}/{len(panels)}; target DOWN {len(down)}; rule lỗi {len(bad_rules)}")
ok = targets and not down and not bad_rules and have >= MIN_PANELS
print("ĐẠT" if ok else "KHÔNG ĐẠT")
raise SystemExit(0 if ok else 1)
