"""JWT dùng chung (HS256) và ma trận quyền công cụ — theo docs/API-SPEC.md.

Dùng ở: agent-api (lớp 1), từng MCP server (lớp 2, tự kiểm lại), research-agent, pipeline.
Không bao giờ log token hay JWT_SECRET.
"""

from __future__ import annotations

import os
import time
from typing import Any

import jwt

ISSUER = "vin-day28"
ALGORITHM = "HS256"
MIN_SECRET_LEN = 24

ROLES: frozenset[str] = frozenset({"viewer", "analyst", "admin", "research"})

_ALL = ROLES
_HUMANS = frozenset({"viewer", "analyst", "admin"})
_WRITERS = frozenset({"analyst", "admin"})

# Ma trận quyền công cụ (docs/API-SPEC.md). Tool không có trong bảng -> từ chối.
TOOL_ROLES: dict[str, frozenset[str]] = {
    "describe_dataset": _ALL,
    "read_crm": _HUMANS,
    "read_erp": _WRITERS,
    "query_gold": _HUMANS,
    "get_lineage": _HUMANS,
    "search_documents": _ALL,
    "get_document": _ALL,
    "create_credit_request": _WRITERS,
    "run_python": _HUMANS,
    "ask_research_agent": _WRITERS,
}

# Thứ bậc tài liệu: viewer < analyst < admin.
# `research` chỉ được analyst/admin gọi (ask_research_agent) nên xem tới mức analyst, không bao giờ admin.
DOC_ROLE_ORDER: tuple[str, ...] = ("viewer", "analyst", "admin")
_DOC_RANK: dict[str, int] = {"viewer": 0, "analyst": 1, "admin": 2, "research": 1}


class AuthError(Exception):
    """Token thiếu, sai chữ ký, hết hạn, sai issuer hoặc thiếu claim -> HTTP 401."""

    status_code = 401


class ForbiddenError(Exception):
    """Token hợp lệ nhưng vai trò không được phép -> HTTP 403."""

    status_code = 403


def _secret(secret: str | None) -> str:
    key = secret if secret is not None else os.environ.get("JWT_SECRET", "")
    if len(key) < MIN_SECRET_LEN:
        raise RuntimeError(f"JWT_SECRET chưa đặt hoặc ngắn hơn {MIN_SECRET_LEN} ký tự")
    return key


def issue(sub: str, role: str, ttl: int = 3600, *, secret: str | None = None) -> str:
    """Ký JWT HS256 {iss, sub, role, iat, exp = iat + ttl}."""
    if role not in ROLES:
        raise ValueError(f"role không hợp lệ: {role!r}")
    if not sub:
        raise ValueError("sub không được rỗng")
    if ttl <= 0:
        raise ValueError("ttl phải > 0")
    now = int(time.time())
    claims = {"iss": ISSUER, "sub": sub, "role": role, "iat": now, "exp": now + ttl}
    return jwt.encode(claims, _secret(secret), algorithm=ALGORITHM)


def bearer_token(header_value: str | None) -> str:
    """Tách token từ header `Authorization: Bearer <token>`."""
    if not header_value:
        raise AuthError("thiếu header Authorization")
    scheme, _, token = header_value.strip().partition(" ")
    token = token.strip()
    if scheme.lower() != "bearer" or not token:
        raise AuthError("Authorization phải có dạng 'Bearer <token>'")
    return token


def verify(token: str, *, secret: str | None = None, leeway: int = 0) -> dict[str, Any]:
    """Kiểm JWT: chỉ nhận HS256 (không nhận `none`), đúng issuer, bắt buộc exp/sub/role.

    Trả về claims. Lỗi token -> AuthError (401); role lạ -> ForbiddenError (403).
    """
    if not token:
        raise AuthError("thiếu token")
    try:
        claims = jwt.decode(
            token,
            _secret(secret),
            algorithms=[ALGORITHM],
            issuer=ISSUER,
            leeway=leeway,
            options={"require": ["iss", "sub", "role", "iat", "exp"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise AuthError("token đã hết hạn") from exc
    except jwt.InvalidTokenError as exc:
        raise AuthError(f"token không hợp lệ: {type(exc).__name__}") from exc
    if claims.get("role") not in ROLES:
        raise ForbiddenError("vai trò không được hỗ trợ")
    return claims


def verify_header(header_value: str | None, *, secret: str | None = None) -> dict[str, Any]:
    """Tiện ích: `verify(bearer_token(header))`."""
    return verify(bearer_token(header_value), secret=secret)


def can_use_tool(role: str, tool: str) -> bool:
    return role in TOOL_ROLES.get(tool, frozenset())


def require_tool(claims: dict[str, Any], tool: str) -> None:
    """Raise ForbiddenError nếu vai trò trong claims không được gọi tool."""
    if not can_use_tool(claims.get("role", ""), tool):
        raise ForbiddenError(f"vai trò {claims.get('role')!r} không được gọi {tool}")


def allowed_doc_roles(role: str) -> list[str]:
    """Các giá trị `min_role` mà vai trò này được thấy — dùng trong filter Qdrant (`match.any`)."""
    if role not in _DOC_RANK:
        raise ForbiddenError("vai trò không được hỗ trợ")
    rank = _DOC_RANK[role]
    return [r for r in DOC_ROLE_ORDER if _DOC_RANK[r] <= rank]


def qdrant_role_filter(role: str, category: str | None = None) -> dict[str, Any]:
    """Filter Qdrant dạng JSON/REST: lọc `min_role` ngay trong truy vấn (không lọc sau)."""
    must: list[dict[str, Any]] = [{"key": "min_role", "match": {"any": allowed_doc_roles(role)}}]
    if category:
        must.append({"key": "category", "match": {"value": category}})
    return {"must": must}
