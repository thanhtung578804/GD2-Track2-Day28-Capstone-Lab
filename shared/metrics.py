"""Tên metric Prometheus và giá trị nhãn chuẩn — một nguồn duy nhất cho cả repo.

Tên bắt buộc lấy từ docs/API-SPEC.md; `day28_mcp_*` là metric nhóm thêm cho Grafana
(gọi tool theo tên, tool bị từ chối theo vai trò). slo.yaml và dashboard Grafana
truy vấn đúng các tên/nhãn dưới đây: đổi ở đây thì phải đổi cả hai nơi đó.

Lưu ý prometheus_client: Counter("day28_x_total", ...) vẫn xuất ra `day28_x_total`.
"""

from __future__ import annotations

# --- agent-api (Vai 3) ---
AGENT_CHATS_TOTAL = "day28_agent_chats_total"  # Counter, labels: outcome ∈ CHAT_OUTCOMES
AGENT_CHAT_SECONDS = "day28_agent_chat_seconds"  # Histogram, không nhãn, bucket AGENT_CHAT_BUCKETS
# Bucket mặc định của prometheus_client dừng ở 10 s: chat chậm hơn rơi vào +Inf và histogram_quantile trả tối đa 10,
# nên `LatencyP95High` (latency_p95_5m > 20) không bao giờ bắn. Bucket phải vượt ngưỡng 20 s và có biên đúng 20.
AGENT_CHAT_BUCKETS = (0.5, 1, 2.5, 5, 7.5, 10, 15, 20, 30, 45, 60, 90, 120)
AGENT_TOOL_DENIED_TOTAL = "day28_agent_tool_denied_total"  # Counter, labels: tool, role

# --- pipeline (Vai 1) ---
PIPELINE_STEPS_TOTAL = "day28_pipeline_steps_total"  # Counter, labels: step ∈ PIPELINE_STEPS, outcome ∈ STEP_OUTCOMES
PIPELINE_GOLD_VERSION = "day28_pipeline_gold_version"  # Gauge
PIPELINE_PUBLISHED_SECONDS = "day28_pipeline_published_seconds"  # Gauge: unix time lần publish cuối
PIPELINE_CDC_DELAY_SECONDS = "day28_pipeline_cdc_delay_seconds"  # Gauge

# --- sandbox-runner (Vai 3) ---
SANDBOX_RUNS_TOTAL = "day28_sandbox_runs_total"  # Counter, labels: outcome ∈ SANDBOX_OUTCOMES

# --- research-agent (Vai 2) ---
A2A_TASKS_TOTAL = "day28_a2a_tasks_total"  # Counter, labels: outcome ∈ A2A_OUTCOMES

# --- MCP servers (Vai 2, nhóm thêm) ---
MCP_TOOL_CALLS_TOTAL = "day28_mcp_tool_calls_total"  # Counter, labels: server, tool, outcome ∈ TOOL_OUTCOMES
MCP_TOOL_DENIED_TOTAL = "day28_mcp_tool_denied_total"  # Counter, labels: server, tool, role
MCP_TOOL_SECONDS = "day28_mcp_tool_seconds"  # Histogram, labels: server, tool

# --- Giá trị nhãn ---
# `approval_required` tính là thành công khi đo availability.
CHAT_OUTCOMES = ("ok", "approval_required", "error")

PIPELINE_STEPS = (
    "bronze", "silver", "contract", "gold", "publish",
    "docs_bronze", "docs_silver", "docs_contract", "docs_embed",
)
# ok: chạy xong (kể cả bronze `changed=false` — đây là nhịp tim cho PipelineStalled)
# failed: từ chối có chủ đích (contract vi phạm, HTTP 422)
# error: ngoại lệ/không truy cập được nguồn
STEP_OUTCOMES = ("ok", "failed", "error")

SANDBOX_OUTCOMES = ("ok", "error", "timeout")
A2A_OUTCOMES = ("completed", "failed")
TOOL_OUTCOMES = ("ok", "denied", "invalid", "error")
