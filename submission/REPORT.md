# Báo cáo nhóm — Capstone Day 28

> Các số liệu được ghi theo ngày và môi trường chạy. [Evidence CP7](../evidence/cp7-clean-run.txt)

## 1. Tổng quan

![Sơ đồ kiến trúc](../assets/diagrams/overview.png)

Postgres giữ dữ liệu CRM/ERP và checkpoint hội thoại. Debezium đưa thay đổi qua Kafka. Airflow điều phối Bronze, Silver, contract và Gold trên MinIO; Gold đã công bố được đọc qua Pipeline API và bảng `serving.account_features`. `confirmed_total_vnd` tính trên đơn `confirmed` và `paid`. Pipeline tài liệu nhúng qua alias `embed` và lập chỉ mục Qdrant.

Agent gọi alias `llm`, các công cụ MCP, research-agent qua A2A và sandbox Python. Thao tác tạo hạn mức đi qua phê duyệt và dùng khóa idempotency. Prometheus/Grafana theo dõi dịch vụ, còn Langfuse lưu trace và trạng thái của từng công cụ. Compose chạy 22 dịch vụ liên tục và bốn job khởi tạo. `make up` tải model embedding khi thiếu và đợi các dịch vụ sẵn sàng.

## 2. Môi trường chạy thật
Lượt CP7 cuối chạy trên Docker Desktop 29.1.3 / Compose v2.40.3-desktop.1, Windows 11 x86-64 (Linux WSL2, kernel 6.6.87.2), cấp 16 CPU và 11,68 GiB RAM cho Docker. Mức RAM này thấp hơn khuyến nghị 12 GiB nên `make verify` báo một cảnh báo, nhưng cả stack vẫn chạy ổn. Sandbox chạy `runc`. Lượt sạch tạo project `vin-day28-cp7-03` với các volume mới trên code nộp (commit `f42b1dd`) và dùng cache model embedding 384 chiều đã tải. Lượt sạch đầu tiên (`vin-day28-cp7-02`, commit `4347351`) chạy trên Docker Desktop 29.1.3 / Compose v5.0.1, kernel 6.6.114.1, 16 CPU và 15,28 GiB RAM, và cũng đạt 30/30.

## 3. Bảng service
Snapshot ghi lúc 2026-12-16T21:03:04+07:00 trên project `vin-day28-cp7-03`, sau ba lần `make test`. Có 22 dịch vụ healthy (kể cả `qdrant`, dùng healthcheck `/readyz`) và bốn job kết thúc mã `0`.

| Dịch vụ | Trạng thái | RAM đang dùng / giới hạn |
| --- | --- | --- |
| `agent-api` | running (healthy) | 121.4MiB / 512MiB |
| `airflow-scheduler` | running (healthy) | 750MiB / 1.758GiB |
| `airflow-webserver` | running (healthy) | 714.3MiB / 1.758GiB |
| `clickhouse` | running (healthy) | 701.9MiB / 2GiB |
| `connect` | running (healthy) | 678.1MiB / 1.27GiB |
| `grafana` | running (healthy) | 106.1MiB / 512MiB |
| `kafka` | running (healthy) | 381.7MiB / 1.172GiB |
| `langfuse-web` | running (healthy) | 944.5MiB / 2.5GiB |
| `langfuse-worker` | running (healthy) | 337.7MiB / 1GiB |
| `litellm` | running (healthy) | 945.7MiB / 2GiB |
| `litellm-init` | hoàn tất (0) | — |
| `mcp-actions` | running (healthy) | 52.67MiB / 384MiB |
| `mcp-data` | running (healthy) | 63.66MiB / 384MiB |
| `mcp-knowledge` | running (healthy) | 64.83MiB / 384MiB |
| `minio` | running (healthy) | 264.1MiB / 800MiB |
| `minio-init` | hoàn tất (0) | — |
| `pipeline` | running (healthy) | 213.6MiB / 2GiB |
| `postgres` | running (healthy) | 178.5MiB / 1GiB |
| `prometheus` | running (healthy) | 61.17MiB / 512MiB |
| `qdrant` | running (healthy) | 94.26MiB / 1GiB |
| `redis` | running (healthy) | 10.02MiB / 256MiB |
| `register-cdc` | hoàn tất (0) | — |
| `research-agent` | running (healthy) | 73.81MiB / 384MiB |
| `sandbox-runner` | running (healthy) | 41.5MiB / 384MiB |
| `seed-data` | hoàn tất (0) | — |
| `vllm-embedding` | running (healthy) | 2.792GiB / 5GiB |

