"""Verify role selection through real stdio MCP and fake CLI boundaries."""

import asyncio
import json
from uuid import uuid4

import pytest
from mcp.client import Client
from mcp.client.stdio import StdioServerParameters

from labflow.__main__ import parse
from labflow.cli import planner_command
from labflow.runtimes import planner_env, restore_executor_env
from labflow.workflow import Journal


def test_effort_environment_cli_and_mcp_precedence(monkeypatch, tmp_path):
    monkeypatch.setenv("LABFLOW_PLANNER_EFFORT", "medium")
    monkeypatch.setenv("LABFLOW_EXECUTOR_EFFORT", "low")
    monkeypatch.setenv("LABFLOW_EXECUTOR_MODEL", "from-shell")
    args = parse(["--planner", "claude", "--executor", "codex"])
    assert (args.planner_effort, args.executor_effort) == ("medium", "low")
    args = parse(
        [
            "--planner",
            "claude-gemini",
            "--planner-effort",
            "low",
            "--executor",
            "codex",
            "--executor-model",
            "",
            "--executor-effort",
            "high",
        ]
    )
    cmd = planner_command(args, tmp_path)
    assert cmd[cmd.index("--effort") + 1] == "low"
    bridge = json.loads(cmd[cmd.index("--mcp-config") + 1])["mcpServers"]["labflow"]
    monkeypatch.setenv("LABFLOW_PLANNER_EFFORT", "invalid")
    monkeypatch.setenv("LABFLOW_EXECUTOR_EFFORT", "invalid")
    child = parse(bridge["args"][bridge["args"].index("_serve") :])
    assert child.action == "_serve" and child.executor_model is None
    assert child.executor_effort == "high" and child.planner_effort is None
    assert parse(["_serve"]).executor_effort is None
    assert parse(["demo"]).planner_effort is None


@pytest.mark.parametrize("role", ["planner", "executor"])
def test_invalid_cli_effort_is_rejected(role):
    with pytest.raises(SystemExit):
        parse([f"--{role}-effort", "invalid"])


def test_codex_planner_and_claude_api_worker(tmp_path, monkeypatch):
    monkeypatch.setenv("LABFLOW_HOME", str(tmp_path / "memory"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    worker = tmp_path / "worker.py"
    worker.write_text("""import json, os, sys
from pathlib import Path
assert "--bare" in sys.argv and "--restricted" in sys.argv
assert os.getenv("ANTHROPIC_API_KEY")=="dummy"
assert "模型B" == sys.argv[sys.argv.index("--model")+1]
assert "low" == sys.argv[sys.argv.index("--effort")+1]
text = sys.stdin.read()
session = "ddd54be0-97eb-4673-8c52-cfb014e09031"
if "--resume" in sys.argv:
    assert sys.argv[sys.argv.index("--resume")+1]==session and "补写文档" in text
report = dict(status="completed",summary="完成",evidence=["检查项目"],artifacts=[],reproduce=[],blockers=[],questions=[])
print(json.dumps(dict(type="result",session_id=session,structured_output=report)))
""")
    monkeypatch.setenv("LABFLOW_CLAUDE", str(worker))
    cmd = planner_command(
        parse(
            [
                "--planner",
                "codex",
                "--executor",
                "claude-api",
                "--executor-model",
                "模型B",
                "--planner-model",
                "模型A",
                "--planner-effort",
                "high",
                "--executor-effort",
                "low",
            ]
        ),
        tmp_path,
    )
    assert cmd[0] == "codex" and "模型A" in cmd
    assert 'model_reasoning_effort="high"' in cmd
    args = json.loads(
        next(i for i in cmd if i.startswith("mcp_servers.labflow.args=")).split("=", 1)[1]
    )
    python = json.loads(
        next(i for i in cmd if i.startswith("mcp_servers.labflow.command=")).split("=", 1)[1]
    )
    params = StdioServerParameters(
        command=python,
        args=args,
        cwd=tmp_path,
        env={"LABFLOW_HOME": str(tmp_path / "memory"), "ANTHROPIC_API_KEY": "dummy"},
    )

    async def exercise():
        async with Client(params, read_timeout_seconds=12) as client:

            async def call(name, **kwargs):
                r = await client.call_tool(name, kwargs)
                assert not r.is_error, r.content
                return json.loads(r.content[0].text)

            a = await call("delegate", title="核查", task="审阅文本")
            assert a["status"] == "completed", a
            b = await call(
                "review", review_id=a["review_id"], decision="revise", feedback="补写文档"
            )
            assert b["status"] == "completed"
            await call("review", review_id=b["review_id"], decision="accept", feedback="完成")
            j = Journal(tmp_path)
            assert j.entry(b["run_id"])["executor"] == "claude-api"
            assert j.entry(a["run_id"])["effort"] == j.entry(b["run_id"])["effort"] == "low"
            with pytest.raises(ValueError, match="跨运行时"):
                await j.delegate("复用", "不同的运行时", b["run_id"], command="codex", seconds=1)

    asyncio.run(exercise())


def test_gemini_launcher_cannot_reroute_anthropic_worker(monkeypatch):
    import os

    monkeypatch.setattr(
        os,
        "environ",
        {"ANTHROPIC_API_KEY": str(uuid4()), "ANTHROPIC_BASE_URL": "https://example.invalid"},
    )
    original = os.environ.copy()
    opts = parse(["--planner", "claude-gemini", "--executor", "claude-api"])
    env = planner_env(opts)
    env.update(
        ANTHROPIC_API_KEY="",
        ANTHROPIC_BASE_URL="http://localhost:10001",
        ANTHROPIC_AUTH_TOKEN="test",
    )
    monkeypatch.setattr(os, "environ", env)
    restore_executor_env()
    assert all(os.environ[name] == value for name, value in original.items())
    assert "ANTHROPIC_AUTH_TOKEN" not in os.environ
