"""Launch the chosen planner with a private LabFlow MCP server."""

import asyncio
import json
import os
import subprocess
import tempfile
from pathlib import Path

from . import sample
from .bridge import server_config
from .network import ProxyError, configure_proxy
from .prompts import PLANNER
from .runtimes import planner_env, planner_profile, profiles
from .workflow import Journal

SMOKE_TASK = (
    "这是一次已授权的联调，立刻调用 LabFlow 的 delegate 一次，"
    "title 填合成阈值对照，task 原样传递下文，不得自己计算或调用别的工具。"
    "等工具返回后用中文简短报告实际 run_id、阈值、测试集误报和召回率。\n" + sample.TASK
)


def planner_command(
    args,
    project: Path,
    *,
    smoke: bool = False,
    headless: bool = False,
    session_id: str | None = None,
    control: Path | None = None,
) -> list[str]:
    profile = planner_profile(args)
    worker = profiles(args.codex)[args.executor]
    config = server_config(
        project,
        worker.command,
        args.minutes,
        args.executor_model,
        single=smoke,
        rounds=args.rounds,
        transport=args.transport,
        executor=worker.id,
        effort=args.executor_effort,
    )
    permission = getattr(args, "permission", "auto") if control else "auto"
    if control:
        config["args"].extend(["--control", str(control), "--web-permission", permission])
    planner = PLANNER + f"\n当前执行端为 {worker.label}。"
    if worker.engine == "claude":
        planner += (
            "执行端只可读写项目文件，无法运行命令，需要训练或测试时提醒用户切换到 Codex 执行端。"
        )
    if not smoke:
        home = Path(os.getenv("XDG_CONFIG_HOME", Path.home() / ".config"))
        preferences = home / "labflow" / "planner.md"
        if preferences.is_file():
            planner += "\n个人偏好：\n" + preferences.read_text(encoding="utf-8")
    if headless:
        planner += "\n网页按角色实时展示你和执行端的公开回复。需要用户选择时直接在回答里列出问题和选项，不要尝试终端交互。"
    if permission == "read-only":
        planner += "\n本轮仅讨论，可读取资料与 history，不可派工、修改文件或记录决策。"
    elif permission == "ask":
        planner += "\n每次派工、补交、答疑都会在网页上请求用户授权。拒绝后停止派工并向用户说明。"
    if profile.engine == "codex":
        from .codex_planner import codex_command

        return codex_command(
            profile.command,
            project,
            planner,
            config,
            model=args.model,
            effort=args.planner_effort,
            confirm=args.confirm and not smoke,
            resume=args.resume and not smoke,
            headless=headless or smoke,
            session_id=session_id,
        )
    allowed = ["mcp__labflow__history", "mcp__labflow__checkpoint"]
    if permission == "read-only":
        allowed = ["mcp__labflow__history"]
    elif not args.confirm or smoke:
        allowed.append("mcp__labflow__delegate")
        if not smoke:
            allowed.append("mcp__labflow__review")
    tools = "Read,Glob,Grep,WebSearch,WebFetch"
    if headless:
        allowed.extend(["Read", "Glob", "Grep"])
    else:
        tools += ",AskUserQuestion,ToolSearch,TaskStop"
    cmd = [
        profile.command,
        "--append-system-prompt",
        planner,
        "--strict-mcp-config",
        "--mcp-config",
        json.dumps({"mcpServers": {"labflow": config}}, ensure_ascii=False),
        "--tools",
        "" if smoke else tools,
        "--allowedTools",
        ",".join(allowed),
    ]
    if profile.id == "claude-api":
        cmd += ["--bare"]
    if args.model:
        cmd += ["--model", args.model]
    if args.planner_effort:
        cmd += ["--effort", args.planner_effort]
    if smoke:
        cmd += [
            "-p",
            "--no-session-persistence",
            "--output-format",
            "json",
            "--permission-mode",
            "dontAsk",
            "--",
            SMOKE_TASK,
        ]
    elif headless:
        cmd += [
            "-p",
            "--output-format",
            "stream-json",
            "--include-partial-messages",
            "--verbose",
            "--permission-mode",
            "dontAsk",
            "--system-prompt-snapshot",
            "off",
        ]
        if session_id:
            cmd += ["--resume", session_id]
    elif args.resume:
        cmd += ["--system-prompt-snapshot", "off", "--resume"]
    return cmd


def launch(args, project: Path) -> int:
    cmd = planner_command(args, project)
    print(
        f"LabFlow · {project}  |  {args.planner} → {args.executor}  |  {args.transport}  |  每个任务最多 {args.rounds} 轮，共 {args.minutes} 分钟",
        flush=True,
    )
    return subprocess.call(cmd, cwd=project, env=planner_env(args))


