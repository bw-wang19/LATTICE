"""Counters from synthetic CLI events, including resumes and replayed events."""

from labflow.usage import ClaudeUsage, CodexUsage, normalize_usage


def test_normalization_separates_inclusive_and_additive_cache_counts():
    assert normalize_usage(
        dict(input_tokens=20, output_tokens=8, cached_input_tokens=17, reasoning_output_tokens=3),
        "codex",
    ) == dict(input=20, output=8, tokens=28)
    assert normalize_usage(
        dict(inputTokens=20, outputTokens=8, cacheReadInputTokens=17, cacheCreationInputTokens=3),
        "claude",
    ) == dict(input=40, output=8, tokens=48)
    assert normalize_usage(dict(input_tokens=0, output_tokens=0), "claude") == dict(
        input=0, output=0, tokens=0
    )
    for raw in (
        None,
        {},
        dict(input_tokens=4),
        dict(output_tokens=-1, input_tokens=3),
        dict(input_tokens=True, output_tokens=1),
    ):
        assert normalize_usage(raw, "codex") is None


def test_codex_resume_unknown_baseline_and_transport_switch(tmp_path):
    session = "c86fe074-7c6e-49e7-b07c-5683b34f91b7"
    legacy = CodexUsage(tmp_path, session, True)
    assert legacy.update(dict(input_tokens=50, output_tokens=10)) == {}
    legacy.save()
    # A user can also advance this same thread outside LabFlow. The live
    # protocol has a more accurate starting point than the previous local run.
    live = CodexUsage(tmp_path, session, True)
    assert live.update(
        dict(inputTokens=120, outputTokens=30, reasoningOutputTokens=10),
        dict(inputTokens=20, outputTokens=4, reasoningOutputTokens=3),
    ) == dict(input_tokens=20, output_tokens=4, reasoning_output_tokens=3)
    live.save()
    resumed = CodexUsage(tmp_path, session, True)
    assert resumed.update(dict(input_tokens=135, output_tokens=32)) == dict(
        input_tokens=15, output_tokens=2
    )


def test_claude_multi_model_steering_and_resume():
    event = {
        "uuid": "first",
        "modelUsage": {
            "primary": dict(inputTokens=5, outputTokens=2, cacheReadInputTokens=10),
            "other": dict(inputTokens=1, outputTokens=2),
        },
        "usage": dict(input_tokens=6, output_tokens=4, cache_read_input_tokens=10),
    }
    turn = ClaudeUsage(False)
    assert turn.update(event, "primary") == [
        dict(model="primary", input=15, output=2, tokens=17),
        dict(model="other", input=1, output=2, tokens=3),
    ]
    assert turn.update(event, "primary") == []
    assert turn.update(dict(event, uuid=None), "primary") == []
    event["uuid"] = "second"
    event["modelUsage"]["primary"].update(inputTokens=8, outputTokens=3)
    event["usage"] = dict(input_tokens=3, output_tokens=1)
    assert turn.update(event, "primary") == [dict(model="primary", input=18, output=3, tokens=21)]
    resumed = ClaudeUsage(True)
    assert resumed.update(event, "primary") == [dict(model="primary", input=3, output=1, tokens=4)]
