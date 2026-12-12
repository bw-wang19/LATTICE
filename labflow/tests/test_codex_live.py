"""Offline app-server peer: a turn cannot complete until we see its first delta."""

import asyncio
import json
import sys
from pathlib import Path

import pytest

from labflow.codex_live import run_codex_live
from labflow.runtimes import Options
from labflow.web_turn import PlannerError

SESSION = "67404b6d-2125-408b-9037-a2449ce55de0"

_PEER = r"""
import json, sys
from pathlib import Path

def read(method):
    msg = json.loads(input())
    assert msg["method"] == method
    return msg

def emit(**data):
    print(json.dumps(data), flush=True)

def event(method, **params):
    emit(method=method, params={"threadId":session, "turnId":"turn1", **params})

assert sys.argv[1:] == ["app-server", "--stdio"]
emit(id=read("initialize")["id"], result={})
read("initialized")
name = "labflow" if case == "conflict" else "local"
emit(id=read("config/read")["id"], result={"config":{"mcp_servers":{name:{"enabled": True}}}})
thread = json.loads(input())
Path("thread.json").write_text(json.dumps(thread))
emit(id=thread["id"], result={
    "model":"test-model", "approvalPolicy":"never", "cwd":str(Path.cwd()),
    "thread":{"id": session if case != "wrong" else "510a11b1-d358-4100-8341-9d799509ff83"},
    "sandbox":{"type":"workspaceWrite" if case == "unsafe" else "readOnly"}
})
msg = read("turn/start")
Path("turn.json").write_text(json.dumps(msg["params"]))
emit(id=msg["id"], result={"turn":{"id":"turn1"}})
event("item/agentMessage/delta", itemId="a", delta="stray", threadId="other")
event("item/agentMessage/delta", itemId="a", delta="old", turnId="turn0")
event("item/reasoning/textDelta", itemId="private", delta="hidden")
event("item/agentMessage/delta", itemId="a", delta="先查")
if case == "usage":
    event("thread/tokenUsage/updated", turnId="old", tokenUsage={
         "total":{"inputTokens":100,"outputTokens":10}, "last":{"inputTokens":5,"outputTokens":1}})
    for total, last in [(1020,20),(1020,20),(1050,30)]:
        event("thread/tokenUsage/updated", tokenUsage={
             "total":{"inputTokens":total,"outputTokens":total//10,"cachedInputTokens":total//2},
             "last":{"inputTokens":last,"outputTokens":last//10,"cachedInputTokens":last//2}})
if case == "network":
    event("error",willRetry=True,error={"message":"request timed out (private)"})
    event("error",willRetry=False,error={"message":"private"})
    sys.exit()
if case == "unavailable":
    event("turn/completed",turn={"id":"turn1","status":"failed",
        "error":{"message":"private","codexErrorInfo":"modelNotFound"}})
    sys.exit()
if case == "cancel":
    sys.stdin.read()
    sys.exit()
if case.startswith("steer"):
    for i in range(2 if case == "steer" else 1):
        req = read("turn/steer")
        Path(f"steer{i}").write_text(json.dumps(req["params"]))
        if case == "steer-refused":
            emit(id=req["id"], error={"message":"private failure"})
        elif case == "steer-wrong":
            emit(id=req["id"], result={"turnId":"other"})
        elif case != "steer-missing":
            emit(id=req["id"], result={"turnId":"turn1"})
event("item/completed", item={"type":"agentMessage","id":"a","phase":"commentary","text":"先查"})
tool={"type":"mcpToolCall","server":"labflow","tool":"history","arguments":{"task":"secret"}}
event("item/started", item=tool)
event("item/completed", item=tool)
event("item/agentMessage/delta", itemId="b", delta="结")
event("item/agentMessage/delta", itemId="b", delta="果")
for _ in range(2):
    event("item/completed", item={"type":"agentMessage","id":"b","phase":"final_answer","text":"结果"})
event("turn/completed", turn={"id":"turn1","status":"completed"})
sys.stdin.read()
"""


class Guidance:
    def __init__(self):
        self.ready = asyncio.Event()
        self.sent = []

    async def wait(self):
        await self.ready.wait()
        if len(self.sent) >= 2:
            await asyncio.Event().wait()
        key = len(self.sent)
        return key, f"引导{key}"

    def accepted(self, key):
        self.sent.append(key)


