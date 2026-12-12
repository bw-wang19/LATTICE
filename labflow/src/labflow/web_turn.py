"""One headless planner turn. Runtime owns context and resumes by native ID."""

import asyncio
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Callable
from uuid import uuid4

from .catalog import CODEX, GEMINI_MODELS, safe_model
from .cli import planner_command
from .codex import _read_lines, _stop, _uuid
from .codex_errors import codex_hint
from .runtimes import planner_env, planner_profile
from .turn_channel import listen, stop_bridge
from .usage import ClaudeUsage, CodexUsage, normalize_usage
from .workflow import state_dir


class PlannerError(RuntimeError):
    """Only fixed, user-facing messages. Never include raw provider or CLI output."""


_FAILURES = (
    (r"server overload|overloaded_error", "模型服务过载，请稍后重试。"),
    (
        r"gemini gateway did not start|gemini 网关未启动",
        "本机 Gemini 网关未启动，请检查 uv、代理连接和密钥文件权限。",
    ),
    (r"connection.*proxy|proxy-port|本机代理", "本机代理不可用，请检查代理端口或 HTTPS_PROXY。"),
    (
        r"no conversation found|session (?:not found|does not exist)|no (?:saved )?session|no rollout found|failed to resume|could not find (?:conversation|session)",
        "未找到可恢复的原生会话，请确认项目目录和运行时账号，或新建对话。",
    ),
    (
        r"session .*already in use|session .*locked",
        "原生会话正被占用，请结束相应的终端会话后再试。",
    ),
    (r"thought[_ ]?signature", "模型拒绝了历史工具调用的思考签名，请新建对话并通过实验记录接续。"),
    (
        r"context[_ ]length|context window|prompt is too long|too many input tokens|exceeds .*token limit",
        "上下文超出模型上限，请新建对话并通过实验记录接续。",
    ),
    (
        r"\b429\b|rate[_ ]limit|quota exceeded|resource_exhausted|usage limit",
        "服务端限流或额度不足，请稍后重试或检查模型配额。",
    ),
    (
        r"\b401\b|unauthorized|authentication[_ ]error|invalid (?:api[_ ]?)?key|api key not valid|not logged in",
        "模型认证失败，请检查该运行时的账号或 API 密钥。",
    ),
    (r"\b403\b|permission_denied|forbidden", "服务端拒绝访问，请核对账号、地区和模型权限。"),
    (
        r"model[_ ]not[_ ]found|unknown model|invalid model|models?/[^ ]+ is not found|unsupported model",
        "模型不可用，请核对模型 ID 及账号权限。",
    ),
    (
        r"timed? ?out|timeout|deadline_exceeded|\b504\b",
        "连接模型服务超时，请检查网络或代理后重试。",
    ),
    (
        r"econnrefused|network error|connection (?:error|failed|refused|reset)|unable to connect|无法连接本机代理",
        "无法连接模型服务，请检查网络、代理或本地网关。",
    ),
    (r"\b50[023]\b|service unavailable", "模型服务暂时不可用，请稍后重试。"),
    (
        r"invalid_request_error|invalid_argument|\b400\b",
        "服务端拒绝了请求，请检查模型、推理强度及历史消息兼容性。",
    ),
)


def _diagnose(value: object) -> str:
    text = str(value)[:8192].lower()
    return next((message for pattern, message in _FAILURES if re.search(pattern, text)), "")


async def _stderr_hint(stream, *, codex=False):
    # Drain even when the client is verbose. Keep only known classifications.
    hint = ""
    while chunk := await stream.read(8192):
        text = chunk.decode("utf-8", errors="replace")
        hint = (codex_hint(text) if codex else "") or _diagnose(text) or hint
    return hint


def _retry_stage(event: dict) -> str:
    status, attempt = event.get("error_status"), event.get("attempt")
    reason = "服务繁忙或限流" if status == 429 else "模型请求失败"
    if type(status) is int and 400 <= status < 600:
        reason += f"（HTTP {status}）"
    if type(attempt) is int and 0 < attempt < 1000:
        return f"{reason}，第 {attempt} 次重试"
    return f"{reason}，正在重试"


