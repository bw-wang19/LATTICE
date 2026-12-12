"""Exercise the local workspace over HTTP with isolated, offline planner CLIs."""

import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from labflow import web
from labflow.workflow import Journal, state_dir, write_json

ORIGIN = "http://localhost:8080"
HEADERS = {"X-LabFlow": "1"}
MESSAGE = dict(text="first private turn", planner="claude", executor="codex")

# Keep the CLI contract real: capture argv and stdin independently and use
# different UUIDs on every fresh invocation. Nothing here calls an external API.
PLANNER = r"""
import json, os, sys, time
from pathlib import Path
from uuid import uuid4

def emit(**event):
    print(json.dumps(event), flush=True)

args = sys.argv[1:]
text = sys.stdin.buffer.read().decode()
name = Path(sys.argv[0]).name
codex = name == "fake-codex"
flag = "resume" if codex else "--resume"
resume = args[args.index(flag) + 1] if flag in args else None
session = resume or str(uuid4())
if text == "wrong-session":
    session = str(uuid4())
if "--bare" in args:
    assert os.environ["ANTHROPIC_API_KEY"] == "server-secret"
    assert not os.getenv("ANTHROPIC_AUTH_TOKEN") and not os.getenv("CLAUDE_CODE_OAUTH_TOKEN")
with Path("calls.jsonl").open("a") as fp:
    trace = dict(name=name, args=args, text=text, session=session, resume=resume)
    print(json.dumps(trace), file=fp)
print("launcher banner")
print("private stderr", file=sys.stderr)
if text == "missing":
    print("No conversation found with session ID: sensitive-id", file=sys.stderr)
    sys.exit(1)
if text == "throttled":
    emit(type="result", session_id=session, is_error=True, result="429 quota exceeded sensitive-key")
    sys.exit(1)
if text == "unexpected-model":
    emit(type="system", subtype="init", session_id=session, model="claude-opus-5-5")
if text == "retrying":
    emit(type="system", subtype="init", session_id=session, model="gemini-4-hydrogen")
    emit(type="system", subtype="api_retry", error_status=429, attempt=2, error="private-error")
    time.sleep(30)
if text == "execute":
    emit(type="system", subtype="init", session_id=session, model="fake-model", effort="high")
    emit(type="assistant", message={"content":[dict(type="tool_use",name="mcp__labflow__delegate")]})
    time.sleep(30)
if codex:
    emit(type="thread.started", thread_id=session)
    emit(type="item.started", item=dict(type="mcp_tool_call",server="labflow",tool="history"))
    emit(type="item.completed", item=dict(type="agent_message",text="draft"))
else:
    emit(type="system", subtype="init", session_id=session)
    emit(type="assistant", message=dict(content=[
        dict(type="tool_use",name="mcp__labflow__history"),dict(type="text",text="draft"),
    ]))
if text == "hold":
    time.sleep(30)
if codex:
    emit(type="item.completed", item=dict(type="agent_message",text="final"))
    emit(type="turn.failed" if text == "fail" else "turn.completed")
else:
    if text == "different-result-id":
        session = str(uuid4())
    emit(type="result",session_id=session,is_error=text=="fail",result="final")
"""


@pytest.fixture
def projects(tmp_path, monkeypatch):
    home = tmp_path / "private-home"
    home.mkdir()
    env = {
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(home / "config"),
        "LABFLOW_HOME": str(home / "state"),
        "ANTHROPIC_API_KEY": "server-secret",
        "ANTHROPIC_AUTH_TOKEN": "private-token",
        "CLAUDE_CODE_OAUTH_TOKEN": "private-oauth",
    }
    for name in ("codex", "claude", "claude-gemini"):
        launcher = home / f"fake-{name}"
        launcher.write_text(f"#!{sys.executable}\n" + PLANNER)
        launcher.chmod(0o700)
        env["LABFLOW_" + name.upper().replace("-", "_")] = str(launcher)
    monkeypatch.setattr(os, "environ", env)
    paths = [tmp_path / "项目 A", tmp_path / "B"]
    for path in paths:
        path.mkdir()
    return paths


