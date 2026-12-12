"""One Codex app-server turn over private stdio, including live questions."""

import asyncio
import json
import os
import sys
from collections import deque
from collections.abc import Awaitable, Callable
from itertools import count
from pathlib import Path

from .catalog import safe_model
from .codex import _stop, _uuid, worker_env
from .codex_errors import codex_hint
from .usage import CodexUsage
from .worker_stream import WorkerStream

_DECLINE = {
    "item/commandExecution/requestApproval": {"decision": "decline"},
    "item/fileChange/requestApproval": {"decision": "decline"},
    "item/permissions/requestApproval": {"permissions": {}, "scope": "turn"},
    "mcpServer/elicitation/request": {
        "action": "decline",
        "content": None,
        "_meta": None,
    },
    "execCommandApproval": {"decision": "abort"},
    "applyPatchApproval": {"decision": "abort"},
}
_EXPIRED = "Codex 的提问已失效或本轮已结束，无法确认答复送达。"


def _questions(data: dict, *, asynchronous: bool) -> list[dict]:
    questions = []
    for i, q in enumerate(data["questions"]):
        if q.get("isSecret"):
            raise RuntimeError("Codex 请求敏感信息，已停止任务，未转发该问题。")
        options = q.get("options") or []
        if not isinstance(options, list):
            raise TypeError
        if asynchronous:
            # Codex TUI uses the JSON tuple itself as the stable per-question ID.
            key = json.dumps(
                ["request_user_input_async", data["id"], i],
                ensure_ascii=False,
                separators=(",", ":"),
            )
            title = q["title"]
        else:
            key, title = q["id"], q["question"]
            options = [
                f"{o['label']}（{o['description']}）" if o.get("description") else o["label"]
                for o in options
            ]
        if not all(isinstance(s, str) and s.strip() for s in [key, title, *options]):
            raise ValueError
        questions.append({"id": key, "question": title, "options": options})
    if not questions or len({q["id"] for q in questions}) != len(questions):
        raise ValueError
    return questions


def _input(text: str) -> list[dict]:
    return [{"type": "text", "text": text, "text_elements": []}]


def _async_reply(questions: list[dict], answers: list[str]) -> str:
    replies = []
    for q, answer in zip(questions, answers, strict=False):
        # Match the TUI's bound on the model-authored title echoed as user input.
        title = q["question"].encode()[:512].decode(errors="ignore")
        title = title.replace("\n", " ").replace("\r", " ")
        replies.append({"questionItemId": q["id"], "question": title, "answer": answer})
    tag = "send_user_message_question_reply"
    return f"<{tag}>\n{json.dumps(replies, ensure_ascii=False)}\n</{tag}>"


async def _send(process, **message):
    process.stdin.write(json.dumps(message, ensure_ascii=False).encode() + b"\n")
    await process.stdin.drain()


async def _receive(process) -> dict:
    while True:
        line = await process.stdout.readline()
        if not line:
            raise RuntimeError("Codex app-server 提前退出，请检查 CLI 版本和运行配置。")
        msg = json.loads(line)
        if not isinstance(msg, dict):
            raise TypeError
        method = msg.get("method")
        if not method or "id" not in msg or method == "item/tool/requestUserInput":
            return msg
        if method in _DECLINE:
            await _send(process, id=msg["id"], result=_DECLINE[method])
        else:
            await _send(process, id=msg["id"], error={"code": -32601, "message": "Unsupported"})


async def _call(process, number: int, method: str, **params) -> dict:
    await _send(process, id=number, method=method, params=params)
    while True:
        msg = await _receive(process)
        if msg.get("method") == "item/tool/requestUserInput":
            raise RuntimeError("Codex 在本轮开始前发出了提问，已停止任务。")
        if "method" not in msg and msg.get("id") == number:
            if "error" in msg:
                raise RuntimeError(
                    codex_hint(msg["error"]) or f"Codex {method} 失败，请检查 CLI 版本和运行配置。"
                )
            return msg["result"]


