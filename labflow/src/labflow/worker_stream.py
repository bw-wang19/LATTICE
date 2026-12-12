"""Append public messages from one executor turn without waiting for review."""

from collections.abc import Callable
from dataclasses import dataclass

from pydantic_core import from_json


def _report_text(report: dict) -> str:
    """Keep wire order so a growing object always extends the preview."""
    parts = []
    for field, value in report.items():
        if field == "summary" and isinstance(value, str) and value:
            parts.append(value)
        elif field in ("evidence", "artifacts", "blockers") and isinstance(value, list):
            parts.extend(f"- {line}" for line in value if isinstance(line, str) and line)
        elif field == "questions" and isinstance(value, list):
            for question in value:
                if isinstance(question, dict):
                    text = question.get("question")
                    if isinstance(text, str) and text:
                        parts.append(f"- {text}")
    return "\n".join(parts)


@dataclass
class _Message:
    raw: str = ""
    sent: str = ""
    parsed: int = 0


class WorkerStream:
    """Combine text deltas and snapshots keyed by runtime item or content block."""

    def __init__(self, output: Callable[[str], None]):
        self.output = output
        self._messages: dict[str, _Message] = {}
        self._last = None
        self._report = None

    def text(self, key: str | None, text: str, *, delta: bool = False, structured: bool = False):
        if not isinstance(text, str) or not text:
            return
        if not isinstance(key, str) or not key:
            # Legacy completed-only messages may not carry an item ID.
            if self._last and self._messages[self._last].raw == text:
                return
            key = f"snapshot-{len(self._messages)}"
        message = self._messages.setdefault(key, _Message())
        raw = message.raw + text if delta else text
        if not delta and len(raw) < len(message.raw) and message.raw.startswith(raw):
            return
        message.raw = raw
        stripped = raw.lstrip()
        if delta and "```json".startswith(stripped.rstrip()):
            return
        candidate = stripped.removeprefix("```json").removeprefix("```\n").lstrip()
        if structured or candidate.startswith("{"):
            # Reparse only occasionally for large reports. The completed item always flushes.
            if delta and len(raw) - message.parsed < len(raw) // 256:
                return
            message.parsed = len(raw)
            try:
                report = from_json(candidate, allow_partial="trailing-strings", cache_strings=False)
            except (ValueError, RecursionError):
                return
            if not isinstance(report, dict):
                return
            visible = _report_text(report)
            if not visible:
                return
            self._report = key
        else:
            visible = raw
        self._publish(key, message, visible)

    def _publish(self, key: str, message: _Message, visible: str):
        if visible.startswith(message.sent) and len(visible) > len(message.sent):
            prefix = "\n\n" if self._last is not None and self._last != key else ""
            self.output(prefix + visible[len(message.sent) :])
            self._last = key
            message.sent = visible

    def report(self, value: dict):
        # Some versions publish only the output file or final structured_output.
        visible = _report_text(value)
        key = self._report or "report"
        if (
            not self._report
            and self._last
            and self._messages[self._last].sent == value.get("summary")
        ):
            key = self._last
        self._publish(key, self._messages.setdefault(key, _Message()), visible)
