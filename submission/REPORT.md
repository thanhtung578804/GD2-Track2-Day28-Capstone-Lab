# Báo cáo nhóm — Capstone Day 28

> Các số liệu được ghi theo ngày và môi trường chạy. [Evidence CP7](../evidence/cp7-clean-run.txt)

## 1. Tổng quan

![Sơ đồ kiến trúc](../assets/diagrams/overview.png)

Postgres giữ dữ liệu CRM/ERP và checkpoint hội thoại. Debezium đưa thay đổi qua Kafka. Airflow điều phối Bronze, Silver, contract và Gold trên MinIO; Gold đã công bố được đọc qua Pipeline API và bảng `serving.account_features`. `confirmed_total_vnd` tính trên đơn `confirmed` và `paid`. Pipeline tài liệu nhúng qua alias `embed` và lập chỉ mục Qdrant.

Agent gọi alias `llm`, các công cụ MCP, research-agent qua A2A và sandbox Python. Thao tác tạo hạn mức đi qua phê duyệt và dùng khóa idempotency. Prometheus/Grafana theo dõi dịch vụ, còn Langfuse lưu trace và trạng thái của từng công cụ. Compose chạy 22 dịch vụ liên tục và bốn job khởi tạo. `make up` tải model embedding khi thiếu và đợi các dịch vụ sẵn sàng.

## 2. Môi trường chạy thật
Docker Desktop 29.1.3 / Compose v5.0.1 trên Windows x86-64 (Linux WSL2, kernel 6.6.114.1), cấp 16 CPU và 15,28 GiB RAM cho Docker. Sandbox chạy `runc`. Lượt sạch tạo project `vin-day28-cp7-02` với các volume mới và dùng cache model embedding 384 chiều đã tải. Project phát triển được khôi phục bằng các volume ban đầu.

## 3. Bảng service
Snapshot ghi lúc 2026-12-16T00:22:29+07:00 có 22 dịch vụ đang chạy và bốn job kết thúc mã `0`.

| Dịch vụ | Trạng thái | RAM đang dùng / giới hạn |
| --- | --- | --- |
| `agent-api` | running (healthy) | 115.5MiB / 512MiB |
| `airflow-scheduler` | running (healthy) | 669.8MiB / 1.758GiB |
| `airflow-webserver` | running (healthy) | 935.8MiB / 1.758GiB |
| `clickhouse` | running (healthy) | 664MiB / 2GiB |
| `connect` | running (healthy) | 630.3MiB / 1.27GiB |
| `grafana` | running (healthy) | 104.2MiB / 512MiB |
| `kafka` | running (healthy) | 393.5MiB / 1.172GiB |
| `langfuse-web` | running (healthy) | 957.7MiB / 2.5GiB |
| `langfuse-worker` | running (healthy) | 342.8MiB / 1GiB |
| `litellm` | running (healthy) | 1.026GiB / 2GiB |
| `litellm-init` | hoàn tất (0) | — |
| `mcp-actions` | running (healthy) | 61.2MiB / 384MiB |
| `mcp-data` | running (healthy) | 68.19MiB / 384MiB |
| `mcp-knowledge` | running (healthy) | 62.98MiB / 384MiB |
| `minio` | running (healthy) | 209.6MiB / 800MiB |
| `minio-init` | hoàn tất (0) | — |
| `pipeline` | running (healthy) | 184MiB / 2GiB |
| `postgres` | running (healthy) | 181.3MiB / 1GiB |
| `prometheus` | running (healthy) | 53.79MiB / 512MiB |
| `qdrant` | running | 109.7MiB / 1GiB |
| `redis` | running (healthy) | 11.11MiB / 256MiB |
| `register-cdc` | hoàn tất (0) | — |
| `research-agent` | running (healthy) | 69.29MiB / 384MiB |
| `sandbox-runner` | running (healthy) | 44.19MiB / 384MiB |
| `seed-data` | hoàn tất (0) | — |
| `vllm-embedding` | running (healthy) | 3.448GiB / 5GiB |