@pytest.fixture
def client(projects):
    with TestClient(web.create_workspace(projects), base_url=ORIGIN, headers=HEADERS) as api:
        yield api


def endpoint(project):
    return "/" + state_dir(project).name


def send(client, project, /, **fields):
    return client.post(endpoint(project) + "/messages", json={**MESSAGE, **fields})


def chat(client, project, key, *, preview=False):
    deadline = time.monotonic() + 5
    while True:
        reply = client.get(f"{endpoint(project)}/chats/{key}")
        assert reply.status_code == 200
        row = reply.json()
        assert "session_id" not in row
        if row["state"] != "running" or (preview and row["preview"]):
            return row
        assert time.monotonic() < deadline, row
        time.sleep(0.01)


def calls(project):
    return [json.loads(line) for line in (project / "calls.jsonl").read_text().splitlines()]


def test_standalone_static_app_does_not_require_lattice(projects, tmp_path, monkeypatch):
    import uvicorn

    # Guard the initial import as well as lazy imports during UI startup.
    subprocess.run(
        [
            sys.executable,
            "-IB",
            "-c",
            "import sys\n"
            "sys.path.insert(0, sys.argv[1])\n"
            "sys.modules['lattice'] = None\n"
            "import labflow.web",
            str(Path(web.__file__).resolve().parents[1]),
        ],
        env=os.environ,
        check=True,
        timeout=10,
    )
    monkeypatch.setitem(sys.modules, "lattice", None)
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("offline")
    launched = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: launched.update(app=app, **kw))
    web.launch_ui(projects[0], 8080, dist)
    assert launched["host"] == "127.0.0.1" and launched["port"] == 8080
    with TestClient(launched["app"], base_url=ORIGIN, headers=HEADERS) as api:
        home = api.get("/", follow_redirects=False)
        assert home.headers["location"] == "/index.html#labflow"
        assert api.get("/index.html").text == "offline"
        meta = api.get("/api/labflow/meta").json()
        assert meta["standalone"] and [p["path"] for p in meta["projects"]] == [str(projects[0])]
        assert api.get("/api/labflow" + endpoint(projects[1]) + "/workspace").status_code == 404


def test_only_local_same_origin_requests(client, projects):
    assert client.get("/meta", headers={"Origin": ORIGIN}).status_code == 200
    for headers, expected in [
        ({"Host": "external.example"}, 400),
        ({"Origin": "http://localhost:9999"}, 403),
        ({"Origin": "null"}, 403),
        ({"Sec-Fetch-Site": "cross-site"}, 403),
        ({"Sec-Fetch-Site": "same-site"}, 403),
    ]:
        response = client.post(endpoint(projects[0]) + "/messages", json=MESSAGE, headers=headers)
        assert response.status_code == expected
    del client.headers["X-LabFlow"]
    assert client.get("/meta").status_code == 403
    assert not list(projects[0].iterdir())


def test_only_server_configured_commands_paths_and_credentials(client, projects):
    meta = client.get("/meta")
    assert meta.headers["cache-control"] == "no-store"
    assert "server-secret" not in meta.text and "private-home" not in meta.text
    assert {p["id"] for p in meta.json()["profiles"]} == {
        "codex",
        "claude",
        "claude-api",
        "claude-gemini",
    }
    project = projects[0]
    for extra in [
        dict(project=str(projects[1])),
        dict(cwd="/"),
        dict(executable="custom"),
        dict(api_key="secret"),
        dict(session_id="injected"),
        dict(chat_id="../private"),
        dict(planner_model="--option"),
        dict(executor_model="bad name"),
        dict(rounds=0),
        dict(minutes=1441),
        dict(text="  "),
        dict(native="false"),
    ]:
        assert send(client, project, **extra).status_code == 422
    assert send(client, project, planner="/tmp/custom").status_code == 400
    assert send(client, project, executor="custom").status_code == 400
    assert send(client, project, planner_effort="invalid").status_code == 400
    assert send(client, project, executor_effort="--config").status_code == 400
    assert client.post("/other/messages", json=MESSAGE).status_code == 404
    del os.environ["ANTHROPIC_API_KEY"]
    for role in ("planner", "executor"):
        assert send(client, project, **{role: "claude-api"}).status_code == 400
    assert not list(project.iterdir())


