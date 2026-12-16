"""Read live checkpoints CP1–CP6 without creating ERP requests or using the chat model."""

import time
from urllib.error import HTTPError, URLError

from cp5_smoke import ENV, login, request, tool, wait_for_agent
from cp6_smoke import LANGFUSE, PROMETHEUS, read_json

PIPELINE = "http://127.0.0.1:28116"
QDRANT = "http://127.0.0.1:28107"
CONNECT = "http://127.0.0.1:28115"
LITELLM = "http://127.0.0.1:28108"


def wait_for_data(timeout=660) -> tuple[int, int]:
    """Allow time for Airflow to publish the first scheduled Gold and document runs."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            gold = read_json(f"{PIPELINE}/publication", {"Authorization": f"Bearer {ENV['PIPELINE_TOKEN']}"})
            index = read_json(f"{QDRANT}/collections/docs", {"api-key": ENV["QDRANT_API_KEY"]})["result"]
            points = index.get("points_count") or 0
            if gold.get("gold_version") is not None and points >= 40:
                return gold["gold_version"], points
        except HTTPError as error:
            if error.code not in (404, 502, 503):
                raise RuntimeError(f"Data readiness returned HTTP {error.code}") from None
        except (URLError, OSError):
            pass
        time.sleep(5)
    raise RuntimeError(f"Airflow had not published Gold and at least 40 documents after {timeout}s")


def main() -> None:
    wait_for_agent()
    version, points = wait_for_data()
    result = request("/v1/embeddings", {"model": "embed", "input": "kiểm tra embedding"},
                     token=f"sk-{ENV['LITELLM_EMBED_KEY']}", base=LITELLM)
    assert len(result["data"][0]["embedding"]) == 384
    print("PASS CP1 LiteLLM embed produced 384 dimensions and Qdrant accepted the API key")

    names = read_json(f"{CONNECT}/connectors")
    assert names, "Debezium has no registered connectors"
    for name in names:
        status = read_json(f"{CONNECT}/connectors/{name}/status")
        assert status["connector"]["state"] == "RUNNING"
        assert status["tasks"] and all(task["state"] == "RUNNING" for task in status["tasks"])
    print("PASS CP2 Debezium connector and tasks are running")
    print(f"PASS CP3 Gold version {version} published and {points} documents indexed")

    viewer = login("viewer")
    assert tool(viewer, "read_crm", limit=1)["rows"]
    request("/tools/call", {"tool": "read_erp"}, token=viewer, expected=403)
    assert request("/.well-known/agent-card.json", base="http://127.0.0.1:28111")["name"] == "research-agent"
    print("PASS CP4 MCP CRM, ERP authorization and public A2A card")

    probe = request("/sandbox/probe", token=viewer)
    assert probe["runtime"] in {"runsc", "runc"}
    executed = tool(viewer, "run_python", code="print(2 + 3)")
    assert executed["exit_code"] == 0 and executed["stdout"].strip() == "5"
    print(f"PASS CP5 JWT login and sandbox on {probe['runtime']}")

    assert read_json(f"{LANGFUSE}/api/public/health")["status"] == "OK"
    targets = read_json(f"{PROMETHEUS}/api/v1/targets?state=active")["data"]["activeTargets"]
    assert len(targets) == 10 and all(target["health"] == "up" for target in targets)
    print("PASS CP6 Langfuse API and all 10 Prometheus targets")


if __name__ == "__main__":
    main()
