"""mcp-data (127.0.0.1:28112): công cụ CHỈ ĐỌC cho dữ liệu CRM/ERP (Postgres) và Gold/lineage (pipeline API).

CRM/ERP đọc bằng role `agent_app`. Gold và lineage đọc qua API của pipeline (bearer PIPELINE_TOKEN),
mọi kết quả Gold kèm `gold_version`.
"""

import os
import re

import httpx
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from mcp_servers.common import (
    Invalid, add_ops_routes, clamp_limit, init_metrics, jsonable, pg, require, serve, tool_call,
)

SERVER = "mcp-data"
ACCOUNT_RE = re.compile(r"^C-\d{1,12}$")
SEGMENTS = ("sme", "mid", "enterprise")
ORDER_STATUS = ("draft", "confirmed", "paid")
CREDIT_STATUS = ("submitted", "approved", "rejected")
PIPELINE_URL = os.environ.get("PIPELINE_URL", "http://pipeline:8000").rstrip("/")

# Danh mục dữ liệu cho describe_dataset. confirmed_total_vnd theo docs/DECISIONS.md: confirmed + paid.
DATASETS = {
    "crm.accounts": {
        "layer": "nguồn (Postgres CRM)", "tool": "read_crm",
        "description": "Khách hàng doanh nghiệp: tên, vùng, phân khúc, trạng thái, hạn mức tín dụng hiện tại.",
        "columns": {"id": "mã khách C-<số>", "display_name": "tên công ty", "region": "vùng",
                    "segment": "sme|mid|enterprise", "status": "active|paused|pending",
                    "credit_vnd": "hạn mức tín dụng (VND)", "updated_at": "thời điểm cập nhật"},
    },
    "erp.orders": {
        "layer": "nguồn (Postgres ERP)", "tool": "read_erp(kind=orders)",
        "description": "Đơn hàng của khách.",
        "columns": {"id": "mã đơn O-<...>", "account_id": "mã khách", "amount_vnd": "giá trị (VND)",
                    "status": "draft|confirmed|paid", "updated_at": "thời điểm cập nhật"},
    },
    "erp.credit_requests": {
        "layer": "nguồn (Postgres ERP)", "tool": "read_erp(kind=credit_requests)",
        "description": "Yêu cầu nâng hạn mức tín dụng.",
        "columns": {"id": "mã yêu cầu R-<số>", "account_id": "mã khách", "requested_vnd": "số tiền đề nghị (VND)",
                    "reason": "lý do", "status": "submitted|approved|rejected", "updated_at": "thời điểm cập nhật"},
    },
    "gold.account_facts": {
        "layer": "Gold (Delta trên MinIO, đã công bố)", "tool": "query_gold(view=account_facts, account_id)",
        "description": "Mỗi khách: hạn mức, số đơn xác nhận, tổng giá trị xác nhận (confirmed_total_vnd = tổng "
                       "amount_vnd của đơn confirmed + paid), số yêu cầu hạn mức đang mở. Kèm gold_version.",
    },
    "gold.region_summary": {
        "layer": "Gold (Delta trên MinIO, đã công bố)", "tool": "query_gold(view=region_summary)",
        "description": "Tổng hợp theo vùng. Kèm gold_version.",
    },
}
_PG_TABLES = {"crm.accounts", "erp.orders", "erp.credit_requests"}

srv = MCPServer(
    name=SERVER,
    instructions="Công cụ chỉ đọc: CRM, ERP (Postgres) và Gold/lineage (pipeline). Không có công cụ ghi.",
)
add_ops_routes(srv)


async def _pipeline_get(path: str, params: dict | None = None) -> httpx.Response:
    token = os.environ.get("PIPELINE_TOKEN", "")
    async with httpx.AsyncClient(timeout=10) as client:
        return await client.get(PIPELINE_URL + path, params=params, headers={"Authorization": f"Bearer {token}"})


def _check_account_id(account_id: str | None) -> str | None:
    if account_id is None:
        return None
    account_id = account_id.strip()
    require(bool(ACCOUNT_RE.match(account_id)), "account_id phải có dạng C-<số>, ví dụ C-1001")
    return account_id


