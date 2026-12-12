"""Per-project research journal. The planner never supplies a shell command or cwd."""

import asyncio
import hashlib
import json
import os
import re
import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from filelock import FileLock, Timeout
from pydantic import BaseModel, ValidationError

from .catalog import safe_model
from .codex import run_codex
from .prompts import WORKER


class Question(BaseModel, extra="forbid"):
    question: str
    options: list[str]
    requires_user: bool


class Report(BaseModel, extra="forbid"):
    status: Literal["completed", "partial", "blocked", "needs_input"]
    summary: str
    evidence: list[str]
    artifacts: list[str]
    reproduce: list[str]
    blockers: list[str]
    questions: list[Question]


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def write_json(path: Path, data: dict) -> None:
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def state_dir(project: Path) -> Path:
    default = Path(os.getenv("XDG_STATE_HOME", Path.home() / ".local/state")) / "labflow"
    home = Path(os.getenv("LABFLOW_HOME", default)).expanduser().resolve()
    key = hashlib.sha256(os.fsencode(project.resolve())).hexdigest()[:20]
    return home / key


def fingerprint(project: Path, name: str) -> dict:
    relative = Path(name)
    target = (project / relative).resolve()
    if relative.is_absolute() or not target.is_relative_to(project) or not target.is_file():
        raise ValueError(f"产物缺失或路径不在项目内：{name[:150]}")
    size = target.stat().st_size
    info = {"path": name, "bytes": size}
    if size <= 8 * 1024 * 1024:
        info["sha256"] = hashlib.sha256(target.read_bytes()).hexdigest()
    return info


def validate(project: Path, report: dict) -> tuple[dict, list[dict]]:
    try:
        parsed = Report.model_validate({"questions": [], **report})
    except ValidationError as exc:
        raise ValueError("执行端最终报告格式不符合约定，查看本轮 report.json。") from exc
    if parsed.status == "needs_input":
        if not parsed.questions or any(not q.question.strip() for q in parsed.questions):
            raise ValueError("执行端要求澄清但缺少问题。")
    elif parsed.questions:
        raise ValueError("待回答的问题必须使用 needs_input。")
    if not parsed.summary.strip():
        raise ValueError("执行端没有交付摘要。")
    if parsed.status == "completed" and not any(item.strip() for item in parsed.evidence):
        raise ValueError("完成报告缺少证据。")
    files = [fingerprint(project, name) for name in dict.fromkeys(parsed.artifacts)]
    return parsed.model_dump(), files