@pytest.mark.skipif(os.name != "posix", reason="Requires directory symlinks")
def test_replacing_project_with_a_symlink_does_not_redirect_work(client, projects, tmp_path):
    project = projects[0]
    path = endpoint(project) + "/messages"
    other = tmp_path / "unregistered"
    other.mkdir()
    project.rename(tmp_path / "moved")
    project.symlink_to(other, target_is_directory=True)
    assert client.post(path, json=MESSAGE).status_code == 409
    assert not list(other.iterdir())


@pytest.mark.parametrize(
    ("planner", "executor", "new_executor"),
    [
        ("codex", "claude-api", "codex"),
        ("claude-api", "codex", "claude-gemini"),
        ("claude-gemini", "claude", "codex"),
    ],
)
def test_native_resume_and_independent_roles(client, projects, planner, executor, new_executor):
    project = projects[0]
    initial = dict(
        planner=planner,
        planner_model="plan-v1",
        planner_effort="high",
        executor=executor,
        executor_model="work",
        executor_effort="low",
    )
    first = send(client, project, **initial)
    assert first.status_code == 202
    key = first.json()["id"]
    row = chat(client, project, key)
    assert row["state"] == "idle" and row["messages"][-1]["text"] == "final"
    previous = calls(project)[0]
    assert previous["resume"] is None and previous["text"] == MESSAGE["text"]
    assert previous["session"] not in json.dumps(row)
    assert previous["name"] == "fake-" + ("claude" if planner == "claude-api" else planner)
    assert ("--bare" in previous["args"]) == (planner == "claude-api")
    invalid = dict(initial, planner="claude")
    assert send(client, project, chat_id=key, **invalid).status_code == 409
    assert client.get(f"{endpoint(projects[1])}/chats/{key}").status_code == 404

    # Recreate the server to force a disk lookup. Only the new user turn goes to stdin.
    with TestClient(web.create_workspace(projects), base_url=ORIGIN, headers=HEADERS) as other:
        follow = dict(
            initial,
            planner_model="plan-v2",
            planner_effort="low",
            executor=new_executor,
            executor_effort="medium",
            chat_id=key,
            text="再试一次",
            native=False,
        )
        assert send(other, project, **follow).status_code == 202
        row = chat(other, project, key)
        assert row["state"] == "idle" and row["config"]["executor"] == new_executor
        assert row["config"]["planner_effort"] == "low"
        assert row["config"]["planner_model"] == "plan-v2"
        assert row["config"]["executor_effort"] == "medium"
        assert [m["text"] for m in row["messages"]] == [
            MESSAGE["text"],
            "final",
            "再试一次",
            "final",
        ]
    previous, current = calls(project)
    assert current["resume"] == previous["session"] and current["text"] == "再试一次"
    for call, worker in [(previous, executor), (current, new_executor)]:
        args = call["args"]
        assert "server-secret" not in str(args) and MESSAGE["text"] not in str(args)
        assert args[args.index("--model") + 1] == ("plan-v2" if call["resume"] else "plan-v1")
        effort = "low" if call["resume"] else "high"
        if planner == "codex":
            assert f'model_reasoning_effort="{effort}"' in args
            setting = next(arg for arg in args if arg.startswith("mcp_servers.labflow.args="))
            bridge = json.loads(setting.split("=", 1)[1])
        else:
            assert args[args.index("--effort") + 1] == effort
            bridge = json.loads(args[args.index("--mcp-config") + 1])["mcpServers"]["labflow"][
                "args"
            ]
        assert bridge[bridge.index("-C") + 1] == str(project)
        assert bridge[bridge.index("--executor") + 1] == worker
        assert bridge[bridge.index("--executor-model") + 1] == "work"
        assert bridge[bridge.index("--executor-effort") + 1] == (
            "medium" if call["resume"] else "low"
        )
        native = worker == "codex" and call["resume"] is None
        assert bridge[bridge.index("--transport") + 1] == ("app-server" if native else "exec")
    fresh = send(client, project, planner="claude").json()["id"]
    assert fresh != key and chat(client, project, fresh)["state"] == "idle"
    assert calls(project)[-1]["resume"] is None


