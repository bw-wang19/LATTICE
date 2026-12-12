"""Exercise the actual child environment for both Codex transports, entirely offline."""

import asyncio
import os
import socket
from unittest.mock import patch

import pytest

from labflow.appserver import run_appserver
from labflow.codex import run_codex

# Return selected synthetic values through the normal report protocol. Never dump
# the child's environment or send a request to an upstream service.
CHILD = r"""
import json, os, sys
from pathlib import Path

assert not any(k.startswith(("ANTHROPIC_", "GEMINI_")) for k in os.environ)
assert not {"GOOGLE_API_KEY", "LABFLOW_GEMINI_UPSTREAM_KEY", "LITELLM_MASTER_KEY"} & os.environ.keys()
assert not any("proxy.example" in arg for arg in sys.argv)
report = json.dumps({k:v for k,v in os.environ.items() if k.lower().endswith("_proxy")})
thread = "b9e40fa3-7359-43ba-8a92-395b85141eb1"

def send(**data):
    print(json.dumps(data), flush=True)

if sys.argv[1:] == ["app-server", "--stdio"]:
    for line in sys.stdin:
        req = json.loads(line)
        if req["method"] == "initialize":
            send(id=req["id"], result={})
        elif req["method"] == "thread/start":
            send(id=req["id"], result={"thread":{"id":thread}, "sandbox":{"type":"workspaceWrite"}})
        elif req["method"] == "turn/start":
            turn = {"id":"active", "status":"completed"}
            send(id=req["id"], result={"turn": turn})
            item = {"type":"agentMessage", "text": report}
            send(method="item/completed", params={"threadId":thread, "turnId":turn["id"], "item":item})
            send(method="turn/completed", params={"threadId":thread, "turn":turn})
            break
else:
    assert "exec" in sys.argv
    send(type="thread.started", thread_id=thread)
    Path(sys.argv[sys.argv.index("-o")+1]).write_text(report)
    send(type="turn.completed")
"""


@pytest.mark.parametrize("transport", ["app-server", "exec"])
@pytest.mark.parametrize("source", ["port-file", "explicit", "direct"])
def test_codex_child_proxy(tmp_path, transport, source):
    cli = tmp_path / "codex.py"
    cli.write_text(CHILD)
    folder = tmp_path / "run"
    folder.mkdir()
    opts = dict(
        executable=str(cli),
        project=tmp_path,
        folder=folder,
        prompt="offline",
        schema={"type": "object"},
        timeout=5,
    )
    env = dict(
        HOME=str(tmp_path),
        ANTHROPIC_AUTH_TOKEN="fixture",
        GEMINI_API_KEY="fixture",
        GOOGLE_API_KEY="fixture",
        LABFLOW_GEMINI_UPSTREAM_KEY="fixture",
        LITELLM_MASTER_KEY="fixture",
    )
    port_file = tmp_path / ".config/claude-gemini/proxy-port"
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        if source != "direct":
            port_file.parent.mkdir(parents=True)
            port_file.write_text(f"{port}\n")
        if source == "explicit":
            env["NO_PROXY"] = "research.example"
            env["HTTPS_PROXY"] = "http://proxy.example:8080"
        with patch.dict(os.environ, env, clear=True):
            if transport == "app-server":
                result = asyncio.run(run_appserver(**opts, on_question=None))
            else:
                result = asyncio.run(run_codex(**opts))
            assert dict(os.environ) == env

    child = result["report"]
    if source == "direct":
        assert not {k for k in child if k.lower() in {"https_proxy", "http_proxy", "all_proxy"}}
    elif source == "explicit":
        assert child["HTTPS_PROXY"] == env["HTTPS_PROXY"]
        assert child.get("https_proxy", child["HTTPS_PROXY"]) == env["HTTPS_PROXY"]
        assert "research.example" in child["NO_PROXY"].split(",")
    else:
        assert child["HTTPS_PROXY"] == child["https_proxy"] == f"http://127.0.0.1:{port}"
        for key in ("NO_PROXY", "no_proxy"):
            assert {"127.0.0.1", "localhost", "::1"} <= set(child[key].split(","))