async def run(tmp_path, case, events, *, permission="auto", session_id=None):
    cmd = tmp_path / "codex"
    cmd.write_text(f"#!{sys.executable}\nsession={SESSION!r}\ncase={case!r}\n" + _PEER)
    cmd.chmod(0o700)
    control = tmp_path / "control"
    control.mkdir()
    guidance = Guidance()
    opts = Options(
        planner="codex",
        executor="codex",
        codex=str(cmd),
        minutes=2,
        rounds=3,
        transport="exec",
        model="test-model",
        planner_effort="high",
        permission=permission,
        guidance=guidance if case.startswith("steer") else None,
    )

    def progress(kind, value):
        events.append((kind, value))
        if kind == "delta":
            guidance.ready.set()

    result = await asyncio.wait_for(
        run_codex_live(opts, tmp_path, "本次请求", session_id, progress, control), 5
    )
    assert result == (SESSION, "结果")
    return guidance.sent


def read(path: Path):
    return json.loads(path.read_text())


def test_live_usage_excludes_previous_turn_and_duplicate_events(tmp_path, monkeypatch):
    monkeypatch.setenv("LABFLOW_HOME", str(tmp_path / "state"))
    events = []
    asyncio.run(run(tmp_path, "usage", events, session_id=SESSION))
    assert [v for k, v in events if k == "usage"] == [
        {"model": "test-model", "input": 20, "output": 2, "tokens": 22},
        {"model": "test-model", "input": 50, "output": 5, "tokens": 55},
    ]


def test_live_steer_and_resume(tmp_path):
    events = []
    assert asyncio.run(run(tmp_path, "steer", events, permission="ask", session_id=SESSION)) == [
        0,
        1,
    ]
    assert events == [
        ("ready", ""),
        ("model", "test-model"),
        ("effort", "high"),
        ("delta", "先查"),
        ("text", "先查"),
        ("tool", "history"),
        ("ready", ""),
        ("boundary", ""),
        ("delta", "结"),
        ("delta", "果"),
        ("text", "结果"),
    ]
    for i in range(2):
        msg = read(tmp_path / f"steer{i}")
        assert msg["threadId"] == SESSION and msg["expectedTurnId"] == "turn1"
        assert msg["input"][0]["text"] == f"引导{i}"
    thread = read(tmp_path / "thread.json")
    assert thread["method"] == "thread/resume"
    params = thread["params"]
    assert params["threadId"] == SESSION and params["excludeTurns"]
    assert params["approvalPolicy"] == "never" and params["sandbox"] == "read-only"
    assert params["model"] == "test-model"
    config = params["config"]
    assert config["mcp_servers.local.enabled"] is False
    assert config["mcp_servers.labflow.args"][-4:] == [
        "--control",
        str(tmp_path / "control"),
        "--web-permission",
        "ask",
    ]
    turn = read(tmp_path / "turn.json")
    assert turn["threadId"] == SESSION and turn["effort"] == "high"
    assert turn["input"][0]["text"] == "本次请求"


@pytest.mark.parametrize("case", ["steer-refused", "steer-wrong", "steer-missing"])
def test_unacknowledged_guidance_does_not_block_or_dequeue(tmp_path, case):
    assert asyncio.run(run(tmp_path, case, [], permission="read-only")) == []
    thread = read(tmp_path / "thread.json")
    assert thread["method"] == "thread/start"
    assert thread["params"]["config"]["mcp_servers.labflow.enabled_tools"] == ["history"]


@pytest.mark.parametrize("case", ["wrong", "unsafe", "conflict"])
def test_never_send_user_text_to_wrong_thread_or_policy(tmp_path, case):
    with pytest.raises(PlannerError, match="会话编号|沙箱|MCP"):
        asyncio.run(run(tmp_path, case, [], session_id=SESSION))
    assert not (tmp_path / "turn.json").exists()
    assert (tmp_path / "control/stop").exists()


def test_cancel_signals_active_bridge(tmp_path):
    async def cancel():
        events = []
        task = asyncio.create_task(run(tmp_path, "cancel", events))
        while not task.done() and ("delta", "先查") not in events:
            await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(cancel())
    assert (tmp_path / "control/stop").exists()


@pytest.mark.parametrize(("case", "hint"), [("network", "代理"), ("unavailable", "模型")])
def test_planner_diagnostics(tmp_path, case, hint):
    events = []
    with pytest.raises(PlannerError, match=hint) as exc:
        asyncio.run(run(tmp_path, case, events))
    assert "private" not in str(exc.value) + str(events)
    assert "登录" not in str(exc.value)
    if case == "network":
        assert any(k == "retry" and "超时" in v for k, v in events)
