"""Small stdio interface launched only inside a LabFlow conversation."""

import asyncio
import json
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from .dialogue import Decision, Dialogue
from .workflow import Journal


def server_config(
    project: Path,
    command: str,
    minutes: int,
    model: str | None,
    *,
    single: bool = False,
    rounds: int = 3,
    transport: str = "exec",
    executor: str = "codex",
    effort: str | None = None,
) -> dict:
    args = [
        "-I",
        "-m",
        "labflow",
        "_serve",
        "-C",
        str(project),
        "--worker-command",
        command,
        "--executor",
        executor,
        "--minutes",
        str(minutes),
        "--rounds",
        str(rounds),
        "--transport",
        transport,
    ]
    if model:
        args.extend(["--executor-model", model])
    if effort:
        args.extend(["--executor-effort", effort])
    if single:
        args.append("--single")
    return {
        "command": sys.executable,
        "args": args,
        "type": "stdio",
        "timeout": (minutes * 60 + 60) * 1000,
    }


def serve(
    journal: Journal,
    command: str,
    minutes: int,
    model: str | None,
    single: bool,
    rounds: int = 3,
    transport: str = "exec",
    executor: str = "codex",
    control: Path | None = None,
    effort: str | None = None,
) -> None:
    from mcp.server import MCPServer

    session = Dialogue(
        journal, command, model, minutes * 60, rounds, transport, executor=executor, effort=effort
    )

    def stopping():
        return control is not None and ((control / "stop").exists() or not control.exists())

    async def watch():
        while not stopping():
            await asyncio.sleep(0.15)
        await session.close()
        (control / "listening").unlink(missing_ok=True)

    @asynccontextmanager
    async def lifespan(_server):
        watcher = None
        if control:
            (control / "listening").touch()
            watcher = asyncio.create_task(watch())
        try:
            yield {}
        finally:
            if watcher:
                watcher.cancel()
                await asyncio.gather(watcher, return_exceptions=True)
            await session.close()
            if control:
                (control / "listening").unlink(missing_ok=True)

    server = MCPServer("labflow", log_level="WARNING", lifespan=lifespan)
    called = False

    async def no_followup(_run_id: str, _questions: list[dict]) -> list[str]:
        raise RuntimeError("单轮联调不处理追加提问。")

    @server.tool()
    async def delegate(title: str, task: str, resume_run: str = "") -> str:
        """用户已授权时，派执行端实现工程、执行实验或生成论文文件。task 含范围与验收条件。仅续做同一任务时填 resume_run。完成自动回传。"""
        nonlocal called
        if stopping():
            raise ValueError("本轮已停止。")
        if single and called:
            raise ValueError("联调只允许一次执行。")
        called = True
        if single:
            result = await journal.delegate(
                title,
                task,
                resume_run,
                command=command,
                executor=executor,
                seconds=minutes * 60,
                model=model,
                effort=effort,
                on_question=no_followup if transport == "app-server" else None,
            )
        else:
            result = await session.start(title, task, resume_run)
        return json.dumps(result, ensure_ascii=False)

    if not single:

        @server.tool()
        async def review(
            review_id: str,
            decision: Decision,
            feedback: str = "",
            answers: list[str] | None = None,
        ) -> str:
            """处理最近一轮。answer 按顺序传 answers。revise 在原会话补交。accept 验收，escalate 停止请用户拍板。后三项需 feedback。"""
            if stopping():
                raise ValueError("本轮已停止。")
            result = await session.review(review_id, decision, feedback, answers)
            return json.dumps(result, ensure_ascii=False)

    @server.tool()
    async def history(run_id: str = "", limit: int = 5) -> str:
        """查看当前课题近期决策和实验摘要。指定 run_id 取完整任务、结果与复现信息。"""
        return json.dumps(journal.history(run_id, limit), ensure_ascii=False)

    @server.tool()
    async def checkpoint(decision: str) -> str:
        """记录用户已确定的科研决策、理由及下一步，供后续会话恢复。不要记录完整聊天。"""
        return json.dumps(journal.checkpoint(decision), ensure_ascii=False)

    server.run()
