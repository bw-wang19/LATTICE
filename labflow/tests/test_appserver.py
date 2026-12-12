import asyncio
import json

import pytest

from labflow.appserver import run_appserver

THREAD = "b9e40fa3-7359-43ba-8a92-395b85141eb1"
MOCK = r"""
import json, os, sys, time

def read(method=None):
    msg = json.loads(input())
    assert msg.get("method") == method
    return msg

def send(**message):
    print(json.dumps(message), flush=True)

assert sys.argv[1:] == ["app-server", "--stdio"]
assert not any(os.environ.get(k) for k in ["ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY"])
thread = "b9e40fa3-7359-43ba-8a92-395b85141eb1"
scope = {"threadId": thread, "turnId": "active"}
init = read("initialize")
assert init["params"]["capabilities"]["experimentalApi"]
send(id=init["id"], result={})
read("initialized")
resume = os.environ.get("MOCK_RESUME")
opening = read("thread/resume" if resume else "thread/start")
params = opening["params"]
assert "effort" not in params
if resume:
    assert params["threadId"] == thread and params["model"] == "chosen"
assert params["approvalPolicy"] == "never" and params["sandbox"] == "workspace-write"
assert params["cwd"] == os.getcwd()
assert params["config"]["features.default_mode_request_user_input"]
send(id=opening["id"], result={"thread":{"id":thread}, "sandbox":{"type":"workspaceWrite"},
                               "model":"resolved" if resume else None})
turn = read("turn/start")
if resume:
    assert turn["params"]["effort"] == "high"
else:
    assert "effort" not in turn["params"]
assert turn["params"]["threadId"] == thread
assert turn["params"]["outputSchema"] == {"type":"object"}
mode = turn["params"]["input"][0]["text"]
if mode == "rpc-rate":
    send(id=turn["id"], error={"code":-1, "message":"private", "data":{"httpStatusCode":429}})
    sys.exit()
if mode == "rpc":
    print("private credentials", file=sys.stderr)
    send(id=turn["id"], error={"code": -1, "message":"private credentials"})
    sys.exit()
send(id=turn["id"], result={"turn":{"id":"active"}})

def finish(status="completed"):
    send(method="turn/completed", params={"threadId":thread, "turn":{"id":"active","status":status}})

if mode == "stream-io":
    send(method="error", params=dict(scope, willRetry=False, error={
        "message":"error sending request for url (https://private.example/)",
        "codexErrorInfo":{"responseTooManyFailedAttempts":{"httpStatusCode":None}}
    }))
    sys.exit()
if mode == "stream-timeout":
    send(method="error", params=dict(scope, willRetry=True, error={"message":"private timed out"}))
    finish("failed")
    sys.exit()
if mode == "stream-auth":
    error={"message":"private", "codexErrorInfo":{"responseStreamDisconnected":{"httpStatusCode":401}}}
    send(method="turn/completed", params={"threadId":thread, "turn":{"id":"active","status":"failed","error":error}})
    sys.exit()
if mode == "approvals":
    for method, result in [
        ("item/commandExecution/requestApproval", {"decision":"decline"}),
        ("item/fileChange/requestApproval", {"decision":"decline"}),
        ("item/permissions/requestApproval", {"permissions":{}, "scope":"turn"}),
        ("mcpServer/elicitation/request", {"action":"decline","content":None,"_meta":None}),
    ]:
        send(id=4, method=method, params=scope)
        assert read() == {"id":4, "result":result}
    send(id=5, method="account/chatgptAuthTokens/refresh", params={})
    assert read()["error"]["code"] == -32601
if mode in ("ask", "secret", "expired", "wait"):
    questions = [
        {"id":"style", "question":"格式？", "options":[{"label":"短", "description":"精简"}]},
        {"id":"notes", "question":"备注？", "options":None, "isSecret":mode=="secret"},
    ]
    send(id=0, method="item/tool/requestUserInput", params=dict(scope, questions=questions))
    if mode == "expired":
        send(method="serverRequest/resolved", params={"threadId":thread, "requestId":0})
    result = read()
    assert result == {"id":0,"result":{"answers":{
        "style":{"answers":["短"]}, "notes":{"answers":["按年"]}}}}
    send(method="serverRequest/resolved", params={"threadId":thread, "requestId":0})
if mode in ("ask", "late", "refused"):
    item = {"type":"agentMessage", "id":"m1", "phase":"final_answer", "delivery":"async",
            "questions":[{"title":"年份？", "options":["今年","去年"]}, {"title":"区域？"}]}
    for turn_id in ("old", "active", "active"):
        send(method="item/completed", params=dict(scope, turnId=turn_id, item=item))
    if mode == "late":
        time.sleep(0.1)
        finish()
    msg = read("turn/steer")
    params = msg["params"]
    assert params["expectedTurnId"] == "active" and params["threadId"] == thread
    text = params["input"][0]["text"]
    tag = "send_user_message_question_reply"
    answers = json.loads(text.removeprefix(f"<{tag}>").removesuffix(f"</{tag}>"))
    assert answers == [
        {"questionItemId":'["request_user_input_async","m1",0]',"question":"年份？","answer":"今年"},
        {"questionItemId":'["request_user_input_async","m1",1]',"question":"区域？","answer":"亚洲"},
    ]
    if mode == "refused":
        send(id=msg["id"], error={"code":-1, "message":"private details"})
    else:
        send(id=msg["id"], result={"turnId":"active"})
if mode == "usage":
    for total, last in [(420, 20), (450,30), (450,30)]:
        send(method="thread/tokenUsage/updated", params=dict(scope, tokenUsage={
            "total":{"inputTokens":total,"outputTokens":total//10},
            "last":{"inputTokens":last,"outputTokens":last//10},
        }))
else:
    send(method="thread/tokenUsage/updated",
         params=dict(scope, tokenUsage={"total":{"inputTokens":10, "private":9000}}))
text = "[]" if mode == "bad" else json.dumps({"mode":mode})
send(method="item/completed", params=dict(scope, item={"type":"agentMessage", "text":text}))
send(method="item/completed", params=dict(scope, item={"type":"agentMessage", "text":"other", "delivery":"async"}))
finish("failed" if mode == "failed" else "completed")
"""


