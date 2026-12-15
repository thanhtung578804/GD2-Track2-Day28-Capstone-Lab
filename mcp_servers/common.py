"""Phần dùng chung của các MCP server (Vai 2).

- Cổng HTTP: mọi request vào /mcp phải có JWT hợp lệ (401/403 trước khi tới MCP).
- Trong từng tool: đọc lại JWT từ chính request HTTP (không tin tham số tool hay backend),
  kiểm TOOL_ROLES, đếm metric theo tool/kết quả, đổi lỗi hạ tầng thành thông điệp rõ ràng.
- /health và /metrics không cần token (docs/DECISIONS.md mục 7).
"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
import psycopg
import uvicorn
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from psycopg.rows import dict_row
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from shared import auth
from shared import metrics as M

log = logging.getLogger("mcp")

TOOL_CALLS = Counter(M.MCP_TOOL_CALLS_TOTAL, "Số lần gọi tool MCP", ["server", "tool", "outcome"])
TOOL_DENIED = Counter(M.MCP_TOOL_DENIED_TOTAL, "Số lần tool bị từ chối theo vai trò", ["server", "tool", "role"])
TOOL_SECONDS = Histogram(M.MCP_TOOL_SECONDS, "Thời gian chạy tool MCP", ["server", "tool"])


class Invalid(ToolError):
    """Tham số sai hoặc dữ liệu không tồn tại: mô hình nên sửa tham số rồi gọi lại."""


def init_metrics(server: str, tools: list[str]) -> None:
    """Tạo sẵn series để Grafana có dữ liệu ngay từ đầu."""
    for tool in tools:
        for outcome in M.TOOL_OUTCOMES:
            TOOL_CALLS.labels(server, tool, outcome).inc(0)


def _claims(ctx: Context) -> dict[str, Any]:
    request = ctx.request_context.request
    header = request.headers.get("authorization") if request is not None else None
    try:
        return auth.verify_header(header)
    except (auth.AuthError, auth.ForbiddenError) as exc:
        raise ToolError(f"TỪ CHỐI: {exc}") from exc


@asynccontextmanager
async def tool_call(ctx: Context, server: str, tool: str) -> AsyncIterator[dict[str, Any]]:
    """Bọc thân một tool: xác thực + phân quyền + metric + đổi lỗi hạ tầng thành ToolError."""
    start = time.perf_counter()
    outcome = "error"
    try:
        outcome = "denied"
        claims = _claims(ctx)
        role = claims["role"]
        if not auth.can_use_tool(role, tool):
            TOOL_DENIED.labels(server, tool, role).inc()
            raise ToolError(f"TỪ CHỐI: vai trò '{role}' không được dùng công cụ {tool}.")
        outcome = "error"
        yield claims
        outcome = "ok"
    except Invalid:
        outcome = "invalid"
        raise
    except ToolError:
        raise
    except psycopg.Error as exc:
        log.warning("tool %s: lỗi Postgres %s", tool, type(exc).__name__)
        raise ToolError(f"Lỗi cơ sở dữ liệu khi chạy {tool} ({type(exc).__name__}). Hãy báo lỗi này cho người dùng.") from exc
    except httpx.HTTPError as exc:
        log.warning("tool %s: lỗi gọi dịch vụ %s", tool, type(exc).__name__)
        raise ToolError(f"Không gọi được dịch vụ phụ thuộc khi chạy {tool} ({type(exc).__name__}). Hãy báo lỗi này cho người dùng.") from exc
    finally:
        TOOL_CALLS.labels(server, tool, outcome).inc()
        TOOL_SECONDS.labels(server, tool).observe(time.perf_counter() - start)


def require(cond: bool, message: str) -> None:
    if not cond:
        raise Invalid(message)


def clamp_limit(limit: int | None, default: int = 20, maximum: int = 100) -> int:
    if limit is None:
        return default
    require(isinstance(limit, int) and 1 <= limit <= maximum, f"limit phải là số nguyên trong 1..{maximum}")
    return limit


@asynccontextmanager
async def pg() -> AsyncIterator[psycopg.AsyncConnection]:
    """Kết nối Postgres theo biến PG* (PGHOST, PGDATABASE, PGUSER=agent_app, PGPASSWORD)."""
    conn = await psycopg.AsyncConnection.connect(autocommit=True, row_factory=dict_row, connect_timeout=5)
    try:
        yield conn
    finally:
        await conn.close()


def jsonable(row: dict[str, Any]) -> dict[str, Any]:
    return {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in row.items()}


class JWTGate:
    """ASGI middleware: /mcp bắt buộc JWT hợp lệ. Lỗi token -> 401, vai trò lạ -> 403."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope["type"] == "http" and scope["path"].startswith("/mcp"):
            header = next((v.decode() for k, v in scope["headers"] if k == b"authorization"), None)
            try:
                auth.verify_header(header)
            except (auth.AuthError, auth.ForbiddenError) as exc:
                resp = JSONResponse({"error": str(exc)}, status_code=exc.status_code,
                                    headers={"WWW-Authenticate": "Bearer"})
                await resp(scope, receive, send)
                return
        await self.app(scope, receive, send)


def add_ops_routes(srv: MCPServer) -> None:
    @srv.custom_route("/health", methods=["GET"])
    async def health(_: Request) -> Response:
        return JSONResponse({"status": "ok"})

    @srv.custom_route("/metrics", methods=["GET"])
    async def metrics(_: Request) -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


def serve(srv: MCPServer) -> None:
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"))
    # host=0.0.0.0: tắt chặn DNS-rebinding mặc định cho localhost, vì client gọi bằng tên service (mcp-data:8000).
    app = JWTGate(srv.streamable_http_app(stateless_http=True, json_response=True, host="0.0.0.0"))
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8000")), log_level="info",
                access_log=False, proxy_headers=False)
