"""Token accounting at runtime boundaries. Only model names and counts leave this module."""

import json
from contextlib import suppress
from pathlib import Path

from .catalog import safe_model

_FIELDS = {
    "inputTokens": "input_tokens",
    "outputTokens": "output_tokens",
    "cachedInputTokens": "cached_input_tokens",
    "cacheWriteInputTokens": "cache_write_input_tokens",
    "reasoningOutputTokens": "reasoning_output_tokens",
    "cacheReadInputTokens": "cache_read_input_tokens",
    "cacheCreationInputTokens": "cache_creation_input_tokens",
}


def counts(raw: object) -> dict[str, int]:
    """Whitelist token counters only. Neither bool nor a malformed value is a zero."""
    if not isinstance(raw, dict):
        return {}
    return {
        key: value
        for alias, key in _FIELDS.items()
        if type(value := raw.get(key, raw.get(alias))) is int and value >= 0
    }


def normalize_usage(raw: dict, engine: str) -> dict | None:
    values = counts(raw)
    if "input_tokens" not in values or "output_tokens" not in values:
        return None
    inputs, outputs = values["input_tokens"], values["output_tokens"]
    # Codex includes cached input and reasoning in input/output. Claude's cache
    # reads and writes are separate from its uncached input count.
    if engine == "claude":
        inputs += values.get("cache_read_input_tokens", 0)
        inputs += values.get("cache_creation_input_tokens", 0)
    return {"tokens": inputs + outputs, "input": inputs, "output": outputs}


def _difference(current: dict, previous: dict) -> dict:
    if any(v < previous.get(k, 0) for k, v in current.items()):
        return {}
    return {k: v - previous.get(k, 0) for k, v in current.items()}


class CodexUsage:
    """One native turn. Both 'exec resume' and app-server report thread totals."""

    def __init__(self, root: Path, session: str, resumed: bool):
        # Callers supply only validated native UUIDs. A small private baseline
        # lets 'exec resume' (which has no 'last') follow either transport.
        self.path = root / "usage" / f"{session}.json"
        self.total = {}
        self.current = {}
        self.baseline = None if resumed else {}

    def update(self, total, last=None) -> dict:
        total = counts(total)
        if not total or total == self.total:
            return self.current
        if self.baseline is None and not self.total:
            # 'last' is one sampling request, not the entire turn. Subtract
            # historical usage exactly once so later tool calls are included.
            if normalize_usage(last, "codex"):
                self.baseline = _difference(total, counts(last)) or None
            else:
                with suppress(OSError, ValueError, RecursionError):
                    saved = counts(json.loads(self.path.read_text()))
                    if normalize_usage(saved, "codex"):
                        self.baseline = saved
        self.total = total
        self.current = _difference(total, self.baseline) if self.baseline is not None else {}
        return self.current

    def save(self):
        from .workflow import write_json

        # Accounting must not prevent delivery of an otherwise valid answer.
        if normalize_usage(self.total, "codex"):
            with suppress(OSError):
                self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                write_json(self.path, self.total)


class ClaudeUsage:
    """Claude Code result.usage is per result, modelUsage spans the resumed session."""

    def __init__(self, resumed: bool):
        self.previous = None if resumed else {}
        self.current = {}
        self.seen = set()

    def update(self, event: dict, model: str) -> list[dict]:
        key = event.get("uuid")
        if isinstance(key, str) and key:
            if key in self.seen:
                return []
            self.seen.add(key)
        raw = event.get("modelUsage")
        snapshot = {}
        if isinstance(raw, dict):
            for name, item in raw.items():
                if safe_model(name) and (value := normalize_usage(item, "claude")):
                    snapshot[name] = value

        if not key and snapshot and snapshot == self.previous:
            return []
        # Split multiple models only if their deltas reconcile with the CLI's
        # current result. On the first resume older models may still be present.
        split = {}
        if self.previous is not None:
            for name, values in snapshot.items():
                delta = _difference(values, self.previous.get(name, {}))
                if delta.get("tokens"):
                    split[name] = delta
        self.previous = snapshot or None
        usage = normalize_usage(event.get("usage"), "claude")
        if usage and (
            not split or any(sum(v[k] for v in split.values()) != n for k, n in usage.items())
        ):
            split = {safe_model(model): usage}
        reports = []
        for name, values in split.items():
            prior = self.current.get(name, {})
            current = {k: prior.get(k, 0) + v for k, v in values.items()}
            self.current[name] = current
            reports.append(dict(model=name, **current))
        return reports
