import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pytest

from labflow import workflow
from labflow.__main__ import parse
from labflow.cli import planner_command
from labflow.workflow import Journal, validate


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("LABFLOW_HOME", str(tmp_path / "memory"))
    folder = tmp_path / "中文 课题"
    folder.mkdir()
    return folder


def successful():
    return dict(
        status="completed",
        summary="对照已完成",
        artifacts=["metrics.json"],
        reproduce=["python compute.py"],
        evidence=["a=1"],
        blockers=[],
    )


def test_per_project_memory_and_specific_resume(project, monkeypatch):
    one = Journal(project)
    two = Journal(project.parent)
    one.checkpoint("暂不调参")
    assert two.history() == {"runs": [], "decisions": []}
    assert Journal(project).history()["decisions"][0]["decision"] == "暂不调参"
    calls = []
    thread = str(uuid4())

    async def worker(**kwargs):
        calls.append(kwargs)
        (project / "metrics.json").write_text("{}", encoding="utf-8")
        return dict(thread_id=thread, usage={}, report=successful())

    monkeypatch.setattr(workflow, "run_codex", worker)
    result = asyncio.run(one.delegate("对照实验", "小样本", command="codex", seconds=30))
    key = result["run_id"]
    assert result["status"] == "completed" and "task" not in result
    assert calls[0]["thread_id"] is None
    assert len(one.entry(key)["files"][0]["sha256"]) == 64
    asyncio.run(one.delegate("补实验", "多跑一个种子", key, command="codex", seconds=60))
    assert calls[-1]["thread_id"] == thread
    assert calls[-1]["project"] == project
    assert len(one.history()["runs"]) == 2
    assert list(project.iterdir()) == [project / "metrics.json"]
    with pytest.raises(ValueError):
        asyncio.run(two.delegate("实验", "继续", key, command="codex", seconds=10))
    with pytest.raises(ValueError):
        one.entry("../outside")


def test_exclusive_and_cancelled(project, monkeypatch):
    journal = Journal(project)

    async def check():
        ready = asyncio.Event()

        async def slow(**kwargs):
            ready.set()
            await asyncio.sleep(10)

        monkeypatch.setattr(workflow, "run_codex", slow)
        task = asyncio.create_task(journal.delegate("运行", "运行测试", command="c", seconds=5))
        await ready.wait()
        assert Journal(project).history()["runs"][0]["status"] == "running"
        for instance in (journal, Journal(project)):
            with pytest.raises(ValueError, match="已有任务"):
                await instance.delegate("另一个", "测试", command="c", seconds=1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert journal.history()["runs"][0]["status"] == "cancelled"

    asyncio.run(check())


def test_interrupted_without_lock(project):
    j = Journal(project)
    key = uuid4().hex[:12]
    (j.root / key).mkdir()
    (j.root / key / "run.json").write_text('{"status":"running"}')
    assert j.entry(key)["status"] == "interrupted"


def test_reject_false_success_and_outside_artifacts(project):
    report = successful()
    for artifact in ("missing", "/etc/passwd", "../other"):
        with pytest.raises(ValueError):
            validate(project, {**report, "artifacts": [artifact]})
    with pytest.raises(ValueError, match="证据"):
        validate(project, {**report, "evidence": []})
    with pytest.raises(ValueError, match="格式"):
        validate(project, {"status": "ok"})
    if os.name != "nt":
        (project / "out").symlink_to(Path(__file__))
        with pytest.raises(ValueError):
            validate(project, {**report, "artifacts": ["out"]})


def test_failed_run_is_durable(project, monkeypatch):
    async def bad(**kwargs):
        raise RuntimeError("模拟连接失败")

    monkeypatch.setattr(workflow, "run_codex", bad)
    result = asyncio.run(Journal(project).delegate("计算", "测试", command="c", seconds=1))
    assert result["status"] == "failed"
    entry = Journal(project).history(result["run_id"])
    assert "模拟连接失败" in entry["summary"] and "finished" in entry


def test_launcher_scope_and_options(project, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(project.parent))
    args = parse(["--planner", "my-claude", "-C", str(project), "--minutes", "15", "--confirm"])
    cmd = planner_command(args, project)
    assert cmd[0] == "my-claude"
    cfg = json.loads(cmd[cmd.index("--mcp-config") + 1])["mcpServers"]["labflow"]
    assert cfg["timeout"] > 15 * 60000 and str(project) in cfg["args"]
    assert "Bash" not in cmd[cmd.index("--tools") + 1]
    assert "delegate" not in cmd[cmd.index("--allowedTools") + 1]
    assert not list(project.iterdir())


def test_demo_via_real_stdio_without_cli(project):
    cmd = [sys.executable, "-I", "-m", "labflow", "demo"]
    env = dict(
        os.environ,
        LABFLOW_PLANNER="no-such-cli",
        LABFLOW_CODEX="no-such-cli",
        TMPDIR=str(project),
        TEMP=str(project),
    )
    demo = subprocess.run(
        cmd, check=True, text=True, capture_output=True, cwd=project, timeout=30, env=env
    )
    assert "通过" in demo.stdout and "75%" in demo.stdout


def test_recovery_on_timeout_and_portable_notes(project, monkeypatch):
    journal = Journal(project)
    thread = str(uuid4())

    async def worker(**kwargs):
        kwargs["on_thread"](thread)
        raise RuntimeError("超时")

    monkeypatch.setattr(workflow, "run_codex", worker)
    journal.checkpoint("记录失败的对照")
    result = asyncio.run(journal.delegate("延迟", "测试", command="c", seconds=1))
    assert journal.entry(result["run_id"])["thread_id"] == thread
    note = journal.markdown()
    assert "记录失败的对照" in note and "超时" in note
    assert result["run_id"] in note and thread not in note


def test_smoke_rechecks_realistic_nested_output(project, monkeypatch, capfd):
    from labflow import cli

    def fake_smoke(args, root):
        result = asyncio.run(cli.offline(root))
        nested = root / "outputs" / result["run_id"]
        nested.mkdir(parents=True)
        (root / "metrics.json").rename(nested / "metrics.json")
        return f"{result['run_id']} 测试召回 100% → 75%，误报 3 → 1"

    monkeypatch.setattr(cli, "smoke_test", fake_smoke)
    monkeypatch.setattr(cli.tempfile, "mkdtemp", lambda **kwargs: str(project))
    monkeypatch.setenv("LABFLOW_HOME", str(project / "state"))
    cli.check(parse(["smoke"]), live=True)
    assert "通过" in capfd.readouterr().out