async def unexpected(_):
    pytest.fail("unexpected question")


@pytest.fixture
def options(tmp_path, monkeypatch):
    for key in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY"):
        monkeypatch.setenv(key, "private")
    cli = tmp_path / "fake codex.py"
    cli.write_text(MOCK, encoding="utf-8")
    project, folder = tmp_path / "research project", tmp_path / "private"
    project.mkdir()
    folder.mkdir()
    return {
        "executable": str(cli),
        "project": project,
        "folder": folder,
        "timeout": 5,
        "schema": {"type": "object"},
        "on_question": unexpected,
    }


def test_both_question_protocols(options):
    sessions, calls = [], []

    async def answer(questions):
        assert sessions == [THREAD]
        calls.append(questions)
        return ["短", "按年"] if len(calls) == 1 else ["今年", "亚洲"]

    options.update(on_thread=sessions.append, on_question=answer)
    result = asyncio.run(run_appserver(**options, prompt="ask"))
    assert calls[0] == [
        {"id": "style", "question": "格式？", "options": ["短（精简）"]},
        {"id": "notes", "question": "备注？", "options": []},
    ]
    assert len(calls) == 2 and calls[1][0]["options"] == ["今年", "去年"]
    assert result == {
        "thread_id": THREAD,
        "usage": {"input_tokens": 10},
        "report": {"mode": "ask"},
    }
    assert json.loads((options["folder"] / "report.json").read_text()) == result["report"]
    assert json.loads((options["folder"] / "schema.json").read_text()) == options["schema"]


def test_worker_usage_aggregates_each_request_once(options, monkeypatch):
    monkeypatch.setenv("MOCK_RESUME", "1")
    result = asyncio.run(
        run_appserver(**options, thread_id=THREAD, model="chosen", effort="high", prompt="usage")
    )
    assert result["model"] == "resolved"
    assert result["usage"] == {"input_tokens": 50, "output_tokens": 5}


def test_resume_and_decline_other_requests(options, monkeypatch):
    monkeypatch.setenv("MOCK_RESUME", "1")
    options.update(model="chosen", effort="high", prompt="approvals")
    result = asyncio.run(run_appserver(**options, thread_id=THREAD))
    assert result["thread_id"] == THREAD
    with pytest.raises(RuntimeError, match="UUID"):
        asyncio.run(run_appserver(**options, thread_id="--last"))


@pytest.mark.parametrize(
    ("mode", "error"),
    [
        ("rpc", "失败"),
        ("rpc-rate", "额度"),
        ("stream-io", "代理"),
        ("stream-timeout", "网络请求超时"),
        ("stream-auth", "认证失败"),
        ("failed", "失败"),
        ("bad", "JSON"),
        ("secret", "敏感"),
        ("late", "失效"),
        ("refused", "失效"),
        ("expired", "失效"),
    ],
)
def test_fail_closed(options, mode, error):
    async def answer(_):
        if mode == "refused":
            return ["今年", "亚洲"]
        await asyncio.sleep(10)

    if mode in {"late", "expired", "refused"}:
        options["on_question"] = answer
    output = options["folder"] / "report.json"
    output.write_text("{}")
    with pytest.raises(RuntimeError, match=error) as exc:
        asyncio.run(run_appserver(**options, prompt=mode))
    assert "private" not in str(exc.value)
    if mode != "stream-auth":
        assert "登录" not in str(exc.value)
    assert not output.exists()


@pytest.mark.parametrize("cancel", [True, False])
def test_waiting_is_bounded_and_cancellable(options, cancel):
    async def check():
        started, stopped = asyncio.Event(), asyncio.Event()

        async def answer(_):
            started.set()
            try:
                await asyncio.sleep(10)
            finally:
                stopped.set()

        options.update(on_question=answer, timeout=4 if cancel else 0.5)
        task = asyncio.create_task(run_appserver(**options, prompt="wait"))
        await asyncio.wait_for(started.wait(), 3)
        if cancel:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            with pytest.raises(RuntimeError, match="超时"):
                await task
        assert stopped.is_set()

    asyncio.run(check())
