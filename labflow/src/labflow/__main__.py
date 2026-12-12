import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from .bridge import serve
from .catalog import validate_effort
from .cli import check, doctor, launch
from .runtimes import default_planner, profiles, restore_executor_env
from .workflow import Journal


def parse(argv=None):
    parser = argparse.ArgumentParser(
        prog="labflow",
        description="科研协作 · 在当前目录打开规划端讨论，可独立选择规划与执行端。",
    )
    parser.add_argument(
        "action",
        nargs="?",
        default="chat",
        choices=["chat", "ui", "demo", "smoke", "history", "journal", "doctor", "_serve"],
        metavar="chat|ui|demo|smoke|history|journal|doctor",
        help="讨论 / 独立网页 / 离线示例 / 真实联调 / 最近记录 / 导出 Markdown / 检查可执行文件",
    )
    parser.add_argument("run_id", nargs="?", help="history 可接本轮编号")
    parser.add_argument("-C", "--project", type=Path, default=Path.cwd(), help="课题目录")
    parser.add_argument(
        "--planner",
        default=default_planner(),
        help="规划端，支持 codex、claude、claude-api、claude-gemini 或 Claude 兼容启动器",
    )
    parser.add_argument(
        "--executor",
        choices=list(profiles()),
        default=os.getenv("LABFLOW_EXECUTOR", "codex"),
        help="执行端，默认 codex",
    )
    parser.add_argument(
        "--codex", default=os.getenv("LABFLOW_CODEX", "codex"), help="Codex CLI 路径"
    )
    parser.add_argument(
        "--model",
        "--planner-model",
        default=os.getenv("LABFLOW_PLANNER_MODEL"),
        help="Planner 模型",
    )
    parser.add_argument(
        "--executor-model",
        "--codex-model",
        dest="executor_model",
        help="执行端模型",
    )
    parser.add_argument("--planner-effort", help="规划端推理强度，留空沿用运行时设置")
    parser.add_argument("--executor-effort", help="执行端推理强度，留空沿用运行时设置")
    parser.add_argument(
        "--minutes",
        type=int,
        default=os.getenv("LABFLOW_MINUTES", "60"),
        help="单个任务多轮合计的分钟数上限，默认 60",
    )
    parser.add_argument(
        "--rounds",
        type=int,
        default=os.getenv("LABFLOW_ROUNDS", "3"),
        help="含首轮、答疑和补交的沟通轮数上限，默认 3",
    )
    parser.add_argument(
        "--transport",
        choices=["exec", "app-server"],
        default=None,
        help="exec 通过报告答疑，app-server 支持执行中的原生选项提问",
    )
    parser.add_argument(
        "--confirm", action="store_true", help="派工工具使用 Claude Code 默认确认规则"
    )
    parser.add_argument("--resume", action="store_true", help="从规划端的会话列表恢复讨论")
    parser.add_argument("--worker-command", help=argparse.SUPPRESS)
    parser.add_argument(
        "--web-permission",
        choices=("auto", "ask", "read-only"),
        default="auto",
        help=argparse.SUPPRESS,
    )
    parser.add_argument("--control", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--single", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--port", type=int, default=8077, help="ui 的本地端口")
    parser.add_argument("--frontend", type=Path, help="ui 的前端构建目录")
    args = parser.parse_args(argv)
    if args.executor not in profiles():
        parser.error("未知执行端。")
    # The MCP child receives the resolved role options from its launcher. In
    # particular, an empty web selection must not inherit CLI-only defaults.
    if args.action in {"chat", "smoke", "doctor"}:
        if args.executor_model is None:
            args.executor_model = os.getenv("LABFLOW_EXECUTOR_MODEL")
            if args.executor == "codex":
                args.executor_model = args.executor_model or os.getenv("LABFLOW_CODEX_MODEL")
        if args.planner_effort is None:
            args.planner_effort = os.getenv("LABFLOW_PLANNER_EFFORT")
        if args.executor_effort is None:
            args.executor_effort = os.getenv("LABFLOW_EXECUTOR_EFFORT")
    try:
        if args.planner_effort and args.action != "_serve":
            planner = args.planner if args.planner in profiles() else "claude"
            validate_effort(planner, args.model, args.planner_effort)
        if args.executor_effort:
            validate_effort(args.executor, args.executor_model, args.executor_effort)
    except ValueError as exc:
        parser.error(str(exc))
    args.transport = args.transport or (
        os.getenv("LABFLOW_TRANSPORT", "exec") if args.executor == "codex" else "exec"
    )
    if args.transport not in ("app-server", "exec") or (
        args.transport == "app-server" and args.executor != "codex"
    ):
        parser.error("app-server 原生问答仅适用于 Codex 执行端。")
    if args.run_id and args.action != "history":
        parser.error("只有 history 接受 run_id。")
    if args.rounds < 1:
        parser.error("轮数必须是正整数。")
    if not args.project.is_dir() or args.minutes < 1:
        parser.error("需要已有目录和正整数分钟。")
    for key in ("planner", "codex"):
        exe = getattr(args, key)
        if not exe:
            parser.error(f"--{key} 需要一个可执行文件。")
        if os.path.dirname(exe):
            setattr(args, key, str(Path(exe).expanduser().resolve()))
    args.project = args.project.resolve()
    return args


def main():
    args = parse()
    try:
        if args.action == "doctor":
            return doctor(args)
        if args.action in ("smoke", "demo"):
            check(args, live=args.action == "smoke")
        elif args.action == "ui":
            from .web import launch_ui

            launch_ui(args.project, args.port, args.frontend)
        elif args.action == "chat":
            return launch(args, args.project)
        elif args.action == "history":
            print(
                json.dumps(Journal(args.project).history(args.run_id), indent=2, ensure_ascii=False)
            )
        elif args.action == "journal":
            print(Journal(args.project).markdown())
        elif args.action == "_serve":
            restore_executor_env()
            serve(
                Journal(args.project),
                args.worker_command or profiles(args.codex)[args.executor].command,
                args.minutes,
                args.executor_model,
                args.single,
                args.rounds,
                args.transport,
                executor=args.executor,
                control=args.control,
                permission=args.web_permission,
                effort=args.executor_effort,
            )
    except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
        if isinstance(exc, subprocess.TimeoutExpired):
            exc = "联调超时，请检查 CLI 登录和连接。"
        print(f"LabFlow · {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
