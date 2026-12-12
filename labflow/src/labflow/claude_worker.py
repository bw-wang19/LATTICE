"""Run one project-scoped Claude Code turn without granting a shell or MCP tools."""

import asyncio
import json
import os
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

from .codex import _read_lines, _stop, _uuid

_LIMITS = (
    "本轮只可在当前项目内检查和编辑文件，不能执行命令、运行测试或启动实验。"
    "若验收需要实际运行，请先完成可直接处理的部分，再返回 partial 或 blocked，"
    "在 blockers 说明缺少的验证。不要把拟执行的命令或已有日志当作本轮实测证据。"
)


def _environment(api: bool) -> dict[str, str]:
    env = os.environ.copy()
    for key in ("CLAUDECODE", "CODEX_API_KEY", "OPENAI_API_KEY"):
        env.pop(key, None)
    if api:
        if not env.get("ANTHROPIC_API_KEY", "").strip():
            raise RuntimeError("Claude API 执行器需要在后端环境设置 ANTHROPIC_API_KEY。")
        for key in list(env):
            if key.startswith(
                (
                    "CLAUDE_CODE_USE_",
                    "CLAUDE_CODE_OAUTH_",
                    "CLAUDE_CODE_AUTH_",
                    "CLAUDE_GEMINI_",
                    "ANTHROPIC_AUTH_",
                    "GEMINI_",
                )
            ) or key in {
                "CLAUDE_CODE_API_KEY_FILE_DESCRIPTOR",
                "ANTHROPIC_API_KEY_FILE_DESCRIPTOR",
                "ANTHROPIC_CUSTOM_HEADERS",
                "GOOGLE_API_KEY",
            }:
                del env[key]
    return env


async def _result(
    process: asyncio.subprocess.Process,
    thread_id: str | None,
    on_thread: Callable[[str], None] | None,
) -> tuple[str, dict]:
    session, result = None, None
    async for line in _read_lines(process.stdout):
        try:
            event = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if not isinstance(event, dict):
            continue
        kind = event.get("type")
        if kind == "result":
            result = event
        elif kind != "system" or event.get("subtype") != "init":
            continue
        # Publish the ID on init so even a cancelled turn can be resumed.
        if event.get("session_id") is not None:
            current = _uuid(event["session_id"])
            expected = session or thread_id
            if not current or (expected and current != expected):
                raise RuntimeError("Claude Code 返回了无效或不匹配的会话 UUID。")
            if not session and on_thread:
                on_thread(current)
            session = current

    await process.wait()
    if process.returncode or (
        result and (result.get("is_error") or result.get("subtype") not in (None, "success"))
    ):
        # CLI output can include credentials and private tool results.
        raise RuntimeError(
            f"Claude Code 执行失败（退出码 {process.returncode}）。"
            "请检查登录、配额、模型和 CLI 版本（需支持 --restricted）。"
        )
    if not result or not session:
        raise RuntimeError("Claude Code 未返回包含会话 UUID 的 JSON 结果。")
    return session, result


async def run_claude(
    *,
    executable: str,
    project: Path,
    folder: Path,
    prompt: str,
    schema: dict,
    timeout: float,
    model: str | None = None,
    effort: str | None = None,
    thread_id: str | None = None,
    on_thread: Callable[[str], None] | None = None,
    api: bool = False,
) -> dict:
    """Run or resume a Claude Code session and save only its structured report."""
    project, folder = project.resolve(), folder.resolve()
    output = folder / "report.json"
    schema_json = json.dumps(schema, ensure_ascii=False)
    argv = [executable]
    if Path(executable).is_absolute() and Path(executable).suffix == ".py":
        argv.insert(0, sys.executable)
    argv += [
        "-p",
        "--verbose",
        "--output-format",
        "stream-json",
        "--json-schema",
        schema_json,
        "--restricted",
        "--safe-mode",
        "--strict-mcp-config",
        "--disable-slash-commands",
        "--permission-mode",
        "acceptEdits",
        "--permission-prompts",
        "none",
        "--tools",
        "Read,Glob,Grep,Edit,Write",
        "--append-system-prompt",
        _LIMITS,
    ]
    if api:
        # --bare skips keychain/OAuth and narrows file tools to Read and Edit.
        argv.append("--bare")
    if model:
        argv += ["--model", model]
    if effort:
        argv += ["--effort", effort]
    if thread_id is not None:
        thread_id = _uuid(thread_id)
        if not thread_id:
            raise RuntimeError("Claude Code 续跑需要有效的会话 UUID。")
        argv += ["--resume", thread_id]
    env = _environment(api)
    try:
        (folder / "schema.json").write_text(schema_json, encoding="utf-8")
        output.unlink(missing_ok=True)
        with tempfile.TemporaryFile(dir=folder) as data:
            data.write(prompt.encode("utf-8"))
            data.seek(0)
            process = await asyncio.create_subprocess_exec(
                *argv,
                cwd=project,
                env=env,
                stdin=data,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                start_new_session=os.name == "posix",
                limit=4 * 1024 * 1024,
            )
    except OSError:
        raise RuntimeError(
            "无法启动 Claude Code，请检查 CLI 路径、项目目录和任务目录权限。"
        ) from None

    try:
        session, event = await asyncio.wait_for(_result(process, thread_id, on_thread), timeout)
    except BaseException as exc:
        # Drain pending output so a full pipe cannot block process.wait() on cancellation.
        async def drain():
            while await process.stdout.read(65536):
                pass

        await asyncio.gather(_stop(process), drain())
        if isinstance(exc, asyncio.TimeoutError):
            raise RuntimeError(f"Claude Code 执行超时（{timeout:g} 秒），已停止任务。") from None
        raise

    report = event.get("structured_output", event.get("result"))
    try:
        if isinstance(report, str):
            report = json.loads(report)
        if not isinstance(report, dict):
            raise ValueError
        raw = json.dumps(report, ensure_ascii=False, allow_nan=False)
        if len(raw.encode()) > 1024 * 1024:
            raise RuntimeError("Claude Code 报告超过 1 MiB，请将详细结果保存为项目文件。")
        output.write_text(raw, encoding="utf-8")
    except (ValueError, RecursionError):
        raise RuntimeError(
            "Claude Code 未返回有效的 JSON 对象，请检查模型对结构化输出的支持。"
        ) from None

    usage = event.get("usage")
    tokens = {k: v for k, v in usage.items() if type(v) is int} if isinstance(usage, dict) else {}
    return {"report": report, "thread_id": session, "usage": tokens}
