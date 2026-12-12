"""Local-only LabFlow workspace. Does not import LATTICE, its graph, or its models."""

from __future__ import annotations

import asyncio
import re
import tempfile
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.middleware import Middleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, StreamingResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from . import sample
from .catalog import display_defaults, validate_effort
from .chat_usage import TurnUsage, restore_usage
from .cli import offline
from .live import Guidance, Transcript, events, snapshot
from .network import ProxyError
from .runtimes import Options, default_planner, profiles
from .web_turn import PlannerError, run_turn
from .workflow import Journal, now, read_json, state_dir, write_json


class Message(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)
    text: str = Field(min_length=1, max_length=40000)
    chat_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{16}$")
    planner: str
    executor: str
    planner_model: str = Field(
        default="", max_length=120, pattern=r"^([A-Za-z0-9_][A-Za-z0-9_./:@+-]*)?$"
    )
    executor_model: str = Field(
        default="", max_length=120, pattern=r"^([A-Za-z0-9_][A-Za-z0-9_./:@+-]*)?$"
    )
    planner_effort: str = Field(default="", max_length=24)
    executor_effort: str = Field(default="", max_length=24)
    permission: Literal["auto", "ask", "read-only"] = "auto"
    native: bool = True
    rounds: int = Field(default=3, ge=1, le=20)
    minutes: int = Field(default=60, ge=1, le=1440)


