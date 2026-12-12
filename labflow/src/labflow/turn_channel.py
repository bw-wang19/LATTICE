"""Per-turn private socket between the local Web server and its stdio MCP child."""

import asyncio
import json
from contextlib import asynccontextmanager, suppress
from pathlib import Path

_LIMIT = 4 * 1024 * 1024


@asynccontextmanager
async def listen(control: Path, progress):
    clients = set()

    def publish(data):
        if "text" in data:
            progress("worker", data["text"])
        elif "usage" in data:
            progress("worker_usage", data["usage"])
        else:
            return False
        return True

    async def handle(reader, writer):
        job = asyncio.current_task()
        clients.add(job)
        try:
            while line := await reader.readline():
                event = json.loads(line)
                if publish(event):
                    continue
                if "ask" in event:
                    # A closed MCP connection invalidates an unanswered request.
                    decision = progress("approval", event["ask"])
                    if decision is None:
                        break
                    try:
                        # An async Codex question need not pause the worker.
                        # Continue forwarding its public text during approval.
                        while not decision.done():
                            incoming = asyncio.create_task(reader.readline())
                            try:
                                done, _ = await asyncio.wait(
                                    (decision, incoming), return_when=asyncio.FIRST_COMPLETED
                                )
                                if incoming in done:
                                    message = incoming.result()
                                    if not message:
                                        return
                                    data = json.loads(message)
                                    if not publish(data):
                                        return
                            finally:
                                incoming.cancel()
                                await asyncio.gather(incoming, return_exceptions=True)
                        if decision.cancelled():
                            return
                        allowed = decision.result()
                    finally:
                        decision.cancel()
                        progress("resolved", decision)
                else:
                    allowed = event == {"sync": True}
                writer.write(b"yes\n" if allowed else b"no\n")
                await writer.drain()
        except (ConnectionError, ValueError):
            pass
        finally:
            writer.close()
            clients.discard(job)

    async with await asyncio.start_unix_server(handle, control / "web.sock", limit=_LIMIT):
        try:
            yield
        finally:
            for client in clients:
                client.cancel()
            await asyncio.gather(*clients, return_exceptions=True)


class BridgeChannel:
    """Send only public text. A broken connection can never grant permission."""

    def __init__(self, control: Path, permission: str, executor: str = "codex"):
        self.engine = "codex" if executor == "codex" else "claude"
        self.socket = control / "web.sock"
        self.ask = permission == "ask"
        self.denied = False
        self.writer = None
        self.remaining = _LIMIT // 4
        self.lock = asyncio.Lock()

    def close(self):
        if self.writer:
            self.writer.close()
            self.writer = None

    def _send(self, event):
        self.writer.write((json.dumps(event, ensure_ascii=False) + "\n").encode())

    def usage(self, run_id: str, model: str, raw: dict):
        from .usage import normalize_usage

        if self.writer and not self.writer.is_closing():
            totals = normalize_usage(raw, self.engine) or {}
            self._send({"usage": dict(run_id=run_id, model=model, **totals)})

    def output(self, chunk):
        if not self.writer or self.writer.is_closing() or not chunk or not self.remaining:
            return
        text = chunk[: self.remaining]
        self.remaining -= len(text)
        if len(text) < len(chunk):
            text += "\n\n（本轮实时预览已达上限，完整结果见运行记录。）"
        self._send({"text": text})

    async def _request(self, event):
        if not self.writer:
            self.reader, self.writer = await asyncio.open_unix_connection(self.socket)
        self._send(event)
        await self.writer.drain()
        return await self.reader.readline() == b"yes\n"

    async def authorize(self, title, task):
        if self.lock.locked():
            raise ValueError("请先等待本次授权结束。")
        async with self.lock:
            if self.denied:
                raise ValueError("用户已拒绝本轮派工，停止执行。")
            if not self.ask:
                # When no Web client is attached, legacy control directories
                # still support cancellation without a preview channel.
                with suppress(OSError):
                    await self._request({"sync": True})
                return
            try:
                approved = await self._request({"ask": {"title": title, "task": task}})
            except OSError:
                approved = False
            if not approved:
                self.denied = True
                raise ValueError("未获用户授权，已停止派工，请向用户说明。")

    async def flush(self):
        # Order worker output before the planner's next message.
        if self.writer:
            async with self.lock:
                with suppress(OSError, asyncio.TimeoutError):
                    await asyncio.wait_for(self._request({"sync": True}), timeout=2)


async def stop_bridge(control: Path):
    """Give the bridge a chance to stop its worker's separate process group."""
    (control / "stop").touch()
    for _ in range(30):
        if not (control / "listening").exists():
            break
        await asyncio.sleep(0.05)
