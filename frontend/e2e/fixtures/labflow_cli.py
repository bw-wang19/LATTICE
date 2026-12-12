"""Local CLI doubles for browser tests. Only LabFlow's stdio bridge runs for real."""

import asyncio
import json
import os
import sys
import time
from pathlib import Path
from uuid import uuid4


def emit(kind: str, **data) -> None:
    print(json.dumps({"type": kind, **data}, ensure_ascii=False), flush=True)


def option(flag: str, args: list[str]) -> str:
    return args[args.index(flag) + 1]


async def run_example(session: str, live: bool) -> str:
    from mcp.client import Client
    from mcp.client.stdio import StdioServerParameters

    config = json.loads(option("--mcp-config", sys.argv))["mcpServers"]["labflow"]
    args = config["args"]
    if (
        not Path(config["command"]).samefile(sys.executable)
        or args[:4] != ["-I", "-m", "labflow", "_serve"]
        or option("--executor", args) != "codex"
        or option("--worker-command", args) != str(Path(__file__).with_name("codex"))
        or option("--transport", args) not in {"exec", "app-server"}
    ):
        raise ValueError("The offline example requires the local LabFlow bridge and Codex stub.")
    params = StdioServerParameters(
        command=config["command"],
        args=args,
        cwd=Path.cwd(),
        env={"LABFLOW_HOME": os.environ["LABFLOW_HOME"], "PATH": os.environ["PATH"]},
    )
    async with Client(params, read_timeout_seconds=30) as client:

        async def call(name, **kwargs):
            block = {
                "type": "tool_use",
                "id": name,
                "name": f"mcp__labflow__{name}",
                "input": kwargs,
            }
            emit("assistant", session_id=session, message={"role": "assistant", "content": [block]})
            result = await client.call_tool(name, kwargs)
            if result.is_error:
                if name == "delegate" and "未获用户授权" in result.content[0].text:
                    return None
                raise RuntimeError(result.content[0].text)
            return json.loads(result.content[0].text)

        if option("--web-permission", args) == "read-only":
            assert [tool.name for tool in (await client.list_tools()).tools] == ["history"]
            await call("history")
            return "已查阅记录，仅开放 history"
        task = "将样例计数写入 result.csv"
        if live:
            task += "\n保留样例原始数据"
        run = await call("delegate", title="离线示例", task=task)
        if run is None:
            return "用户拒绝，未启动执行端"
        review = await call(
            "review", review_id=run["review_id"], decision="accept", feedback="已核对样例计数"
        )
        return "运行编号 " + review["run_id"]


def worker_report() -> str:
    Path("result.csv").write_text("sample,count\nA,3\n", encoding="utf-8")
    report = {
        "status": "completed",
        "summary": "已生成样例计数表",
        "evidence": ["样例 A 的计数为 3"],
        "artifacts": ["result.csv"],
        "reproduce": ["cat result.csv"],
        "blockers": [],
        "questions": [],
    }
    return json.dumps(report, ensure_ascii=False)


def app_server() -> None:
    """Handle a single native worker turn, the default transport in the browser."""

    def send(**message):
        print(json.dumps(message), flush=True)

    thread = str(uuid4())
    for line in sys.stdin:
        request = json.loads(line)
        method = request["method"]
        if method == "initialize":
            send(id=request["id"], result={})
        elif method == "thread/start":
            send(
                id=request["id"],
                result={
                    "thread": {"id": thread},
                    "model": request["params"].get("model", "offline-worker"),
                    "sandbox": {"type": "workspaceWrite"},
                },
            )
        elif method == "turn/start":
            send(id=request["id"], result={"turn": {"id": "active"}})
            if "保留样例原始数据" in request["params"]["input"][0]["text"]:
                scope = {"threadId": thread, "turnId": "active"}
                send(
                    method="item/reasoning/textDelta", params={**scope, "delta": "offline-private"}
                )
                send(
                    method="item/agentMessage/delta",
                    params={**scope, "itemId": "first", "delta": "正在**统计样例**"},
                )
                time.sleep(1.5)
            usage = {
                "inputTokens": 1000,
                "cachedInputTokens": 100,
                "outputTokens": 23,
                "reasoningOutputTokens": 5,
                "totalTokens": 1023,
            }
            send(
                method="thread/tokenUsage/updated",
                params={
                    "threadId": thread,
                    "turnId": "active",
                    "tokenUsage": {"last": usage, "total": usage},
                },
            )
            item = {"type": "agentMessage", "id": "report", "text": worker_report()}
            send(
                method="item/completed",
                params={"threadId": thread, "turnId": "active", "item": item},
            )
            send(
                method="turn/completed",
                params={"threadId": thread, "turn": {"id": "active", "status": "completed"}},
            )
            return


def main() -> None:
    codex = Path(sys.argv[0]).name == "codex"
    if codex and sys.argv[1:] == ["app-server", "--stdio"]:
        return app_server()
    question = sys.stdin.read().strip()
    resume = "resume" if codex else "--resume"
    session = option(resume, sys.argv) if resume in sys.argv else str(uuid4())
    if codex:
        emit("thread.started", thread_id=session)
        emit("turn.started")
    else:
        emit("system", subtype="init", session_id=session)

    if resume and question == "模拟限流":
        print("429 quota exceeded offline-only-sensitive", file=sys.stderr)
        sys.exit(1)
    if codex and "--output-schema" in sys.argv:
        answer = worker_report()
        Path(option("-o", sys.argv)).write_text(answer, encoding="utf-8")
    else:
        if "等待" in question:
            time.sleep(90)
        label = "Codex" if codex else "Claude"
        continued = "（已续接）" if resume in sys.argv else ""
        answer = f"{label} 已回复{continued}：{question}"
        if not codex and "运行示例" in question:
            live = "流式" in question
            if live:
                block = {"type": "text", "text": "我先**核对输入**。"}
                emit(
                    "assistant",
                    session_id=session,
                    message={"role": "assistant", "id": "preview", "content": [block]},
                )
            answer += "。" + asyncio.run(run_example(session, live))

    usage = {"input_tokens": 10, "output_tokens": 5}
    if codex:
        emit("item.completed", item={"type": "agent_message", "id": "item_0", "text": answer})
        emit("turn.completed", usage=usage)
    else:
        message = {"role": "assistant", "content": [{"type": "text", "text": answer}]}
        emit("assistant", session_id=session, message=message)
        emit(
            "result",
            session_id=session,
            subtype="success",
            is_error=False,
            result=answer,
            usage=usage,
        )


if __name__ == "__main__":
    main()
