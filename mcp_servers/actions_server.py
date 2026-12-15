"""mcp-actions (127.0.0.1:28114): công cụ GHI duy nhất của hệ thống — tạo yêu cầu nâng hạn mức.

Ghi bằng role Postgres `agent_app` (chỉ INSERT erp.credit_requests). Idempotent theo `idempotency_key`.
"""


import hashlib
import re

from mcp.server.mcpserver import Context, MCPServer

from mcp_servers.common import Invalid, add_ops_routes, init_metrics, jsonable, pg, require, serve, tool_call

SERVER = "mcp-actions"
MAX_REQUESTED_VND = 5_000_000_000
ACCOUNT_RE = re.compile(r"^C-\d{1,12}$")

srv = MCPServer(
    name=SERVER,
    instructions="Công cụ ghi: tạo yêu cầu nâng hạn mức tín dụng (idempotent). Chỉ analyst/admin.",
)
add_ops_routes(srv)


def request_id_for(idempotency_key: str) -> str:
    """Mã R-<10 chữ số> suy ra xác định từ idempotency_key (cùng key -> cùng mã)."""
    n = int(hashlib.sha256(idempotency_key.encode("utf-8")).hexdigest()[:15], 16)
    return f"R-{1_000_000_000 + n % 9_000_000_000}"


def validate(account_id: str, requested_vnd: int, reason: str, idempotency_key: str) -> tuple[str, int, str, str]:
    account_id = (account_id or "").strip()
    reason = (reason or "").strip()
    key = idempotency_key or ""
    require(bool(ACCOUNT_RE.match(account_id)), "account_id phải có dạng C-<số>, ví dụ C-1001")
    require(isinstance(requested_vnd, int) and not isinstance(requested_vnd, bool),
            "requested_vnd phải là số nguyên VND")
    require(0 < requested_vnd <= MAX_REQUESTED_VND,
            f"requested_vnd phải trong khoảng 1..{MAX_REQUESTED_VND:,} VND".replace(",", "."))
    require(0 < len(reason) <= 500, "reason (lý do) không được rỗng và tối đa 500 ký tự")
    require(8 <= len(key) <= 80 and key == key.strip(), "idempotency_key phải dài 8..80 ký tự, không có khoảng trắng đầu/cuối")
    return account_id, requested_vnd, reason, key


@srv.tool()
async def create_credit_request(account_id: str, requested_vnd: int, reason: str, idempotency_key: str,
                                ctx: Context) -> dict:
    """Tạo MỘT yêu cầu nâng hạn mức tín dụng cho khách hàng (ghi vào ERP, trạng thái `submitted`).

    Khi nào dùng: chỉ khi người dùng yêu cầu rõ ràng tạo/nâng hạn mức và đã có đủ mã khách hàng,
    số tiền và lý do; agent-api phải có người duyệt đồng ý trước khi gọi. KHÔNG dùng cho câu hỏi
    nghiên cứu/tra cứu. Nếu người dùng gửi lại đúng yêu cầu cũ, hãy GỌI LẠI công cụ này với cùng
    idempotency_key: hệ thống trả lại đúng mã cũ (`idempotent_replay=true`), không tạo bản ghi mới.

    Tham số:
    - account_id: mã khách hàng dạng `C-<số>` (phải tồn tại trong CRM).
    - requested_vnd: số tiền đề nghị (VND, số nguyên), 0 < requested_vnd <= 5.000.000.000.
    - reason: lý do nghiệp vụ, không rỗng.
    - idempotency_key: 8..80 ký tự, cố định cho cùng một yêu cầu.

    Quyền: analyst, admin. Viewer bị từ chối.
    Trả về: {request_id (R-<số>), status, created, idempotent_replay, account_id, requested_vnd}.
    """
    async with tool_call(ctx, SERVER, "create_credit_request"):
        account_id, requested_vnd, reason, key = validate(account_id, requested_vnd, reason, idempotency_key)
        request_id = request_id_for(key)
        async with pg() as conn:
            cur = await conn.execute("SELECT 1 FROM crm.accounts WHERE id = %s", (account_id,))
            if await cur.fetchone() is None:
                raise Invalid(f"Không tìm thấy khách hàng {account_id} trong CRM; không tạo yêu cầu.")
            cur = await conn.execute(
                """INSERT INTO erp.credit_requests (id, account_id, requested_vnd, reason, status, idempotency_key)
                   VALUES (%s, %s, %s, %s, 'submitted', %s)
                   ON CONFLICT (idempotency_key) DO NOTHING
                   RETURNING id, status""",
                (request_id, account_id, requested_vnd, reason, key),
            )
            row = await cur.fetchone()
            if row is not None:
                return {"request_id": row["id"], "status": row["status"], "created": True,
                        "idempotent_replay": False, "account_id": account_id, "requested_vnd": requested_vnd}
            cur = await conn.execute(
                "SELECT id, account_id, requested_vnd, reason, status FROM erp.credit_requests WHERE idempotency_key = %s",
                (key,),
            )
            old = jsonable(await cur.fetchone())
        if (old["account_id"], old["requested_vnd"], old["reason"]) != (account_id, requested_vnd, reason):
            raise Invalid("idempotency_key này đã dùng cho một yêu cầu KHÁC (khác khách/số tiền/lý do); "
                          "không ghi đè. Hãy dùng key mới cho yêu cầu mới.")
        return {"request_id": old["id"], "status": old["status"], "created": False, "idempotent_replay": True,
                "account_id": account_id, "requested_vnd": requested_vnd}


init_metrics(SERVER, ["create_credit_request"])

if __name__ == "__main__":
    serve(srv)
