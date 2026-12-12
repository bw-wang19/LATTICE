"""Web Codex planner over private app-server stdio, one native turn at a time."""

import asyncio
import json
import os
import re
from itertools import count
from pathlib import Path

from .appserver import _call, _close, _input, _receive, _send
from .catalog import CODEX, safe_model
from .cli import planner_command
from .codex import _uuid
from .codex_errors import codex_hint
from .runtimes import planner_env
from .turn_channel import stop_bridge
from .usage import CodexUsage, normalize_usage
from .workflow import state_dir


async def _start(process, cmd, project, args, session_id):
    await _call(
        process,
        1,
        "initialize",
        clientInfo={"name": "labflow", "version": "1"},
        capabilities={"experimentalApi": True},
    )
    await _send(process, method="initialized")

    # The headless planner builder emits JSON primitives as TOML overrides.
    # Keep the exact bridge args (including this turn's control dir and policy).
    config = {}
    for i, arg in enumerate(cmd):
        if arg == "-c":
            key, value = cmd[i + 1].split("=", 1)
            config[key] = json.loads(value)
    # Codex merges maps recursively. An empty mcp_servers table would leave
    # unrelated local servers enabled, and reusing a name could inherit env.
    local = await _call(process, 2, "config/read", cwd=str(project))
    for server in local["config"].get("mcp_servers", {}):
        if server == "labflow" or not re.fullmatch(r"[\w-]+", server):
            raise RuntimeError("本机 MCP 配置与 LabFlow 冲突，请检查 Codex 的 MCP 服务名称。")
        config[f"mcp_servers.{server}.enabled"] = False
        config[f"mcp_servers.{server}.required"] = False

    params = {
        "cwd": str(project),
        "sandbox": "read-only",
        "approvalPolicy": config.pop("approval_policy"),
        "approvalsReviewer": config.pop("approvals_reviewer"),
        "developerInstructions": config.pop("developer_instructions"),
        "config": config,
    }
    if args.model:
        params["model"] = args.model
    if session_id:
        params.update(threadId=session_id, excludeTurns=True)
    response = await _call(process, 3, "thread/resume" if session_id else "thread/start", **params)
    if (
        response.get("approvalPolicy") != "never"
        or response.get("sandbox", {}).get("type") != "readOnly"
        or response["sandbox"].get("networkAccess")
        or Path(response["cwd"]).resolve() != project
    ):
        raise RuntimeError("Codex 未采用指定的工作目录、只读沙箱或审批策略，已停止任务。")
    session = _uuid(response["thread"]["id"])
    if not session or (session_id and session_id != session):
        raise RuntimeError("规划端返回的原生会话编号不匹配，已停止。原对话已保留。")
    return session, response


