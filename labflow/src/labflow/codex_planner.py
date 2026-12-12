"""Per-invocation Codex configuration for the LabFlow planner."""

import json
from pathlib import Path
from uuid import UUID

from .network import PROXY_VARIABLES


def codex_command(
    executable: str,
    project: Path,
    prompt: str,
    mcp: dict,
    *,
    model: str | None = None,
    effort: str | None = None,
    confirm: bool = False,
    resume: bool = False,
    headless: bool = False,
    session_id: str | None = None,
) -> list[str]:
    """Open the TUI or send one user turn on stdin and receive JSONL on stdout."""
    if headless and confirm:
        raise ValueError("Codex exec 无法弹出权限确认，请在交互终端使用 --confirm。")
    if headless and resume and session_id is None:
        # The most recent thread may belong to a worker in this same directory.
        raise ValueError("续接 Codex Planner 需要指定会话 UUID。")
    if session_id is not None:
        try:
            session_id = str(UUID(session_id))
        except (ValueError, TypeError, AttributeError):
            raise ValueError("无效的 Codex Planner 会话 UUID。") from None

    project = project.resolve()
    cmd = [executable]
    if headless:
        cmd += ["exec", "--json"]
        if not any((p / ".git").exists() for p in (project, *project.parents)):
            cmd.append("--skip-git-repo-check")
    else:
        cmd.append("--no-daemon")
    cmd += ["--cd", str(project), "--sandbox", "read-only"]
    if model:
        cmd += ["--model", model]

    args = mcp["args"]
    env_vars = ["LABFLOW_HOME", "LABFLOW_CLAUDE", "LABFLOW_CLAUDE_GEMINI", "CLAUDE_CONFIG_DIR"]
    executor = next(
        (arg.split("=", 1)[1] for arg in args if arg.startswith("--executor=")), "codex"
    )
    if "--executor" in args:
        executor = args[args.index("--executor") + 1]
    if executor in {"codex", "claude-gemini"}:
        env_vars.extend(PROXY_VARIABLES)
    if executor == "codex":
        env_vars.append("CODEX_HOME")
    elif executor == "claude-api":
        env_vars += ["ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL"]

    # Allow MCP confirmations without offering shell or filesystem escalation.
    if confirm:
        cmd += [
            "-c",
            "approval_policy={granular={sandbox_approval=false,rules=false,"
            "mcp_elicitations=true,request_permissions=false,skill_approval=false}}",
        ]
    else:
        cmd += ["-c", 'approval_policy="never"']

    smoke = headless and "--single" in args
    tools = ["delegate"] if smoke else ["delegate", "review", "history", "checkpoint"]
    if "--web-permission" in args and args[args.index("--web-permission") + 1] == "read-only":
        tools = ["history"]
    settings = {
        "developer_instructions": prompt,
        "approvals_reviewer": "user",
        "features.apps": False,
        "features.plugins": False,
        "features.multi_agent": False,
        "features.multi_agent_v2": False,
        "mcp_servers.labflow.enabled": True,
        "mcp_servers.labflow.required": True,
        "mcp_servers.labflow.command": mcp["command"],
        "mcp_servers.labflow.args": args,
        "mcp_servers.labflow.env_vars": env_vars,
        "mcp_servers.labflow.tool_timeout_sec": mcp["timeout"] / 1000,
        "mcp_servers.labflow.enabled_tools": tools,
    }
    if effort:
        settings["model_reasoning_effort"] = effort
    if smoke:
        # The synthetic check must get its answer from the worker.
        cmd.append("--ephemeral")
        settings.update(
            {
                "features.shell_tool": False,
                "features.view_image": False,
                "web_search": "disabled",
            }
        )
    for tool in tools:
        ask = confirm and tool in ("delegate", "review")
        settings[f"mcp_servers.labflow.tools.{tool}.approval_mode"] = "prompt" if ask else "approve"
    for key, value in settings.items():
        # These primitive JSON values are also TOML. Keep Unicode code points intact.
        encoded = json.dumps(value, ensure_ascii=False).replace("\x7f", "\\u007f")
        cmd += ["-c", f"{key}={encoded}"]

    if resume or session_id is not None:
        cmd.append("resume")
        if session_id is not None:
            cmd.append(session_id)
    if headless:
        cmd.append("-")
    return cmd
