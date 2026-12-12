"""Local model choices for the two roles. Never query a paid endpoint for a menu."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

BASE = ("low", "medium", "high")
EXTENDED = (*BASE, "xhigh")
CLAUDE = (*EXTENDED, "max")
CODEX = ("none", "minimal", *CLAUDE, "ultra", "persistent")

# Suggestions, not an entitlement check. Unknown model IDs remain usable.
GEMINI_MODELS = (
    ("gemini-4-hydrogen", "Gemini 4 Hydrogen", EXTENDED),
    ("gemini-4-carbon", "Gemini 4 Carbon", BASE),
    ("gemini-4-neon", "Gemini 4 Neon", EXTENDED),
)
CLAUDE_MODELS = (
    ("opus", "Claude Opus", CLAUDE),
    ("sonnet", "Claude Sonnet", CLAUDE),
    ("haiku", "Claude Haiku", CLAUDE),
)
CODEX_FALLBACK = (
    ("gpt-6.3-astra", "GPT-6.3 Astra", EXTENDED),
    ("gpt-6.2-sol", "GPT-6.2 Sol", EXTENDED),
    ("gpt-6.1-terra", "GPT-6.1 Terra", EXTENDED),
)


def codex_models():
    """Read only picker fields, skipping hidden models and private model instructions."""
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    try:
        data = json.loads((home / "models_cache.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return CODEX_FALLBACK
    if not isinstance(data, dict) or not isinstance(data.get("models"), list):
        return CODEX_FALLBACK
    result = {}
    for row in data["models"]:
        if not isinstance(row, dict) or row.get("visibility") != "list":
            continue
        slug = row.get("slug")
        if not isinstance(slug, str) or not re.fullmatch(r"[\w][\w./:@+-]{0,119}", slug, re.ASCII):
            continue
        label = row.get("display_name")
        levels = row.get("supported_reasoning_levels")
        efforts = EXTENDED
        if isinstance(levels, list):
            efforts = tuple(
                level
                for level in CODEX
                if any(isinstance(item, dict) and item.get("effort") == level for item in levels)
            )
        result[slug] = (slug, label if isinstance(label, str) and label else slug, efforts)
    return tuple(result.values()) or CODEX_FALLBACK


def choices(runtime: str):
    if runtime == "codex":
        return codex_models(), EXTENDED
    if runtime == "claude-gemini":
        return GEMINI_MODELS, BASE
    return CLAUDE_MODELS, CLAUDE


def public_catalog(runtime: str) -> dict:
    models, defaults = choices(runtime)
    return {
        "models": [
            dict(id=slug, label=name, efforts=list(levels)) for slug, name, levels in models
        ],
        "efforts": list(defaults),
    }


def validate_effort(runtime: str, model: str | None, effort: str | None) -> None:
    if not effort:
        return
    models, defaults = choices(runtime)
    if runtime == "claude-gemini" and not model:
        model = GEMINI_MODELS[0][0]
    supported = next((levels for slug, _, levels in models if slug == model), defaults)
    if effort not in supported:
        raise ValueError(f"{model or runtime} 不支持此推理强度，请选择运行时默认或可用档位。")


def display_defaults(runtime: str, *, bundled: bool = False) -> tuple[str, str]:
    """Best available local defaults for status text only. Do not override a CLI."""
    if bundled:
        return GEMINI_MODELS[0][0], ""
    if runtime == "codex":
        home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
        try:
            import tomllib

            settings = tomllib.loads((home / "config.toml").read_text(encoding="utf-8"))
        except (ImportError, OSError, ValueError, RecursionError):
            return "", ""
        model = settings.get("model")
        effort = settings.get("model_reasoning_effort")
    elif runtime in {"claude", "claude-api"}:
        model = os.getenv("ANTHROPIC_MODEL")
        effort = os.getenv("CLAUDE_CODE_EFFORT_LEVEL")
    else:
        return "", ""
    return safe_model(model), effort if effort in CODEX else ""


def safe_model(value: object) -> str:
    if isinstance(value, str) and re.fullmatch(r"[\w][\w./:@+-]{0,119}", value, re.ASCII):
        return value
    return ""