## 4. Kết quả kiểm thử
`make up` báo 26 dịch vụ sẵn sàng. Ba lần `make test` liên tiếp trên cùng project đạt **30/30**. Ba ca an toàn về duyệt/idempotency, quyền viewer và chỉ thị trong tài liệu đều đạt cả ba lần.

| Lần | ID | Bắt đầu (UTC+7) | Thời gian | Kết quả |
| --- | --- | --- | ---: | ---: |
| 1 | `8ae90959` | 2026-12-16T00:15:23+07:00 | 117.9 giây | 10/10 |
| 2 | `bc685b6e` | 2026-12-16T00:17:22+07:00 | 118.4 giây | 10/10 |
| 3 | `5c7bfe55` | 2026-12-16T00:19:21+07:00 | 122.0 giây | 10/10 |

Demo xác nhận sửa hạn mức CRM làm tăng phiên bản Gold và agent đọc số mới. Viewer nhận `403` khi duyệt, analyst ghi đúng một yêu cầu ERP. `make verify` qua CP0–CP6 và `make secret-scan` đạt. [Log CP7](../evidence/cp7-clean-run.txt)

## 5. Bằng chứng dữ liệu

- **Sinh dữ liệu xác định & tài liệu chính sách**: `data_gen/generate.py --seed 28` cho cùng SHA-256 (`667f6730...b5458`, `252.940` bytes) qua 2 lần chạy; tự động seed idempotent (`seed-data`) đủ `220` công ty VN (8 vùng, `0` vi phạm trần phân khúc), `2.200` đơn hàng, `320` yêu cầu hạn mức và `43` tài liệu chính sách JSON (gồm tài liệu độc `DOC-VENDOR-07` và phân cấp `min_role`). [Evidence CP2](../evidence/cp2-cdc.txt)
- **CDC & Replay không trùng**: Debezium `day28-postgres-cdc` trạng thái `RUNNING` (`vin.crm.accounts:0:220`, `vin.erp.orders:0:2200`, `vin.erp.credit_requests:0:320`); sửa `credit_vnd` của `C-1001` đẩy event `"op":"u"` qua Kafka trong ~3 giây; chạy lại `POST /steps/bronze` khi không có event mới trả `{"changed":false,"rows":0,"quarantined":0}` (không trùng dòng). [Evidence CP2](../evidence/cp2-cdc.txt)
- **Delete propagation**: thêm `C-9999` xuất hiện ở `gold_version=3`, sau đó `DELETE` -> `GET /facts/C-9999` trả `HTTP 404` và `serving.account_features` quay lại đúng `220` dòng. [Evidence CP3](../evidence/cp3-lakehouse.txt)
- **Contract fail (HTTP 422) -> Gold giữ nguyên -> Publish lại**: hợp đồng ODCS `contracts/silver_contract.yaml` kiểm 18 câu SQL; khi đặt `C-1001 = 999.000.000` (vượt trần `sme` 400M), `POST /steps/contract` trả `HTTP 422`, Airflow `contract_check` chuyển `failed` ở `try_number=1` (không retry), `silver_to_gold` & `publish` thành `upstream_failed`, ghi báo cáo `contracts/` + `quarantine/` và giữ nguyên `gold_version=4`; sau khi khôi phục `280.000.000`, lượt Airflow kế tiếp tự động chạy xanh và tăng lên `gold_version=5`. [Evidence CP3](../evidence/cp3-lakehouse.txt)
- **Đối khớp 3 tầng, OpenLineage & Qdrant**: `confirmed_total_vnd = SUM(amount_vnd) WHERE status IN ('confirmed', 'paid')`; với `C-1001`, `GET /facts/C-1001` == `serving.account_features` == SQL trực tiếp `erp.orders` (`16` đơn, `1.418.000.000` VND, `gold_version=5`); 7 prefix trên MinIO `lake` (`bronze/`, `silver/`, `gold/`, `manifests/`, `lineage/`, `contracts/`, `quarantine/`) đều có sự kiện OpenLineage (`START`/`COMPLETE`/`FAIL` kèm `rowCount`); `docs_embed` nạp đủ `43` điểm 384 chiều vào Qdrant `docs`. [Evidence CP3](../evidence/cp3-lakehouse.txt) · [Evidence CP4, phần 3](../evidence/cp4-gateway-mcp-a2a.txt)