def _tool(name: str, arguments) -> str:
    if name == "review" and isinstance(arguments, dict):
        decision = arguments.get("decision")
        if decision in ("answer", "revise"):
            return decision
    return name


async def run_turn(
    args, project: Path, text: str, session_id: str | None, progress: Callable
) -> tuple[str, str]:
    # Workers use their own process groups. Let the bridge stop its active
    # worker before terminating the planner process group.
    with tempfile.TemporaryDirectory(prefix="labflow-control-") as directory:
        control = Path(directory)
        async with listen(control, progress):
            if args.planner == "codex" and not os.getenv("LABFLOW_CODEX") and not args.codex:
                from .codex_live import run_codex_live

                return await run_codex_live(args, project, text, session_id, progress, control)
            return await _run(args, project, text, session_id, progress, control)


async def _run(args, project, text, session_id, progress, control):
    if session_id is not None and _uuid(session_id) != session_id:
        raise PlannerError("无效的原生会话编号，请新建对话。")
    cmd = planner_command(args, project, headless=True, session_id=session_id, control=control)
    profile = planner_profile(args)
    engine = profile.engine

    # Explicit custom launchers keep their original one-prompt stdin contract.
    guidance = getattr(args, "guidance", None)
    duplex = (
        engine == "claude"
        and guidance is not None
        and not os.getenv("LABFLOW_CLAUDE")
        and (profile.id in ("claude", "claude-api") or profile.bundled)
    )
    if duplex:
        cmd.extend(["--input-format", "stream-json", "--replay-user-messages"])

    native_model = safe_model(args.model)

    def report_model(value):
        nonlocal native_model
        model = safe_model(value)
        if not model:
            return
        if profile.id == "claude-gemini":
            expected = args.model or (GEMINI_MODELS[0][0] if profile.bundled else None)
            if model.startswith("claude-") or (profile.bundled and model != expected):
                raise PlannerError(
                    "Gemini 运行时返回了与选择不符的模型，已停止本轮。请检查启动器路由。"
                )
        native_model = model
        progress("model", model)

    process = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=project,
        env=planner_env(args, headless=True),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=os.name == "posix",
        limit=8 * 1024 * 1024,
    )

    diagnostics = asyncio.create_task(_stderr_hint(process.stderr, codex=engine == "codex"))

    steering = None
    in_flight = None
    acknowledged = asyncio.Event()

    async def send_user(key, content):
        payload = dict(
            type="user",
            uuid=key,
            session_id="",
            parent_tool_use_id=None,
            message=dict(role="user", content=content),
        )
        process.stdin.write((json.dumps(payload, ensure_ascii=False) + "\n").encode())
        await process.stdin.drain()

    async def steer():
        nonlocal in_flight
        while True:
            key, content = await guidance.wait()
            if process.stdin.is_closing():
                return
            acknowledged.clear()
            in_flight = key
            await send_user(key, content)
            await acknowledged.wait()

    async def consume() -> tuple[str, str]:
        nonlocal steering, in_flight
        native = answer = hint = ""
        claude_usage = ClaudeUsage(bool(session_id))
        codex_usage = None
        finished = False
        if duplex:
            await send_user(str(uuid4()), text)
            steering = asyncio.create_task(steer())
        else:
            process.stdin.write(text.encode("utf-8"))
            await process.stdin.drain()
            process.stdin.close()
        async for line in _read_lines(process.stdout):
            try:
                event = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if not isinstance(event, dict):
                continue
            kind = event.get("type")
            sid = None
            if engine == "codex":
                if kind in ("thread.started", "turn.started", "turn.completed"):
                    report_model(event.get("model"))
                if kind == "thread.started":
                    sid = event.get("thread_id")
                    progress("ready", "")
                elif kind == "item.started":
                    item = event["item"]
                    if item.get("type") == "mcp_tool_call" and item.get("server") == "labflow":
                        progress("tool", _tool(item.get("tool", ""), item.get("arguments")))
                elif kind == "item.completed" and event["item"].get("type") == "mcp_tool_call":
                    progress("ready", "")
                elif kind == "item.completed" and event["item"].get("type") == "agent_message":
                    answer = event["item"]["text"]
                    progress("text", answer)
                elif kind == "turn.completed":
                    finished = True
                    if native and isinstance(event.get("usage"), dict):
                        if codex_usage is None:
                            codex_usage = CodexUsage(state_dir(project), native, bool(session_id))
                        usage = normalize_usage(codex_usage.update(event["usage"]), "codex")
                        codex_usage.save()
                        if usage:
                            progress("usage", dict(model=native_model, **usage))
                elif kind in {"turn.failed", "error"}:
                    error = event.get("error", event.get("message"))
                    hint = codex_hint(error) or _diagnose(error) or hint
                    finished = False
            else:
                if kind == "system" and event.get("subtype") == "init":
                    sid = event.get("session_id")
                    progress("ready", "")
                    report_model(event.get("model"))
                    effort = event.get("effort") or event.get("effortLevel")
                    if effort in CODEX:
                        progress("effort", effort)
                elif kind == "system" and event.get("subtype") == "api_retry":
                    progress("retry", _retry_stage(event))
                elif kind == "user":
                    if in_flight and event.get("uuid") == in_flight and event.get("isReplay", True):
                        guidance.accepted(in_flight)
                        in_flight = None
                        acknowledged.set()
                        finished = False
                    progress("ready", "")
                elif kind == "stream_event" and not event.get("parent_tool_use_id"):
                    packet = event.get("event", {})
                    subtype = packet.get("type")
                    if subtype == "message_start":
                        report_model(packet.get("message", {}).get("model"))
                    elif (
                        subtype == "content_block_start"
                        and packet.get("content_block", {}).get("type") == "text"
                    ):
                        progress("boundary", "")
                    elif subtype == "content_block_delta":
                        delta = packet.get("delta", {})
                        if delta.get("type") == "text_delta" and isinstance(delta.get("text"), str):
                            progress("delta", delta["text"])
                elif kind == "assistant" and event.get("error"):
                    hint = _diagnose((event.get("error"), event.get("message"))) or hint
                elif kind == "assistant" and not event.get("parent_tool_use_id"):
                    report_model(event["message"].get("model"))
                    for block in event["message"]["content"]:
                        if block.get("type") == "tool_use":
                            progress(
                                "tool",
                                _tool(
                                    block["name"].removeprefix("mcp__labflow__"), block.get("input")
                                ),
                            )
                        elif block.get("type") == "text":
                            progress("text", block["text"])
                elif kind == "result":
                    sid = event.get("session_id")
                    finished = not event.get("is_error") and event.get("subtype") in (
                        "success",
                        None,
                    )
                    answer = event.get("result") or ""
                    if duplex:
                        # Claude Code drains input queued during the request
                        # before exiting. Keep reading replay ACKs and results.
                        process.stdin.close()
                    if not finished:
                        hint = _diagnose((answer, event.get("errors"))) or hint
            if sid:
                expected = native or session_id
                native = _uuid(sid)
                if not native or (expected and expected != native):
                    raise PlannerError(
                        hint or "规划端返回的原生会话编号不匹配，已停止。原对话已保留。"
                    )
            if engine == "claude" and kind == "result":
                for report in claude_usage.update(event, native_model):
                    progress("usage", report)
        await process.wait()
        stderr_hint = await diagnostics
        if process.returncode or not finished or not native or not answer.strip():
            if hint or stderr_hint:
                raise PlannerError(hint or stderr_hint)
            phase = "恢复原生会话" if session_id else "启动规划端"
            if native:
                phase = "生成回复"
            if finished and native and not answer.strip():
                raise PlannerError("规划端返回了空回复，请核查执行记录后重试。")
            raise PlannerError(
                f"{phase}时未收到完整结果（退出码 {process.returncode}）。请核查执行记录后重试。"
            )
        return native, answer.strip()

    try:
        return await asyncio.wait_for(consume(), args.minutes * 60 + 120)
    except BaseException:
        try:
            await stop_bridge(control)
        finally:
            await _stop(process)
        raise
    finally:
        if steering:
            steering.cancel()
            await asyncio.gather(steering, return_exceptions=True)
        diagnostics.cancel()
        await asyncio.gather(diagnostics, return_exceptions=True)
