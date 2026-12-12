"""One bounded Planner ↔ Executor conversation per active MCP server."""

import asyncio
import json
import time
import uuid
from collections.abc import Callable
from typing import Literal

from .workflow import Journal

Decision = Literal["answer", "revise", "accept", "escalate"]


class Dialogue:
    def __init__(
        self,
        journal: Journal,
        command: str,
        model: str | None,
        seconds: int,
        rounds: int,
        transport: str,
        executor: str = "codex",
        effort: str | None = None,
        on_output: Callable[[str], None] | None = None,
        on_usage: Callable[[str, str, dict], None] | None = None,
    ):
        self.journal = journal
        self.command = command
        self.executor = executor
        self.model = model
        self.effort = effort
        self.on_output = on_output
        self.on_usage = on_usage
        self.seconds = seconds
        self.rounds = rounds
        self.native = transport == "app-server"
        self.pending: dict | None = None
        self.running: asyncio.Task | None = None
        self.response: asyncio.Future | None = None

    async def start(self, title: str, task: str, resume_run: str = "") -> dict:
        if self.running or self.pending:
            raise ValueError("上一轮未结束，请先处理已返回的 review_id，勿重复派工。")
        self.title = title
        self.deadline = time.monotonic() + self.seconds
        self.number = 1
        return await self._run(task, resume_run)

    async def _run(self, task: str, previous: str) -> dict:
        self.question = asyncio.get_running_loop().create_future()
        self.running = asyncio.create_task(
            self.journal.delegate(
                self.title,
                task,
                previous,
                command=self.command,
                executor=self.executor,
                seconds=max(0.01, self.deadline - time.monotonic()),
                model=self.model,
                effort=self.effort,
                on_question=self._ask if self.native else None,
                round_number=self.number,
                on_output=self.on_output,
                on_usage=self.on_usage,
            )
        )
        return await self._receive()

    async def _ask(self, run_id: str, questions: list[dict]) -> list[str]:
        # Keep the original RPC pending; the planner sees one short tool result.
        if self.number >= self.rounds:
            raise RuntimeError(
                "已达本任务沟通上限，尚有待答问题："
                + " / ".join(q["question"] for q in questions)[:400]
            )
        self.response = asyncio.get_running_loop().create_future()
        self.question.set_result(
            dict(run_id=run_id, status="needs_input", questions=questions, live=True)
        )
        try:
            return await self.response
        finally:
            self.response = None

    async def _receive(self) -> dict:
        job = self.running
        assert job is not None
        try:
            await asyncio.wait({job, self.question}, return_when=asyncio.FIRST_COMPLETED)
            if job.done():
                self.running = None
                result = job.result()
            else:
                result = self.question.result()
        except asyncio.CancelledError:
            await self.close()
            raise
        result.update(
            round=self.number,
            remaining_rounds=self.rounds - self.number,
            remaining_seconds=max(0, int(self.deadline - time.monotonic())),
        )
        if result["status"] in {"failed", "cancelled", "blocked", "interrupted"}:
            result["next"] = "停止自动执行，向用户说明原因。"
            return result
        if result.get("live") is not True:
            row = self.journal.entry(result["run_id"])
            if not row.get("thread_id"):
                result["remaining_rounds"] = 0
        if any(q.get("requires_user") for q in result.get("questions", [])):
            result["next"] = "请用户决策，勿自行回答。获批后用该 run_id 续做。"
            return result
        result["review_id"] = uuid.uuid4().hex[:16]
        result["next"] = (
            "有待答问题。按顺序用 review(answer) 回复，涉及用户决策则 escalate。"
            if result["status"] == "needs_input"
            else "根据原任务验收。合格用 review(accept)，缺项用 review(revise) 提出具体补交要求。"
        )
        if result["remaining_rounds"] == 0 or result["remaining_seconds"] == 0:
            result["next"] = "已达预算。仅可 review(accept) 或 review(escalate)，不得重新派工。"
        self.pending = result
        return result

    async def review(
        self,
        review_id: str,
        decision: Decision,
        feedback: str = "",
        answers: list[str] | None = None,
    ) -> dict:
        item = self.pending
        if not item or review_id != item["review_id"]:
            raise ValueError("已处理或过期的 review_id，勿重复执行。")
        run_id = item["run_id"]
        if self.running and (self.running.done() or self.response is None or self.response.done()):
            # The turn can close while the planner is answering an async
            # question. Wait for cleanup, never return the old question again.
            self.pending = None
            self.question = asyncio.get_running_loop().create_future()
            return await self._receive()
        if decision not in {"answer", "revise", "accept", "escalate"}:
            raise ValueError("未知复核操作。")
        if decision != "answer" and not feedback.strip():
            raise ValueError("请说明复核依据、具体缺项或需要用户决定的事项。")
        if len(feedback) > 6000:
            raise ValueError("复核意见过长。")
        if decision in {"accept", "escalate"}:
            if decision == "accept" and item["status"] != "completed":
                raise ValueError("执行尚未完成，不能标记为通过。")
            self.pending = None
            if self.running:
                await self.close()
            self.journal.record_review(run_id, decision, feedback)
            return {"run_id": run_id, "decision": decision, "round": self.number}

        if not item["remaining_rounds"] or time.monotonic() >= self.deadline:
            raise ValueError("本任务预算已用完，请停止自动执行并汇报。")
        questions = item.get("questions", [])
        if decision == "answer":
            if (
                not questions
                or not answers
                or len(questions) != len(answers)
                or not all(a.strip() for a in answers)
            ):
                raise ValueError("需要按每个问题的顺序逐一回答。")
            feedback = "对上轮问题的回答（按顺序）\n" + json.dumps(answers, ensure_ascii=False)
            if len(feedback) > 6000:
                raise ValueError("答案过长。")
        elif questions:
            raise ValueError("还有未答的问题，请用 answer 或 escalate。")

        self.pending = None
        self.number += 1
        if self.running:
            assert self.response is not None
            self.question = asyncio.get_running_loop().create_future()
            self.response.set_result(answers)
            return await self._receive()
        self.journal.record_review(run_id, decision, feedback)
        return await self._run("继续同一任务，保持原定范围和验收标准。\n" + feedback, run_id)

    async def close(self) -> None:
        if self.running:
            self.running.cancel()
            await asyncio.gather(self.running, return_exceptions=True)
            self.running = None
        self.pending = None
