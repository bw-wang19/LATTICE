import asyncio
import json
import os

import pytest

from labflow.claude_worker import run_claude
from labflow.workflow import Report, validate

SESSION = "43958a0b-7de2-4628-bbd2-eec24dc341b8"
MOCK = r"""
import json, os, sys, time
from pathlib import Path

args = sys.argv[1:]
prompt = sys.stdin.buffer.read().decode("utf-8")
assert not any("private" in arg for arg in args)
assert not os.environ.get("OPENAI_API_KEY") and not os.environ.get("CLAUDECODE")
if "--bare" in args:
    assert os.environ["ANTHROPIC_API_KEY"] == "private-key"
    assert os.environ["ANTHROPIC_BASE_URL"] == "http://localhost:9999"
    assert not any(k in os.environ for k in (
        "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_CUSTOM_HEADERS",
        "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_GEMINI_UPSTREAM_TOKEN", "GEMINI_API_KEY",
    ))
else:
    assert os.environ["CLAUDE_CODE_OAUTH_TOKEN"] == "private-login"
    assert os.environ["CLAUDE_GEMINI_UPSTREAM_TOKEN"] == "private-upstream"
Path("args.json").write_text(json.dumps(args))
sid = "43958a0b-7de2-4628-bbd2-eec24dc341b8"
print("private stderr", file=sys.stderr)
print("private launcher banner")
if prompt == "cancel":
    import signal
    def stopped(*args):
        Path("stopped").touch()
        sys.exit(0)
    signal.signal(signal.SIGTERM, stopped)
print(json.dumps(dict(type="system", subtype="init", session_id=sid, model="resolved")), flush=True)
if prompt in ("hang", "cancel"):
    time.sleep(10)
if prompt == "empty":
    sys.exit(0)
print(json.dumps(dict(type="assistant", text="private" * 100000)))
Path("notes.txt").write_text("ok")
report = dict(
    status="completed", summary=prompt, evidence=["notes.txt contains ok"],
    artifacts=["notes.txt"], reproduce=[], blockers=[], questions=[],
)
event = dict(
    type="result", session_id=sid, subtype="success", is_error=False,
    usage=dict(input_tokens=15, output_tokens=6, details={"private": 12}, flag=True),
    structured_output=report, result="private",
)
if prompt == "text":
    event["result"] = json.dumps(event.pop("structured_output"))
if prompt == "failed":
    event["is_error"] = True
if prompt == "mismatch":
    event["session_id"] = "72f9d0c2-538b-4922-a995-da6189a5cbee"
if prompt == "bad":
    event["structured_output"] = []
if prompt == "oversized":
    report["summary"] = "a" * 1048576
print(json.dumps(event))
if prompt == "exit":
    sys.exit(2)
"""


@pytest.fixture
def options(tmp_path, monkeypatch):
    monkeypatch.setattr(
        os,
        "environ",
        {
            "CLAUDECODE": "1",
            "OPENAI_API_KEY": "private-other",
            "ANTHROPIC_API_KEY": "private-key",
            "ANTHROPIC_BASE_URL": "http://localhost:9999",
            "ANTHROPIC_AUTH_TOKEN": "private-token",
            "ANTHROPIC_CUSTOM_HEADERS": "private-headers",
            "CLAUDE_CODE_OAUTH_TOKEN": "private-login",
            "CLAUDE_CODE_USE_BEDROCK": "1",
            "CLAUDE_GEMINI_UPSTREAM_TOKEN": "private-upstream",
            "GEMINI_API_KEY": "private-gemini",
        },
    )
    cli = tmp_path / "mock claude.py"
    cli.write_text(MOCK)
    project, folder = tmp_path / "research project", tmp_path / "run"
    project.mkdir()
    folder.mkdir()
    return dict(
        executable=str(cli),
        project=project,
        folder=folder,
        timeout=5,
        schema=Report.model_json_schema(),
    )


