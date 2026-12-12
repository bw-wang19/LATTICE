"""Check the planner's CLI contract without a Codex account or model."""

from uuid import uuid4

import pytest

from labflow.bridge import server_config
from labflow.codex_planner import codex_command

try:
    import tomllib
except ImportError:  # Python 3.10, supplied by pytest
    import tomli as tomllib


def overrides(cmd):
    return tomllib.loads("\n".join(cmd[i + 1] for i, arg in enumerate(cmd) if arg == "-c"))


def test_interactive_planner(tmp_path):
    project = tmp_path / '实验 "A"'
    project.mkdir()
    mcp = server_config(project, "worker path", 15, "worker-model")
    prompt = '审核 "实验" 🧪\n保留 \\ 以及 =\nother = true'
    cmd = codex_command("custom-codex", project, prompt, mcp, model="planner-model")

    assert cmd[0] == "custom-codex"
    assert "--no-daemon" in cmd and "exec" not in cmd
    assert cmd[cmd.index("--cd") + 1] == str(project)
    assert cmd[cmd.index("--sandbox") + 1] == "read-only"
    assert cmd[cmd.index("--model") + 1] == "planner-model"
    cfg = overrides(cmd)
    assert cfg["developer_instructions"] == prompt and "other" not in cfg
    assert cfg["approval_policy"] == "never"
    assert set(cfg["mcp_servers"]) == {"labflow"}
    server = cfg["mcp_servers"]["labflow"]
    assert server["command"] == mcp["command"]
    assert server["args"] == mcp["args"]
    assert server["required"] and server["tool_timeout_sec"] == 960
    assert set(server["enabled_tools"]) == {"history", "checkpoint", "delegate", "review"}
    assert server["tools"] == {t: {"approval_mode": "approve"} for t in server["enabled_tools"]}
    assert not list(project.iterdir())


def test_confirm_in_resume_picker(tmp_path):
    mcp = server_config(tmp_path, "worker", 1, None)
    cmd = codex_command("codex", tmp_path, "", mcp, confirm=True, resume=True)
    assert cmd[-1] == "resume" and "--last" not in cmd
    cfg = overrides(cmd)
    policy = cfg["approval_policy"]["granular"]
    assert cfg["approvals_reviewer"] == "user"
    assert policy["mcp_elicitations"] and not policy["sandbox_approval"]
    tools = cfg["mcp_servers"]["labflow"]["tools"]
    assert tools["delegate"]["approval_mode"] == tools["review"]["approval_mode"] == "prompt"
    assert tools["history"]["approval_mode"] == tools["checkpoint"]["approval_mode"] == "approve"


def test_headless_and_resume_by_id(tmp_path):
    mcp = server_config(tmp_path, "worker", 1, None)
    cmd = codex_command("codex", tmp_path, "plan", mcp, headless=True)
    assert cmd[:2] == ["codex", "exec"] and "--json" in cmd
    assert cmd[-1] == "-" and "--skip-git-repo-check" in cmd
    assert "--trust" not in cmd and "--ephemeral" not in cmd

    (tmp_path / ".git").mkdir()
    session = str(uuid4())
    cmd = codex_command("codex", tmp_path, "plan", mcp, headless=True, session_id=session)
    assert cmd[-3:] == ["resume", session, "-"]
    assert "--skip-git-repo-check" not in cmd and "--json" in cmd
    assert cmd[cmd.index("--sandbox") + 1] == "read-only"
    assert overrides(cmd)["developer_instructions"] == "plan"
    for options in ({"resume": True}, {"session_id": "--last"}, {"session_id": "abc"}):
        with pytest.raises(ValueError, match="UUID"):
            codex_command("codex", tmp_path, "", mcp, headless=True, **options)
    with pytest.raises(ValueError, match="--confirm"):
        codex_command("codex", tmp_path, "", mcp, headless=True, confirm=True)


def test_smoke_uses_worker_for_results(tmp_path):
    mcp = server_config(tmp_path, "worker", 1, None, single=True)
    cmd = codex_command("codex", tmp_path, "", mcp, headless=True)
    cfg = overrides(cmd)
    assert "--ephemeral" in cmd
    assert not cfg["features"]["shell_tool"] and not cfg["features"]["view_image"]
    assert cfg["mcp_servers"]["labflow"]["enabled_tools"] == ["delegate"]


@pytest.mark.parametrize("executor", ["codex", "claude", "claude-gemini", "claude-api"])
def test_bridge_receives_environment_names_only(tmp_path, monkeypatch, executor):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "dummy-private-value")
    mcp = server_config(tmp_path, "worker", 1, None, executor=executor)
    cmd = codex_command("codex", tmp_path, "", mcp)
    assert "dummy-private-value" not in " ".join(cmd)
    server = overrides(cmd)["mcp_servers"]["labflow"]
    expected = {"LABFLOW_HOME", "LABFLOW_CLAUDE", "LABFLOW_CLAUDE_GEMINI", "CLAUDE_CONFIG_DIR"}
    if executor in {"codex", "claude-gemini"}:
        for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"):
            expected.update({name, name.lower()})
    if executor == "codex":
        expected.add("CODEX_HOME")
    elif executor == "claude-api":
        expected.update({"ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL"})
    assert set(server["env_vars"]) == expected


def test_codex_planner_uses_existing_port_without_a_gemini_key(monkeypatch, tmp_path):
    import os
    import socket

    from labflow.network import ProxyError
    from labflow.runtimes import Options, planner_env

    monkeypatch.setattr(
        os, "environ", {"HOME": str(tmp_path), "no_proxy": "private.test,localhost"}
    )
    config = tmp_path / ".config" / "claude-gemini" / "proxy-port"
    config.parent.mkdir(parents=True)
    options = Options("codex", "codex", 1, 1, "app-server")
    with socket.socket() as proxy:
        proxy.bind(("127.0.0.1", 0))
        proxy.listen()
        port = proxy.getsockname()[1]
        config.write_text(str(port))
        env = planner_env(options, headless=True)
        assert env["HTTPS_PROXY"] == f"http://127.0.0.1:{port}"
        assert env["NO_PROXY"] == env["no_proxy"] == "private.test,localhost,127.0.0.1,::1"
        assert "HTTPS_PROXY" not in os.environ
    config.write_text("private-unrecognized-value")
    with pytest.raises(ProxyError, match="proxy-port") as exc:
        planner_env(options)
    assert "private-unrecognized" not in str(exc.value)
    monkeypatch.setenv("all_proxy", "http://proxy.example:8080")
    assert planner_env(options)["all_proxy"] == os.environ["all_proxy"]