def test_legacy_conversation_uses_runtime_defaults(client, projects):
    project = projects[0]
    key = send(client, project).json()["id"]
    assert chat(client, project, key)["state"] == "idle"
    path = state_dir(project) / "web" / f"{key}.json"
    old = json.loads(path.read_text())
    old["config"].pop("planner_effort")
    old["config"].pop("executor_effort")
    write_json(path, old)
    assert chat(client, project, key)["config"]["planner_effort"] == ""
    assert send(client, project, chat_id=key, text="继续").status_code == 202
    assert chat(client, project, key)["state"] == "idle"
    args = calls(project)[-1]["args"]
    assert "--effort" not in args
    bridge = json.loads(args[args.index("--mcp-config") + 1])["mcpServers"]["labflow"]
    assert "--executor-effort" not in bridge["args"]


@pytest.mark.parametrize("planner", ["codex", "claude"])
def test_parallel_chats_stop_independently_in_one_project(client, projects, planner):
    project, second = projects
    key = send(client, project, planner=planner, text="hold").json()["id"]
    row = chat(client, project, key, preview=True)
    assert row["preview"] == "draft" and row["state"] == "running"
    assert send(client, project, planner=planner, chat_id=key).status_code == 409
    assert client.post(f"{endpoint(project)}/chats/other/stop").status_code == 409
    parallel = send(client, project, planner=planner, text="hold").json()["id"]
    assert parallel != key
    assert chat(client, project, parallel, preview=True)["preview"] == "draft"
    assert send(client, project, planner=planner, chat_id=parallel).status_code == 409
    history = client.get(endpoint(project) + "/workspace").json()["chats"]
    assert {c["id"]: c["state"] for c in history} == {key: "running", parallel: "running"}
    first, second_call = calls(project)
    assert first["session"] != second_call["session"]
    quick = send(client, project).json()["id"]
    assert chat(client, project, quick)["state"] == "idle"
    another = send(client, second).json()["id"]
    assert chat(client, second, another)["state"] == "idle"
    stop = f"{endpoint(project)}/chats/{key}/stop"
    stopped = client.post(stop).json()
    assert stopped["state"] == "stopped" and not stopped["preview"]
    assert stopped["messages"][-1]["role"] == "user" and stopped["messages"][-1]["error"]
    assert client.post(stop).status_code == 409
    assert chat(client, project, key)["state"] == "stopped"
    assert chat(client, project, parallel, preview=True)["state"] == "running"
    retry = send(client, project, planner=planner, chat_id=key)
    assert retry.status_code == 202
    assert chat(client, project, key)["state"] == "idle"
    assert client.post(f"{endpoint(project)}/chats/{parallel}/stop").json()["state"] == "stopped"
    assert chat(client, project, key)["state"] == "idle"


def test_shutdown_stops_all_chats_and_removes_separate_control_directories(projects):
    project = projects[0]
    with TestClient(web.create_workspace(projects), base_url=ORIGIN, headers=HEADERS) as api:
        keys = [send(api, project, text="hold").json()["id"] for _ in range(2)]
        for key in keys:
            assert chat(api, project, key, preview=True)["state"] == "running"
        controls = []
        for call in calls(project):
            args = call["args"]
            bridge = json.loads(args[args.index("--mcp-config") + 1])["mcpServers"]["labflow"]
            controls.append(Path(bridge["args"][bridge["args"].index("--control") + 1]))
        assert len(set(controls)) == 2 and all(path.is_dir() for path in controls)
    assert not any(path.exists() for path in controls)
    for key in keys:
        row = json.loads((state_dir(project) / "web" / f"{key}.json").read_text())
        assert row["state"] == "stopped" and not row["preview"]


