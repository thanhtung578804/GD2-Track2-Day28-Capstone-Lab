"""CP5 Agent API with JWT authorization and Postgres-backed conversations."""

import hmac
import logging
import os
import secrets
import time
from contextlib import asynccontextmanager
from typing import Annotated, Any, Literal
from uuid import uuid4

import httpx
import psycopg
from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.types import Command
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from psycopg.conninfo import make_conninfo
from pydantic import BaseModel, Field, StringConstraints

from agent_api.backends import Backends, Caller, ToolError
from agent_api.tracing import langfuse_tracer, observation, record_outcome, trace_attributes
from agent_api.workflow import SYSTEM_PROMPT, build_agent, report_denial, response_messages
from shared.auth import AuthError, ForbiddenError, TOOL_ROLES, bearer_token, can_use_tool, issue, verify
from shared.metrics import AGENT_CHAT_BUCKETS, AGENT_CHAT_SECONDS, AGENT_CHATS_TOTAL, CHAT_OUTCOMES

LOG = logging.getLogger(__name__)
CHAT_COUNT = Counter(AGENT_CHATS_TOTAL, "Agent chat requests by outcome", ["outcome"])
CHAT_DURATION = Histogram(AGENT_CHAT_SECONDS, "Agent chat request duration", buckets=AGENT_CHAT_BUCKETS)
for outcome in CHAT_OUTCOMES:
    CHAT_COUNT.labels(outcome).inc(0)

ThreadId = Annotated[str, StringConstraints(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")]


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=256)


class LoginResult(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    role: Literal["analyst", "viewer"]


class ChatRequest(BaseModel):
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=8000)]
    thread_id: ThreadId | None = None


class ResumeRequest(BaseModel):
    thread_id: ThreadId
    approve: bool = Field(strict=True)


class Approval(BaseModel):
    action: Literal["create_credit_request"]
    account_id: str
    requested_vnd: int
    reason: str
    message: str


class ChatResult(BaseModel):
    thread_id: str
    status: Literal["done", "approval_required"] = "done"
    answer: str
    tool_calls: list[str]
    denied_tools: list[str]
    interrupt: Approval | None = None


class ThreadMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str


class ThreadResult(BaseModel):
    thread_id: str
    messages: int
    checkpoint_id: str
    last: list[ThreadMessage]


class ToolRequest(BaseModel):
    tool: str = Field(min_length=1, max_length=64)
    args: dict[str, Any] = Field(default_factory=dict)


class ToolResult(BaseModel):
    tool: str
    result: Any


class SandboxProbe(BaseModel):
    kernel: str
    runtime: str


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.passwords = {name: os.environ[f"{name.upper()}_PASSWORD"].encode() for name in ("analyst", "viewer")}
    app.state.dsn = make_conninfo(connect_timeout=5)
    with langfuse_tracer() as tracer:
        async with AsyncPostgresSaver.from_conn_string(app.state.dsn) as saver, httpx.AsyncClient(timeout=35) as http:
            await saver.setup()
            app.state.saver = saver
            app.state.backends = Backends(http)
            app.state.tracer = tracer
            yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.exception_handler(RequestValidationError)
async def invalid_request(_request: Request, error: RequestValidationError) -> JSONResponse:
    details = [{key: item[key] for key in ("loc", "type", "msg")} for item in error.errors()]
    return JSONResponse(status_code=422, content={"detail": details})


def identify(authorization: Annotated[str | None, Header()] = None) -> Caller:
    try:
        token = bearer_token(authorization)
        claims = verify(token)
    except AuthError as error:
        raise HTTPException(401, str(error), headers={"WWW-Authenticate": "Bearer"}) from None
    except ForbiddenError as error:
        raise HTTPException(403, str(error)) from None
    return Caller(claims["sub"], claims["role"], token, secrets.token_hex(16))


Identity = Annotated[Caller, Depends(identify)]


def thread_config(caller: Caller, thread_id: str) -> dict:
    return {"configurable": {"thread_id": f"{caller.sub}:{thread_id}"}, "recursion_limit": 24}


@asynccontextmanager
async def lock_thread(dsn: str, key: str):
    # The session lock is released when this dedicated connection closes, including on errors.
    async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as conn:
        cursor = await conn.execute("SELECT pg_try_advisory_lock(hashtextextended(%s, 0))", (key,))
        if not (await cursor.fetchone())[0]:
            raise HTTPException(409, "Hội thoại đang xử lý yêu cầu khác")
        yield


@app.get("/health")
async def health(request: Request) -> dict[str, str]:
    try:
        async with await psycopg.AsyncConnection.connect(request.app.state.dsn) as conn:
            await conn.execute("SELECT 1")
    except psycopg.Error:
        raise HTTPException(503, "Postgres chưa sẵn sàng") from None
    return {"status": "ok"}


@app.get("/metrics")
def metrics() -> Response:
    return Response(generate_latest(), headers={"Content-Type": CONTENT_TYPE_LATEST})


@app.post("/auth/login")
def login(body: LoginRequest, request: Request) -> LoginResult:
    expected = request.app.state.passwords.get(body.username, b"")
    if not hmac.compare_digest(body.password.encode(), expected) or not expected:
        raise HTTPException(401, "Sai tài khoản hoặc mật khẩu", headers={"WWW-Authenticate": "Bearer"})
    return LoginResult(access_token=issue(body.username, body.username), role=body.username)


