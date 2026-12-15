"""Clients for the CP4 tool gateway, A2A research agent, and sandbox runner."""

import json
import os
import secrets
import time
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

import httpx
from a2a.client import ClientConfig, create_client
from a2a.types import Message, Part, Role, SendMessageRequest, TaskState
from google.protobuf.json_format import MessageToDict
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

from shared.auth import TOOL_ROLES

MCP_SERVERS = ("mcp_data", "mcp_knowledge", "mcp_actions")


class ToolError(Exception):
    """A tool could not supply a result safe to report as successful."""


@dataclass(frozen=True)
class Caller:
    sub: str
    role: str
    jwt: str
    trace_id: str

    def trace_header(self) -> dict[str, str]:
        headers: dict[str, str] = {}
        TraceContextTextMapPropagator().inject(headers)
        return headers or {"traceparent": f"00-{self.trace_id}-{secrets.token_hex(8)}-01"}


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    schema: dict[str, Any]
    remote_name: str | None = None


SANDBOX_TOOL = ToolSpec(
    "run_python",
    "Chạy Python để tính toán và kiểm tra kết quả. Dùng print để trả kết quả. "
    "Sandbox không có mạng, hệ thống tệp gốc chỉ đọc. Báo đúng lỗi và runtime nếu được hỏi.",
    {"type": "object", "properties": {"code": {"type": "string", "minLength": 1, "maxLength": 8000}},
     "required": ["code"], "additionalProperties": False},
)
RESEARCH_TOOL = ToolSpec(
    "ask_research_agent",
    "Nhờ research-agent tìm chính sách và trả lời bằng tiếng Việt có nguồn [DOC-...]. "
    "Dùng khi người dùng yêu cầu nghiên cứu qua research-agent. Quyền analyst/admin.",
    {"type": "object", "properties": {"question": {"type": "string", "minLength": 1, "maxLength": 1000}},
     "required": ["question"], "additionalProperties": False},
)