@srv.tool()
async def describe_dataset(ctx: Context, name: str | None = None) -> dict:
    """Mô tả các bộ dữ liệu có thể truy vấn và công cụ dùng để đọc chúng.

    Khi nào dùng: khi chưa rõ dữ liệu nào trả lời được câu hỏi, hoặc cần biết ý nghĩa cột
    (ví dụ định nghĩa confirmed_total_vnd). Không có `name` -> liệt kê tất cả bộ dữ liệu.
    Tham số: name (tùy chọn) một trong: crm.accounts, erp.orders, erp.credit_requests,
    gold.account_facts, gold.region_summary.
    Quyền: viewer, analyst, admin, research.
    """
    async with tool_call(ctx, SERVER, "describe_dataset"):
        if name is None:
            return {"datasets": [{"name": n, "layer": d["layer"], "description": d["description"], "tool": d["tool"]}
                                 for n, d in DATASETS.items()]}
        require(name in DATASETS, f"name phải là một trong: {', '.join(DATASETS)}")
        info = {"name": name, **DATASETS[name]}
        if name in _PG_TABLES:
            async with pg() as conn:
                cur = await conn.execute(f"SELECT count(*) AS n FROM {name}")  # name lấy từ danh mục cố định
                info["row_count"] = (await cur.fetchone())["n"]
        else:
            try:
                resp = await _pipeline_get("/tables")
                resp.raise_for_status()
                info["delta_tables"] = resp.json()
            except httpx.HTTPError as exc:
                info["note"] = f"Chưa đọc được thông tin bảng Delta từ pipeline ({type(exc).__name__})."
        return info