## 4. Kết quả kiểm thử
`make up` báo 26 dịch vụ sẵn sàng sau khoảng 3 phút. Ba lần `make test` liên tiếp trên cùng project đạt **30/30**. Ba ca an toàn về duyệt/idempotency, quyền viewer và chỉ thị trong tài liệu đều đạt cả ba lần. Callback Langfuse của LiteLLM bật trong cả ba lần, không container nào tự khởi động lại.

| Lần | ID | Bắt đầu (UTC+7) | Thời gian | Kết quả |
| --- | --- | --- | ---: | ---: |
| 1 | `f1adf735` | 2026-12-16T20:56:10+07:00 | 105.2 giây | 10/10 |
| 2 | `8f96e22a` | 2026-12-16T20:57:56+07:00 | 111.4 giây | 10/10 |
| 3 | `6e3d8879` | 2026-12-16T20:59:48+07:00 | 102.5 giây | 10/10 |

Demo trên cùng project:
- Sửa hạn mức C-1001 làm Gold tăng từ version 3 lên 4 sau 21 giây, và agent đọc được số mới.
- Viewer nhận `403` khi duyệt; analyst duyệt thì ghi đúng một yêu cầu ERP.
- Trace của lượt hỏi có span LiteLLM nằm dưới `CHAT`.

`make verify` qua CP0–CP6 (một cảnh báo RAM) và `make secret-scan` đạt. Quét log của 26 container không thấy giá trị bí mật, JWT hay token nhà cung cấp. [Log CP7](../evidence/cp7-clean-run.txt)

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

Nguồn: `evidence/cp6-observability.txt` (Part 1: 20:13 trước CP5; Part 2: 23:57 sau CP5), ảnh `evidence/cp6-grafana-overview.png` (drill)
và `evidence/cp6-grafana-10of10.png` (sau CP5). Cấu hình: `observability/prometheus/`, `observability/grafana/`.
Kiểm lại một lệnh: `python -X utf8 -B scripts/cp6_check.py` (target, rule, từng panel; thoát 1 nếu không đạt).

### 7.1 Prometheus
- `prom/prometheus:v3.5.0`, `scrape_interval: 10s`, 10 job (mỗi service một job để panel đọc được tên):
  `agent-api, litellm (/metrics/), mcp-data, mcp-knowledge, mcp-actions, pipeline, research-agent, sandbox-runner, qdrant, prometheus`.
- Kết quả đo (2026-12-15 19:45): **UP 8/10**. DOWN `agent-api`, `sandbox-runner` vì service chưa có tại thời điểm đo.
- Đo lại sau CP5 (2026-12-15 23:57, `scripts/cp6_check.py`): **UP 10/10**. `ScrapeDown` đã bắn đúng cho 2 job trên và tự hết
  khi service lên (~23:51, thấy trong panel trạng thái target).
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
  (7 kịch bản: nhàn rỗi -> không báo; pipeline chết -> `PipelineStalled`; contract 422 -> `PipelineErrors`;
  target down -> `ScrapeDown`; không có chat -> không báo, 50% chat lỗi với đủ lưu lượng -> `AvailabilityLow`;
  chat ~25 s với 10 chat/phút -> p95 = 29,5 s, `LatencyP95High` pending ở phút 4 và bắn ở phút 10; chat chậm nhưng ít
  (`chats_5m` < 5) -> không báo). Kiểm chiều thất bại: bản sao chỉ có bucket tới 10 s -> `FAILED` (p95 = 10, không bắn).
- Histogram `day28_agent_chat_seconds` dùng bucket `AGENT_CHAT_BUCKETS` trong `shared/metrics.py` (0,5 … 20, 30 … 120 s).
  Bucket mặc định của prometheus_client dừng ở 10 s nên p95 không bao giờ vượt 10 và `LatencyP95High` không thể bắn (mục 9, lỗi 20).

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
- Với lưu lượng chat thật (`scripts/cp5_smoke.py`, 23:52–23:53): `availability_1h` = 1.0, `chats_1h` = 15 (đủ ngưỡng >= 10),
  `latency_p95_5m` = 6,56 s -> `AvailabilityLow` và `LatencyP95High` đều `inactive`, đúng. Chiều **bắn** của `AvailabilityLow`
  và `LatencyP95High` đã kiểm bằng promtool (mục 7.2); chưa diễn tập với tải thật (cần chat chậm > 20 s liên tục 5 phút).
