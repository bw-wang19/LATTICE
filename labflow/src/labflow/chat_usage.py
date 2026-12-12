"""Per-turn snapshots for the Web UI. Never infer usage from the transcript."""

from collections.abc import Iterable

from .catalog import safe_model

ROLES = ("planner", "executor")


def _merge(entries: Iterable[dict]) -> list[dict]:
    """Combine distinct calls by model, retaining any gaps in the reports."""
    models = {}
    for entry in entries:
        name = entry["model"]
        if name not in models:
            models[name] = entry.copy()
            continue
        current = models[name]
        if entry.get("partial") or current["tokens"] is None or entry["tokens"] is None:
            current["partial"] = True
        if entry["tokens"] is None:
            continue
        for field in ("tokens", "input", "output"):
            if field in entry:
                current[field] = (current.get(field) or 0) + entry[field]
    return list(models.values())


def combine(*turns: dict | None) -> dict:
    """Missing legacy turns mean the known sum is only a lower bound."""
    counts = {}
    for role in ROLES:
        values = _merge(item for turn in turns if turn for item in turn[role])
        if None in turns:
            if not values:
                values = [{"model": "", "tokens": None}]
            for entry in values:
                entry["partial"] = True
        counts[role] = values
    return counts


def restore_usage(row: dict) -> None:
    # Older versions stored one start time for the latest turn only.
    turns = [
        msg for msg in row.get("messages", []) if msg["role"] == "user" and not msg.get("guidance")
    ]
    if turns and row.get("started"):
        turns[-1].setdefault("started", row["started"])
    if turns and "usage" in row:
        # A stopped process may leave a persisted in-flight snapshot.
        turns[-1]["usage"] = row.pop("usage")
    if "totals" not in row:
        row["totals"] = combine(*(msg.get("usage") for msg in turns))


class TurnUsage:
    def __init__(self, row: dict, models: dict):
        self.row = row
        self.models = models
        self.previous = row.get("totals", combine())
        self.planner = {}
        self.workers = {}
        self.refresh()

    def update(self, kind: str, event: dict) -> None:
        role = "planner" if kind == "usage" else "executor"
        model = safe_model(event.get("model")) or self.models[role]
        entry = {"model": model, "tokens": None}
        for field in ("tokens", "input", "output"):
            value = event.get(field)
            if type(value) is int and value >= 0:
                entry[field] = value
        if event.get("partial") is True:
            entry["partial"] = True
        if role == "planner":
            # The CLI sends replacement snapshots, including across steering.
            self.planner[model] = entry
        else:
            # A revision is a new call. A question answered inside a native
            # turn keeps the same run ID and replaces the previous snapshot.
            self.workers[event["run_id"]] = entry
        self.refresh()

    def refresh(self):
        usage = {
            "planner": list(self.planner.values())
            or [{"model": self.models["planner"], "tokens": None}],
            "executor": _merge(self.workers.values()),
        }
        self.row["usage"] = usage
        self.row["totals"] = combine(self.previous, usage)