def doctor(args) -> int:
    ok = True
    for label, profile in [
        ("Planner", planner_profile(args)),
        ("Executor", profiles(args.codex)[args.executor]),
    ]:
        print(f"{label}  {profile.label} · {profile.command} · {profile.problem or '可用'}")
        ok = ok and not profile.problem
    if "codex" in (args.planner, args.executor) or any(
        p.bundled for p in (planner_profile(args), profiles(args.codex)[args.executor])
    ):
        try:
            print("HTTPS 代理 · " + configure_proxy(os.environ.copy()))
        except ProxyError as exc:
            print("HTTPS 代理 · " + str(exc))
            ok = False
    return 0 if ok else 1


async def offline(project: Path, home: Path | None = None) -> dict:
    from mcp.client import Client
    from mcp.client.stdio import StdioServerParameters

    cfg = server_config(project, str(Path(sample.__file__).resolve()), 1, None)
    transport = StdioServerParameters(
        command=cfg["command"],
        args=cfg["args"],
        cwd=project,
        # The local synthetic worker must not depend on a live user proxy.
        env={
            "LABFLOW_HOME": str(home) if home else os.environ["LABFLOW_HOME"],
            "HOME": str(project.parent),
        },
    )
    async with Client(transport, read_timeout_seconds=75) as client:
        response = await client.call_tool(
            "delegate", {"title": "离线阈值对照", "task": sample.TASK}
        )
    message = response.content[0].text
    if response.is_error:
        raise RuntimeError(message)
    return json.loads(message)


def smoke_test(args, project: Path) -> str:
    """Only give the planner the bridge, never the answer key or direct file tools."""
    args.minutes = min(5, args.minutes)
    env = planner_env(args, headless=True)
    codex_planner = planner_profile(args).engine == "codex"
    env["CLAUDE_CODE_MCP_AUTO_BACKGROUND_MS"] = "0"
    env["ENABLE_TOOL_SEARCH"] = "false"
    cmd = planner_command(args, project, smoke=True)
    completed = subprocess.run(
        cmd,
        cwd=project,
        env=env,
        input=SMOKE_TASK if codex_planner else "",
        text=True,
        capture_output=True,
        timeout=args.minutes * 60 + 90,
        check=False,
    )
    try:
        if codex_planner:
            messages = [json.loads(line) for line in completed.stdout.splitlines() if line.strip()]
            texts = [
                e["item"]["text"]
                for e in messages
                if e.get("type") == "item.completed" and e["item"].get("type") == "agent_message"
            ]
            if not texts:
                raise ValueError
            message = {"result": texts[-1]}
        else:
            message = json.loads(completed.stdout)
        answer = message["result"].strip()
    except (ValueError, KeyError, TypeError, AttributeError):
        raise RuntimeError(
            f"Planner 未返回预期 JSON，退出码 {completed.returncode}。请检查 CLI 版本及登录。"
        ) from None
    if completed.returncode or message.get("is_error"):
        if "429" in answer:
            raise RuntimeError("Planner 返回 429。请稍后重试，或用 --planner 指定另一兼容启动器。")
        raise RuntimeError(f"Planner 调用失败：{answer[:400]}")
    return answer


def check(args, *, live: bool) -> None:
    if live and args.executor != "codex":
        raise ValueError("合成实验联调需要运行 Python，当前需选择 Codex 执行端。")
    base = Path(tempfile.mkdtemp(prefix="labflow-"))
    project = base / "experiment"
    project.mkdir()
    sample.prepare(project)
    os.environ["LABFLOW_HOME"] = str(base / "state")
    journal = Journal(project)
    print(f"合成数据与输出目录  {project}", flush=True)
    if live:
        print(f"真实联调  {args.planner} → LabFlow → {args.executor}，等待回传…", flush=True)
        answer = smoke_test(args, project)
        print(answer)
    else:
        print("离线演示  模拟 Planner 和 Codex，实际调用本地 MCP 并运行 Python 计算。")
        result = asyncio.run(offline(project))
        print(result["summary"])
        for line in result.get("evidence", []):
            print("  " + line)
    runs = journal.history()["runs"]
    if len(runs) != 1 or runs[0]["status"] != "completed":
        raise RuntimeError(f"预期完成一轮实验。实际记录：{runs}")
    run_id = runs[0]["run_id"]
    if live and run_id not in answer:
        raise RuntimeError("Planner 没有回报本轮编号，未能确认结果回传。")
    sample.verify(project)
    print(f"通过  {run_id}  验证集阈值、两档测试指标与预先独立计数一致。")
    print(f"本轮记录  {journal.root / run_id / 'run.json'}")
