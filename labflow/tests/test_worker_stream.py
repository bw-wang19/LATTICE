"""Exercise public previews against isolated local subprocesses with no model calls."""

import asyncio

import pytest

from labflow.appserver import run_appserver
from labflow.claude_worker import run_claude
from labflow.codex import run_codex
from labflow.dialogue import Dialogue
from labflow.worker_stream import WorkerStream
from labflow.workflow import Journal

PREAMBLE = r"""
import json, sys, time
from pathlib import Path
sid = "43958a0b-7de2-4628-bbd2-eec24dc341b8"
report = dict(status="completed", summary="已完成", evidence=["3/4"], artifacts=[],
              reproduce=["private command"], blockers=[], questions=[])
raw = json.dumps(report, ensure_ascii=False)
def send(**data):
    print(json.dumps(data), flush=True)
def wait():
    # The parent must have received a *partial* update before we can finish.
    while not Path("received").exists():
        time.sleep(.01)
print("private credentials", file=sys.stderr)
"""

APP_SERVER = r"""
def read():
    return json.loads(input())["id"]
send(id=read(), result={})
input()
send(id=read(), result={"thread":{"id":sid}})
send(id=read(), result={"turn":{"id":"active"}})
def event(method="item/agentMessage/delta", **params):
    send(method=method, params=dict({"threadId":sid, "turnId":"active"}, **params))
event(itemId="a", threadId="other", delta="private")
event(itemId="a", turnId="old", delta="private")
event("item/reasoning/textDelta", itemId="a", delta="private")
event("item/commandExecution/outputDelta", itemId="a", delta="private")
event("item/started", item={"type":"agentMessage","id":"b","delivery":"async"})
event(itemId="b", delta="private")
event(itemId="a", delta="正在")
event("item/completed", item={"type":"agentMessage","phase":"commentary","id":"a","text":"正在检查"})
i = raw.index("完成")
event(itemId="z", delta=raw[:i])
wait()
event(itemId="z", delta=raw[i:])
event("item/completed", item={"type":"agentMessage","phase":"final_answer","id":"z","text":raw})
event("turn/completed", turn={"id":"active","status":"completed"})
"""

CODEX = r"""
send(type="thread.started", thread_id=sid)
def item(kind, text, **scope):
    send(type=kind, item={"type":"agent_message","id":"a","text":text}, **scope)
item("item.completed", "private", thread_id="other")
send(type="item.completed", item={"type":"reasoning","text":"private"})
send(type="item.completed", item={"type":"command_execution","aggregated_output":"private"})
item("item.updated", "正在")
item("item.completed", "正在检查")
send(type="item.completed", item={"type":"agent_message","id":"z","text":raw})
wait()
send(type="turn.completed")
Path(sys.argv[sys.argv.index("-o")+1]).write_text(raw)
"""

CLAUDE = r"""
assert "--include-partial-messages" in sys.argv
send(type="system", subtype="init", session_id=sid)
def partial(kind, **props):
    send(type="stream_event", session_id=sid, event=dict(type=kind, **props))
def delta(index, kind, **props):
    partial("content_block_delta", index=index, delta=dict(type=kind, **props))
def assistant(block, session=sid, **kwargs):
    send(type="assistant", session_id=session, message=dict(id="m",content=[block]), **kwargs)
partial("message_start", message={"id":"m"})
assistant(dict(type="text",text="private"), session="other")
assistant(dict(type="text",text="private"), parent_tool_use_id="subagent")
assistant(dict(type="text",text="private"), error="api_error")
delta(0, "thinking_delta", thinking="private")
partial("content_block_start", index=1, content_block=dict(type="text",text=""))
delta(1, "text_delta", text="正在")
assistant(dict(type="text", text="正在检查"))
partial("content_block_start", index=2, content_block=dict(type="tool_use",name="Write"))
delta(2, "input_json_delta", partial_json='{"summary":"private"}')
partial("content_block_start", index=3, content_block=dict(type="tool_use",name="StructuredOutput"))
i = raw.index("完成")
delta(3, "input_json_delta", partial_json=raw[:i])
wait()
delta(3, "input_json_delta", partial_json=raw[i:])
assistant(dict(type="tool_use", name="StructuredOutput", input=report))
send(type="result", session_id=sid, subtype="success", structured_output=report, result="private")
"""


@pytest.mark.parametrize(
    ("runner", "script"), [(run_appserver, APP_SERVER), (run_codex, CODEX), (run_claude, CLAUDE)]
)
def test_stream_before_exit_deduplicates_snapshots_and_filters_private(tmp_path, runner, script):
    cli = tmp_path / "mock.py"
    cli.write_text(PREAMBLE + script)
    chunks = []

    def output(chunk):
        chunks.append(chunk)
        if "已" in chunk:
            (tmp_path / "received").touch()

    extra = {"on_question": pytest.fail} if runner is run_appserver else {}
    result = asyncio.run(
        runner(
            executable=str(cli),
            project=tmp_path,
            folder=tmp_path,
            prompt="测试",
            schema={},
            timeout=4,
            on_output=output,
            **extra,
        )
    )
    assert "".join(chunks) == "正在检查\n\n已完成\n- 3/4"
    assert chunks[0] == "正在"
    if runner is not run_codex:
        assert chunks[2] == "\n\n已"
    assert result["report"]["reproduce"] == ["private command"]


@pytest.mark.parametrize("executor", ["codex", "claude"])
def test_final_only_previews_still_reach_dialogue_before_validation(tmp_path, executor):
    cli = tmp_path / "legacy.py"
    cli.write_text(
        PREAMBLE
        + """
report["evidence"] = []
if "-o" in sys.argv:
    Path(sys.argv[sys.argv.index("-o")+1]).write_text(json.dumps(report))
else:
    send(type="result", session_id=sid, subtype="success", result=json.dumps(report))
"""
    )
    chunks = []
    d = Dialogue(
        Journal(tmp_path, tmp_path / "state"),
        str(cli),
        None,
        4,
        3,
        "exec",
        executor=executor,
        on_output=chunks.append,
    )
    result = asyncio.run(d.start("测试", "验证报告"))
    assert chunks == ["已完成"]
    assert result["status"] == "failed" and "缺少证据" in result["summary"]


def test_incremental_escaped_report_fields_and_independent_instances():
    one, two = [], []
    a, b = WorkerStream(one.append), WorkerStream(two.append)
    raw = r'{"summary":"A\u8bc1\nB","evidence":["one","two"],"reproduce":["private"]}'
    for token in raw:
        a.text("a", token, delta=True)
    b.text("a", "其他任务")
    a.text("a", raw)
    assert "".join(one) == "A证\nB\n- one\n- two"
    assert two == ["其他任务"]


def test_legacy_anonymous_snapshots_and_fenced_partial_json():
    chunks = []
    stream = WorkerStream(chunks.append)
    stream.text(None, "先检查")
    stream.text(None, "先检查")
    for token in '```json\n{"summary":"结果","blockers":["缺文件"]}\n```':
        stream.text("z", token, delta=True)
    stream.report({"summary": "结果", "blockers": ["缺文件"]})
    assert "".join(chunks) == "先检查\n\n结果\n- 缺文件"


def test_result_can_repeat_the_last_plain_summary():
    chunks = []
    stream = WorkerStream(chunks.append)
    stream.text("m", "已完成")
    stream.report({"summary": "已完成", "evidence": ["3/4"]})
    assert "".join(chunks) == "已完成\n- 3/4"
