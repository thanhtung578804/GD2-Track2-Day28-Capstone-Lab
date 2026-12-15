# Quyết định kiến trúc & Quy ước chung (CP0)

Tài liệu này chốt các hợp đồng dùng chung giữa 3 thành viên trước khi tách nhánh ở **CP0** để tránh xung đột khi tích hợp từ CP1 đến CP7.

## 1. Hạ tầng Docker Compose

- **Tên project cố định**: `vin-day28`
- **5 mạng (networks)**:
  - `core-net` (`bridge`): giao tiếp giữa Postgres, Kafka, MinIO, Qdrant, Pipeline, LiteLLM, MCP.
  - `agents-net` (`bridge`): giao tiếp giữa `agent-api`, `litellm`, 3 MCP server, `research-agent`.
  - `obs-net` (`bridge`): Prometheus, Grafana, Langfuse, ClickHouse, Redis và `/metrics` của các service.
  - `sandbox-net` (`bridge`, **`internal: true`**): `agent-api` gọi `sandbox-runner`, Prometheus đọc metrics. Container chạy code Python dùng `network_mode: none`.
  - `models` (`bridge`, **`internal: true`**): chỉ dành cho `vllm-embedding` và `litellm` (không có Internet, đọc `./models` chỉ đọc).
- **Cổng host (`127.0.0.1` bắt buộc)**: chỉ publish các cổng trong dải `28101–28116` theo [docs/SERVICES.md](SERVICES.md):
  - `28101`: `agent-api`
  - `28102`: `airflow-webserver`
  - `28103` / `28104`: `minio` API / Console
  - `28105`: `grafana`
  - `28106`: `prometheus`
  - `28107`: `qdrant`
  - `28108`: `litellm`
  - `28109`: `langfuse-web`
  - `28111`: `research-agent` (A2A)
  - `28112` / `28113` / `28114`: `mcp-data` / `mcp-knowledge` / `mcp-actions`
  - `28115`: `connect` (Debezium)
  - `28116`: `pipeline`

## 2. Cấu trúc file Compose & Profiles

`Makefile` ghép `docker-compose.yml` cùng 5 file con qua cờ `-f` để đảm bảo chạy đồng nhất trên Windows, macOS và Linux:

| File | Vai phụ trách | Services | Profiles |
|---|---|---|---|
| `docker-compose.yml` | Vai 3 | Project `vin-day28`, khai báo 5 networks | — |
| `compose/core.yml` | Vai 1 & Vai 2 | `postgres`, `minio`, `qdrant`, `vllm-embedding`, `litellm` | `core` |
| `compose/data.yml` | Vai 1 | `kafka`, `connect`, `register-cdc`, `airflow-webserver`, `airflow-scheduler`, `pipeline` | `data` |
| `compose/tools.yml` | Vai 2 | `mcp-data`, `mcp-knowledge`, `mcp-actions`, `research-agent` | `agents` |
| `compose/agent.yml` | Vai 3 | `agent-api`, `sandbox-runner` | `agents` |
| `compose/observability.yml` | Vai 2 & Vai 3 | `prometheus`, `grafana`, `clickhouse`, `redis`, `langfuse-web`, `langfuse-worker` | `observability` |

## 3. Quyền sở hữu thư mục theo vai

- **Vai 1 (Data & Lakehouse)**: `db/`, `data_gen/`, `docs_corpus/`, `pipeline/`, `airflow/`, `contracts/`, `compose/data.yml` (và phần DB/MinIO/Qdrant trong `compose/core.yml`).
- **Vai 2 (Gateway, MCP, A2A & Metrics)**: `shared/`, `litellm/`, `mcp/`, `research-agent/`, `observability/prometheus/`, `observability/grafana/`, `compose/tools.yml` (và `vllm-embedding`/`litellm` trong `compose/core.yml`).
- **Vai 3 (Platform, Agent, Sandbox, Tracing & QA)**: `docker-compose.yml`, `Makefile`, `scripts/`, `agent_api/`, `sandbox_runner/`, `observability/langfuse/`, `tests/`, `compose/agent.yml`.

## 4. Định nghĩa nghiệp vụ dùng chung