@pytest.mark.parametrize("planner", ["codex", "claude"])
def test_failed_turn_or_wrong_resume_does_not_replace_session(client, projects, planner):
    project = projects[0]
    key = send(client, project, planner=planner).json()["id"]
    assert chat(client, project, key)["state"] == "idle"
    original = calls(project)[0]["session"]
    for text in ("fail", "wrong-session"):
        assert send(client, project, chat_id=key, planner=planner, text=text).status_code == 202
        row = chat(client, project, key)
        assert row["state"] == "error" and row["messages"][-1]["role"] == "user"
        assert "private stderr" not in str(row) and original not in str(row)
    assert send(client, project, chat_id=key, planner=planner, text="retry").status_code == 202
    assert chat(client, project, key)["state"] == "idle"
    assert calls(project)[-1]["resume"] == original


def test_initial_claude_result_must_match_init_session(client, projects):
    project = projects[0]
    key = send(client, project, text="different-result-id").json()["id"]
    failed = chat(client, project, key)
    assert failed["state"] == "error"
    assert [m["role"] for m in failed["messages"]] == ["user"]
    assert send(client, project, chat_id=key, text="retry").status_code == 202
    assert chat(client, project, key)["state"] == "idle"
    assert calls(project)[-1]["resume"] is None


def test_history_hides_internal_fields_and_marks_interrupted_chats(client, projects):
    project = projects[0]
    journal = Journal(project)
    journal.checkpoint("固定验证集")
    run_id, key = "a" * 12, "b" * 16
    folder = journal.root / run_id
    folder.mkdir()
    write_json(
        folder / "run.json",
        dict(
            run_id=run_id,
            started="now",
            title="实验",
            status="completed",
            summary="完成",
            thread_id="private-thread",
            task="private-task",
            evidence=["ok"],
        ),
    )
    write_json(
        journal.root / "web" / f"{key}.json",
        dict(
            id=key,
            title="旧对话",
            state="running",
            updated="now",
            config={},
            session_id="private-id",
        ),
    )
    history = client.get(endpoint(project) + "/workspace").json()
    assert history["runs"][0]["run_id"] == run_id
    assert history["decisions"][0]["decision"] == "固定验证集"
    assert history["chats"][0]["state"] == "error"
    run = client.get(f"{endpoint(project)}/runs/{run_id}").json()
    assert run["evidence"] == ["ok"] and "thread_id" not in run and "task" not in run
    assert "private" not in str(history) and "private-id" not in str(chat(client, project, key))
    assert client.get(f"{endpoint(projects[1])}/runs/{run_id}").status_code == 404


def test_web_stop_reaches_separate_executor_process_group(client, projects, tmp_path):
    """The planner and the worker have separate process groups on POSIX."""
    project = projects[0]
    Path(os.environ["LABFLOW_CLAUDE"]).write_text(
        f"#!{sys.executable}\n"
        + r"""
import asyncio, json, os, sys
from mcp.client import Client
from mcp.client.stdio import StdioServerParameters
cfg=json.loads(sys.argv[sys.argv.index("--mcp-config")+1])["mcpServers"]["labflow"]
async def main():
    params=StdioServerParameters(command=cfg["command"],args=cfg["args"],env={"LABFLOW_HOME":os.environ['LABFLOW_HOME']})
    async with Client(params) as mcp:
        await mcp.call_tool("delegate",{"title":"停止测试","task":"等待取消"})
asyncio.run(main())
"""
    )
    Path(os.environ["LABFLOW_CODEX"]).write_text(
        f"#!{sys.executable}\n"
        + r"""
from pathlib import Path
import time
Path("started").touch()
time.sleep(3)
Path("escaped").touch()
"""
    )
    key = send(client, project, native=False).json()["id"]
    for _ in range(160):
        if (project / "started").exists():
            break
        time.sleep(0.05)
    assert (project / "started").exists()
    # The running executor is owned by a separate MCP process. A second
    # planner may discuss the same project, but cannot overlap its writes.
    journal = Journal(project)
    with pytest.raises(ValueError, match="已有任务在执行"):
        asyncio.run(journal.delegate("并发", "占用中", command="unused", seconds=1))
    assert len(journal.history()["runs"]) == 1
    path = f"{endpoint(project)}/chats/{key}"
    running = client.get(path + "?progress=1").json()
    assert running["state"] == "running" and "messages" not in running
    assert client.post(path + "/stop").json()["state"] == "stopped"
    assert Journal(project).history()["runs"][0]["status"] == "cancelled"
    assert not (project / "escaped").exists()