class Journal:
    def __init__(self, project: Path, root: Path | None = None):
        self.project = project.resolve(strict=True)
        self.root = root or state_dir(self.project)
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)

    def checkpoint(self, decision: str) -> dict:
        if not 1 <= len(decision.strip()) <= 1200:
            raise ValueError("决策请写成 1 到 1200 字。")
        item = {"time": now(), "decision": decision.strip()}
        write_json(self.root / f"note-{uuid.uuid4().hex}.json", item)
        return item

    def entry(self, run_id: str) -> dict:
        if not re.fullmatch(r"[0-9a-f]{12}", run_id):
            raise ValueError("无效的 run_id。")
        path = self.root / run_id / "run.json"
        if not path.is_file():
            raise ValueError("当前项目没有这一轮记录。")
        record = read_json(path)
        if record["status"] == "running":
            # A crashed server leaves no OS lock. Check this run's file again
            # after acquiring the lock to avoid racing a normal completion.
            try:
                with FileLock(self.root / "worker.lock", timeout=0):
                    record = read_json(path)
                    if record["status"] == "running":
                        record.update(
                            status="interrupted", summary="上次执行中断，请核查已有产物。"
                        )
                        write_json(path, record)
            except Timeout:
                pass
        return record

    def history(self, run_id: str = "", limit: int = 5) -> dict:
        if run_id:
            return self.entry(run_id)
        limit = max(1, min(20, limit))
        paths = sorted(
            self.root.glob("*/run.json"), key=lambda p: p.stat().st_mtime_ns, reverse=True
        )
        notes = sorted(
            self.root.glob("note-*.json"), key=lambda p: p.stat().st_mtime_ns, reverse=True
        )
        runs = []
        for path in paths[:limit]:
            row = self.entry(path.parent.name)
            runs.append(
                {key: row[key] for key in ("run_id", "started", "title", "status", "summary")}
            )
        return {"runs": runs, "decisions": [read_json(path) for path in notes[:limit]]}

    def markdown(self) -> str:
        """Portable notes omit local paths, session IDs and worker internals."""
        lines = [f"# {self.project.name} · 科研记录"]
        entries = [read_json(p) for p in self.root.glob("note-*.json")]
        entries.extend(self.entry(p.parent.name) for p in self.root.glob("*/run.json"))
        for row in sorted(entries, key=lambda r: r.get("time") or r["started"]):
            if "decision" in row:
                lines.extend(["", f"## 决策 · {row['time']}", "", row["decision"]])
                continue
            lines.extend(
                [
                    "",
                    f"## {row['title']} · `{row['run_id']}`",
                    "",
                    f"{row['started']} · {row['status']}",
                    "",
                    row["summary"],
                ]
            )
            for field, label in [
                ("evidence", "证据"),
                ("blockers", "待解决"),
                ("artifacts", "产物"),
            ]:
                if row.get(field):
                    lines.extend(["", f"### {label}", ""])
                    for value in row[field]:
                        lines.append(f"- `{value}`" if field == "artifacts" else f"- {value}")
            if row.get("questions"):
                lines.extend(["", "### 澄清问题", ""])
                lines.extend(f"- {q['question']}" for q in row["questions"])
            for exchange in row.get("interactions", []):
                lines.extend(["", "### 执行中答疑", ""])
                for question, answer in zip(
                    exchange["questions"], exchange["answers"], strict=False
                ):
                    lines.extend(["- " + question["question"], "  - " + answer])
            if row.get("review"):
                lines.extend(["", "### Planner 复核", "", row["review"]["feedback"]])
            if row.get("reproduce"):
                lines.extend(["", "### 复现", "", "```sh", *row["reproduce"], "```"])
        return "\n".join(lines)

    async def delegate(
        self,
        title: str,
        task: str,
        resume_run: str = "",
        *,
        command: str,
        seconds: float,
        model: str | None = None,
        effort: str | None = None,
        on_question: Callable[[str, list[dict]], Awaitable[list[str]]] | None = None,
        round_number: int = 1,
        executor: str = "codex",
        on_output: Callable[[str], None] | None = None,
        on_usage: Callable[[str, str, dict], None] | None = None,
    ) -> dict:
        if not 1 <= len(title.strip()) <= 120 or not 1 <= len(task.strip()) <= 12000:
            raise ValueError("请提供简短标题（1–120 字）和完整任务（1–12000 字）。")
        if executor != "codex" and on_question:
            raise ValueError("只有 Codex 执行端支持原生问答。")
        thread = None
        if resume_run:
            previous = self.entry(resume_run)
            if previous.get("executor", "codex") != executor:
                raise ValueError("执行端已变更，不能跨运行时续接。请新建任务并引用原结果。")
            thread = previous.get("thread_id")
            if not thread:
                raise ValueError("该轮没有可续接的执行端会话，请在新任务里引用产物。")
        # A FileLock instance is reentrant, even for different coroutines.
        lock = FileLock(self.root / "worker.lock", timeout=0)
        try:
            lock.acquire()
        except Timeout as exc:
            raise ValueError("这个项目已有任务在执行。用 history 查看，勿重复派工。") from exc
        try:
            run_id = uuid.uuid4().hex[:12]
            folder = self.root / run_id
            folder.mkdir(mode=0o700)
            row = dict(
                run_id=run_id,
                started=now(),
                title=title.strip(),
                task=task.strip(),
                resume_run=resume_run,
                status="running",
                summary="",
                budget_seconds=seconds,
                round_number=round_number,
                executor=executor,
                model=model,
                effort=effort,
                transport="app-server" if on_question else "exec",
            )
            write_json(folder / "run.json", row)
            prompt = f"{WORKER}\n\n本轮编号 {run_id}，最长 {seconds:g} 秒。\n{title}\n{task}"

            def save_thread(session_id: str) -> None:
                row["thread_id"] = session_id
                write_json(folder / "run.json", row)

            async def ask(questions: list[dict]) -> list[str]:
                assert on_question is not None
                row["questions"] = questions
                write_json(folder / "run.json", row)
                answers = await on_question(run_id, questions)
                row.pop("questions")
                row.setdefault("interactions", []).append(
                    {"questions": questions, "answers": answers}
                )
                write_json(folder / "run.json", row)
                return answers

            runner = run_codex
            extra = {}
            if on_output is not None:
                extra["on_output"] = on_output
                prompt += (
                    "\n执行中可用简短的公开消息说明进度和中间结果，勿附原始日志、"
                    "密钥、会话标识或内部推理。最终交付仍只用指定 JSON。"
                )
            if executor != "codex":
                from .claude_worker import run_claude

                runner = run_claude
                extra["api"] = executor == "claude-api"
            if on_question:
                from .appserver import run_appserver

                runner = run_appserver
                extra["on_question"] = ask
                prompt += "\n既定范围内可用原生提问工具询问 Planner，收到答复再继续相关步骤。需本人拍板的事项按上文交付 needs_input 和 requires_user=true，不走原生提问。"
            else:
                prompt += "\n本轮所有提问通过 needs_input 交付，不要调用交互式提问工具。"
            try:
                if on_usage:
                    on_usage(run_id, model or "", {})
                result = await runner(
                    executable=command,
                    project=self.project,
                    folder=folder,
                    prompt=prompt,
                    schema=Report.model_json_schema(),
                    timeout=seconds,
                    model=model,
                    effort=effort,
                    thread_id=thread,
                    on_thread=save_thread,
                    **extra,
                )
                row.update(thread_id=result["thread_id"], usage=result["usage"])
                if actual_model := safe_model(result.get("model")):
                    row["model"] = actual_model
                if on_usage:
                    on_usage(run_id, row["model"] or "", row["usage"])
                report, files = validate(self.project, result["report"])
                row.update(report, files=files)
            except asyncio.CancelledError:
                row.update(status="cancelled", summary="执行已取消，请核查工作区中的部分产物。")
                raise
            except (RuntimeError, ValueError, OSError) as exc:
                row.update(status="failed", summary=str(exc)[:700])
            finally:
                row["finished"] = now()
                write_json(folder / "run.json", row)
            return {
                k: row[k]
                for k in (
                    "run_id",
                    "status",
                    "summary",
                    "evidence",
                    "artifacts",
                    "reproduce",
                    "blockers",
                    "questions",
                )
                if k in row
            }
        finally:
            lock.release()

    def record_review(self, run_id: str, decision: str, feedback: str) -> None:
        row = self.entry(run_id)
        if row["status"] == "running":
            raise ValueError("任务仍在运行。")
        row["review"] = {"decision": decision, "feedback": feedback, "time": now()}
        write_json(self.root / run_id / "run.json", row)