class Backends:
    def __init__(self, http: httpx.AsyncClient):
        self.http = http
        self.gateway = os.environ["LITELLM_URL"].rstrip("/")
        self.gateway_key = os.environ["LITELLM_AGENT_KEY"]
        self.sandbox = os.environ["SANDBOX_URL"].rstrip("/")
        self.sandbox_token = os.environ["SANDBOX_TOKEN"]
        self.research = os.environ["A2A_URL"].rstrip("/")
        self.a2a_token = os.environ["A2A_TOKEN"]
        self.catalog: dict[str, tuple[float, dict[str, ToolSpec]]] = {}

    async def tools(self, caller: Caller) -> dict[str, ToolSpec]:
        cached = self.catalog.get(caller.role)
        if cached and cached[0] > time.monotonic():
            return cached[1]

        listing = await self.mcp(caller, "tools/list")
        remote_tools = listing.get("tools")
        if not isinstance(remote_tools, list):
            raise ToolError("Gateway MCP không trả danh sách công cụ hợp lệ.")
        tools = {spec.name: spec for spec in (SANDBOX_TOOL, RESEARCH_TOOL)}
        for item in remote_tools:
            if not isinstance(item, dict) or not isinstance(item.get("name"), str):
                continue
            server, _, name = item["name"].partition("-")
            schema = item.get("inputSchema")
            if server not in MCP_SERVERS or name not in TOOL_ROLES or name in tools or not isinstance(schema, dict):
                continue
            tools[name] = ToolSpec(name, str(item.get("description") or name), schema, item["name"])
        if set(tools) != TOOL_ROLES.keys():
            raise ToolError("Gateway MCP chưa cung cấp đầy đủ công cụ CP5.")
        self.catalog[caller.role] = (time.monotonic() + 300, tools)
        return tools

    async def mcp(self, caller: Caller, method: str, params: dict | None = None) -> dict:
        headers = {
            "Authorization": f"Bearer {self.gateway_key}",
            "Accept": "application/json, text/event-stream",
            **caller.trace_header(),
            **{f"x-mcp-{server}-authorization": f"Bearer {caller.jwt}" for server in MCP_SERVERS},
        }
        request_id = str(uuid4())
        payload = {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params or {}}
        try:
            response = await self.http.post(f"{self.gateway}/mcp/", json=payload, headers=headers)
            response.raise_for_status()
            if response.headers.get("content-type", "").startswith("text/event-stream"):
                messages = (json.loads(line[5:]) for line in response.text.splitlines() if line.startswith("data:"))
                data = next((item for item in messages if item.get("id") == request_id), {})
            else:
                data = response.json()
            result = data.get("result")
        except (httpx.HTTPError, ValueError, AttributeError):
            raise ToolError("Gateway MCP không phản hồi hợp lệ.") from None
        if data.get("id") != request_id or not isinstance(result, dict):
            raise ToolError("Gateway MCP không hoàn thành lời gọi.")
        return result

    async def call(self, caller: Caller, spec: ToolSpec, args: dict) -> Any:
        if spec.name == SANDBOX_TOOL.name:
            return await self.sandbox_request(caller, "/run", args)
        if spec.name == RESEARCH_TOOL.name:
            return await self.ask_research(caller, args.get("question"))

        result = await self.mcp(caller, "tools/call", {"name": spec.remote_name, "arguments": args})
        text = "\n".join(
            part["text"] for part in result.get("content", [])
            if isinstance(part, dict) and isinstance(part.get("text"), str)
        )
        if result.get("isError"):
            raise ToolError(text[:800] or "Công cụ MCP báo lỗi.")
        if result.get("structuredContent") is not None:
            return result["structuredContent"]
        try:
            return json.loads(text)
        except ValueError:
            return text

    async def sandbox_request(self, caller: Caller, path: str, args: dict | None = None) -> dict:
        try:
            response = await self.http.request(
                "GET" if args is None else "POST",
                f"{self.sandbox}{path}",
                headers={"Authorization": f"Bearer {self.sandbox_token}", **caller.trace_header()},
                json=args,
                timeout=25,
            )
            response.raise_for_status()
            return response.json()
        except (httpx.HTTPError, ValueError):
            raise ToolError("Sandbox không hoàn thành yêu cầu.") from None

    async def ask_research(self, caller: Caller, question: Any) -> dict:
        if not isinstance(question, str) or not 1 <= len(question.strip()) <= 1000:
            raise ToolError("Câu hỏi nghiên cứu phải dài từ 1 đến 1000 ký tự.")
        headers = {"Authorization": f"Bearer {self.a2a_token}", **caller.trace_header()}
        try:
            async with httpx.AsyncClient(headers=headers, timeout=90) as http:
                client = await create_client(self.research, ClientConfig(streaming=False, httpx_client=http))
                request = SendMessageRequest(message=Message(
                    role=Role.ROLE_USER, message_id=str(uuid4()), parts=[Part(text=question)]
                ))
                task = None
                async for response in client.send_message(request):
                    if response.HasField("task"):
                        task = response.task
        except Exception as error:
            raise ToolError(f"Research-agent không hoàn thành tác vụ ({type(error).__name__}).") from None
        if task is None or task.status.state != TaskState.TASK_STATE_COMPLETED:
            raise ToolError("Research-agent báo tác vụ thất bại.")
        artifacts = {artifact.name: artifact for artifact in task.artifacts}
        if "answer" not in artifacts or "sources" not in artifacts or not artifacts["sources"].parts:
            raise ToolError("Research-agent thiếu câu trả lời hoặc nguồn.")
        answer = "\n".join(part.text for part in artifacts["answer"].parts if part.text)
        sources = MessageToDict(artifacts["sources"].parts[0]).get("data", {}).get("sources", [])
        return {"answer": answer, "sources": sources}