def test_resume_errors_are_specific_and_redacted(client, projects):
    project = projects[0]
    key = send(client, project).json()["id"]
    assert chat(client, project, key)["state"] == "idle"
    for text, hint in [
        ("missing", "未找到"),
        ("throttled", "限流"),
        ("wrong-session", "编号不匹配"),
    ]:
        send(client, project, chat_id=key, text=text)
        row = chat(client, project, key)
        assert row["state"] == "error" and hint in row["error"]
        assert "sensitive-" not in str(row) and "private stderr" not in str(row)
    send(client, project, chat_id=key, text="retry")
    assert chat(client, project, key)["state"] == "idle"
    assert calls(project)[-1]["resume"] == calls(project)[0]["session"]


def test_progress_shows_current_role_and_duration(client, projects):
    project = projects[0]
    first = send(
        client,
        project,
        text="execute",
        planner_model="sonnet",
        planner_effort="low",
        executor_model="test-worker",
        executor_effort="high",
    ).json()
    assert first["active_role"] == "planner" and first["active_model"] == "sonnet"
    assert first["active_effort"] == "low"
    url = endpoint(project) + "/chats/" + first["id"]
    deadline = time.monotonic() + 5
    while True:
        row = client.get(url + "?progress=1").json()
        if row["active_role"] == "executor":
            break
        assert time.monotonic() < deadline
        time.sleep(0.02)
    assert row["active_model"] == "test-worker" and row["active_effort"] == "high"
    assert row["started"] == first["started"] and row["elapsed_ms"] > 0
    assert client.get(url).json()["elapsed_ms"] >= row["elapsed_ms"]
    assert client.post(url + "/stop").json()["state"] == "stopped"


def test_gemini_blocks_an_unexpected_claude_model_and_keeps_original_session(client, projects):
    project = projects[0]
    options = dict(planner="claude-gemini")
    key = send(client, project, **options).json()["id"]
    assert chat(client, project, key)["state"] == "idle"
    original = calls(project)[0]["session"]
    send(client, project, **options, chat_id=key, text="unexpected-model")
    failed = chat(client, project, key)
    assert failed["state"] == "error" and "模型" in failed["error"]
    assert failed["active_model"] != "claude-opus-5-5"
    send(
        client,
        project,
        **options,
        chat_id=key,
        planner_model="gemini-4-carbon",
        planner_effort="high",
    )
    assert chat(client, project, key)["state"] == "idle"
    assert calls(project)[-1]["resume"] == original


def test_retry_status_replaces_thinking_without_exposing_raw_error(client, projects):
    project = projects[0]
    key = send(client, project, text="retrying", planner="claude-gemini").json()["id"]
    url = endpoint(project) + "/chats/" + key
    deadline = time.monotonic() + 5
    while True:
        row = client.get(url + "?progress=1").json()
        if "重试" in row["stage"]:
            break
        assert time.monotonic() < deadline
        time.sleep(0.02)
    assert "HTTP 429" in row["stage"] and "第 2 次重试" in row["stage"]
    assert row["active_model"] == "gemini-4-hydrogen"
    assert "private-error" not in str(row)
    assert client.post(url + "/stop").json()["state"] == "stopped"


def wait_for(client, path, predicate):
    deadline = time.monotonic() + 6
    while True:
        state = client.get(path).json()
        if predicate(state):
            return state
        assert state["state"] == "running" and time.monotonic() < deadline, state
        time.sleep(0.01)