class Approval(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: str = Field(pattern=r"^[a-f0-9]{32}$")
    allow: bool


class FollowUp(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    started: str = Field(max_length=48)
    text: str = Field(min_length=1, max_length=40000)


def public(row: dict) -> dict:
    return {k: v for k, v in row.items() if k != "session_id"}


def _json(data, status=200):
    return JSONResponse(data, status_code=status, headers={"Cache-Control": "no-store"})


@dataclass
class ActiveTurn:
    row: dict
    job: asyncio.Task
    start: float
    guidance: Guidance
    decision: asyncio.Future | None = None
    stopping: bool = False

    def request(self, data):
        if self.stopping or self.decision is not None or self.row["config"]["permission"] != "ask":
            return None
        self.decision = asyncio.get_running_loop().create_future()
        self.row.update(
            approval=dict(title=data["title"], task=data["task"], id=uuid4().hex),
            stage="等待派工确认",
        )
        return self.decision

    def resolve(self, decision):
        if self.decision is decision:
            self.decision = None
            self.row.update(approval=None, stage="等待运行时响应")

    def elapsed(self) -> int:
        return round((time.monotonic() - self.start) * 1000)

    async def stop(self):
        # Enter _respond's cleanup scope even for an immediate stop. A second
        # cancellation must not interrupt cleanup of the worker process group.
        if not self.stopping and not self.job.done():
            self.stopping = True
            await asyncio.sleep(0)
            self.job.cancel()
        await asyncio.shield(self.job)


class Workspace:
    """One server-authorized directory. The browser cannot set a path or command."""

    def __init__(self, project: Path):
        self.project = project
        self.journal = Journal(project)
        self.chats = self.journal.root / "web"
        self.chats.mkdir(exist_ok=True, mode=0o700)
        self.summaries: dict[str, tuple[int, dict]] = {}
        self.active: dict[str, ActiveTurn] = {}

    def path(self, chat_id: str) -> Path:
        if not re.fullmatch("[a-f0-9]{16}", chat_id):
            raise HTTPException(404, "找不到对话")
        return self.chats / (chat_id + ".json")

    def get(self, chat_id: str) -> dict:
        if chat_id in self.active:
            turn = self.active[chat_id]
            turn.row["elapsed_ms"] = turn.elapsed()
            return turn.row
        file = self.path(chat_id)
        if not file.is_file():
            raise HTTPException(404, "找不到对话")
        row = read_json(file)
        row["config"].setdefault("permission", "auto")
        row["config"].setdefault("planner_effort", "")
        row["config"].setdefault("executor_effort", "")
        restore_usage(row)
        if row["state"] == "running":
            row.update(state="error", error="上次网页服务已中断，请先核查运行记录。")
        return row

    def list(self):
        rows = []
        for f in sorted(
            self.chats.glob("*.json"), key=lambda x: x.stat().st_mtime_ns, reverse=True
        ):
            modified = f.stat().st_mtime_ns
            saved = self.summaries.get(f.stem)
            if not saved or saved[0] != modified:
                row = self.get(f.stem)
                summary = {
                    k: row[k] for k in ("id", "title", "updated", "state", "config", "totals")
                }
                self.summaries[f.stem] = (modified, summary)
            turn = self.active.get(f.stem)
            rows.append(
                dict(
                    self.summaries[f.stem][1],
                    pending_approval=bool(turn and turn.row["approval"]),
                    totals=turn.row["totals"] if turn else self.summaries[f.stem][1]["totals"],
                )
            )
        return rows

    def save(self, row: dict):
        write_json(self.path(row["id"]), row)
        self.summaries.pop(row["id"], None)

    async def send(self, msg: Message) -> dict:
        # No await between checking the chat and registering its task. The
        # separate project-wide executor lock lives in Journal.delegate.
        if msg.chat_id in self.active:
            raise HTTPException(409, "当前对话已有 Planner 正在工作。")
        available = profiles()
        for name in (msg.planner, msg.executor):
            if name not in available:
                raise HTTPException(400, "未知运行时。")
            if name != msg.planner and msg.permission == "read-only":
                continue
            if available[name].problem:
                raise HTTPException(400, available[name].problem)
        try:
            validate_effort(msg.planner, msg.planner_model, msg.planner_effort)
            if msg.permission != "read-only":
                validate_effort(msg.executor, msg.executor_model, msg.executor_effort)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        if not self.project.is_dir() or self.project.resolve() != self.project:
            raise HTTPException(409, "项目目录已移动。")
        config = msg.model_dump(exclude={"chat_id", "text"})
        if msg.chat_id:
            row = self.get(msg.chat_id)
            if row["config"]["planner"] != msg.planner:
                raise HTTPException(
                    409, "切换 Planner 运行时请新建对话。原对话可直接切换模型和推理强度。"
                )
        else:
            row = dict(id=uuid4().hex[:16], title=msg.text.splitlines()[0][:56], messages=[])
        defaults = {
            role: display_defaults(runtime, bundled=available[runtime].bundled)
            for role, runtime in (("planner", msg.planner), ("executor", msg.executor))
        }
        start = time.monotonic()
        row.update(
            config=config,
            started=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            elapsed_ms=0,
            active_role="planner",
            active_model=msg.planner_model or defaults["planner"][0],
            active_effort=msg.planner_effort or defaults["planner"][1],
            updated=now(),
            state="running",
            stage="正在恢复会话" if row.get("session_id") else "正在连接",
            error="",
            preview="",
            approval=None,
            output=[],
            guidance=[],
        )
        row["messages"].append(dict(role="user", text=msg.text, started=row["started"]))
        models = {
            "planner": row["active_model"],
            "executor": msg.executor_model or defaults["executor"][0],
        }
        usage = TurnUsage(row, models)
        self.save(row)
        self.active[row["id"]] = ActiveTurn(
            row, asyncio.create_task(self._respond(msg, row, defaults, usage)), start, Guidance(row)
        )
        return public(row)

    async def _respond(self, msg: Message, row: dict, defaults: dict, usage: TurnUsage):
        models = usage.models
        efforts = {
            "planner": row["active_effort"],
            "executor": msg.executor_effort or defaults["executor"][1],
        }

        turn = self.active[row["id"]]
        transcript = Transcript(row)
        answer = None

        def progress(kind, value):
            if kind in {"usage", "worker_usage"}:
                usage.update(kind, value)
                return
            if kind == "approval":
                return turn.request(value)
            if kind == "resolved":
                turn.resolve(value)
                return
            transcript.update(kind, value)
            if kind == "boundary":
                return
            role = "planner"
            stage = "正在思考"
            if kind == "model":
                models["planner"] = value
                usage.refresh()
                if row["active_role"] == "planner":
                    row["active_model"] = value
                return
            if kind == "effort":
                efforts["planner"] = value
                if row["active_role"] == "planner":
                    row["active_effort"] = value
                return
            if kind == "retry":
                row["stage"] = value
                return
            if kind == "worker":
                role, stage = "executor", "正在执行"
            elif kind in ("text", "delta"):
                stage = "正在整理回复"
            elif kind == "tool":
                if value in {"delegate", "revise", "answer"}:
                    role, stage = "executor", "正在执行"
                else:
                    stage = {
                        "review": "正在答疑或复核结果",
                        "history": "正在核对实验记录",
                        "checkpoint": "正在记录研究决策",
                    }.get(value, "正在查阅资料")
            row.update(
                active_role=role,
                active_model=models[role],
                active_effort=efforts[role],
                stage="等待派工确认" if row["approval"] else stage,
            )

        try:
            args = Options(
                planner=msg.planner,
                permission=msg.permission,
                guidance=turn.guidance,
                executor=msg.executor,
                minutes=msg.minutes,
                rounds=msg.rounds,
                model=msg.planner_model or None,
                executor_model=msg.executor_model or None,
                planner_effort=msg.planner_effort or None,
                executor_effort=msg.executor_effort or None,
                transport="app-server" if msg.executor == "codex" and msg.native else "exec",
            )
            session, answer = await run_turn(
                args, self.project, msg.text, row.get("session_id"), progress
            )
            row.update(session_id=session, state="idle")
        except asyncio.CancelledError:
            row.update(state="stopped", error="已停止本轮。已完成的文件改动会保留。")
        except asyncio.TimeoutError:
            row.update(state="error", error="规划端等待超时，请核查运行记录。")
        except (PlannerError, ProxyError) as exc:
            row.update(state="error", error=str(exc))
        except OSError:
            row.update(state="error", error="无法启动规划端，请检查本机启动器和目录权限。")
        except Exception:
            row.update(state="error", error="读取规划端响应失败，请核查本机 CLI 版本及运行记录。")
        finally:
            row["elapsed_ms"] = self.active.pop(row["id"]).elapsed()
            if turn.decision is not None:
                turn.decision.cancel()
            queued = row["guidance"]
            row.update(updated=now(), stage="", preview="", approval=None, guidance=[])
            row["messages"][-1]["usage"] = row.pop("usage")
            if row["state"] != "idle":
                row["messages"][-1]["error"] = row["error"]
            runtimes = profiles()
            transcript.finish(
                answer,
                {
                    "assistant": runtimes[msg.planner].label,
                    "executor": runtimes[msg.executor].label,
                },
            )
            row["output"] = []
            self.save(row)

        # A non-steerable launcher or an already completed turn can leave
        # unacknowledged guidance. Resume with only that text, once, in FIFO order.
        if queued and row["state"] == "idle" and not turn.stopping:
            follow = msg.model_copy(update={"chat_id": row["id"], "text": queued[0]["text"]})
            try:
                await self.send(follow)
            except HTTPException:
                pass
            else:
                for item in queued[1:]:
                    self.active[row["id"]].guidance.add(item["text"])
                return
        if queued:
            for item in queued:
                row["messages"].append(
                    dict(
                        role="user",
                        guidance=True,
                        text=item["text"],
                        error="引导未送达，未自动重试。",
                    )
                )
            self.save(row)


def create_workspace(projects: list[Path], *, standalone=False) -> Starlette:
    workspaces = {}
    for path in projects:
        path = Path(path).expanduser().resolve(strict=True)
        if not path.is_dir():
            raise ValueError("请选择已有项目目录。")
        workspaces[state_dir(path).name] = Workspace(path)

    def current(req: Request) -> Workspace:
        ws = workspaces.get(req.path_params["project"])
        if not ws:
            raise HTTPException(404, "项目未启用。")
        return ws

    async def meta(req):
        available = profiles()
        preferred = default_planner()
        return _json(
            dict(
                standalone=standalone,
                streaming=True,
                default_planner=preferred if preferred in available else "",
                profiles=[p.public() for p in available.values()],
                projects=[
                    dict(id=i, name=w.project.name, path=str(w.project))
                    for i, w in workspaces.items()
                ],
            )
        )

    async def listing(req):
        ws = current(req)
        return _json(dict(chats=ws.list(), **ws.journal.history(limit=20)))

    async def chat(req):
        ws = current(req)
        key = req.path_params["chat"]
        if req.method == "POST":
            turn = ws.active.get(key)
            if not turn:
                raise HTTPException(409, "该会话没有正在运行的任务。")
            await turn.stop()
            return _json(public(turn.row))
        row = ws.get(key)
        if req.query_params.get("progress") and row["state"] == "running":
            return _json(snapshot(row))
        return _json(public(row))

    async def stream(req):
        ws = current(req)
        key = req.path_params["chat"]
        row = ws.get(key)
        return StreamingResponse(
            events(ws.active.get(key), row, req.query_params.get("started", row.get("started"))),
            media_type="application/x-ndjson",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    async def interact(req):
        ws = current(req)
        key = req.path_params["chat"]
        try:
            action = Approval if req.url.path.endswith("/approval") else FollowUp
            msg = action.model_validate_json(await req.body())
        except (ValueError, ValidationError) as exc:
            raise HTTPException(422, "请检查授权或追加引导的内容。") from exc
        turn = ws.active.get(key)
        if turn is None or turn.stopping:
            raise HTTPException(409, "该轮已经结束。")
        if isinstance(msg, Approval):
            approval = turn.row["approval"]
            decision = turn.decision
            if not approval or msg.id != approval["id"] or decision is None or decision.done():
                raise HTTPException(409, "该授权已失效。")
            decision.set_result(msg.allow)
            turn.resolve(decision)
        else:
            if turn.row["started"] != msg.started:
                raise HTTPException(409, "该轮已经结束，请刷新对话。")
            if len(turn.row["guidance"]) >= 10:
                raise HTTPException(409, "待发送的引导已满，请等待当前引导送达。")
            turn.guidance.add(msg.text)
        return _json({"ok": True})

    async def run(req):
        try:
            row = current(req).journal.entry(req.path_params["run"])
        except ValueError as exc:
            raise HTTPException(404, "找不到本轮记录。") from exc
        return _json({k: v for k, v in row.items() if k not in {"thread_id", "task"}})

    async def send(req):
        try:
            msg = Message.model_validate_json(await req.body())
        except (ValidationError, ValueError) as exc:
            raise HTTPException(422, "请检查输入、模型名、轮数和时间限制。") from exc
        return _json(await current(req).send(msg), 202)

    async def demo(req):
        with tempfile.TemporaryDirectory(prefix="labflow-web-") as tmp:
            project = Path(tmp) / "experiment"
            project.mkdir()
            sample.prepare(project)
            reply = await offline(project, Path(tmp) / "state")
            sample.verify(project)
            return _json(reply)

    @asynccontextmanager
    async def lifespan(_):
        try:
            yield
        finally:
            await asyncio.gather(
                *(turn.stop() for ws in workspaces.values() for turn in ws.active.values())
            )

    async def error(req, exc):
        return _json({"detail": exc.detail}, exc.status_code)

    app = Starlette(
        routes=[
            Route("/meta", meta),
            Route("/demo", demo, methods=["POST"]),
            Route("/{project}/workspace", listing),
            Route("/{project}/messages", send, methods=["POST"]),
            Route("/{project}/chats/{chat}", chat),
            Route("/{project}/chats/{chat}/events", stream),
            Route("/{project}/chats/{chat}/approval", interact, methods=["POST"]),
            Route("/{project}/chats/{chat}/guidance", interact, methods=["POST"]),
            Route("/{project}/chats/{chat}/stop", chat, methods=["POST"]),
            Route("/{project}/runs/{run}", run),
        ],
        lifespan=lifespan,
        exception_handlers={HTTPException: error},
        middleware=[
            Middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "[::1]"])
        ],
    )

    async def local_only(req, call_next):
        origin = req.headers.get("origin")
        if (
            req.headers.get("x-labflow") != "1"
            or (origin and origin != f"{req.url.scheme}://{req.headers.get('host')}")
            or req.headers.get("sec-fetch-site", "same-origin") not in {"same-origin", "none"}
        ):
            return _json({"detail": "仅限同源本地工作台。"}, 403)
        return await call_next(req)

    app.add_middleware(BaseHTTPMiddleware, dispatch=local_only)
    return app


def launch_ui(project: Path, port: int, frontend: Path | None = None):
    import uvicorn

    bundled = Path(__file__).resolve().parent / "static"
    directory = frontend or (
        bundled
        if (bundled / "index.html").is_file()
        else Path(__file__).resolve().parents[3] / "frontend" / "dist"
    )
    if not (directory / "index.html").is_file():
        raise ValueError("请先在 LATTICE/frontend 运行 npm run build，并用 --frontend 指向 dist。")
    api = create_workspace([project], standalone=True)

    async def home(req):
        return RedirectResponse("/index.html#labflow")

    app = Starlette(
        routes=[
            Route("/", home),
            Mount("/api/labflow", app=api),
            Mount("/", StaticFiles(directory=directory, html=True)),
        ],
        lifespan=api.router.lifespan_context,
    )
    uvicorn.run(app, host="127.0.0.1", port=port)