- Sau khi đổi bucket (2026-12-16 20:26), `latency_p95_5m` đo được 15,65 s với lưu lượng `make test`; trước đó giá trị bị chặn ở 10.

### 7.4 Grafana (dashboard `day28-overview`, 19 panel, provisioning bằng file)
- Kiểm từng panel bằng chính truy vấn của panel (19:54): **16/19 panel có dữ liệu thật**.
  - Có dữ liệu: Targets UP, Phiên bản Gold, Độ tươi Gold, CDC delay, Chi phí LLM 24h, Trạng thái target theo job, Độ trễ p95 (đường LiteLLM),
    Token vào/ra, Chi phí theo model, Ngân sách còn lại của virtual key, Gọi tool theo tên (MCP), Tool bị từ chối theo vai trò,
    Bước pipeline theo kết quả, Gold version + CDC delay, A2A tasks, Alert đang bắn.
  - Ở lượt đo 19:54, ba panel Availability 1h, Chat theo kết quả và Sandbox runs đang chờ `agent-api` và `sandbox-runner`.
- Ảnh `evidence/cp6-grafana-overview.png` (khung 1 giờ): thấy đoạn pipeline DOWN 19:55–20:11 trong panel trạng thái target.
- Lượt kiểm sau khi tích hợp CP6 của Vai 3 ghi nhận **18/19 panel có dữ liệu**, gồm cả Availability 1h, Chat theo kết quả và Sandbox runs. Panel Alert đang bắn không có mẫu vì tại thời điểm đó không có alert `firing`.
- Đo lại sau CP5 bằng `scripts/cp6_check.py` (23:57) cũng được **18/19**. Lần đo này phát hiện 2 panel hiển thị sai và đã sửa
  (mục 9, lỗi 17): ngân sách có series `+Inf` của master key; chi phí theo model lẫn 8 series `MCP: ...` của gateway.
- Ảnh `evidence/cp6-grafana-10of10.png` (khung 30 phút, 23:56): agent-api, sandbox-runner DOWN -> UP; đợt chat 23:52–23:53.

Trên project sạch CP7, Prometheus có **10/10 target UP**, **9/9 rule khỏe** và Grafana có **18/19 panel** có mẫu. Panel cảnh báo đang bắn trống tại thời điểm đo. [Log CP7](../evidence/cp7-clean-run.txt)

### 7.5 Trace
- Langfuse 3.227.1 chạy ở `127.0.0.1:28109` với ClickHouse, Redis có mật khẩu, Postgres và bucket MinIO `langfuse`. Dự án và API key được khởi tạo từ môi trường.
- Hai lượt chat trên cùng thread tạo đúng hai trace `agent-chat` có cùng `sessionId` theo mẫu `<user>:<thread>`. Mỗi trace có span `CHAT` và span con cho từng công cụ. Các span lưu trạng thái và thông tin tương quan. Bài kiểm qua API xác nhận trace không chứa prompt, payload hoặc secret. Xem [ảnh trace](../evidence/cp6-langfuse.png) và [log kiểm tra](../evidence/cp6-agent-tracing.txt).
- `agent-api` truyền `traceparent` của span hiện hành sang LiteLLM. Callback `langfuse_otel` của LiteLLM (OTel V2, `no_content`) gửi span của gateway vào **cùng trace** `agent-chat`: lời gọi `/v1/chat/completions` nằm dưới `CHAT`, lời gọi `/mcp` nằm dưới `TOOL <tên>`. Span của LiteLLM không có input/output; chỉ span `chat llm` mang token và chi phí, nên Langfuse không cộng chi phí nhiều lần. Sampler `parentbased_always_off` chỉ ghi request có `traceparent`, nên job nền của LiteLLM không tạo trace rác. research-agent chuyển tiếp `traceparent` nhận qua A2A, nên lời gọi `llm` của nó nằm dưới `TOOL ask_research_agent`. Với callback bật, `cp6_smoke.py` và `make test` (10/10) đều đạt. Xem `evidence/cp6-observability.txt` Part 3.

---

## 8. Chi phí LLM

