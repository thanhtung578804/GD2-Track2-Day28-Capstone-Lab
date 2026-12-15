import base64
import json
import time

import jwt
import pytest

from shared import auth

SECRET = "x" * 32


def _b64(obj: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(obj).encode()).rstrip(b"=").decode()


def test_issue_verify_roundtrip():
    claims = auth.verify(auth.issue("analyst", "analyst", ttl=60, secret=SECRET), secret=SECRET)
    assert claims["sub"] == "analyst"
    assert claims["role"] == "analyst"
    assert claims["iss"] == "vin-day28"
    assert claims["exp"] - claims["iat"] == 60


def test_alg_none_rejected():
    now = int(time.time())
    payload = {"iss": "vin-day28", "sub": "x", "role": "admin", "iat": now, "exp": now + 60}
    forged = f"{_b64({'alg': 'none', 'typ': 'JWT'})}.{_b64(payload)}."
    with pytest.raises(auth.AuthError):
        auth.verify(forged, secret=SECRET)


def test_wrong_secret_rejected():
    token = auth.issue("a", "admin", secret="y" * 32)
    with pytest.raises(auth.AuthError):
        auth.verify(token, secret=SECRET)


def test_expired_rejected():
    now = int(time.time())
    token = jwt.encode(
        {"iss": "vin-day28", "sub": "a", "role": "viewer", "iat": now - 120, "exp": now - 60},
        SECRET, algorithm="HS256",
    )
    with pytest.raises(auth.AuthError):
        auth.verify(token, secret=SECRET)


def test_wrong_issuer_rejected():
    now = int(time.time())
    token = jwt.encode(
        {"iss": "other", "sub": "a", "role": "viewer", "iat": now, "exp": now + 60},
        SECRET, algorithm="HS256",
    )
    with pytest.raises(auth.AuthError):
        auth.verify(token, secret=SECRET)


@pytest.mark.parametrize("missing", ["exp", "sub", "role"])
def test_missing_claim_rejected(missing):
    now = int(time.time())
    payload = {"iss": "vin-day28", "sub": "a", "role": "viewer", "iat": now, "exp": now + 60}
    del payload[missing]
    token = jwt.encode(payload, SECRET, algorithm="HS256")
    with pytest.raises(auth.AuthError):
        auth.verify(token, secret=SECRET)


def test_unknown_role_forbidden():
    now = int(time.time())
    token = jwt.encode(
        {"iss": "vin-day28", "sub": "a", "role": "root", "iat": now, "exp": now + 60},
        SECRET, algorithm="HS256",
    )
    with pytest.raises(auth.ForbiddenError):
        auth.verify(token, secret=SECRET)


def test_issue_rejects_unknown_role_and_short_secret():
    with pytest.raises(ValueError):
        auth.issue("a", "root", secret=SECRET)
    with pytest.raises(RuntimeError):
        auth.issue("a", "viewer", secret="short")


@pytest.mark.parametrize("header", [None, "", "Basic abc", "Bearer ", "token-only"])
def test_bearer_token_malformed(header):
    with pytest.raises(auth.AuthError):
        auth.bearer_token(header)


def test_verify_header():
    token = auth.issue("v", "viewer", secret=SECRET)
    assert auth.verify_header(f"Bearer {token}", secret=SECRET)["role"] == "viewer"


@pytest.mark.parametrize(
    "role,tool,ok",
    [
        ("viewer", "read_crm", True),
        ("viewer", "read_erp", False),
        ("viewer", "create_credit_request", False),
        ("viewer", "ask_research_agent", False),
        ("viewer", "run_python", True),
        ("analyst", "read_erp", True),
        ("analyst", "create_credit_request", True),
        ("research", "search_documents", True),
        ("research", "get_document", True),
        ("research", "describe_dataset", True),
        ("research", "read_crm", False),
        ("research", "create_credit_request", False),
        ("admin", "unknown_tool", False),
    ],
)
def test_tool_matrix(role, tool, ok):
    assert auth.can_use_tool(role, tool) is ok


def test_require_tool_raises():
    with pytest.raises(auth.ForbiddenError):
        auth.require_tool({"role": "viewer"}, "read_erp")
    auth.require_tool({"role": "analyst"}, "read_erp")


def test_allowed_doc_roles():
    assert auth.allowed_doc_roles("viewer") == ["viewer"]
    assert auth.allowed_doc_roles("analyst") == ["viewer", "analyst"]
    assert auth.allowed_doc_roles("admin") == ["viewer", "analyst", "admin"]
    assert auth.allowed_doc_roles("research") == ["viewer", "analyst"]
    with pytest.raises(auth.ForbiddenError):
        auth.allowed_doc_roles("root")


def test_qdrant_role_filter():
    f = auth.qdrant_role_filter("viewer", category="credit")
    assert f == {
        "must": [
            {"key": "min_role", "match": {"any": ["viewer"]}},
            {"key": "category", "match": {"value": "credit"}},
        ]
    }
