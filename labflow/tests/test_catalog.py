import json

import pytest

from labflow.catalog import public_catalog, validate_effort
from labflow.runtimes import default_planner, profiles


def test_codex_cache_exposes_only_visible_pickable_fields(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    cache = {
        "models": [
            {"slug": "other", "visibility": "hide"},
            {"slug": "--invalid", "visibility": "list"},
            {
                "slug": "test-model",
                "display_name": "Test",
                "visibility": "list",
                "instructions": "private",
                "supported_reasoning_levels": [{"effort": "ultra"}, {"effort": "low"}],
            },
            {"slug": "simple", "visibility": "list", "supported_reasoning_levels": []},
        ]
    }
    (tmp_path / "models_cache.json").write_text(json.dumps(cache))
    assert profiles()["codex"].public()["models"] == [
        dict(id="test-model", label="Test", efforts=["low", "ultra"]),
        dict(id="simple", label="simple", efforts=[]),
    ]
    validate_effort("codex", "test-model", "ultra")
    with pytest.raises(ValueError):
        validate_effort("codex", "simple", "low")


@pytest.mark.parametrize("raw", ["", "null", "[]", '{"models": [null]}', '{"models": false}'])
def test_codex_fallback_and_custom_ids(tmp_path, monkeypatch, raw):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    (tmp_path / "models_cache.json").write_text(raw)
    assert public_catalog("codex")["models"]
    validate_effort("codex", "custom-1", "high")
    validate_effort("codex", None, "")


def test_model_specific_efforts():
    validate_effort("claude-gemini", "gemini-4-hydrogen", "xhigh")
    validate_effort("claude-api", "opus", "max")
    with pytest.raises(ValueError):
        validate_effort("claude-gemini", "gemini-4-carbon", "xhigh")
    with pytest.raises(ValueError):
        validate_effort("claude", "sonnet", "--model")


def test_configured_gemini_is_the_default_unless_explicitly_overridden(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("LABFLOW_CLAUDE_GEMINI", raising=False)
    monkeypatch.delenv("LABFLOW_PLANNER", raising=False)
    assert default_planner() == "claude"
    key = tmp_path / ".config/claude-gemini/gemini-api-key"
    key.parent.mkdir(parents=True)
    key.touch(mode=0o600)
    assert default_planner() == "claude-gemini"
    assert profiles()["claude-gemini"].public()["default_model"] == "gemini-4-hydrogen"
    validate_effort("claude-gemini", "", "xhigh")
    monkeypatch.setenv("LABFLOW_PLANNER", "codex")
    assert default_planner() == "codex"
