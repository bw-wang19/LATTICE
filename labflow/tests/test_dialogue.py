"""Protocol checks with no network calls or model credentials."""

import asyncio
import json
import tempfile
from contextlib import AsyncExitStack
from pathlib import Path
from uuid import uuid4

import pytest
from mcp.client import Client
from mcp.client.stdio import StdioServerParameters

from labflow import workflow
from labflow.__main__ import parse
from labflow.bridge import server_config
from labflow.cli import planner_command
from labflow.dialogue import Dialogue
from labflow.turn_channel import listen
from labflow.workflow import Journal

THREAD = str(uuid4())
QUESTION = {"question": "需要哪种报告？", "options": ["简版", "详版"], "requires_user": False}


def report(status="completed", questions=None):
    return {
        "status": status,
        "summary": "已评估",
        "evidence": ["3/4"],
        "artifacts": [],
        "reproduce": [],
        "blockers": [],
        "questions": questions or [],
    }


def dialogue(tmp_path, monkeypatch, reports, rounds=3):
    calls = []

    async def worker(**kwargs):
        calls.append(kwargs)
        return {"thread_id": THREAD, "report": reports[len(calls) - 1], "usage": {}}

    monkeypatch.setattr(workflow, "run_codex", worker)
    return Dialogue(Journal(tmp_path, tmp_path / "state"), "codex", None, 60, rounds, "exec"), calls


def test_review_rounds_original_thread_and_budget(tmp_path, monkeypatch):
    d, calls = dialogue(
        tmp_path, monkeypatch, [report("needs_input", [QUESTION]), report(), report()]
    )

    async def exchange():
        a = await d.start("报告", "详版，包含表格")
        assert a["questions"][0]["options"] == ["简版", "详版"]
        with pytest.raises(ValueError):
            await d.review(a["review_id"], "accept", "完成")
        with pytest.raises(ValueError):
            await d.review(a["review_id"], "answer", answers=[])
        b = await d.review(a["review_id"], "answer", answers=["详版"])
        with pytest.raises(ValueError):
            await d.review(a["review_id"], "answer", answers=["简版"])
        assert b["remaining_rounds"] == 1
        c = await d.review(b["review_id"], "revise", "缺原始表，补上")
        assert c["remaining_rounds"] == 0
        with pytest.raises(ValueError, match="预算"):
            await d.review(c["review_id"], "revise", "重复")
        with pytest.raises(ValueError):
            await d.start("重复", "跳过上限")
        assert (await d.review(c["review_id"], "accept", "对照数据已核查"))["decision"] == "accept"
        assert d.journal.entry(c["run_id"])["resume_run"] == b["run_id"]
        assert d.journal.entry(b["run_id"])["resume_run"] == a["run_id"]
        assert [i["thread_id"] for i in calls] == [None, THREAD, THREAD]
        assert calls[0]["timeout"] >= calls[1]["timeout"] >= calls[2]["timeout"]
        assert "详版" in calls[1]["prompt"] and "缺原始表" in calls[2]["prompt"]
        assert "对照数据已核查" in d.journal.markdown()

    asyncio.run(exchange())


@pytest.mark.parametrize(
    "raw", [report("blocked"), report("needs_input", [{**QUESTION, "requires_user": True}])]
)
def test_user_decision_blocks_automatic_answer(tmp_path, monkeypatch, raw):
    d, calls = dialogue(tmp_path, monkeypatch, [raw])
    r = asyncio.run(d.start("测试", "不改变评测协议"))
    assert "review_id" not in r
    assert len(calls) == 1


def test_expired_budget(tmp_path, monkeypatch):
    d, calls = dialogue(tmp_path, monkeypatch, [report("partial")])

    async def exercise():
        r = await d.start("标题", "任务")
        d.deadline = 0
        with pytest.raises(ValueError, match="预算"):
            await d.review(r["review_id"], "revise", "补对照")
        await d.review(r["review_id"], "escalate", "无法按时补齐")
        assert len(calls) == 1

    asyncio.run(exercise())


def test_approval_flags_and_transport(tmp_path):
    for confirm in (True, False):
        args = parse(
            ["--transport", "app-server", "--rounds", "4"] + (["--confirm"] if confirm else [])
        )
        cmd = planner_command(args, tmp_path)
        config = json.loads(cmd[cmd.index("--mcp-config") + 1])["mcpServers"]["labflow"]
        assert config["args"][-4:] == ["--rounds", "4", "--transport", "app-server"]
        assert ("mcp__labflow__review" in cmd[cmd.index("--allowedTools") + 1]) != confirm
    with pytest.raises(SystemExit):
        parse(["--rounds", "0"])