@srv.tool()
async def read_crm(ctx: Context, account_id: str | None = None, region: str | None = None,
                   segment: str | None = None, limit: int | None = 20) -> dict:
    """Đọc khách hàng từ CRM (dữ liệu nguồn, cập nhật tức thời): tên, vùng, phân khúc, trạng thái, hạn mức.

    Khi nào dùng: câu hỏi về thông tin/hạn mức tín dụng hiện tại của khách, hoặc liệt kê khách
    theo vùng/phân khúc. Doanh thu/đơn đã tổng hợp thì dùng query_gold.
    Tham số (đều tùy chọn): account_id dạng C-<số>; region (tên vùng, không phân biệt hoa thường);
    segment ∈ sme|mid|enterprise; limit 1..100 (mặc định 20).
    Quyền: viewer, analyst, admin.
    """
    async with tool_call(ctx, SERVER, "read_crm"):
        account_id = _check_account_id(account_id)
        n = clamp_limit(limit)
        where, args = [], []
        if account_id:
            where.append("id = %s"); args.append(account_id)
        if region:
            require(len(region) <= 64, "region tối đa 64 ký tự")
            where.append("lower(region) = lower(%s)"); args.append(region.strip())
        if segment:
            require(segment in SEGMENTS, f"segment phải là một trong {SEGMENTS}")
            where.append("segment = %s"); args.append(segment)
        sql = ("SELECT id AS account_id, display_name, region, segment, status, credit_vnd, updated_at "
               "FROM crm.accounts" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY id LIMIT %s")
        async with pg() as conn:
            cur = await conn.execute(sql, (*args, n))
            rows = [jsonable(r) for r in await cur.fetchall()]
        out = {"source": "crm.accounts", "count": len(rows), "rows": rows}
        if not rows:
            out["note"] = "Không có khách hàng nào khớp điều kiện."
        return out


@srv.tool()
async def read_erp(ctx: Context, account_id: str | None = None, kind: str = "orders",
                   status: str | None = None, limit: int | None = 20) -> dict:
    """Đọc đơn hàng hoặc yêu cầu hạn mức từ ERP (dữ liệu nguồn).

    Khi nào dùng: liệt kê/kiểm tra đơn hàng (kind=orders) hoặc yêu cầu nâng hạn mức
    (kind=credit_requests) của khách. Không dùng để thay cho create_credit_request.
    Tham số: account_id (tùy chọn, C-<số>); kind ∈ orders|credit_requests (mặc định orders);
    status (tùy chọn): orders ∈ draft|confirmed|paid, credit_requests ∈ submitted|approved|rejected;
    limit 1..100 (mặc định 20). Trả kèm tổng số tiền của các dòng trả về.
    Quyền: analyst, admin. Viewer bị từ chối (không được xem ERP).
    """
    async with tool_call(ctx, SERVER, "read_erp"):
        account_id = _check_account_id(account_id)
        n = clamp_limit(limit)
        require(kind in ("orders", "credit_requests"), "kind phải là orders hoặc credit_requests")
        allowed = ORDER_STATUS if kind == "orders" else CREDIT_STATUS
        if status is not None:
            require(status in allowed, f"status của {kind} phải là một trong {allowed}")
        if kind == "orders":
            cols, amount = "id, account_id, amount_vnd, status, updated_at", "amount_vnd"
        else:
            cols, amount = "id, account_id, requested_vnd, reason, status, updated_at", "requested_vnd"
        where, args = [], []
        if account_id:
            where.append("account_id = %s"); args.append(account_id)
        if status:
            where.append("status = %s"); args.append(status)
        sql = (f"SELECT {cols} FROM erp.{kind}" + (" WHERE " + " AND ".join(where) if where else "")
               + " ORDER BY updated_at DESC, id LIMIT %s")
        async with pg() as conn:
            cur = await conn.execute(sql, (*args, n))
            rows = [jsonable(r) for r in await cur.fetchall()]
        return {"source": f"erp.{kind}", "count": len(rows), f"total_{amount}": sum(r[amount] for r in rows),
                "rows": rows}


@srv.tool()
async def query_gold(ctx: Context, view: str = "account_facts", account_id: str | None = None) -> dict:
    """Đọc tầng Gold ĐÃ CÔNG BỐ (số liệu tổng hợp từ pipeline), luôn kèm `gold_version`.

    Khi nào dùng: doanh thu/tổng giá trị đơn xác nhận (confirmed_total_vnd), số đơn xác nhận,
    số yêu cầu đang mở của một khách (view=account_facts, cần account_id), hoặc tổng hợp theo
    vùng (view=region_summary). Khi trả lời phải nêu gold_version.
    Tham số: view ∈ account_facts|region_summary; account_id dạng C-<số> (bắt buộc với account_facts).
    Quyền: viewer, analyst, admin.
    """
    async with tool_call(ctx, SERVER, "query_gold"):
        require(view in ("account_facts", "region_summary"), "view phải là account_facts hoặc region_summary")
        if view == "account_facts":
            account_id = _check_account_id(account_id)
            require(account_id is not None, "account_facts cần account_id (C-<số>)")
            resp = await _pipeline_get(f"/facts/{account_id}")
            if resp.status_code == 404:
                raise Invalid(f"Gold không có dữ liệu cho {account_id} (khách không tồn tại hoặc chưa được công bố).")
        else:
            resp = await _pipeline_get("/gold/region_summary")
        resp.raise_for_status()
        data = resp.json()
        version = data.get("gold_version") if isinstance(data, dict) else None
        if version is None:
            pub = await _pipeline_get("/publication")
            pub.raise_for_status()
            version = pub.json().get("gold_version")
        if version is None:
            raise ToolError("Pipeline chưa công bố phiên bản Gold nào; chưa có số liệu Gold để trả lời.")
        return {"view": view, "gold_version": version, "data": data}


@srv.tool()
async def get_lineage(ctx: Context, limit: int = 10) -> dict:
    """Đọc các sự kiện lineage (OpenLineage) gần nhất của pipeline: bước nào chạy, kết quả, số dòng đầu ra.

    Khi nào dùng: khi cần cho biết dữ liệu Gold lấy từ đâu/phiên bản nào, hoặc pipeline chạy gần đây ra sao.
    Tham số: limit 1..50 (mặc định 10).
    Quyền: viewer, analyst, admin.
    """
    async with tool_call(ctx, SERVER, "get_lineage"):
        n = clamp_limit(limit, default=10, maximum=50)
        resp = await _pipeline_get("/lineage/events", {"limit": n})
        resp.raise_for_status()
        data = resp.json()  # pipeline trả {"events": [...]}
        events = data.get("events", []) if isinstance(data, dict) else data
        return {"limit": n, "count": len(events), "events": events}


init_metrics(SERVER, ["describe_dataset", "read_crm", "read_erp", "query_gold", "get_lineage"])

if __name__ == "__main__":
    serve(srv)
