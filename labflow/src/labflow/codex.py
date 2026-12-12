"""Run one bounded Codex CLI turn with optional public message previews."""

import asyncio
import json
import os
import signal
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from uuid import UUID

from .catalog import safe_model
from .codex_errors import codex_hint
from .network import configure_proxy
from .usage import CodexUsage, counts
from .worker_stream import WorkerStream


def worker_env() -> dict[str, str]:
    """Use the Codex account, without forwarding planner credentials."""
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("ANTHROPIC_", "GEMINI_"))
        and k
        not in {
            "CLAUDE_CODE_OAUTH_TOKEN",
            "GOOGLE_API_KEY",
            "CLAUDE_GEMINI_UPSTREAM_TOKEN",
            "LABFLOW_GEMINI_UPSTREAM_KEY",
            "LITELLM_MASTER_KEY",
        }
    }
    configure_proxy(env)
    return env


def _uuid(value: str) -> str | None:
    try:
        return str(UUID(value))
    except (ValueError, TypeError, AttributeError):
        return None


async def _read_lines(stream: asyncio.StreamReader):
    while True:
        try:
            line = await stream.readline()
        except ValueError:
            # A single command output event may exceed the stream limit.
            continue
        if not line:
            break
        yield line


async def _stop(process: asyncio.subprocess.Process) -> None:
    try:
        if os.name == "posix":
            os.killpg(process.pid, signal.SIGTERM)
            # A child can outlive the CLI or ignore SIGTERM.
            try:
                await asyncio.sleep(0.3)
            finally:
                os.killpg(process.pid, signal.SIGKILL)
        elif process.returncode is None:
            process.kill()
    except ProcessLookupError:
        pass
    await process.wait()


async def run_codex(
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
    on_output: Callable[[str], None] | None = None,
) -> dict:
    """Run or resume a turn. The caller owns the private folder and schema."""
    project, folder = project.resolve(), folder.resolve()
    schema_path, output = folder / "schema.json", folder / "report.json"
    argv = [executable]
    if Path(executable).is_absolute() and Path(executable).suffix == ".py":
        argv.insert(0, sys.executable)
    argv += [
        "-a",
        "never",
        "exec",
        "-c",
        'approval_policy="never"',
        "-C",
        str(project),
        "-s",
        "workspace-write",
        "--json",
        "--output-schema",
        str(schema_path),
        "-o",
        str(output),
    ]
    if not any((p / ".git").exists() for p in (project, *project.parents)):
        argv.append("--skip-git-repo-check")
    if model:
        argv += ["--model", model]
    if effort:
        argv += ["-c", f"model_reasoning_effort={json.dumps(effort)}"]
    if thread_id is not None:
        thread_id = _uuid(thread_id)
        if not thread_id:
            raise RuntimeError("Codex 续跑需要有效的会话 UUID。")
        argv += ["resume", thread_id]
    argv.append("-")
    env = worker_env()
    try:
        schema_path.write_text(json.dumps(schema), encoding="utf-8")
        output.unlink(missing_ok=True)
        # File-backed stdin avoids command-line quoting, size limits and leaks via ps.
        with tempfile.TemporaryFile(dir=folder) as data:
            data.write(prompt.encode("utf-8"))
            data.seek(0)
            process = await asyncio.create_subprocess_exec(
                *argv,
                cwd=project,
                env=env,
                stdin=data,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                start_new_session=os.name == "posix",
            )
    except OSError:
        raise RuntimeError("无法启动 Codex，请检查 CLI 路径、项目目录和任务目录权限。") from None

    resumed = thread_id is not None
    native_model = ""
    usage = {}
    preview = WorkerStream(on_output) if on_output else None
    failed = False
    hint = stderr_hint = ""

    async def consume(stream, *, events):
        nonlocal thread_id, usage, failed, hint, stderr_hint, native_model
        async for line in _read_lines(stream):
            if events:
                try:
                    event = json.loads(line)
                except (ValueError, RecursionError):
                    continue
                if not isinstance(event, dict):
                    continue
                kind = event.get("type")
                if kind in ("thread.started", "turn.started", "turn.completed"):
                    native_model = safe_model(event.get("model")) or native_model
                if kind == "thread.started":
                    current = _uuid(event.get("thread_id")) or thread_id
                    if thread_id and current != thread_id:
                        raise RuntimeError("Codex 返回了不匹配的会话 UUID。")
                    thread_id = current
                    if thread_id and on_thread:
                        on_thread(thread_id)
                if preview and kind in ("item.started", "item.updated", "item.completed"):
                    item = event.get("item")
                    if (
                        isinstance(item, dict)
                        and item.get("type") == "agent_message"
                        and item.get("delivery") != "async"
                        and not item.get("questions")
                        and event.get("thread_id", thread_id) == thread_id
                    ):
                        preview.text(item.get("id"), item.get("text"))
                if kind == "turn.completed" and isinstance(event.get("usage"), dict):
                    usage = counts(event["usage"])
                if kind == "turn.failed":
                    failed = True
                if kind not in ("turn.failed", "error"):
                    continue
                hint = codex_hint(event) or hint
            else:
                # Prefer the actual turn failure over unrelated startup warnings.
                if b"unexpected argument" in line.lower():
                    stderr_hint = "请检查 Codex CLI 版本和参数。"
                else:
                    stderr_hint = codex_hint(line) or stderr_hint

    done = asyncio.gather(
        consume(process.stdout, events=True),
        consume(process.stderr, events=False),
        process.wait(),
    )
    try:
        await asyncio.wait_for(asyncio.shield(done), timeout)
    except BaseException as exc:
        await _stop(process)
        # The CLI may have exited before the last child closed its pipes.
        try:
            await asyncio.wait_for(asyncio.gather(done, return_exceptions=True), 1)
        except asyncio.TimeoutError:
            pass
        if isinstance(exc, asyncio.TimeoutError):
            raise RuntimeError(f"Codex 执行超时（{timeout:g} 秒），已停止任务。") from None
        raise

    if usage and thread_id:
        counter = CodexUsage(folder.parent, thread_id, resumed)
        usage = counter.update(usage)
        counter.save()
    if failed or process.returncode:
        hint = hint or stderr_hint or "运行时未返回具体原因。"
        raise RuntimeError(f"Codex 执行失败（退出码 {process.returncode}）。{hint}")
    try:
        if output.stat().st_size > 1024 * 1024:
            raise RuntimeError("Codex 报告超过 1 MiB，请将详细结果保存为项目文件。")
        report = json.loads(output.read_text(encoding="utf-8"))
        if not isinstance(report, dict):
            raise ValueError
    except (OSError, ValueError, RecursionError):
        raise RuntimeError("Codex 未返回有效的 JSON 对象，请检查输出格式和模型支持。") from None
    if preview:
        preview.report(report)
    return {"report": report, "thread_id": thread_id, "usage": usage, "model": native_model}