@pytest.mark.parametrize("web", [False, True])
def test_mcp_followup_reaches_same_codex_process_context(tmp_path, web):
    executable = tmp_path / "fake.py"
    executable.write_text(
        """import sys,json
from pathlib import Path
args=sys.argv
task=sys.stdin.read()
assert 'model_reasoning_effort="high"' in args
if "resume" in args:
    assert args[-2]==%r and "详版" in task
    result=%r
else:
    result=%r
print(json.dumps({"type":"thread.started","thread_id":%r}))
Path(args[args.index("-o")+1]).write_text(json.dumps(result))
"""
        % (THREAD, report(), report("needs_input", [QUESTION]), THREAD)
    )
    cfg = server_config(tmp_path, str(executable), 1, None, effort="high")
    params = StdioServerParameters(
        command=cfg["command"],
        args=cfg["args"],
        cwd=tmp_path,
        env={"LABFLOW_HOME": str(tmp_path / "state")},
    )

    approvals = []
    output = []

    def progress(kind, value):
        if kind == "worker":
            output.append(value)
        elif kind == "approval":
            approvals.append(value)
            choice = asyncio.get_running_loop().create_future()
            choice.set_result(True)
            return choice

    async def exercise():
        async with AsyncExitStack() as stack:
            if web:
                control = stack.enter_context(tempfile.TemporaryDirectory())
                await stack.enter_async_context(listen(Path(control), progress))
                params.args.extend(["--control", control, "--web-permission", "ask"])
            client = await stack.enter_async_context(Client(params, read_timeout_seconds=10))

            async def call(name, **kwargs):
                res = await client.call_tool(name, kwargs)
                assert not res.is_error, res.content
                return json.loads(res.content[0].text)

            first = await call("delegate", title="报告", task="需要详细过程")
            second = await call(
                "review", review_id=first["review_id"], decision="answer", answers=["详版"]
            )
            assert second["status"] == "completed" and second["round"] == 2
            if web:
                assert "已评估" in "".join(output)
                second = await call(
                    "review", review_id=second["review_id"], decision="revise", feedback="详版补表"
                )
            await call(
                "review", review_id=second["review_id"], decision="accept", feedback="已核对"
            )
            rec = await call("history", run_id=second["run_id"])
            assert rec["review"]["decision"] == "accept"
            assert rec["effort"] == "high"
            if web:
                assert [item["task"] for item in approvals] == [
                    "需要详细过程",
                    "需要哪种报告？\n→ 详版",
                    "详版补表",
                ]

    asyncio.run(exercise())


def native_dialogue(tmp_path, monkeypatch, worker, rounds=3):
    from labflow import appserver

    monkeypatch.setattr(appserver, "run_appserver", worker)
    return Dialogue(Journal(tmp_path, tmp_path / "state"), "codex", None, 60, rounds, "app-server")


def test_live_questions_revise_and_accept(tmp_path, monkeypatch):
    calls = []

    async def worker(**kwargs):
        calls.append(kwargs["thread_id"])
        kwargs["on_thread"](THREAD)
        if len(calls) == 1:
            assert await kwargs["on_question"]([QUESTION]) == ["详版"]
        else:
            assert "缺表" in kwargs["prompt"]
        return {"thread_id": THREAD, "report": report(), "usage": {}}

    d = native_dialogue(tmp_path, monkeypatch, worker)

    async def exercise():
        a = await d.start("报告", "要详版")
        assert a["live"] and d.journal.entry(a["run_id"])["questions"] == [QUESTION]
        b = await d.review(a["review_id"], "answer", answers=["详版"])
        assert a["run_id"] == b["run_id"]
        with pytest.raises(ValueError, match="过期"):
            await d.review(a["review_id"], "answer", answers=["简版"])
        c = await d.review(b["review_id"], "revise", "缺表")
        assert c["remaining_rounds"] == 0 and calls == [None, THREAD]
        assert d.journal.entry(b["run_id"])["interactions"][0]["answers"] == ["详版"]
        await d.review(c["review_id"], "accept", "已核对")
        assert "详版" in d.journal.markdown()

    asyncio.run(exercise())


def test_expired_native_question_during_cleanup(tmp_path, monkeypatch):
    expire = asyncio.Event()
    cleaning = asyncio.Event()

    async def worker(**kwargs):
        question = asyncio.create_task(kwargs["on_question"]([QUESTION]))
        await expire.wait()
        question.cancel()
        await asyncio.gather(question, return_exceptions=True)
        cleaning.set()
        await asyncio.sleep(0.02)
        raise RuntimeError("已失效")

    d = native_dialogue(tmp_path, monkeypatch, worker)

    async def exercise():
        a = await d.start("报告", "要详版")
        expire.set()
        await cleaning.wait()
        b = await d.review(a["review_id"], "answer", answers=["详版"])
        assert b["status"] == "failed" and "review_id" not in b and d.pending is None
        assert b["round"] == 1

    asyncio.run(exercise())


@pytest.mark.parametrize("stop", ["close", "escalate", "limit"])
def test_stop_while_waiting_releases_lock(tmp_path, monkeypatch, stop):
    async def worker(**kwargs):
        kwargs["on_thread"](THREAD)
        await kwargs["on_question"]([QUESTION])
        raise AssertionError("answer not expected")

    d = native_dialogue(tmp_path, monkeypatch, worker, 1 if stop == "limit" else 3)

    async def exercise():
        a = await d.start("报告", "要详版")
        if stop == "close":
            await d.close()
        elif stop == "escalate":
            await d.review(a["review_id"], "escalate", "请用户选")
        else:
            assert a["status"] == "failed" and "上限" in a["summary"]
        rec = d.journal.entry(a["run_id"])
        assert rec["status"] == ("failed" if stop == "limit" else "cancelled")
        assert rec["questions"] == [QUESTION] and "interactions" not in rec
        assert d.running is None
        with workflow.FileLock(d.journal.root / "worker.lock", timeout=0):
            pass

    asyncio.run(exercise())


def test_worker_output_may_continue_while_an_async_answer_awaits_approval():
    from labflow.turn_channel import BridgeChannel

    async def exercise(control):
        received = asyncio.Event()
        pending = asyncio.get_running_loop().create_future()
        chunks = []

        def progress(kind, value):
            if kind == "approval":
                received.set()
                return pending
            if kind == "worker":
                chunks.append(value)
                pending.set_result(True)

        async with listen(control, progress):
            channel = BridgeChannel(control, "ask")
            try:
                job = asyncio.create_task(channel.authorize("回复问题", "详版"))
                await asyncio.wait_for(received.wait(), 2)
                channel.output("还有一项检查")
                await asyncio.wait_for(job, 2)
                await channel.flush()
                assert chunks == ["还有一项检查"]
            finally:
                channel.close()

    with tempfile.TemporaryDirectory() as root:
        asyncio.run(exercise(Path(root)))
