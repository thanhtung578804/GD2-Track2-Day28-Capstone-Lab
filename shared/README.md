# shared/: JWT, quyền công cụ, tên metric

Do Vai 2 sở hữu. Vai 1 (`pipeline`) và Vai 3 (`agent-api`, `sandbox-runner`) import từ đây. Không tự viết lại logic JWT hay gõ tay tên metric.

## Dùng trong service

Build Docker với context là gốc repo để copy được `shared/`:

```dockerfile
# compose: build: { context: ., dockerfile: agent-api/Dockerfile }
COPY shared/ /app/shared/
RUN pip install -r /app/shared/requirements.txt
ENV PYTHONPATH=/app
```

```python
from shared import auth, metrics

claims = auth.verify_header(request.headers.get("Authorization"))  # 401: AuthError, 403: ForbiddenError
auth.require_tool(claims, "read_erp")                              # 403 nếu vai trò không được phép
token = auth.issue("research-agent", "research", ttl=120)          # đọc JWT_SECRET từ env

Counter(metrics.AGENT_CHATS_TOTAL, "...", ["outcome"])
```

`AuthError.status_code == 401`, `ForbiddenError.status_code == 403`. Thông điệp lỗi không chứa token.

## Hợp đồng

| Mục | Giá trị |
|---|---|
| Thuật toán | chỉ `HS256` (token `alg=none` hoặc thuật toán khác đều bị từ chối) |
| `iss` | `vin-day28` |
| Claim bắt buộc | `iss`, `sub`, `role`, `iat`, `exp` |
| Vai trò | `viewer`, `analyst`, `admin`, `research` |
| Secret | env `JWT_SECRET`, tối thiểu 24 ký tự |
| Ma trận tool | `auth.TOOL_ROLES`, đúng bảng trong [docs/API-SPEC.md](../docs/API-SPEC.md). Tool lạ thì từ chối |
| Lọc tài liệu | `auth.qdrant_role_filter(role, category)` đưa thẳng vào `filter` của truy vấn Qdrant, không lọc sau |

## Các quyết định Vai 2 đề xuất (cần Vai 1 và Vai 3 xác nhận khi review)

1. **`research` xem tài liệu tới mức `analyst`.** Chỉ analyst/admin được gọi `ask_research_agent`, nên research agent không cần thấy tài liệu `admin`.
2. **Bước `bronze` luôn đếm `outcome="ok"` kể cả khi `changed=false`.** Alert `PipelineStalled` dựa trên nhịp tim này. Nếu lần chạy không có thay đổi mà không đếm `ok`, alert sẽ báo sai khi hệ nhàn rỗi.
3. **`outcome` của `day28_pipeline_steps_total`:** `ok`, `failed` (contract vi phạm, HTTP 422), `error` (ngoại lệ). `PipelineErrors` bắt `failed|error`.
4. **`outcome` của `day28_agent_chats_total`:** `ok`, `approval_required`, `error`. Availability tính `approval_required` là thành công.
5. Nhóm thêm 3 metric `day28_mcp_*` cho panel Grafana "gọi tool theo tên" và "tool bị từ chối theo vai trò".

## Kiểm thử

```bash
pip install -r shared/requirements.txt pytest
python -m pytest -q shared/tests
```
