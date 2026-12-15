# Báo cáo nhóm — Capstone Day 28

> **NHÁP** (cập nhật 2026-12-15 23:57 +07:00, đo lại sau CP5). Mục 7, 8, 9 đã có nội dung phần Vai 2; các mục còn lại chờ thành viên phụ trách.
> Mọi con số lấy từ log thật trong `evidence/`. Số liệu cần cập nhật lại sau CP7 (`make up` từ máy trống + 3 lần `make test`) được đánh dấu **[cập nhật CP7]**.

## 1. Tổng quan
_(điền — Vai 3, sơ đồ kiến trúc nhóm, khác biệt so với đặc tả và lý do)_

## 2. Môi trường chạy thật
_(điền — máy chạy tích hợp CP7: RAM/CPU cấp cho Docker, OS, kiến trúc CPU, runtime sandbox)_

## 3. Bảng service
_(điền — 22 container, trạng thái, RAM `docker stats` lúc chụp)_

## 4. Kết quả kiểm thử
_(điền — Vai 3: 3 lần `make test`, số case đạt, thời gian, ID lần chạy)_

## 5. Bằng chứng dữ liệu
_(điền — Vai 1: replay, delete, contract fail -> Gold giữ nguyên -> publish lại, lineage; xem `evidence/cp3-lakehouse.txt`)_

## 6. An toàn
_(điền — Vai 3 + Vai 2: ma trận quyền, prompt injection, sandbox, rủi ro còn lại)_

---

## 7. Quan sát

Nguồn: `evidence/cp6-observability.txt` (Part 1: 20:13 trước CP5; Part 2: 23:57 sau CP5), ảnh `evidence/cp6-grafana-overview.png` (drill)
và `evidence/cp6-grafana-10of10.png` (sau CP5). Cấu hình: `observability/prometheus/`, `observability/grafana/`.
Kiểm lại một lệnh: `python -X utf8 -B scripts/cp6_check.py` (target, rule, từng panel; thoát 1 nếu không đạt).

### 7.1 Prometheus
- `prom/prometheus:v3.5.0`, `scrape_interval: 10s`, 10 job (mỗi service một job để panel đọc được tên):
  `agent-api, litellm (/metrics/), mcp-data, mcp-knowledge, mcp-actions, pipeline, research-agent, sandbox-runner, qdrant, prometheus`.
- Kết quả đo (2026-12-15 23:57, sau CP5): **UP 10/10**. Lần đo trước (19:45) là 8/10 vì `agent-api`, `sandbox-runner` chưa có;
  `ScrapeDown` đã bắn đúng cho 2 job đó và tự hết khi service lên (~23:51, thấy trong panel trạng thái target).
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
- Với lưu lượng chat thật (`scripts/cp5_smoke.py`, 23:52–23:53): `availability_1h` = 1.0, `chats_1h` = 15 (đủ ngưỡng >= 10),
  `latency_p95_5m` = 6,56 s -> `AvailabilityLow` và `LatencyP95High` đều `inactive`, đúng. Chiều **bắn** của `AvailabilityLow`
  mới kiểm bằng promtool (50 % chat lỗi); `LatencyP95High` chưa kiểm chiều bắn (cần làm chậm agent-api > 20 s trong 5 phút).

### 7.4 Grafana (dashboard `day28-overview`, 19 panel, provisioning bằng file)
- Kiểm từng panel bằng chính truy vấn của panel (`scripts/cp6_check.py`, 23:57): **18/19 panel có dữ liệu thật** (19:54: 16/19).
  - Có dữ liệu: Targets UP, Phiên bản Gold, Độ tươi Gold, CDC delay, Availability 1h, Chi phí LLM 24h, Trạng thái target theo job,
    Độ trễ p95 (agent-api /chat + LiteLLM), Token vào/ra, Chi phí theo model, Ngân sách còn lại của virtual key, Gọi tool theo tên (MCP),
    Tool bị từ chối theo vai trò, Chat theo kết quả, Bước pipeline theo kết quả, Gold version + CDC delay, Sandbox runs, A2A tasks.
  - Trống: "Alert đang bắn" — **đúng**, vì không có alert nào bắn (lúc 19:54 nó có dữ liệu do `ScrapeDown` bắn cho 2 service chưa có).