async def _stream(process, session, turn, progress, guidance, usage, model):
    from .web_turn import _tool

    pending = {}

    async def steer():
        # Only one request in flight. Do not dequeue on refusal, missing ACK,
        # or a mismatched turn. The reader never waits for steering to finish.
        for number in count(5):
            key, text = await guidance.wait()
            accepted = asyncio.Event()
            pending[number] = key, accepted
            await _send(
                process,
                id=number,
                method="turn/steer",
                params={
                    "threadId": session,
                    "expectedTurnId": turn,
                    "input": _input(text),
                },
            )
            await accepted.wait()

    steering = asyncio.create_task(steer()) if guidance is not None else None
    answer = ""
    retry_hint = ""
    last_usage = None
    current = None
    finished = set()
    try:
        while True:
            msg = await _receive(process)
            method, params = msg.get("method"), msg.get("params", {})
            if not method and msg.get("id") in pending:
                key, ack = pending.pop(msg["id"])
                result = msg.get("result")
                if "error" not in msg and isinstance(result, dict) and result.get("turnId") == turn:
                    guidance.accepted(key)
                    ack.set()
                continue
            if method == "item/tool/requestUserInput":
                # Web planner asks the user via its public response.
                await _send(process, id=msg["id"], result={"answers": {}})
                continue
            if params.get("threadId") != session:
                continue
            if method == "turn/completed" and params["turn"]["id"] == turn:
                if params["turn"]["status"] != "completed":
                    raise RuntimeError(
                        codex_hint(params["turn"].get("error"))
                        or retry_hint
                        or "Codex 规划失败或中断，未返回具体原因。"
                    )
                if not answer.strip():
                    raise RuntimeError("规划端返回了空回复，请核查执行记录后重试。")
                return answer.strip()
            if params.get("turnId") != turn:
                continue
            if method == "thread/tokenUsage/updated":
                packet = params.get("tokenUsage")
                if isinstance(packet, dict):
                    raw = usage.update(packet.get("total"), packet.get("last"))
                    report = normalize_usage(raw, "codex")
                    if report and report != last_usage:
                        progress("usage", dict(model=model, **report))
                        last_usage = report
                continue
            if method == "error":
                retry_hint = codex_hint(params.get("error")) or retry_hint
                if not params.get("willRetry"):
                    raise RuntimeError(retry_hint or "Codex 规划失败，未返回具体原因。")
                progress("retry", (retry_hint or "模型请求失败。") + "正在重试…")
                continue
            if method == "item/agentMessage/delta":
                item_id = params["itemId"]
                if item_id in finished or not params["delta"]:
                    continue
                kind, value = "delta", params["delta"]
            elif method in ("item/started", "item/completed"):
                item = params["item"]
                if item["type"] == "mcpToolCall" and item.get("server") == "labflow":
                    if method == "item/started":
                        progress("tool", _tool(item["tool"], item.get("arguments")))
                    else:
                        progress("ready", "")
                    continue
                if method != "item/completed" or item["type"] != "agentMessage":
                    continue
                item_id = item["id"]
                if item_id in finished:
                    continue
                finished.add(item_id)
                kind, value = "text", item["text"]
                if item.get("phase") in (None, "final_answer") and item.get("delivery") != "async":
                    answer = value
            else:
                continue
            if current is not None and current != item_id:
                progress("boundary", "")
            current = item_id
            progress(kind, value)
    finally:
        if steering:
            steering.cancel()
            await asyncio.gather(steering, return_exceptions=True)


async def run_codex_live(args, project, text, session_id, progress, control) -> tuple[str, str]:
    """Emit public planner output immediately. Keep native IDs only on success."""
    from .web_turn import PlannerError, _stderr_hint

    if session_id is not None and _uuid(session_id) != session_id:
        raise PlannerError("无效的原生会话编号，请新建对话。")
    project = project.resolve()
    cmd = planner_command(args, project, headless=True, session_id=session_id, control=control)
    process = await asyncio.create_subprocess_exec(
        cmd[0],
        "app-server",
        "--stdio",
        cwd=project,
        env=planner_env(args, headless=True),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=os.name == "posix",
        limit=8 * 1024 * 1024,
    )
    diagnostics = asyncio.create_task(_stderr_hint(process.stderr, codex=True))

    async def consume():
        session, response = await _start(process, cmd, project, args, session_id)
        progress("ready", "")
        model = (
            safe_model(response.get("model"))
            or safe_model(response["thread"].get("model"))
            or safe_model(args.model)
        )
        if model:
            progress("model", model)
        effort = args.planner_effort or response.get("reasoningEffort")
        if effort in CODEX:
            progress("effort", effort)
        response = await _call(
            process,
            4,
            "turn/start",
            threadId=session,
            input=_input(text),
            **({"effort": args.planner_effort} if args.planner_effort else {}),
        )
        turn = response["turn"]["id"]
        if not isinstance(turn, str) or not turn:
            raise ValueError
        usage = CodexUsage(state_dir(project), session, bool(session_id))
        try:
            return session, await _stream(
                process, session, turn, progress, getattr(args, "guidance", None), usage, model
            )
        finally:
            usage.save()

    finished = False
    try:
        result = await asyncio.wait_for(consume(), args.minutes * 60 + 120)
        finished = True
        return result
    except RuntimeError as exc:
        hint = diagnostics.result() if diagnostics.done() else ""
        raise PlannerError(hint or str(exc)) from None
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        raise PlannerError("Codex app-server 通信失败，请检查 CLI 版本和协议。") from None
    finally:
        try:
            if not finished:
                await stop_bridge(control)
        finally:
            await _close(process, graceful=finished)
            diagnostics.cancel()
            await asyncio.gather(diagnostics, return_exceptions=True)
