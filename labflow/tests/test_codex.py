import asyncio
import json
import os
import time

import pytest

from labflow.codex import run_codex

THREAD = "b9e40fa3-7359-43ba-8a92-395b85141eb1"
MOCK = r"""
import json, os, subprocess, sys, time
from pathlib import Path

args = sys.argv[1:]
report = Path(args[args.index("-o") + 1])
schema = Path(args[args.index("--output-schema") + 1])
prompt = sys.stdin.buffer.read().decode("utf-8")
assert os.getcwd() == args[args.index("-C") + 1]
assert not os.environ.get("ANTHROPIC_API_KEY")
assert json.loads(schema.read_text()) == {"type":"object"}
if prompt == "error":
    print("secret from stderr. unauthorized", file=sys.stderr)
    sys.exit(3)
if prompt == "network":
    print("unrelated stderr unauthorized", file=sys.stderr)
    print(json.dumps({"type":"turn.failed","error":{"message":"request timed out: private"}}))
    sys.exit(1)
if prompt == "omit":
    sys.exit(0)
if prompt == "bad":
    report.write_text("[]")
    sys.exit(0)
if prompt == "block":
    # This child ignores SIGTERM and will write a file if it escapes cleanup.
    subprocess.Popen([sys.executable, "-c", '''
import signal, sys, time
from pathlib import Path
signal.signal(signal.SIGTERM, signal.SIG_IGN)
Path(sys.argv[1], "ready").touch()
time.sleep(0.8)
Path(sys.argv[1], "escaped").touch()
''', str(report.parent)])
    time.sleep(5)
if prompt == "failed":
    print(json.dumps({"type":"turn.failed", "message":"private error"}))
print("x" * 300000)
print("y" * 300000, file=sys.stderr)
print(json.dumps({"type":"thread.started","thread_id":"b9e40fa3-7359-43ba-8a92-395b85141eb1"}))
usage = {"input_tokens":9,"private":"ignored"}
if prompt.isnumeric():
    usage = {"input_tokens":int(prompt),"output_tokens":int(prompt)//10}
print(json.dumps({"type":"turn.completed","usage":usage, "model":"resolved"}))
report.write_text(json.dumps({"prompt":prompt,"args":args}))
"""


@pytest.fixture
def options(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "fake")
    cli = tmp_path / "mock codex.py"
    cli.write_text(MOCK)
    project, folder = tmp_path / "research project", tmp_path / "run"
    project.mkdir()
    folder.mkdir()
    return dict(
        executable=str(cli), project=project, folder=folder, timeout=5, schema={"type": "object"}
    )


def test_codex_turn(options):
    prompt = "实验\n'$(echo secret)'"
    result = asyncio.run(run_codex(**options, prompt=prompt, model="sample"))
    assert result["thread_id"] == THREAD
    assert result["usage"] == {"input_tokens": 9}
    assert result["report"]["prompt"] == prompt
    args = result["report"]["args"]
    assert args[:3] == ["-a", "never", "exec"]
    assert not any(arg.startswith("model_reasoning_effort=") for arg in args)
    assert args[args.index("-s") + 1] == "workspace-write"
    assert "--skip-git-repo-check" in args and "--json" in args
    assert args[-3:] == ["--model", "sample", "-"]
    assert prompt not in args
    assert not list(options["project"].iterdir())
    assert sorted(p.name for p in options["folder"].iterdir()) == ["report.json", "schema.json"]


def test_exec_thread_totals_become_turn_usage(options):
    first = asyncio.run(run_codex(**options, prompt="100"))
    assert first["usage"] == {"input_tokens": 100, "output_tokens": 10}
    assert first["model"] == "resolved"
    second = asyncio.run(run_codex(**options, prompt="160", thread_id=THREAD))
    assert second["usage"] == {"input_tokens": 60, "output_tokens": 6}


def test_resume_explicit_uuid_in_git(options):
    (options["project"] / ".git").mkdir()
    result = asyncio.run(run_codex(**options, prompt="continue", thread_id=THREAD))
    args = result["report"]["args"]
    assert args[-3:] == ["resume", THREAD, "-"]
    assert "--skip-git-repo-check" not in args
    with pytest.raises(RuntimeError, match="UUID"):
        asyncio.run(run_codex(**options, prompt="continue", thread_id="--last"))


@pytest.mark.parametrize(
    ("prompt", "message"),
    [
        ("error", "codex login"),
        ("network", "网络请求超时"),
        ("omit", "JSON"),
        ("bad", "JSON"),
        ("failed", "失败"),
    ],
)
def test_error_does_not_leak_or_reuse_stale_report(options, prompt, message):
    (options["folder"] / "report.json").write_text(json.dumps({"stale": True}))
    with pytest.raises(RuntimeError, match=message) as exc:
        asyncio.run(run_codex(**options, prompt=prompt))
    assert "secret" not in str(exc.value) and "private" not in str(exc.value)


def test_timeout(options):
    options["timeout"] = 0.2
    with pytest.raises(RuntimeError, match="超时"):
        asyncio.run(run_codex(**options, prompt="block"))


@pytest.mark.skipif(os.name != "posix", reason="POSIX process groups")
def test_cancellation_stops_descendant(options):
    async def check():
        task = asyncio.create_task(run_codex(**options, prompt="block"))
        deadline = time.monotonic() + 3
        while not (options["folder"] / "ready").exists():
            assert time.monotonic() < deadline
            await asyncio.sleep(0.02)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.sleep(0.9)
        assert not (options["folder"] / "escaped").exists()

    asyncio.run(check())
