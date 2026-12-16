#!/usr/bin/env python3
"""Tạo/cập nhật virtual key LiteLLM có ngân sách (one-shot `litellm-init`, idempotent).

Giá trị key do `.env` quyết định (compose ghép `sk-` + LITELLM_*_KEY), nên chạy lại không sinh key mới:
key đã có -> /key/update cho khớp models/ngân sách; chưa có -> /key/generate.
Chỉ dùng thư viện chuẩn. Không bao giờ in giá trị key.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

URL = os.environ.get("LITELLM_URL", "http://litellm:4000").rstrip("/")
MASTER = os.environ["LITELLM_MASTER_KEY"]

# alias, biến môi trường chứa key, models được phép, ngân sách USD
KEYS = [
    ("agent-api", "AGENT_KEY", ["llm"], 1.0),
    ("research-agent", "RESEARCH_KEY", ["llm"], 0.5),
    # pipeline (docs_embed) và mcp-knowledge chỉ gọi embed (chi phí 0)
    ("embedder", "EMBED_KEY", ["embed"], 0.1),
]


def call(method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    req = urllib.request.Request(
        URL + path,
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {MASTER}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.load(resp)
    except urllib.error.HTTPError as exc:
        try:
            return exc.code, json.load(exc)
        except ValueError:
            return exc.code, {}


def wait_ready(timeout: int = 180) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(URL + "/health/readiness", timeout=5) as resp:
                if resp.status == 200 and json.load(resp).get("db") == "connected":
                    return
        except (urllib.error.URLError, ValueError, OSError):
            pass
        time.sleep(3)
    raise SystemExit("[litellm-init] LiteLLM/DB chưa sẵn sàng")


def main() -> int:
    wait_ready()
    for alias, env, models, budget in KEYS:
        key = os.environ[env]
        if not key.startswith("sk-") or len(key) < 27:
            print(f"[litellm-init] {alias}: {env} phải có dạng sk-<>=24 ký tự>", file=sys.stderr)
            return 1
        spec = {"key": key, "key_alias": alias, "models": models, "max_budget": budget,
                "metadata": {"service": alias, "managed_by": "litellm-init"}}
        if alias == "agent-api":
            spec["object_permission"] = {"mcp_servers": ["mcp_data", "mcp_knowledge", "mcp_actions"]}
        status, _ = call("GET", "/key/info?" + urllib.parse.urlencode({"key": key}))
        if status == 200:
            status, _ = call("POST", "/key/update", spec)
            action = "updated"
        else:
            status, _ = call("POST", "/key/generate", spec)
            action = "created"
        if status != 200:
            print(f"[litellm-init] {alias}: lỗi HTTP {status}", file=sys.stderr)
            return 1
        print(f"[litellm-init] {alias}: {action} (models={models}, max_budget={budget} USD)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
