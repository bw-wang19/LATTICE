"""Trusted, role-independent launch profiles. The browser only sees public labels."""

from __future__ import annotations

import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .live import Guidance

from .catalog import GEMINI_MODELS, public_catalog
from .network import configure_proxy


@dataclass(frozen=True)
class Options:
    """Explicit launch settings for hosts that do not parse CLI flags."""

    planner: str
    executor: str
    minutes: int
    rounds: int
    transport: str
    model: str | None = None
    executor_model: str | None = None
    codex: str | None = None
    confirm: bool = False
    resume: bool = False
    planner_effort: str | None = None
    executor_effort: str | None = None
    permission: str = "auto"
    guidance: Guidance | None = None


@dataclass(frozen=True)
class Runtime:
    id: str
    label: str
    command: str
    engine: str
    auth: str
    bundled: bool = False

    @property
    def problem(self) -> str:
        if not shutil.which(self.command):
            return "未安装启动器"
        if self.id == "claude-api" and not os.getenv("ANTHROPIC_API_KEY"):
            return "服务端未设置 ANTHROPIC_API_KEY"
        if self.bundled:
            from .gemini import problem

            return problem()
        return ""

    def public(self) -> dict:
        return dict(
            id=self.id,
            label=self.label,
            engine=self.engine,
            auth=self.auth,
            problem=self.problem,
            default_model=GEMINI_MODELS[0][0] if self.bundled else "",
            **public_catalog(self.id),
        )


def default_planner() -> str:
    """Prefer the configured Gemini adapter unless the user chose another planner."""
    if value := os.getenv("LABFLOW_PLANNER"):
        return value
    if (Path.home() / ".config/claude-gemini/gemini-api-key").is_file():
        return "claude-gemini"
    return "claude"


def profiles(codex: str | None = None) -> dict[str, Runtime]:
    code = codex or os.getenv("LABFLOW_CODEX", "codex")
    claude = os.getenv("LABFLOW_CLAUDE", "claude")
    gemini = os.getenv("LABFLOW_CLAUDE_GEMINI")
    # The venv's console scripts need not be on PATH (e.g. .venv/bin/lattice serve).
    launcher = Path(sys.executable).with_name("labflow-gemini")
    if not gemini and not (Path.home() / ".config/claude-gemini/gemini-api-key").is_file():
        gemini = shutil.which("claude-gemini")
    return {
        "codex": Runtime("codex", "Codex", code, "codex", "本机配置"),
        "claude": Runtime("claude", "Claude Code", claude, "claude", "本机配置"),
        "claude-api": Runtime("claude-api", "Claude Code · API", claude, "claude", "Anthropic API"),
        "claude-gemini": Runtime(
            "claude-gemini",
            "Gemini",
            gemini or str(launcher),
            "claude",
            "Claude Code · Gemini API",
            bundled=not gemini,
        ),
    }


def planner_profile(args) -> Runtime:
    # Keep the original CLI's ability to use a custom Claude-compatible launcher.
    if args.planner in profiles():
        return profiles(args.codex)[args.planner]
    return Runtime("custom", "Claude Code", args.planner, "claude", "本机配置")


def planner_env(args, *, headless=False) -> dict[str, str]:
    env = os.environ.copy()
    profile = planner_profile(args)
    if profile.engine == "codex":
        configure_proxy(env)
    if profile.engine == "claude":
        env.setdefault("ENABLE_TOOL_SEARCH", "false")
        env.setdefault("CLAUDE_CODE_MCP_AUTO_BACKGROUND_MS", "10000")
        env.setdefault("CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT", str((args.minutes * 60 + 60) * 1000))
        if headless:
            env["CLAUDE_CODE_MCP_AUTO_BACKGROUND_MS"] = "0"
    if profile.id == "claude-api":
        if not env.get("ANTHROPIC_API_KEY"):
            raise ValueError("Claude Code API 模式需要服务端环境变量 ANTHROPIC_API_KEY。")
        for name in (
            "ANTHROPIC_AUTH_TOKEN",
            "CLAUDE_CODE_OAUTH_TOKEN",
            "CLAUDE_CODE_USE_BEDROCK",
            "CLAUDE_CODE_USE_VERTEX",
            "CLAUDE_CODE_USE_FOUNDRY",
        ):
            env.pop(name, None)
    if profile.id == "claude-gemini" and args.executor in {"claude", "claude-api"}:
        # The Gemini wrapper changes ANTHROPIC_* in its child process. Restore
        # the original endpoint in _serve before starting an Anthropic worker.
        env["LABFLOW_RESTORE_ANTHROPIC"] = "1"
        for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL"):
            env["LABFLOW_ORIGINAL_" + k] = env.get(k, "")
    return env


def restore_executor_env() -> None:
    if os.environ.pop("LABFLOW_RESTORE_ANTHROPIC", None) == "1":
        for key in list(os.environ):
            if key.startswith("ANTHROPIC_"):
                del os.environ[key]
        for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL"):
            value = os.environ.pop("LABFLOW_ORIGINAL_" + k, "")
            if value:
                os.environ[k] = value