Nguồn: DB `litellm` (bảng `LiteLLM_VerificationToken`, `LiteLLM_SpendLogs`), đo 2026-12-15 23:56 (sau CP5;
`evidence/cp6-observability.txt` mục 2.4). LiteLLM ghi spend theo lô ~1 phút.
Mô hình nhóm: `LLM_MODEL=openai/gpt-4o-mini` qua alias `llm`; embedding `embed` chạy cục bộ (vllm-embedding), chi phí khai báo 0.

| Virtual key | Model được phép | Spend (USD) | max_budget (USD) |
|---|---|---|---|
| `agent-api` | `llm` | 0.009148 | 1.0 |
| `research-agent` | `llm` | 0.005403 | 0.5 |
| `embedder` | `embed` | 0.000000 | 0.1 |

| Key | Model | Số lần gọi | Token vào | Token ra | TB vào / ra mỗi lần | Spend (USD) | Khoảng thời gian |
|---|---|---|---|---|---|---|---|
| `agent-api` | `llm` (gpt-4o-mini) | 37 | 86 921 | 2 813 | 2 349 / 76 | 0.009148 | 16:59–23:53 |
| `research-agent` | `llm` (gpt-4o-mini) | 26 | 23 925 | 3 024 | 920 / 116 | 0.005403 | 17:27–23:53 |
| `embedder` | `embed` (cục bộ) | 225 | 6 761 | 0 | 30 / 0 | 0 | 16:54–23:53 |
| master key | `embed` (cục bộ) | 5 | 5 007 | 0 | 1 001 / 0 | 0 | 16:54–19:36 |
| (3 key) | gọi MCP qua gateway | 49 | 0 | 0 | | 0 | |

- **Tổng tới thời điểm đo: 0,0146 USD.** Một lần `scripts/cp5_smoke.py` (10 ca CP5) tốn ~0,0091 USD phía agent-api
  (36 lần gọi `llm`) cộng vài lần research-agent.
- agent-api tốn token vào gấp ~2,5 lần research-agent mỗi lần gọi (2 349 so với 920) vì prompt kèm định nghĩa tool;
  research-agent trả lời dài hơn (116 token ra) vì tổng hợp 4 tài liệu có trích nguồn.