- **Định nghĩa `confirmed_total_vnd` (mặc định của nhóm)**:
  $$\text{confirmed\_total\_vnd} = \sum \text{amount\_vnd} \quad \text{với } \text{status} \in \{\text{'confirmed'}, \text{'paid'}\}$$
  Định nghĩa này phải được áp dụng nhất quán ở cả:
  1. `gold/account_facts` (DuckDB trong `pipeline`),
  2. `serving.account_features` (Postgres),
  3. Câu trả lời của `agent-api` và `mcp-data`.

## 5. Chính sách Sandbox & Embedding

- **Sandbox runtime (`sandbox-runner`)**:
  - Tự động phát hiện runtime `runsc` (gVisor) nếu chạy trên Linux có hỗ trợ.
  - Trên Windows/macOS (Docker Desktop không hỗ trợ `runsc`), fallback sang `runc` cứng hóa đầy đủ: `network_mode=none`, `read_only=True`, `cap_drop=["ALL"]`, `security_opt=["no-new-privileges"]`, `user=65534`, `pids_limit`, `mem_limit=memswap_limit`, giới hạn CPU, `tmpfs /tmp` với `noexec,nosuid`, timeout ~10s, luôn xóa container sau khi chạy. Ghi rõ lựa chọn này vào `submission/REPORT.md`.
- **Embedding serving (`vllm-embedding`)**:
  - Mặc định dùng `vllm/vllm-openai-cpu:v0.35.0` (`--runner pooling --served-model-name embed --max-model-len 512`), mô hình đa ngôn ngữ 384 chiều mount chỉ đọc từ `./models`, mạng nội bộ `models`.
  - Nếu máy Apple Silicon / arm64 không giả lập được `vllm`, được phép thay bằng máy chủ embedding chuẩn OpenAI `/v1/embeddings` (ví dụ Text Embeddings Inference), giữ nguyên alias `embed` và số chiều 384, rồi ghi rõ vào `submission/REPORT.md`.

## 6. Chính sách Bí mật & LLM API Key

- **`.env`**: tự sinh bởi `scripts/init_env.py` từ [.env.example](../.env.example) với secret ngẫu nhiên >= 24 ký tự (32 hex chars), quyền `600` trên POSIX, nằm trong `.gitignore` (tuyệt đối không commit).
- **`.llm.env`**: mỗi máy/nhóm tự tạo thủ công từ [.llm.env.example](../.llm.env.example), chứa `LLM_API_KEY` và `LLM_MODEL` của nhà cung cấp nhóm chọn (OpenRouter/OpenAI/Anthropic...), **bật giới hạn chi tiêu** (~5 USD), quyền `600` trên POSIX, nằm trong `.gitignore`.
- **Mô hình nhóm chọn (CP0, 2026-12-15)**: OpenAI `LLM_MODEL=openai/gpt-4o-mini` (tool calling, tiếng Việt, context 128k). Đã kiểm qua LiteLLM alias `llm`: chat và tool calling OK (xem `evidence/cp1-core.txt` mục 2.3).
- Mọi service không đọc `.llm.env` trực tiếp; **chỉ `litellm`** đọc `LLM_API_KEY` và `LLM_MODEL` để giảng viên có thể thay key/model của mình khi chấm.

## 7. Quy ước cổng nội bộ & quan sát (Vai 2 đề xuất, CP1/CP6)

- **Cổng trong container**: mọi service tự build (`agent-api`, `pipeline`, `sandbox-runner`, 3 MCP server, `research-agent`) nghe **`8000`**; compose map ra host `127.0.0.1:281xx:8000`. LiteLLM nghe `4000`, Qdrant `6333`.
- **`/metrics` và `/health` không cần token** (chỉ trong mạng compose + `127.0.0.1`), để Prometheus scrape được. Riêng Qdrant bật API key: Prometheus gửi `Authorization: Bearer <QDRANT_API_KEY>`.
- **Mạng của Prometheus**: `obs-net`, `core-net`, `agents-net`, `sandbox-net`. Service nào có `/metrics` thì nằm trên ít nhất một trong các mạng này.
- **Khởi tạo nhãn counter**: service nên gọi `.labels(...).inc(0)` cho các tổ hợp nhãn chính lúc khởi động, để panel Grafana có series ngay (không "No data").
- Tên metric và giá trị nhãn: [shared/metrics.py](../shared/metrics.py). SLO: [observability/prometheus/slo.yaml](../observability/prometheus/slo.yaml) (có unit test promtool).