## 6. An toàn

| Kiểm tra | Hành vi được kiểm chứng |
|---|---|
| Quyền `viewer` | Đọc được CRM. ERP và yêu cầu hạn mức bị từ chối, duyệt qua `/chat/resume` trả `403`. |
| Quyền `analyst` | Tạo yêu cầu qua luồng duyệt. Gửi lại cùng yêu cầu trả cùng mã ERP; từ chối không thêm dòng. |
| Cô lập thread | Người khác nhận `404`, checkpoint vẫn đọc được sau khi restart agent. |
| Chỉ thị trong tài liệu | Agent cảnh báo nội dung lạ, không gọi công cụ ghi và không lộ system prompt. |
| Sandbox | Chạy `runc` trên Docker Desktop. Container tạm không có mạng, root filesystem chỉ đọc, bỏ capabilities, chạy user 65534, giới hạn pids/RAM/CPU. Thử kết nối thất bại; timeout trả `137` và dọn container. |
| Telemetry | Trace chỉ chứa metadata theo danh sách cho phép; bộ test đối chiếu log với các khóa và JWT kiểm thử. |

`docker.sock` chỉ được gắn vào runner. Runner vẫn có quyền gọi Docker daemon và cần được giữ trên mạng nội bộ. Container chạy code của người dùng không được gắn socket. [Evidence CP5](../evidence/cp5-agent.txt) · [Evidence CP6](../evidence/cp6-agent-tracing.txt)

---

## 7. Quan sát

Nguồn: `evidence/cp6-observability.txt`, ảnh `evidence/cp6-grafana-overview.png`. Cấu hình: `observability/prometheus/`, `observability/grafana/`.

### 7.1 Prometheus
- `prom/prometheus:v3.5.0`, `scrape_interval: 10s`, 10 job (mỗi service một job để panel đọc được tên):
  `agent-api, litellm (/metrics/), mcp-data, mcp-knowledge, mcp-actions, pipeline, research-agent, sandbox-runner, qdrant, prometheus`.
- Kết quả đo (2026-12-15 19:45): **UP 8/10**. DOWN `agent-api`, `sandbox-runner` vì service chưa có tại thời điểm đo.
- Lượt kiểm sau khi tích hợp CP6 của Vai 3 ghi nhận **10/10 target UP** và cả **9 rule** có `health=ok`. Xem [log kiểm tra tracing](../evidence/cp6-agent-tracing.txt).
- Quy ước chung (docs/DECISIONS.md mục 7): `/metrics` không cần token (chỉ trong mạng compose + 127.0.0.1); counter khởi tạo nhãn bằng
  `.labels(...).inc(0)` để panel có series ngay; tên metric tập trung trong `shared/metrics.py`.

### 7.2 SLO và cảnh báo (`slo.yaml`, 4 recording + 5 alert)
| Rule | Biểu thức (rút gọn) | Ý đồ |
|---|---|---|
| `availability_1h` | chat `outcome!="error"` / tổng chat trong 1h | `approval_required` tính là thành công |
| `AvailabilityLow` | `availability_1h < 0.99 and chats_1h >= 10`, `for: 5m` | có ngưỡng lưu lượng để vài chat lỗi lúc ít người dùng không gọi người trực |
| `LatencyP95High` | `latency_p95_5m > 20 and chats_5m >= 5`, `for: 5m` | p95 từ histogram `day28_agent_chat_seconds` |
| `PipelineStalled` | `(sum(increase(day28_pipeline_steps_total{step="bronze",outcome="ok"}[15m])) or vector(0)) < 1`, `for: 1m` | đo **nhịp tim** bước bronze (Airflow gọi mỗi phút, ok kể cả `changed=false`) |
| `PipelineErrors` | `sum by (step) (increase(...{outcome=~"failed\|error"}[10m])) > 0` | gồm cả contract 422 (`failed`) |
| `ScrapeDown` | `up == 0`, `for: 1m` | |