@app.get("/threads/{thread_id}")
async def history(thread_id: ThreadId, request: Request, caller: Identity) -> ThreadResult:
    checkpoint = await request.app.state.saver.aget_tuple(thread_config(caller, thread_id))
    if checkpoint is None:
        raise HTTPException(404, "Không tìm thấy hội thoại")
    messages = checkpoint.checkpoint["channel_values"].get("messages", [])
    last = [
        ThreadMessage(role="user" if isinstance(message, HumanMessage) else "assistant", content=message.text)
        for message in messages if isinstance(message, (HumanMessage, AIMessage)) and message.text
    ]
    return ThreadResult(thread_id=thread_id, messages=len(messages), checkpoint_id=checkpoint.checkpoint["id"], last=last[-10:])


@app.post("/chat", response_model_exclude_none=True)
async def chat(body: ChatRequest, request: Request, caller: Identity) -> ChatResult:
    return await run_chat(request, caller, body.thread_id or uuid4().hex, message=body.message)


@app.post("/chat/resume", response_model_exclude_none=True)
async def resume(body: ResumeRequest, request: Request, caller: Identity) -> ChatResult:
    if caller.role not in ("analyst", "admin"):
        raise HTTPException(403, "Chỉ analyst hoặc admin được duyệt yêu cầu")
    return await run_chat(request, caller, body.thread_id, approve=body.approve)


async def run_chat(
    request: Request, caller: Caller, thread_id: str, *, message: str | None = None, approve: bool | None = None,
) -> ChatResult:
    start = time.monotonic()
    outcome = "error"
    state = request.app.state
    config = thread_config(caller, thread_id)
    key = config["configurable"]["thread_id"]
    attributes = trace_attributes(caller.sub, key, caller.role)
    attributes["langfuse.trace.metadata.operation"] = "chat" if approve is None else "resume"
    with (
        observation(state.tracer, "agent-chat", "agent", attributes) as trace,
        observation(state.tracer, "CHAT", "chain", attributes) as span,
    ):
        try:
            async with lock_thread(state.dsn, key):
                if approve is not None:
                    checkpoint = await state.saver.aget_tuple(config)
                    if checkpoint is None:
                        raise HTTPException(404, "Không tìm thấy hội thoại")
                    messages = checkpoint.checkpoint["channel_values"].get("messages", [])
                    message = next((msg.text for msg in reversed(messages) if isinstance(msg, HumanMessage)), "")
                tools = await state.backends.tools(caller)
                graph, model = build_agent(state.backends, tools, caller, key, message or "", state.saver, state.tracer)
                snapshot = await graph.aget_state(config)
                if approve is not None:
                    if len(snapshot.interrupts) != 1:
                        raise HTTPException(409, "Không có một yêu cầu duy nhất chờ duyệt")
                    input_data = Command(resume={"approved": approve, "by": caller.sub})
                else:
                    if snapshot.interrupts:
                        raise HTTPException(409, "Hội thoại đang có yêu cầu chờ duyệt")
                    input_data = {"messages": [HumanMessage(content=message)]}

                result = await graph.ainvoke(input_data, config)
                messages = result["messages"]
                answer, calls, denied = response_messages(messages)
                if pending := result.get("__interrupt__"):
                    approval = Approval.model_validate(pending[0].value)
                    outcome = "approval_required"
                    return ChatResult(
                        thread_id=thread_id, status="approval_required", answer=approval.message,
                        tool_calls=calls, denied_tools=denied, interrupt=approval,
                    )
                if not answer:
                    summary = await model.ainvoke([
                        SystemMessage(content=SYSTEM_PROMPT), *messages,
                        HumanMessage(content="Tổng hợp câu trả lời từ kết quả hiện có, bằng văn bản, không gọi thêm công cụ."),
                    ])
                    answer = summary.text.strip() or "Mô hình chưa trả lời được. Vui lòng thử lại."
                    await graph.aupdate_state(config, {"messages": [AIMessage(content=answer)]}, as_node="model")
                outcome = "ok"
                return ChatResult(thread_id=thread_id, answer=answer, tool_calls=calls, denied_tools=denied)
        except HTTPException:
            raise
        except Exception as error:
            LOG.warning("Agent request failed (%s)", type(error).__name__)
            raise HTTPException(502, "Agent không hoàn thành lượt này") from None
        finally:
            record_outcome(trace, outcome)
            record_outcome(span, outcome)
            CHAT_COUNT.labels(outcome).inc()
            CHAT_DURATION.observe(time.monotonic() - start)


@app.post("/tools/call")
async def direct_tool(body: ToolRequest, request: Request, caller: Identity) -> ToolResult:
    if body.tool not in TOOL_ROLES:
        raise HTTPException(404, "Không tìm thấy công cụ")
    if not can_use_tool(caller.role, body.tool):
        raise HTTPException(403, report_denial(caller, body.tool))
    if body.tool == "create_credit_request":
        raise HTTPException(409, "Dùng /chat và /chat/resume để tạo yêu cầu có phê duyệt")
    backends = request.app.state.backends
    try:
        tool = (await backends.tools(caller))[body.tool]
        result = await backends.call(caller, tool, body.args)
    except ToolError as error:
        raise HTTPException(502, str(error)) from None
    return ToolResult(tool=body.tool, result=result)


@app.get("/sandbox/probe")
async def sandbox_probe(request: Request, caller: Identity) -> SandboxProbe:
    if not can_use_tool(caller.role, "run_python"):
        raise HTTPException(403, report_denial(caller, "run_python"))
    try:
        return SandboxProbe.model_validate(await request.app.state.backends.sandbox_request(caller, "/probe"))
    except ToolError as error:
        raise HTTPException(502, str(error)) from None