def test_scoped_turn_and_evidence(options):
    prompt = "检查文档\n'$(echo private)'"
    seen = []
    result = asyncio.run(
        run_claude(**options, prompt=prompt, model="sonnet", on_thread=seen.append)
    )
    assert result["thread_id"] == SESSION and seen == [SESSION]
    assert result["model"] == "resolved"
    assert result["usage"] == {"input_tokens": 15, "output_tokens": 6}
    report, files = validate(options["project"], result["report"])
    assert report["summary"] == prompt and files[0]["bytes"] == 2
    args = json.loads((options["project"] / "args.json").read_text())
    assert {"-p", "--restricted", "--safe-mode", "--strict-mcp-config", "--verbose"} <= set(args)
    assert "--effort" not in args
    assert not {"--bare", "--resume", "--add-dir", "--dangerously-skip-permissions"} & set(args)
    assert args[args.index("--output-format") + 1] == "stream-json"
    assert args[args.index("--permission-mode") + 1] == "acceptEdits"
    assert args[args.index("--permission-prompts") + 1] == "none"
    assert set(args[args.index("--tools") + 1].split(",")) == {
        "Edit",
        "Write",
        "Read",
        "Glob",
        "Grep",
    }
    assert "不能执行命令" in args[args.index("--append-system-prompt") + 1]
    assert args[args.index("--model") + 1] == "sonnet"
    assert json.loads(args[args.index("--json-schema") + 1]) == options["schema"]
    assert json.loads((options["folder"] / "schema.json").read_text()) == options["schema"]
    assert json.loads((options["folder"] / "report.json").read_text()) == report


def test_api_resume_and_json_text_fallback(options):
    result = asyncio.run(run_claude(**options, prompt="text", api=True, thread_id=SESSION))
    assert result["thread_id"] == SESSION and result["report"]["summary"] == "text"
    args = json.loads((options["project"] / "args.json").read_text())
    assert "--bare" in args and args[args.index("--resume") + 1] == SESSION
    assert os.environ["ANTHROPIC_AUTH_TOKEN"] == "private-token"


def test_missing_key_and_invalid_resume_rejected_before_launch(options):
    del os.environ["ANTHROPIC_API_KEY"]
    with pytest.raises(RuntimeError, match="ANTHROPIC_API_KEY"):
        asyncio.run(run_claude(**options, prompt="api", api=True))
    with pytest.raises(RuntimeError, match="UUID"):
        asyncio.run(run_claude(**options, prompt="again", thread_id="--last"))
    assert not list(options["project"].iterdir())


@pytest.mark.parametrize(
    ("prompt", "message"),
    [
        ("exit", "失败"),
        ("failed", "失败"),
        ("mismatch", "UUID"),
        ("empty", "JSON"),
        ("bad", "JSON"),
        ("oversized", "1 MiB"),
    ],
)
def test_private_errors_and_no_stale_report(options, prompt, message):
    stale = options["folder"] / "report.json"
    stale.write_text("{}")
    with pytest.raises(RuntimeError, match=message) as exc:
        asyncio.run(run_claude(**options, prompt=prompt))
    assert "private" not in str(exc.value)
    assert not stale.exists()


def test_timeout_still_records_thread(options):
    seen = []
    options["timeout"] = 0.5
    with pytest.raises(RuntimeError, match="超时"):
        asyncio.run(run_claude(**options, prompt="hang", on_thread=seen.append))
    assert seen == [SESSION]


@pytest.mark.skipif(os.name != "posix", reason="SIGTERM handler")
def test_cancellation_stops_worker(options):
    async def cancel_after_init():
        started = asyncio.Event()
        task = asyncio.create_task(
            run_claude(**options, prompt="cancel", on_thread=lambda _: started.set())
        )
        await asyncio.wait_for(started.wait(), 3)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(cancel_after_init())
    assert (options["project"] / "stopped").exists()
    assert not (options["folder"] / "report.json").exists()
