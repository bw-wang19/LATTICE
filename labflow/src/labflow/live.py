"""One in-memory chat turn, with a bounded queue and reconnectable HTTP events."""

import asyncio
import json
from uuid import uuid4

FIELDS = (
    "id",
    "state",
    "stage",
    "started",
    "elapsed_ms",
    "active_role",
    "active_model",
    "active_effort",
    "approval",
    "guidance",
    "usage",
    "totals",
    "output",
)


def snapshot(row):
    return {k: row[k] for k in (*FIELDS, "preview")}


def _patch(before, row):
    # Entries are replaced on append, never edited in-place. Slow clients
    # can skip frames without keeping any backlog of individual token events.
    changes = {k: row[k] for k in FIELDS if k != "elapsed_ms" and before[k] != row[k]}
    if "output" in changes:
        old, new = before["output"], row["output"]
        if (
            old
            and len(old) == len(new)
            and old[:-1] == new[:-1]
            and (old[-1]["role"] == new[-1]["role"] and new[-1]["text"].startswith(old[-1]["text"]))
        ):
            changes["append"] = dict(
                role=new[-1]["role"], text=new[-1]["text"][len(old[-1]["text"]) :]
            )
            del changes["output"]
        elif (
            len(new) == len(old) + 1
            and new[:-1] == old
            and (not old or new[-1]["role"] == "user" or old[-1]["role"] != new[-1]["role"])
        ):
            changes["append"] = new[-1]
            del changes["output"]
    if row["elapsed_ms"] - before["elapsed_ms"] >= 1000:
        changes["elapsed_ms"] = row["elapsed_ms"]
    return changes


async def events(turn, row, started):
    previous = None
    while turn and row["state"] == "running" and row["started"] == started:
        row["elapsed_ms"] = turn.elapsed()
        change = snapshot(row) if previous is None else _patch(previous, row)
        if change:
            previous = snapshot(row)
            yield json.dumps(change, ensure_ascii=False) + "\n"
        await asyncio.sleep(0.04)
    # The client reloads persisted messages, including a possible next turn.
    yield (
        json.dumps(
            {"id": row["id"], "state": "idle" if row["state"] == "running" else row["state"]}
        )
        + "\n"
    )


class Guidance:
    def __init__(self, row):
        self.row = row
        self.ready = asyncio.Event()

    def add(self, text):
        self.row["guidance"] = [*self.row["guidance"], dict(id=str(uuid4()), text=text)]
        self.ready.set()

    async def wait(self):
        await self.ready.wait()
        item = self.row["guidance"][0]
        return item["id"], item["text"]

    def accepted(self, key):
        queue = self.row["guidance"]
        if not queue or queue[0]["id"] != key:
            return
        self.row["guidance"] = queue[1:]
        if len(queue) == 1:
            self.ready.clear()
        self.row["output"] = [
            *self.row["output"],
            dict(role="user", text=queue[0]["text"], guidance=True),
        ]


class Transcript:
    """Stitch public deltas and matching final snapshots in display order."""

    def __init__(self, row):
        self.row = row
        self.boundary = False
        self.streamed = False

    def update(self, kind, text):
        if kind in ("tool", "boundary", "ready"):
            self.boundary = True
            return
        if kind not in ("text", "delta", "worker") or not text:
            return
        self.streamed |= kind in {"worker", "delta"}
        role = "executor" if kind == "worker" else "assistant"
        output = self.row["output"]
        last = output[-1] if output else None
        if last and last["role"] == role and not self.boundary:
            if kind != "text":
                text = last["text"] + text
            output = output[:-1]
        self.boundary = False
        self.row["output"] = [*output, dict(role=role, text=text)]
        if role == "assistant":
            self.row["preview"] = text

    def finish(self, answer, labels):
        output = self.row["output"]
        if answer and output and output[-1]["role"] == "assistant":
            # CLI result may contain several adjacent text blocks. Drop the
            # corresponding preview, preserving earlier exchanges across tools.
            output = output[:-1]
            while (
                output
                and output[-1]["role"] == "assistant"
                and answer.startswith(output[-1]["text"] + "\n")
            ):
                output = output[:-1]
        for item in output:
            if item["role"] == "user":
                self.row["messages"].append(item if answer else dict(**item, error="本轮未完成。"))
            elif answer or self.streamed:
                self.row["messages"].append(
                    dict(**item, intermediate=True, name=labels[item["role"]])
                )
        if answer:
            self.row["messages"].append(
                dict(role="assistant", text=answer, name=labels["assistant"])
            )