def test_live_events_only_include_public_deltas_and_preserve_order(client, projects, monkeypatch):
    project = projects[0]

    async def runtime(args, root, text, session, progress):
        progress("delta", "先")
        await asyncio.sleep(0.11)
        progress("delta", "分析")
        await asyncio.sleep(0.11)
        progress("text", "先分析")
        progress("tool", "delegate")
        progress("worker", "现场结果")
        await asyncio.sleep(0.11)
        progress("worker", "是 3")
        await asyncio.sleep(0.11)
        progress("ready", "")
        progress("delta", "核对完成")
        return "private-native-id", "核对完成"

    monkeypatch.setattr(web, "run_turn", runtime)
    assert client.get("/meta").json()["streaming"]
    start = send(client, project).json()
    path = f"{endpoint(project)}/chats/{start['id']}"
    response = client.get(path + "/events", params={"started": start["started"]})
    assert response.headers["content-type"].startswith("application/x-ndjson")
    assert "private-native-id" not in response.text and "first private turn" not in response.text
    patches = [json.loads(line) for line in response.iter_lines()]
    assert patches[0]["state"] == "running" and patches[-1]["state"] == "idle"
    appends = [p["append"] for p in patches if "append" in p]
    assert dict(role="assistant", text="分析") in appends
    assert dict(role="executor", text="是 3") in appends
    history = client.get(path).json()["messages"]
    assert [m["text"] for m in history] == [MESSAGE["text"], "先分析", "现场结果是 3", "核对完成"]
    assert history[1]["intermediate"] and history[2]["intermediate"]
    assert not history[3].get("intermediate")


def test_approval_bound_to_chat_turn_and_one_decision(client, projects, monkeypatch):
    project = projects[0]

    async def runtime(args, root, text, session, progress):
        for label in ("派工", "补交"):
            future = progress("approval", dict(title=label, task=text))
            if not await future:
                return "native", "用户拒绝"
        return "native", "任务完成"

    monkeypatch.setattr(web, "run_turn", runtime)
    paths = [
        f"{endpoint(project)}/chats/{send(client, project, permission='ask').json()['id']}"
        for _ in range(2)
    ]
    path, other = paths
    row = wait_for(client, path, lambda r: r["approval"])
    assert client.get(endpoint(project) + "/workspace").json()["chats"][0]["pending_approval"]
    url = path + "/approval"
    allow = dict(id=row["approval"]["id"], allow=True)
    assert client.post(url, json={**allow, "allow": "false"}).status_code == 422
    assert client.post(other + "/approval", json=allow).status_code == 409
    assert client.post(url, json=allow).status_code == 200
    next_row = wait_for(client, path, lambda r: r["approval"])
    assert next_row["approval"]["title"] == "补交"
    assert client.post(url, json=allow).status_code == 409
    assert (
        client.post(url, json=dict(id=next_row["approval"]["id"], allow=False)).status_code == 200
    )
    assert chat(client, project, row["id"])["messages"][-1]["text"] == "用户拒绝"
    assert client.post(other + "/stop").json()["approval"] is None
    assert not any(
        c["pending_approval"] for c in client.get(endpoint(project) + "/workspace").json()["chats"]
    )


def test_discussion_does_not_require_worker_and_permissions_are_strict(client, projects):
    project = projects[0]
    del os.environ["ANTHROPIC_API_KEY"]
    assert send(client, project, permission="ignore").status_code == 422
    first = send(client, project, permission="read-only", executor="claude-api").json()
    assert chat(client, project, first["id"])["state"] == "idle"
    args = calls(project)[0]["args"]
    tools = args[args.index("--allowedTools") + 1].split(",")
    assert {t for t in tools if t.startswith("mcp__")} == {"mcp__labflow__history"}
    assert "--include-partial-messages" in args
    assert (
        send(
            client, project, chat_id=first["id"], permission="ask", executor="claude-api"
        ).status_code
        == 400
    )


