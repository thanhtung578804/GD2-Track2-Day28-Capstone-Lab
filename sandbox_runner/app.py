"""Run Python in resource-limited Docker containers on an internal network."""

import hmac
import logging
import os
import platform
import time
from contextlib import asynccontextmanager, suppress
from threading import BoundedSemaphore
from typing import Annotated

import docker
from docker.errors import DockerException, NotFound
from docker.types import LogConfig
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from prometheus_client import CONTENT_TYPE_LATEST, Counter, generate_latest
from pydantic import BaseModel, ConfigDict, Field
from requests.exceptions import RequestException, Timeout
from urllib3.exceptions import ReadTimeoutError

from shared.metrics import SANDBOX_OUTCOMES, SANDBOX_RUNS_TOTAL

IMAGE = "python:3.12-slim"
SECONDS = 10
SLOTS = BoundedSemaphore(2)
LOG = logging.getLogger(__name__)
RUNS = Counter(SANDBOX_RUNS_TOTAL, "Sandbox runs by outcome", ["outcome"])
for outcome in SANDBOX_OUTCOMES:
    RUNS.labels(outcome).inc(0)


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.token = os.environ["SANDBOX_TOKEN"].encode()
    if not app.state.token:
        raise RuntimeError("SANDBOX_TOKEN is empty")
    client = docker.from_env(timeout=5)
    try:
        client.images.get(IMAGE)
        app.state.engine = client
        app.state.runtime = "runsc" if "runsc" in client.info()["Runtimes"] else "runc"
        yield
    finally:
        client.close()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


class CodeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str = Field(min_length=1, max_length=8000)


class Probe(BaseModel):
    kernel: str
    runtime: str


class RunResult(BaseModel):
    exit_code: int
    timed_out: bool
    stdout: str
    stderr: str
    oom_killed: bool
    runtime: str
    seconds: float


def require_token(
    request: Request,
    token: Annotated[HTTPAuthorizationCredentials | None, Depends(HTTPBearer(auto_error=False))],
) -> None:
    if not token or not hmac.compare_digest(token.credentials.encode(), request.app.state.token):
        raise HTTPException(401, "Thiếu hoặc sai sandbox token", headers={"WWW-Authenticate": "Bearer"})


@app.get("/health")
def health(request: Request) -> dict[str, str]:
    try:
        if request.app.state.engine.ping():
            return {"status": "ok"}
    except (DockerException, RequestException):
        pass
    raise HTTPException(503, "Docker chưa sẵn sàng")


@app.get("/metrics")
def metrics() -> Response:
    return Response(generate_latest(), headers={"Content-Type": CONTENT_TYPE_LATEST})


@app.get("/probe", dependencies=[Depends(require_token)])
def probe(request: Request) -> Probe:
    return Probe(kernel=platform.release(), runtime=request.app.state.runtime)


@app.post("/run", dependencies=[Depends(require_token)])
def run(body: CodeRequest, request: Request) -> RunResult:
    if not SLOTS.acquire(blocking=False):
        RUNS.labels("error").inc()
        raise HTTPException(503, "Sandbox đang bận")
    outcome = "error"
    try:
        result = execute(request.app.state.engine, request.app.state.runtime, body.code)
        outcome = "timeout" if result.timed_out else "ok" if result.exit_code == 0 else "error"
        return result
    except (DockerException, RequestException) as error:
        LOG.warning("Sandbox Docker request failed (%s)", type(error).__name__)
        raise HTTPException(503, "Không chạy được container sandbox") from None
    finally:
        RUNS.labels(outcome).inc()
        SLOTS.release()


def execute(engine: docker.DockerClient, runtime: str, code: str) -> RunResult:
    start = time.monotonic()
    container = engine.containers.create(
        IMAGE,
        command=["python", "-I", "-c", code],
        network_mode="none",
        read_only=True,
        cap_drop=["ALL"],
        security_opt=["no-new-privileges:true"],
        user="65534:65534",
        pids_limit=32,
        mem_limit="128m",
        memswap_limit="128m",
        nano_cpus=500_000_000,
        tmpfs={"/tmp": "rw,noexec,nosuid,nodev,size=16m,mode=1777"},
        runtime=runtime,
        log_config=LogConfig(type=LogConfig.types.JSON, config={"max-size": "64k", "max-file": "1"}),
        labels={"vin-day28.sandbox": "true"},
    )
    try:
        container.start()
        timed_out = False
        try:
            exit_code = container.wait(timeout=SECONDS)["StatusCode"]
        except RequestException as error:
            # Docker's Unix-socket transport can wrap a read timeout in ConnectionError.
            if not isinstance(error, Timeout) and not isinstance(error.__context__, ReadTimeoutError):
                raise
            timed_out = True
            with suppress(NotFound):
                container.kill()
            exit_code = 137
        container.reload()
        return RunResult(
            exit_code=exit_code,
            timed_out=timed_out,
            stdout=container.logs(stdout=True, stderr=False).decode("utf-8", "replace")[:4000],
            stderr=container.logs(stdout=False, stderr=True).decode("utf-8", "replace")[:2000],
            oom_killed=container.attrs["State"]["OOMKilled"],
            runtime=container.attrs["HostConfig"]["Runtime"],
            seconds=round(time.monotonic() - start, 3),
        )
    finally:
        with suppress(NotFound):
            container.remove(force=True)
