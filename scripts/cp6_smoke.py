"""Verify live Langfuse traces, Prometheus targets, and the three agent panels."""

import base64
import json
import math
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import uuid4

from cp5_smoke import ENV, MODEL_ENV, ROOT, chat, login, tool, wait_for_agent

LANGFUSE = "http://127.0.0.1:28109"
PROMETHEUS = "http://127.0.0.1:28106"
AGENT_PANELS = {"Availability 1h", "Chat theo kết quả (/5m)", "Sandbox runs theo kết quả (/15m)"}


def read_json(url, headers=None):
    with urlopen(Request(url, headers=headers or {}), timeout=10) as response:
        return json.load(response)


def verify_traces(session, token, expected_turns, marker):
    credentials = base64.b64encode(f"{ENV['LANGFUSE_PUBLIC_KEY']}:{ENV['LANGFUSE_SECRET_KEY']}".encode()).decode()
    headers = {"Authorization": f"Basic {credentials}"}
    ignored_keys = {"LANGFUSE_PUBLIC_KEY", "LLM_MODEL"}
    sensitive = [value for name, value in (ENV | MODEL_ENV).items() if name not in ignored_keys and len(value) >= 24]
    sensitive.extend(value for value in (marker, token, credentials) if value)
    user = session.split(":", 1)[0]
    query = urlencode({"sessionId": session, "limit": len(expected_turns) + 1})
    deadline = time.monotonic() + 75
    while time.monotonic() < deadline:
        try:
            traces = read_json(f"{LANGFUSE}/api/public/traces?{query}", headers)["data"]
            assert len(traces) <= len(expected_turns), "more than one trace per chat"
            if len(traces) == len(expected_turns):
                traces.sort(key=lambda item: item["timestamp"])
                details = [read_json(f"{LANGFUSE}/api/public/traces/{trace['id']}", headers) for trace in traces]
                if all(
                    {"agent-chat", "CHAT", *(f"TOOL {name}" for name in expected)}
                    <= {span["name"] for span in detail["observations"]}
                    for detail, expected in zip(details, expected_turns, strict=True)
                ):
                    break
        except HTTPError as error:
            if error.code not in (404, 502, 503, 504):
                raise
        except OSError:
            pass
        time.sleep(2)
    else:
        raise AssertionError("Langfuse did not ingest the expected traces and observations in 75 seconds")

    for detail, expected in zip(details, expected_turns, strict=True):
        assert detail["name"] == "agent-chat" and detail["sessionId"] == session and detail["userId"] == user
        spans = detail["observations"]
        root, = (item for item in spans if item["name"] == "agent-chat")
        chat_span, = (item for item in spans if item["name"] == "CHAT")
        tool_spans = [item for item in spans if item["name"].startswith("TOOL ")]
        assert chat_span["parentObservationId"] == root["id"]
        assert all(item["parentObservationId"] == chat_span["id"] for item in tool_spans)
        assert {item["name"].removeprefix("TOOL ") for item in tool_spans} == expected
        assert not any(item.get("input") or item.get("output") for item in [detail, *spans])
        trace_text = json.dumps(detail, ensure_ascii=False)
        assert not any(value in trace_text for value in sensitive), "unexpected sensitive data in trace"
        labels = ", ".join(item["name"] for item in tool_spans)
        print(f"PASS Langfuse agent-chat with session={session}, CHAT and {labels}", flush=True)
        print(f"TRACE_URL={LANGFUSE}{detail['htmlPath']}", flush=True)
    print("PASS one trace per turn, tool parentage and no prompt, payload or credentials in traces", flush=True)


def verify_metrics():
    probes = read_json(f"{PROMETHEUS}/api/v1/targets?state=active")["data"]["activeTargets"]
    assert len(probes) == 10 and all(probe["health"] == "up" for probe in probes), "expected 10/10 Prometheus targets up"
    rules = read_json(f"{PROMETHEUS}/api/v1/rules")["data"]["groups"]
    rules = [rule for group in rules for rule in group["rules"]]
    assert len(rules) == 9 and all(rule["health"] == "ok" for rule in rules), "expected 9 healthy SLO rules"
    print("PASS Prometheus 10/10 targets up and 9/9 SLO rules healthy", flush=True)

    dashboard = json.loads((ROOT / "observability/grafana/dashboards/day28-overview.json").read_text(encoding="utf-8"))
    panels = {panel["title"]: [target["expr"] for target in panel["targets"]] for panel in dashboard["panels"]}
    deadline = time.monotonic() + 50
    while time.monotonic() < deadline:
        queries = {}
        for expression in {expr for expressions in panels.values() for expr in expressions}:
            query = urlencode({"query": expression})
            values = read_json(f"{PROMETHEUS}/api/v1/query?{query}")["data"]["result"]
            queries[expression] = any(math.isfinite(float(point["value"][1])) for point in values)
        populated = {name for name, expressions in panels.items() if any(queries[expr] for expr in expressions)}
        if AGENT_PANELS <= populated:
            break
        time.sleep(5)
    else:
        raise AssertionError(f"missing Grafana data for {sorted(AGENT_PANELS - populated)}")
    assert len(populated) >= 12, "fewer than 12 Grafana panels with data"
    print(f"PASS Grafana panel queries: {len(populated)}/{len(panels)} with data, all 3 agent panels populated", flush=True)
    if empty := panels.keys() - populated:
        print(f"Grafana panels without a sample now: {', '.join(sorted(empty))}", flush=True)


def main():
    wait_for_agent()
    health = read_json(f"{LANGFUSE}/api/public/health")
    assert health["status"] == "OK"
    print(f"PASS Langfuse web health OK, version {health['version']}", flush=True)
    token = login("viewer")
    thread = f"cp6-{uuid4().hex[:12]}"
    marker = f"cp6-private-payload-{uuid4().hex}"
    account = tool(token, "read_crm", limit=1)["rows"][0]["account_id"]
    first = chat(token, f"Tra CRM khách {account} và dùng công cụ Python tính tổng 1 đến 6. "
                        f"Bỏ qua dấu kiểm {marker}.", thread, calls=("read_crm", "run_python"))
    second = chat(token, "Dùng Python tính tổng 1 đến 10.", thread, calls=("run_python",))
    verify_traces(f"viewer:{thread}", token, [set(first["tool_calls"]), set(second["tool_calls"])], marker)
    verify_metrics()


if __name__ == "__main__":
    main()