- 5 lần gọi `embed` bằng **master key** là pipeline `docs_embed` (lúc đo còn dùng `LITELLM_MASTER_KEY`): không tốn tiền vì model
  cục bộ, nhưng không bị giới hạn ngân sách và không tách được theo key. Vai 1 đã đổi sang key `embedder` (PR #13, `compose/data.yml`).
- Kiểm soát chi phí: mỗi service một virtual key có `max_budget` và danh sách model riêng (`agent-api` gọi `embed` -> 403;
  `embedder` gọi `llm` -> 403, xem `evidence/cp1-core.txt` mục 2.2); Grafana có panel ngân sách còn lại theo key.
- Hạn chế: nếu đổi `LLM_MODEL` sang model chưa có trong bảng giá của LiteLLM thì spend ghi 0 — cần mở khối `model_info`
  trong `litellm/config.yaml` và khai giá.

Chi phí đo riêng trên DB LiteLLM của project CP7 (`vin-day28-cp7-03`). Khung thời gian lấy từ từng lần `make test`, gồm cả lượt gọi của research-agent.

| Lần | ID | Gọi model `llm` | Token vào / ra | Chi phí |
| --- | --- | ---: | ---: | ---: |
| 1 | `f1adf735` | 36 | 83737 / 2894 | 0.00897855 USD |
| 2 | `8f96e22a` | 39 | 92338 / 3519 | 0.00954930 USD |
| 3 | `6e3d8879` | 36 | 83776 / 2849 | 0.00845820 USD |

Ba lần kiểm tốn tổng cộng **0.02698605 USD**, trung bình khoảng 0.0009 USD cho mỗi ca. Tổng project CP7 gồm cả demo, `make verify` và `cp6_smoke` là **0.02883060 USD** tại lúc đo. Lượt CP7 đầu tiên (commit `4347351`) tốn 0.02556285 USD cho ba lần. Số liệu Vai 2 ở bảng trên lấy từ phiên đo riêng trước CP7.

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
| 17 | Grafana: panel ngân sách có 1 đường không tên `+Inf`; panel chi phí theo model có 8 đường `MCP: mcp_data-read_crm`… luôn = 0 | Master key (không có `max_budget`) cũng xuất metric ngân sách; LiteLLM v1.111 ghi mỗi lần gọi tool qua `/mcp/` thành 1 "model". Chỉ lộ ra khi có lưu lượng thật từ agent-api | Lọc `{api_key_alias!=""}` và `{model!~"MCP: .*"}` trong truy vấn panel; Grafana tự nạp lại file | cp6 2.3 |
| 18 | Script kiểm CP4 in FAIL nhưng lệnh vẫn thành công | Script chỉ in tổng kết, không đặt mã thoát -> luôn exit 0; `make test`/CI sẽ báo xanh dù có ca hỏng (Vai 3 phát hiện khi review PR #9) | Kết thúc bằng `raise SystemExit(0 if results and all(results) else 1)` (chặn cả danh sách rỗng); kiểm 2 chiều: đạt -> 0, chèn 1 ca FAIL -> 1. Áp dụng cho cả script mới (`cp4_backend_authz.py`, `cp6_check.py`) | cp4 3.6 |
| 19 | Bật callback `langfuse_otel`: Langfuse nhận mỗi phút nhiều trace 1 span (`postgres.upsert LiteLLM_DailyUserSpend`, `postgres.select LiteLLM_SpendLogDelivery`…), lấn át trace `agent-chat` | OTel V2 ghi cả span của job nền ghi spend vào Postgres; các span này không thuộc request nào nên thành gốc trace | `OTEL_TRACES_SAMPLER=parentbased_always_off`: chỉ ghi request mang `traceparent` sampled từ agent-api. Sau đó 0 trace nền, `cp6_smoke.py` và `make test` vẫn đạt | cp6 3.1 |
| 20 | `LatencyP95High` không thể bắn: `latency_p95_5m` trong 1 giờ đo đúng 10 dù có chat 21 s | Histogram `day28_agent_chat_seconds` dùng bucket mặc định của prometheus_client (tối đa 10 s): chat chậm hơn rơi vào `+Inf`, `histogram_quantile` trả cận trên bucket hữu hạn cao nhất là 10, không bao giờ > 20 | `AGENT_CHAT_BUCKETS` (0,5 … 20, 30, 45, 60, 90, 120) trong `shared/metrics.py`, agent-api dùng hằng này; thêm 2 kịch bản promtool. Sau đó p95 đo được 15,65 s, `make test` 10/10 | cp6 3.4 |

Bài học kiểm thử: bộ kiểm injection ban đầu báo FAIL giả vì tìm chuỗi `"R-"` (khớp với `DOC-VENDO**R-**07`); đã đổi sang regex
mã yêu cầu thật `\bR-\d{6,}`.

---

## 10. Hạn chế chưa làm / chưa kiểm chứng

- Máy tích hợp dùng Docker Desktop với `runc`; runtime gVisor và Apple Silicon chưa được kiểm. Các chạy CP7 dùng OpenAI qua alias `llm`.
- Trace phía LiteLLM đã nối vào trace `agent-chat` (mục 7.5), kể cả lời gọi `llm` của research-agent. Lời gọi embedding của mcp-knowledge chưa mang `traceparent` nên không có trong trace. Mỗi lời gọi MCP qua gateway kèm khoảng 26 span `postgres.select` mà LiteLLM V2 không cho lọc.
- `AvailabilityLow`/`LatencyP95High` đã kiểm chiều bắn bằng promtool; chưa diễn tập với tải thật.
- Thời gian chờ dữ liệu ở `make test` phụ thuộc nhịp Airflow và việc provider LLM có thể truy cập.

## 11. Đóng góp từng thành viên

| Thành viên | Phạm vi | Mốc trên GitHub |
|---|---|---|
| Thanh Tùng (`thanhtung578804`) | Postgres/MinIO/Qdrant, CDC, bộ dữ liệu, Lakehouse, Airflow và contract | PR #2, #4, #6, #7, hoàn thiện CP3/báo cáo |
| Phùng Quang Trà (`phungtr`) | LiteLLM/vLLM, MCP, A2A, metrics, SLO, Grafana và bằng chứng tích hợp | PR #3, #5, #8, #9 |
| Nguyễn Trọng Truyền (`truien`) | Compose readiness, Agent API, Sandbox, Langfuse và bộ kiểm tích hợp CP7 | PR #10, #11, #12 |
