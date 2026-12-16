# Capstone Day 28 · Trợ lý dữ liệu nội bộ

Ứng dụng chạy bằng Docker Compose với dữ liệu CRM/ERP mẫu, trợ lý tiếng Việt và luồng duyệt hạn mức tín dụng.

## Bài toán

Một nhà phân phối thiết bị văn phòng cần trợ lý trả lời bằng tiếng Việt về khách hàng, đơn hàng, hạn mức tín dụng và chính sách nội bộ; được phép đề xuất **nâng hạn mức** nhưng chỉ ghi vào ERP sau khi người có quyền duyệt. Mọi câu trả lời phải đi qua dữ liệu thật của hệ thống (CRM/ERP -> CDC -> lakehouse Gold), có phân quyền, có vết (trace) và đo được (metrics).

## Kiến trúc hệ thống

```
Postgres(CRM,ERP) --Debezium--> Kafka --> Bronze -> Silver -> [contract] -> Gold -> publish   (Delta trên MinIO, Airflow điều phối)
Tài liệu chính sách --> embed (LiteLLM -> vLLM embedding) --> Qdrant (lọc theo vai trò)
Agent API (FastAPI + LangChain/LangGraph, nhớ hội thoại trong Postgres, duyệt người trước khi ghi)
   -> LiteLLM gateway (alias `llm` -> nhà cung cấp mô hình của nhóm: OpenRouter, OpenAI, Anthropic...) -> 3 MCP server (data / knowledge / actions) -> Postgres, Gold, Qdrant
   -> sandbox-runner (chạy Python lạ, không mạng) ; research-agent (A2A)
Prometheus + Grafana (SLO) ; Langfuse (+ClickHouse, Redis) trace
```

![Tổng quan kiến trúc](assets/diagrams/overview.png)

## Chạy từ máy mới

Cần Docker Compose, Git, GNU Make, Bash và Python 3.11 trở lên. Trên Windows, chạy các lệnh trong Git Bash. Cấp cho Docker ít nhất 12 GiB RAM, 6 CPU và chuẩn bị API key của mô hình hỗ trợ tool calling. [Hướng dẫn chuẩn bị máy](guides/00-SETUP-LAPTOP.md)

Để kiểm CP7 trước khi merge vào `main`, thêm `--branch feat/cp7-integration` vào lệnh clone.

```bash
git clone https://github.com/thanhtung578804/GD2-Track2-Day28-Capstone-Lab.git
cd GD2-Track2-Day28-Capstone-Lab
cp .llm.env.example .llm.env
# Điền LLM_API_KEY và LLM_MODEL trong .llm.env bằng trình soạn thảo.
make up
make test
```

`make up` sinh các khóa nội bộ, tải embedding nếu thiếu và chờ Docker Compose sẵn sàng. `make test` tự tạo môi trường Pytest trong `.work/`, chờ Airflow công bố Gold và lập chỉ mục tài liệu rồi chạy 10 ca thật. Bộ kiểm gọi LLM, tạo bản ghi hạn mức mẫu và restart `agent-api`. Dùng `make verify` để kiểm nhanh từng checkpoint và `make stop` để dừng stack, giữ volume.

## Cổng trên máy chạy

Tất cả cổng chỉ bind vào `127.0.0.1`. [Danh sách đầy đủ và healthcheck](docs/SERVICES.md)

| Cổng | Dịch vụ |
| --- | --- |
| `28101` | Agent API |
| `28102` | Airflow |
| `28103`, `28104` | MinIO API và Console |
| `28105`, `28106` | Grafana và Prometheus |
| `28107`, `28108`, `28109` | Qdrant, LiteLLM và Langfuse |
| `28111` | Research agent A2A |
| `28112`, `28113`, `28114` | MCP Data, Knowledge và Actions |
| `28115`, `28116` | Debezium Connect và Pipeline |

## Thành viên

| Thành viên | Phần phụ trách |
| --- | --- |
| Thanh Tùng (`thanhtung578804`) | Data, CDC, Lakehouse và Airflow |
| Phùng Quang Trà (`phungtr`) | Gateway, MCP, A2A, Prometheus và Grafana |
| Nguyễn Trọng Truyền (`truien`) | Compose, Agent API, Sandbox, Langfuse và kiểm thử tích hợp |

Xem [phân công](TEAM.md), [báo cáo nhóm](submission/REPORT.md) và [log CP7](evidence/cp7-clean-run.txt).

## Đọc theo thứ tự

1. [guides/00-SETUP-LAPTOP.md](guides/00-SETUP-LAPTOP.md) : máy, Docker, API key mô hình của nhóm, chia vai
2. [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), [docs/SERVICES.md](docs/SERVICES.md) : kiến trúc, danh sách service, cổng, phiên bản
3. [docs/DATA-SPEC.md](docs/DATA-SPEC.md), [docs/API-SPEC.md](docs/API-SPEC.md) : dữ liệu và hợp đồng API
4. [guides/PHASES.md](guides/PHASES.md) : 7 chặng với checkpoint tự kiểm
5. [pseudocode/](pseudocode/) : thuật toán từng thành phần (không phải code để chép)
6. [tests/ACCEPTANCE.md](tests/ACCEPTANCE.md) : 10 ca chấp nhận và cách chấm
7. [RUBRIC.md](RUBRIC.md), [SUBMISSION.md](SUBMISSION.md), [TROUBLESHOOTING.md](TROUBLESHOOTING.md)

## Quy trình làm việc

Một người tạo repo công khai của nhóm từ repo này (Use this template / fork), mời các bạn còn lại. Mỗi vai một nhánh, hợp nhất bằng Pull Request có review chéo (lịch sử commit là bằng chứng đóng góp). Điền [TEAM.md](TEAM.md). Không commit bí mật (`.env`, khóa mô hình): repo công khai, lộ khóa là bị trừ điểm nặng và khóa bị thu hồi.