async def _turn(
    process, thread_id, turn_id, on_question, usage: CodexUsage, stream: WorkerStream | None = None
) -> str:
    report = ""
    retry_hint = ""
    private = set()
    pending = deque()
    seen = set()
    steers = set()
    numbers = count(4)

    async def reply(batch, answers):
        request_id, questions = batch
        if (
            not isinstance(answers, list)
            or len(answers) != len(questions)
            or not all(isinstance(a, str) and a.strip() for a in answers)
        ):
            raise RuntimeError("Codex 每个问题都需要一条非空答复。")
        if request_id is not None:
            result = {q["id"]: {"answers": [a]} for q, a in zip(questions, answers, strict=False)}
            await _send(process, id=request_id, result={"answers": result})
        else:
            number = next(numbers)
            steers.add(number)
            params = {
                "threadId": thread_id,
                "expectedTurnId": turn_id,
                "input": _input(_async_reply(questions, answers)),
            }
            await _send(process, id=number, method="turn/steer", params=params)

    incoming = answering = None
    try:
        while True:
            # Keep reading even while the planner is thinking. Async questions
            # can expire, and multiple question batches must be answered in order.
            if answering is not None and answering.done():
                await reply(pending.popleft(), answering.result())
                answering = None
            if incoming is None:
                incoming = asyncio.create_task(_receive(process))
            if pending and answering is None:
                answering = asyncio.ensure_future(on_question(pending[0][1]))
            if answering is not None:
                await asyncio.wait([incoming, answering], return_when=asyncio.FIRST_COMPLETED)
                if not incoming.done():
                    continue

            msg = await incoming
            incoming = None
            method, params = msg.get("method"), msg.get("params", {})
            if not method and msg.get("id") in steers:
                if msg.get("result", {}).get("turnId") != turn_id:
                    raise RuntimeError(_EXPIRED)
                steers.remove(msg["id"])
                continue
            if method == "item/tool/requestUserInput":
                if type(msg["id"]) not in (int, str):
                    raise ValueError
                if params.get("threadId") != thread_id or params.get("turnId") != turn_id:
                    await _send(process, id=msg["id"], result={"answers": {}})
                else:
                    pending.append((msg["id"], _questions(params, asynchronous=False)))
                continue
            if params.get("threadId") != thread_id:
                continue
            if method == "serverRequest/resolved":
                if any(rid == params["requestId"] for rid, _ in pending):
                    raise RuntimeError(_EXPIRED)
            elif method == "turn/completed" and params["turn"]["id"] == turn_id:
                if params["turn"]["status"] != "completed":
                    raise RuntimeError(
                        codex_hint(params["turn"].get("error"))
                        or retry_hint
                        or "Codex 执行失败或中断，未返回具体原因。"
                    )
                if pending or steers:
                    raise RuntimeError(_EXPIRED)
                return report
            elif params.get("turnId") != turn_id:
                continue
            elif stream and method == "item/started":
                item = params["item"]
                if item.get("delivery") == "async" or item.get("questions"):
                    private.add(item["id"])
            elif stream and method == "item/agentMessage/delta":
                if params["itemId"] not in private:
                    stream.text(params["itemId"], params["delta"], delta=True)
            elif method == "item/completed" and params["item"]["type"] == "agentMessage":
                item = params["item"]
                if item.get("questions"):
                    if item["id"] not in seen:
                        seen.add(item["id"])
                        pending.append((None, _questions(item, asynchronous=True)))
                elif item.get("delivery") != "async":
                    if stream and item.get("id") not in private:
                        stream.text(item.get("id"), item["text"])
                    if item.get("phase") in (None, "final_answer"):
                        report = item["text"]
            elif method == "thread/tokenUsage/updated":
                packet = params.get("tokenUsage")
                if isinstance(packet, dict):
                    usage.update(packet.get("total"), packet.get("last"))
            elif method == "error":
                retry_hint = codex_hint(params.get("error")) or retry_hint
                if not params.get("willRetry"):
                    raise RuntimeError(retry_hint or "Codex 执行失败，未返回具体原因。")
    finally:
        tasks = [t for t in (incoming, answering) if t is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def _close(process, *, graceful: bool):
    async def drain():
        while await process.stdout.read(65536):
            pass

    process.stdin.close()
    reader = asyncio.create_task(drain())
    try:
        if graceful:
            # EOF lets app-server finish flushing a resumable thread.
            await asyncio.wait_for(process.wait(), 1)
    except asyncio.TimeoutError:
        pass
    finally:
        await _stop(process)
        reader.cancel()
        await asyncio.gather(reader, return_exceptions=True)


async def run_appserver(
    *,
    executable: str,
    project: Path,
    folder: Path,
    prompt: str,
    schema: dict,
    timeout: float,
    model: str | None = None,
    effort: str | None = None,
    thread_id: str | None = None,
    on_thread: Callable[[str], None] | None = None,
    on_question: Callable[[list[dict]], Awaitable[list[str]]],
    on_output: Callable[[str], None] | None = None,
) -> dict:
    """Start or resume a thread. The turn budget includes waiting for answers."""
    project, folder = project.resolve(), folder.resolve()
    output = folder / "report.json"
    if thread_id is not None:
        thread_id = _uuid(thread_id)
        if not thread_id:
            raise RuntimeError("Codex 续跑需要有效的会话 UUID。")
    argv = [executable, "app-server", "--stdio"]
    if Path(executable).is_absolute() and Path(executable).suffix == ".py":
        argv.insert(0, sys.executable)
    try:
        (folder / "schema.json").write_text(json.dumps(schema), encoding="utf-8")
        output.unlink(missing_ok=True)
        process = await asyncio.create_subprocess_exec(
            *argv,
            cwd=project,
            env=worker_env(),
            start_new_session=os.name == "posix",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            limit=8 * 1024 * 1024,
        )
    except OSError:
        raise RuntimeError("无法启动 Codex app-server，请检查路径和目录权限。") from None

    async def run():
        await _call(
            process,
            1,
            "initialize",
            clientInfo={"name": "labflow", "version": "1"},
            capabilities={"experimentalApi": True},
        )
        await _send(process, method="initialized")
        params = {
            "cwd": str(project),
            "sandbox": "workspace-write",
            "approvalPolicy": "never",
            "config": {"features.default_mode_request_user_input": True},
        }
        if model:
            params["model"] = model
        if thread_id:
            params.update(threadId=thread_id, excludeTurns=True)
        response = await _call(
            process, 2, "thread/resume" if thread_id else "thread/start", **params
        )
        if (
            response.get("approvalPolicy", "never") != "never"
            or response.get("sandbox", {}).get("type", "workspaceWrite") != "workspaceWrite"
        ):
            raise RuntimeError("Codex 未采用指定的沙箱或审批策略，已停止任务。")
        session = _uuid(response["thread"]["id"])
        if not session or (thread_id and session != thread_id):
            raise RuntimeError("Codex 返回了无效的会话 UUID。")
        native_model = safe_model(response.get("model")) or safe_model(
            response["thread"].get("model")
        )
        if on_thread:
            on_thread(session)
        response = await _call(
            process,
            3,
            "turn/start",
            threadId=session,
            input=_input(prompt),
            outputSchema=schema,
            **({"effort": effort} if effort else {}),
        )
        turn_id = response["turn"]["id"]
        if not isinstance(turn_id, str) or not turn_id:
            raise ValueError
        stream = WorkerStream(on_output) if on_output else None
        usage = CodexUsage(folder.parent, session, bool(thread_id))
        try:
            report = await _turn(process, session, turn_id, on_question, usage, stream)
        finally:
            usage.save()
        return session, report, usage.current, native_model

    finished = False
    try:
        session, raw, usage, native_model = await asyncio.wait_for(run(), timeout)
        finished = True
    except asyncio.TimeoutError:
        raise RuntimeError(f"Codex 执行超时（{timeout:g} 秒），已停止任务。") from None
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        raise RuntimeError("Codex app-server 通信失败，请检查 CLI 版本和协议。") from None
    finally:
        await _close(process, graceful=finished)

    try:
        if len(raw.encode()) > 1024 * 1024:
            raise RuntimeError("Codex 报告超过 1 MiB，请将详细结果保存为项目文件。")
        report = json.loads(raw)
        if not isinstance(report, dict):
            raise TypeError
        output.write_text(raw, encoding="utf-8")
    except (TypeError, ValueError, AttributeError, RecursionError):
        raise RuntimeError("Codex 未返回有效的 JSON 对象，请检查输出格式和模型支持。") from None
    result = {"thread_id": session, "report": report, "usage": usage}
    if native_model:
        result["model"] = native_model
    return result
