# 7 chặng và checkpoint

Mỗi chặng kết thúc bằng **bằng chứng** (log/đầu ra thật) lưu trong `evidence/` (văn bản hoặc ảnh, không chứa bí mật). Làm tuần tự; chặng sau cần chặng trước.

## CP1 · Core
Postgres+pgvector (wal_level=logical, vai trò, schema), MinIO (3 bucket), Qdrant (có API key), `vllm-embedding` (embedding serving, 384 chiều), LiteLLM (alias `llm` và `embed`, virtual key có ngân sách).
Tự kiểm: `pg_isready`; `\dx` có `vector`; Qdrant từ chối khi thiếu `api-key`; LiteLLM `/health/liveliness` OK, key sai -> 401, một lệnh chat qua alias `llm` trả lời được; `POST /v1/embeddings` với model `embed` trả vector đúng 384 chiều và ghi spend; `/metrics/` có chuỗi `litellm_*`.
Bằng chứng: `evidence/cp1-core.txt`.

## CP2 · Dữ liệu và CDC
Bộ sinh dữ liệu xác định (hai lần chạy -> cùng checksum), nạp Postgres, Debezium connector `RUNNING`, ba topic `vin.*`, snapshot đủ dòng.
Tự kiểm: sửa `credit_vnd` một khách -> thấy sự kiện trong topic trong vài giây.

## CP3 · Lakehouse + Airflow
Pipeline 5 bước, hai DAG, contract YAML, lineage, quarantine, Qdrant `docs`.
Tự kiểm (đây là phần hay mất điểm):
1. Sửa nguồn -> trong ~1–2 phút `gold_version` tăng và `GET /facts/<id>` đổi.
2. Đặt `credit_vnd` vượt trần phân khúc -> DAG đỏ ở `contract_check`, `silver_to_gold` = upstream_failed, Gold **không** đổi, có quarantine. Sửa lại -> xanh, Gold công bố.
3. Xóa 1 khách -> biến mất khỏi Gold.
4. Chạy lại bronze 2 lần -> số dòng không đổi.
5. Tìm kiếm ngữ nghĩa "Ai được phê duyệt hạn mức tín dụng?" trả đúng tài liệu tín dụng.

## CP4 · Gateway, MCP, A2A
JWT dùng chung, 3 MCP server, `/mcp` trên LiteLLM chuyển tiếp JWT, research-agent.
Tự kiểm: `tools/list` thấy đủ công cụ; viewer gọi `read_erp` -> 403/từ chối ở **cả** backend và MCP trực tiếp; `create_credit_request` gọi 2 lần cùng key -> 1 dòng; agent card đọc được không cần token, gửi tác vụ cần token.

## CP5 · Agent
agent-api, bộ nhớ Postgres, duyệt người, sandbox-runner.
Tự kiểm: chạy [tests/ACCEPTANCE.md](../tests/ACCEPTANCE.md) từng case thủ công; restart `agent-api` rồi hỏi "khách hàng đó" vẫn đúng; sandbox tính tổng và báo lỗi thật khi gọi mạng.
Sau `make up` và khi pipeline đã công bố Gold và tài liệu, chạy `python scripts/cp5_smoke.py` để kiểm tra 10 ca CP5 qua API thật. Script dùng dữ liệu mẫu, tạo yêu cầu hạn mức thử nghiệm, gọi model theo ngân sách đã cấu hình và restart `agent-api` ở ca bộ nhớ.

## CP6 · Quan sát
Prometheus 10/10 target up, SLO rule nạp, Grafana dashboard >= 12 panel có dữ liệu, Langfuse thấy trace `agent-chat` với span tool và trace LiteLLM.
Tự kiểm: tắt `pipeline` -> alert `PipelineStalled`/`ScrapeDown` chuyển trạng thái; bật lại -> hết.
Phần Vai 3 chạy bằng `make up`. Langfuse tại `http://127.0.0.1:28109` khởi tạo dự án `Capstone Agent` và tài khoản `admin@vin-day28.example` với `LANGFUSE_ADMIN_PASSWORD` do `make init-env` sinh trong `.env`. Giữ các giá trị Langfuse khi dùng lại volume. Đặt `LANGFUSE_HOST` rỗng trong môi trường shell để chạy `agent-api` với tracing tắt.

Chạy `python scripts/cp6_smoke.py` khi các service sẵn sàng. Script gửi hai lượt chat đọc/tính toán trên cùng thread, đối chiếu quan hệ giữa trace, `CHAT` và các span công cụ qua API Langfuse, rồi kiểm target, rule và dữ liệu panel qua Prometheus. Trace chỉ lưu trường tương quan và trạng thái. URL để kiểm tra ảnh nằm ở các dòng `TRACE_URL=`.

## CP7 · Tích hợp và bàn giao
`make up` từ máy trống hoặc từ project với volume mới. Chạy `make test` đạt 10/10 ba lần liên tiếp, kiểm tra khóa trong log rồi hoàn tất báo cáo và demo. Xem [SUBMISSION.md](../SUBMISSION.md).

Có thể thử lần khởi động sạch bằng một project Compose mới với `make up PROJECT=vin-day28-cp7`, sau đó dùng cùng giá trị `PROJECT` trong ba lần `make test`. Chỉ chạy một stack trên dải cổng của lab tại một thời điểm. Ghi ID, thời gian và kết quả từng lần, kèm kiểm tra `make verify`, `make secret-scan` và [log CP7](../evidence/cp7-clean-run.txt).

## Gợi ý chia thời gian
CP1–CP2 làm song song theo vai; CP3 và CP4 song song; CP5 cần CP3+CP4; CP6 có thể làm sớm từng phần (thêm metrics ngay khi viết service).