def test_steering_ack_and_fallback_are_mutually_exclusive(client, projects, monkeypatch):
    project = projects[0]
    prompts = []

    async def runtime(args, root, text, session, progress):
        prompts.append((text, session))
        if not session:
            progress("delta", "分析中")
            key, _ = await args.guidance.wait()
            args.guidance.accepted(key)
            await args.guidance.wait()
            progress("text", "已调整")
            return "native", "已调整"
        return "native", "已续发"

    monkeypatch.setattr(web, "run_turn", runtime)
    start = send(client, project).json()
    path = f"{endpoint(project)}/chats/{start['id']}"
    url = path + "/guidance"

    def guide(text, started=start["started"]):
        return client.post(url, json=dict(started=started, text=text)).status_code

    assert guide("不该串到新对话", "stale") == 409
    assert guide(" ") == 422
    assert guide("中途修改") == 200
    live = wait_for(client, path, lambda r: len(r["output"]) > 1)
    assert live["output"][-1]["role"] == "user" and not live["guidance"]
    assert guide("排队") == 200
    history = chat(client, project, start["id"])["messages"]
    assert prompts == [(MESSAGE["text"], None), ("排队", "native")]
    assert [m["text"] for m in history] == [
        MESSAGE["text"],
        "分析中",
        "中途修改",
        "已调整",
        "排队",
        "已续发",
    ]
    assert history[2]["guidance"]
    assert guide("已经结束") == 409


def test_turn_usage_replaces_stream_snapshots_and_accumulates_distinct_calls(
    client, projects, monkeypatch
):
    async def runtime(args, project, text, session, progress):
        if not session:
            progress("model", "alpha")
            progress("usage", dict(model="alpha", tokens=8))
            progress("usage", dict(model="alpha", tokens=20, input=15, output=5))
            progress("worker_usage", dict(model="gamma", run_id="a"))
            for _ in range(2):
                progress("worker_usage", dict(model="gamma", run_id="a", tokens=30))
            progress("worker_usage", dict(model="gamma", run_id="b", tokens=4))
        else:
            progress("usage", dict(model="beta", tokens=40))
        return "test", "done"

    monkeypatch.setattr(web, "run_turn", runtime)
    project = projects[0]
    key = send(client, project).json()["id"]
    first = chat(client, project, key)
    question = first["messages"][0]
    assert question["started"] == first["started"]
    assert question["started"].endswith("+00:00")
    assert (
        question["usage"]
        == first["totals"]
        == {
            "planner": [dict(model="alpha", tokens=20, input=15, output=5)],
            "executor": [dict(model="gamma", tokens=34)],
        }
    )
    assert send(client, project, chat_id=key, text="next").is_success
    second = chat(client, project, key)
    assert second["messages"][0] == question
    assert second["messages"][2]["usage"] == {
        "planner": [dict(model="beta", tokens=40)],
        "executor": [],
    }
    assert second["totals"]["planner"] == [
        dict(model="alpha", tokens=20, input=15, output=5),
        dict(model="beta", tokens=40),
    ]
    assert second["totals"]["executor"] == first["totals"]["executor"]
    listing = client.get(endpoint(project) + "/workspace").json()
    assert listing["chats"][0]["totals"] == second["totals"]
    other = send(client, project).json()["id"]
    assert chat(client, project, other)["totals"] == first["totals"]


def test_old_turns_have_no_invented_usage_or_times():
    from labflow.chat_usage import TurnUsage, restore_usage

    row = dict(messages=[dict(role="user"), dict(role="user")], started="latest")
    restore_usage(row)
    assert "started" not in row["messages"][0]
    assert row["messages"][1]["started"] == "latest"
    usage = TurnUsage(row, {"planner": "a", "executor": "b"})
    usage.update("usage", dict(tokens=12))
    usage.update("worker_usage", dict(run_id="first", tokens=34))
    usage.update("worker_usage", dict(run_id="retry", tokens=None))
    assert row["usage"]["executor"] == [dict(model="b", tokens=34, partial=True)]
    for role in ("planner", "executor"):
        assert row["totals"][role][0]["partial"] is True
        assert row["totals"][role][0]["tokens"] is None