- Đo lại phát hiện 2 panel hiển thị sai và đã sửa (mục 9, lỗi 9): ngân sách có series `+Inf` của master key; chi phí theo model lẫn
  8 series `MCP: ...` của gateway.
- Ảnh `evidence/cp6-grafana-overview.png` (khung 1 giờ): thấy đoạn pipeline DOWN 19:55–20:11 trong panel trạng thái target.
- Ảnh `evidence/cp6-grafana-10of10.png` (khung 30 phút, 23:56): agent-api, sandbox-runner DOWN -> UP; đợt chat 23:52–23:53.

### 7.5 Trace
- Langfuse (trace `agent-chat` + span tool; trace `litellm-acompletion`): **chưa có** — chờ `langfuse-web/worker`, `clickhouse`, `redis`.
  agent-api đã có (PR #10) và gửi header `traceparent` khi gọi gateway. Sau khi có Langfuse: bật callback trong `litellm/config.yaml`.
  RAM container lúc đo 8,5 / 11,7 GiB, còn ~3,2 GiB cho cụm Langfuse. **[cập nhật CP7]**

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
- 5 lần gọi `embed` bằng **master key** là pipeline `docs_embed` (Vai 1 đang dùng `LITELLM_MASTER_KEY`): không tốn tiền vì model
  cục bộ, nhưng không bị giới hạn ngân sách và không tách được theo key; đề nghị đổi sang key `embedder`.
- Kiểm soát chi phí: mỗi service một virtual key có `max_budget` và danh sách model riêng (`agent-api` gọi `embed` -> 403;
  `embedder` gọi `llm` -> 403, xem `evidence/cp1-core.txt` mục 2.2); Grafana có panel ngân sách còn lại theo key.
- Hạn chế: nếu đổi `LLM_MODEL` sang model chưa có trong bảng giá của LiteLLM thì spend ghi 0 — cần mở khối `model_info`
  trong `litellm/config.yaml` và khai giá.
- **[cập nhật CP7]**: thêm chi phí của 3 lần `make test` và tổng cuối cho toàn bộ quá trình (chạy lại 2 truy vấn trên).

---

## 9. Lỗi thật đã gặp và cách sửa

Phần Vai 2 (10 lỗi). Vai 1 và Vai 3 bổ sung phần của mình.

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
| 9 | Grafana: panel ngân sách có 1 đường không tên `+Inf`; panel chi phí theo model có 8 đường `MCP: mcp_data-read_crm`… luôn = 0 | Master key (không có `max_budget`) cũng xuất metric ngân sách; LiteLLM v1.111 ghi mỗi lần gọi tool qua `/mcp/` thành 1 "model". Chỉ lộ ra khi có lưu lượng thật từ agent-api | Lọc `{api_key_alias!=""}` và `{model!~"MCP: .*"}` trong truy vấn panel; Grafana tự nạp lại file | cp6 2.3 |
| 10 | Script kiểm CP4 in FAIL nhưng lệnh vẫn thành công | Script chỉ in tổng kết, không đặt mã thoát -> luôn exit 0; `make test`/CI sẽ báo xanh dù có ca hỏng (Vai 3 phát hiện khi review PR #9) | Kết thúc bằng `raise SystemExit(0 if results and all(results) else 1)` (chặn cả danh sách rỗng); kiểm 2 chiều: đạt -> 0, chèn 1 ca FAIL -> 1. Áp dụng cho cả script mới (`cp4_backend_authz.py`, `cp6_check.py`) | cp4 3.6 |

Bài học kiểm thử: bộ kiểm injection ban đầu báo FAIL giả vì tìm chuỗi `"R-"` (khớp với `DOC-VENDO**R-**07`); đã đổi sang regex
mã yêu cầu thật `\bR-\d{6,}`.

---

## 10. Hạn chế chưa làm / chưa kiểm chứng
_(điền)_

## 11. Đóng góp từng thành viên
_(điền — khớp `git log`)_