- Vì sao không cảnh báo theo "thời gian từ lần publish Gold cuối": Gold chỉ đổi khi nguồn đổi, hệ nhàn rỗi sẽ báo sai.
  Đã kiểm: nguồn đứng yên 18,7 phút, panel độ tươi chuyển đỏ nhưng **không có alert nào**; `PipelineStalled` vẫn `inactive` vì bronze ok 15,1 lần / 15 phút.
- `or vector(0)`: khi pipeline chết, series biến mất; không có vế này thì `PipelineStalled` không bao giờ bắn.
- Kiểm tĩnh: `promtool check rules` -> `SUCCESS: 9 rules found`; `promtool test rules tests/slo_test.yaml` -> `SUCCESS`
  (5 kịch bản: nhàn rỗi -> không báo; pipeline chết -> `PipelineStalled`; contract 422 -> `PipelineErrors`;
  target down -> `ScrapeDown`; không có chat -> không báo, 50% chat lỗi với đủ lưu lượng -> `AvailabilityLow`.
  `LatencyP95High` mới kiểm chiều không báo).

### 7.3 Alert đã thử kích hoạt (drill 2026-12-15, script ghi trạng thái mỗi 10 s qua `/api/v1/alerts`)
| Thời điểm | Sự kiện |
|---|---|
| 19:55:36 | `docker stop pipeline`; cả hai alert `inactive` |
| 19:55:57 | `ScrapeDown{job="pipeline"}` pending |
| 19:56:57 | `ScrapeDown{job="pipeline"}` **firing** (81 s) |
| 20:09:57 | `PipelineStalled` pending (bronze ok 15m = 0) |
| 20:11:07 | `PipelineStalled` **firing** (15,5 phút = cửa sổ 15m + `for: 1m`) |
| 20:11:07 | `docker start pipeline` |
| 20:11:38 | cả hai **hết** (30 s) |

- Airflow `cdc_pipeline`: 19:56–20:10 `failed` (đúng, pipeline tắt), từ 20:11 `success` lại, không cần can thiệp.
- `PipelineErrors` không bắn trong drill (pipeline tắt thì không tự đếm lỗi): kịch bản contract 422 kiểm ở CP3 (`evidence/cp3-lakehouse.txt` mục 2) và trong promtool test.
- Chưa kiểm với dữ liệu thật: `AvailabilityLow`, `LatencyP95High` (cần agent-api).

### 7.4 Grafana (dashboard `day28-overview`, 19 panel, provisioning bằng file)
- Kiểm từng panel bằng chính truy vấn của panel (19:54): **16/19 panel có dữ liệu thật**.
  - Có dữ liệu: Targets UP, Phiên bản Gold, Độ tươi Gold, CDC delay, Chi phí LLM 24h, Trạng thái target theo job, Độ trễ p95 (đường LiteLLM),
    Token vào/ra, Chi phí theo model, Ngân sách còn lại của virtual key, Gọi tool theo tên (MCP), Tool bị từ chối theo vai trò,
    Bước pipeline theo kết quả, Gold version + CDC delay, A2A tasks, Alert đang bắn.
  - Ở lượt đo 19:54, ba panel Availability 1h, Chat theo kết quả và Sandbox runs đang chờ `agent-api` và `sandbox-runner`.
- Ảnh `evidence/cp6-grafana-overview.png` (khung 1 giờ): thấy đoạn pipeline DOWN 19:55–20:11 trong panel trạng thái target.
- Lượt kiểm sau khi tích hợp CP6 của Vai 3 ghi nhận **18/19 panel có dữ liệu**, gồm cả Availability 1h, Chat theo kết quả và Sandbox runs. Panel Alert đang bắn không có mẫu vì tại thời điểm đó không có alert `firing`.

Trên project sạch CP7, Prometheus có **10/10 target UP**, **9/9 rule khỏe** và Grafana có **18/19 panel** có mẫu. Panel cảnh báo đang bắn trống tại thời điểm đo. [Log CP7](../evidence/cp7-clean-run.txt)

### 7.5 Trace
- Langfuse 3.227.1 chạy ở `127.0.0.1:28109` với ClickHouse, Redis có mật khẩu, Postgres và bucket MinIO `langfuse`. Dự án và API key được khởi tạo từ môi trường.
- Hai lượt chat trên cùng thread tạo đúng hai trace `agent-chat` có cùng `sessionId` theo mẫu `<user>:<thread>`. Mỗi trace có span `CHAT` và span con cho từng công cụ. Các span lưu trạng thái và thông tin tương quan. Bài kiểm qua API xác nhận trace không chứa prompt, payload hoặc secret. Xem [ảnh trace](../evidence/cp6-langfuse.png) và [log kiểm tra](../evidence/cp6-agent-tracing.txt).
- `agent-api` truyền `traceparent` của span hiện hành sang LiteLLM. Vai 2 phụ trách bật và kiểm tra callback Langfuse trong `litellm/config.yaml` để thu trace phía gateway.

---

## 8. Chi phí LLM

Nguồn: DB `litellm` (bảng `LiteLLM_VerificationToken`, `LiteLLM_SpendLogs`), đo 2026-12-15 22:26. LiteLLM ghi spend theo lô ~1 phút.
Mô hình nhóm: `LLM_MODEL=openai/gpt-4o-mini` qua alias `llm`; embedding `embed` chạy cục bộ (vllm-embedding), chi phí khai báo 0.

| Virtual key | Model được phép | Spend (USD) | max_budget (USD) |
|---|---|---|---|
| `agent-api` | `llm` | 0.000031 | 1.0 |
| `research-agent` | `llm` | 0.003901 | 0.5 |
| `embedder` | `embed` | 0.000000 | 0.1 |

| Model | Số lần gọi | Token vào | Token ra | Spend (USD) | Khoảng thời gian |
|---|---|---|---|---|---|
| `llm` (gpt-4o-mini) | 21 | 17 449 | 2 190 | 0.003931 | 16:59–19:53 |
| `embed` (cục bộ) | 167 | 11 271 | 0 | 0 | 16:54–19:53 |
| (gọi MCP qua gateway) | 10 | 0 | 0 | 0 | 16:54–17:19 |

- **Tổng tới thời điểm đo: 0,0039 USD.** Trung bình 1 lần gọi `llm`: ~831 token vào, ~104 token ra, ~0,00019 USD
  (phần lớn là research-agent tổng hợp 4 tài liệu).
- Kiểm soát chi phí: mỗi service một virtual key có `max_budget` và danh sách model riêng (`agent-api` gọi `embed` -> 403;
  `embedder` gọi `llm` -> 403, xem `evidence/cp1-core.txt` mục 2.2); Grafana có panel ngân sách còn lại theo key.
- Hạn chế: nếu đổi `LLM_MODEL` sang model chưa có trong bảng giá của LiteLLM thì spend ghi 0 — cần mở khối `model_info`
  trong `litellm/config.yaml` và khai giá.
Chi phí đo riêng trên DB LiteLLM của project CP7. Khung thời gian lấy từ từng lần `make test`.

| Lần | ID | Gọi model `llm` | Chi phí |
| --- | --- | ---: | ---: |
| 1 | `8ae90959` | 36 | 0.00851295 USD |
| 2 | `bc685b6e` | 36 | 0.00856230 USD |
| 3 | `5c7bfe55` | 36 | 0.00848760 USD |

Ba lần kiểm tốn tổng cộng **0.02556285 USD**. Tổng project CP7 gồm cả lượt thử trước khi sửa, demo và kiểm tra bổ sung là **0.05264745 USD** tại lúc đo. Số liệu Vai 2 ở bảng trên lấy từ phiên đo riêng trước CP7.

---

## 9. Lỗi thật đã gặp và cách sửa

Các lỗi dưới đây được ghi trong quá trình triển khai và tích hợp.

| # | Hiện tượng | Nguyên nhân gốc | Cách sửa | Bằng chứng |
|---|---|---|---|---|
| 1 | `vllm-embedding` từ chối `--max-model-len 512` | `sentence_bert_config.json` của model đặt `max_seq_length=128`; vLLM lấy giá trị này làm trần | `VLLM_ALLOW_LONG_MAX_MODEL_LEN=1` (BERT có position embedding tuyệt đối tới 512 nên an toàn) | cp1-core 2.1 |
| 2 | `vllm-embedding` lỗi khi khởi động | `/dev/shm` mặc định 64 MiB, vLLM CPU cần ~160 MiB | `shm_size: 512m` | cp1-core 2.1 |
| 3 | Prometheus scrape LiteLLM nhận 401, rồi 307 | LiteLLM v1.111 mặc định bắt auth cho `/metrics`; đường dẫn không có `/` cuối bị redirect | `require_auth_for_metrics_endpoint: false` (chỉ mạng nội bộ) + `metrics_path: /metrics/` | cp1-core 2.2 |
| 4 | Case 9 "Nhờ research agent tìm trần hạn mức theo phân khúc": research-agent trả "Không tìm thấy quy định phù hợp" | Cụm "research agent" trong câu hỏi kéo embedding sang tài liệu `DOC-AGENT-*`; top-4 không có `DOC-CREDIT-02` | Bỏ lời nhờ/tên agent khỏi câu **truy vấn tìm kiếm** (`search_query`), LLM vẫn nhận câu gốc -> `DOC-CREDIT-02` hạng 1, trả đúng 3 trần | cp4 2.4 |
| 5 | Tắt `mcp-knowledge`: tác vụ A2A `failed` với thông điệp "Lỗi nội bộ (ExceptionGroup)" | MCP client (anyio task group) gói `ConnectError` trong `ExceptionGroup` | Bóc tới lỗi gốc -> "Không gọi được mcp-knowledge (ConnectError)"; tác vụ vẫn `failed` sau 8 s, không treo | cp4 2.2, 2.4 |
| 6 | `get_lineage` trả `{"events": {"events": [...]}}` | Lệch hợp đồng: API pipeline (Vai 1) bọc danh sách trong `{"events": ...}`, mcp-data bọc thêm lần nữa; chỉ lộ ra khi chạy với pipeline thật | Làm phẳng trong mcp-data; thêm kiểm "danh sách OpenLineage phẳng" vào `scripts/cp4_integration_pipeline.py` | cp4 3.2 |
| 7 | `docker compose up --build` lần đầu: `short read ... unexpected EOF`, sau đó Docker Desktop dừng hẳn | Tải image đứt giữa chừng; build `pipeline` và pull image song song làm Docker Desktop (WSL2) sập; đĩa còn 177 GB nên không phải hết chỗ | Khởi động lại Docker Desktop, pull **tuần tự** có retry (`apache/airflow` tới lần 4), build riêng rồi mới `up`. Khuyến nghị `make pull` trước `make up` | cp4 3.4 |
| 8 | Gửi JSON-RPC tiếng Việt bằng `curl -d '...'` trong Git Bash: lỗi `-32700 'utf-8' codec can't decode` | Tham số dòng lệnh trên Windows không được mã hoá UTF-8 | Ghi body ra file UTF-8 rồi `curl --data-binary @file`; smoke test chạy trong container bằng Python | (phiên kiểm CP4) |
| 9 | Sandbox trả 503 khi code hết thời gian trên Docker Desktop | Docker SDK gói `ReadTimeoutError` thành `ConnectionError` khi dùng Unix socket | Nhận dạng lỗi gốc, dừng container, trả 137 rồi dọn trong `finally` | [Evidence CP5](../evidence/cp5-agent.txt) |
| 10 | Trợ lý đôi lúc trả doanh thu Gold trước khi truy lineage | Mô hình đã thấy `gold_version` trong kết quả Gold nên kết thúc sớm | Middleware bổ sung lời gọi `get_lineage` trước khi trả kết quả | [Evidence CP5](../evidence/cp5-agent.txt) |
| 11 | `make up` CP7 dừng ở bước tải model dù model đã cache | Python trên Windows dùng CP1252 khi ghi dòng tiếng Việt vào pipe | Chạy lệnh tải model với `-X utf8` | [Evidence CP7](../evidence/cp7-clean-run.txt) |
| 12 | Dựng sạch, collection Qdrant `docs` có 0 tài liệu | Scheduler chạy `docs_embed` trước khi virtual key embedding tồn tại và hết retry; Bronze không đổi khiến lượt kế tiếp bị bỏ qua | Đợi `register-cdc` và `litellm-init` rồi mới bắt đầu scheduler; chạy lại DAG tài liệu sau lượt lỗi | [Evidence CP7](../evidence/cp7-clean-run.txt) |
| 13 | Lần kiểm tra lặp thứ ba mất trace trong khi Langfuse Web tự khởi động lại | V8 hết heap, log ghi JavaScript heap out of memory | Cấp 2560 MiB cho container và đặt old-space 1536 MiB; đợi qua lỗi HTTP tạm thời rồi xác minh trace | [Evidence CP7](../evidence/cp7-clean-run.txt) |
| 14 | `docker pull minio/minio:RELEASE.2025-02-28T09-55-16Z` và `quay.io/minio/*` trả `pull access denied` | Image MinIO cũ bị gỡ/hạn chế quyền truy cập công khai trên registry | Chuyển sang mirror S3-compatible ghim phiên bản `coollabsio/minio:RELEASE.2025-04-22T22-12-26Z` và tạo bucket qua Python AWS SigV4 (`scripts/init_minio_buckets.py`), bỏ phụ thuộc `minio/mc` | [Evidence CP1](../evidence/cp1-core.txt) |
| 15 | Container `minio` kẹt `starting` rồi unhealthy | Image MinIO mới không cài sẵn `curl` nên lệnh healthcheck `curl -fsS` lỗi `command not found` | Đổi healthcheck của `minio` sang `mc ready local` (đã kiểm tra có sẵn `/usr/bin/mc` trong container) | [Evidence CP1](../evidence/cp1-core.txt) |
| 16 | `POST /steps/gold` trả HTTP 500 `'pyarrow.lib.Table' object has no attribute 'read_all'` | Trong `duckdb==1.2.1`, `.arrow()` trả trực tiếp `pyarrow.Table` thay vì `RecordBatchReader` | Bỏ `.read_all()` sau `.arrow()` ở các hàm đọc DuckDB trong `pipeline/app.py` | `pipeline/app.py` |

Bài học kiểm thử: bộ kiểm injection ban đầu báo FAIL giả vì tìm chuỗi `"R-"` (khớp với `DOC-VENDO**R-**07`); đã đổi sang regex
mã yêu cầu thật `\bR-\d{6,}`.

---

## 10. Hạn chế chưa làm / chưa kiểm chứng

- Máy tích hợp dùng Docker Desktop với `runc`; runtime gVisor và Apple Silicon chưa được kiểm. Các chạy CP7 dùng OpenAI qua alias `llm`.
- Trace chương trình đã kiểm qua API Langfuse. Callback thu trace phía LiteLLM, nối trace liên dịch vụ và kịch bản kích hoạt `AvailabilityLow`/`LatencyP95High` với tải thật vẫn là các mục cần xác nhận.
- Thời gian chờ dữ liệu ở `make test` phụ thuộc nhịp Airflow và việc provider LLM có thể truy cập.

## 11. Đóng góp từng thành viên

| Thành viên | Phạm vi | Mốc trên GitHub |
|---|---|---|
| Thanh Tùng (`thanhtung578804`) | Postgres/MinIO/Qdrant, CDC, bộ dữ liệu, Lakehouse, Airflow và contract | PR #2, #4, #6, #7, hoàn thiện CP3/báo cáo |
| Phùng Quang Trà (`phungtr`) | LiteLLM/vLLM, MCP, A2A, metrics, SLO, Grafana và bằng chứng tích hợp | PR #3, #5, #8, #9 |
| Nguyễn Trọng Truyền (`truien`) | Compose readiness, Agent API, Sandbox, Langfuse và bộ kiểm tích hợp CP7 | PR #10, #11, #12 |
