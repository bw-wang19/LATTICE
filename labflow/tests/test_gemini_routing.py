"""Opt-in Claude Code routing test. Both possible endpoints are local stubs."""

import asyncio
import json
import os
import sys
import threading
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import pytest

from labflow.live import Guidance
from labflow.runtimes import Options
from labflow.web_turn import run_turn

HOST = "127.0.0.1"


class Messages(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        self.send_response(200)
        self.end_headers()

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        model = body["model"]
        token = os.getenv("LITELLM_MASTER_KEY")
        authorized = bool(token) and self.headers.get("Authorization") == f"Bearer {token}"
        resumed = "answer-gemini-4-hydrogen" in json.dumps(body["messages"])
        with self.server.record.open("a", encoding="utf-8") as stream:
            print(json.dumps([model, authorized, resumed]), file=stream)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()

        def emit(kind, **payload):
            data = json.dumps(dict(type=kind, **payload))
            self.wfile.write(f"event: {kind}\ndata: {data}\n\n".encode())

        message = dict(
            id=f"msg_{model}",
            type="message",
            role="assistant",
            model=model,
            content=[],
            stop_reason=None,
            stop_sequence=None,
            usage=dict(input_tokens=5, output_tokens=1),
        )
        emit("message_start", message=message)
        emit("content_block_start", index=0, content_block=dict(type="text", text=""))
        emit("content_block_delta", index=0, delta=dict(type="text_delta", text="answer-"))
        self.wfile.flush()
        if "synthetic question" in json.dumps(body["messages"]) and not resumed:
            import time

            time.sleep(0.4)
        emit("content_block_delta", index=0, delta=dict(type="text_delta", text=model))
        emit("content_block_stop", index=0)
        emit("message_delta", delta=dict(stop_reason="end_turn"), usage=dict(output_tokens=3))
        emit("message_stop")


def _gateway():
    # Substitute only uv/LiteLLM. The launcher chooses the port and token as usual.
    with ThreadingHTTPServer((HOST, int(sys.argv[-2])), Messages) as server:
        server.record = Path.home() / "gateway.jsonl"
        server.serve_forever()


@pytest.mark.skipif(
    os.getenv("LABFLOW_TEST_CLAUDE_ROUTING") != "1", reason="Opt in with a local Claude Code CLI"
)
def test_gemini_ignores_other_provider_on_start_and_resume(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    key = tmp_path / ".config/claude-gemini/gemini-api-key"
    key.parent.mkdir(parents=True)
    key.write_text("synthetic-fixture-only")
    key.chmod(0o600)
    uv = tmp_path / "uv"
    uv.write_text(
        f"#!{sys.executable}\nimport runpy\nrunpy.run_path({str(Path(__file__).resolve())!r})['_gateway']()\n"
    )
    uv.chmod(0o700)
    env = {
        "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
        "HOME": str(tmp_path),
        "UV_OFFLINE": "1",
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "HTTP_PROXY": f"http://{HOST}:1",
        "HTTPS_PROXY": f"http://{HOST}:1",
        "NO_PROXY": f"{HOST},localhost",
    }
    options = Options("claude-gemini", "codex", minutes=1, rounds=2, transport="app-server")

    async def turn(args, previous, model):
        events = []
        row = {"guidance": [], "output": []}
        guidance = Guidance(row)

        def progress(kind, value):
            if kind == "delta" and not previous and not any(k == "delta" for k, v in events):
                guidance.add("synthetic follow-up")
            events.append((kind, value))

        call = run_turn(
            replace(args, guidance=guidance), project, "synthetic question", previous, progress
        )
        session, answer = await asyncio.wait_for(call, timeout=30)
        assert session and (not previous or session == previous)
        assert [v for k, v in events if k == "model"][0] == model
        assert answer == f"answer-{model}"
        assert [v for k, v in events if k == "usage"] == [
            dict(model=model, input=5 * i, output=3 * i, tokens=8 * i)
            for i in range(1, 2 if previous else 3)
        ]
        assert "".join(v for k, v in events if k == "delta") == answer * (1 if previous else 2)
        if not previous:
            assert not row["guidance"] and [item["text"] for item in row["output"]] == [
                "synthetic follow-up"
            ]
        return session

    with patch.dict(os.environ, env, clear=True), ThreadingHTTPServer((HOST, 0), Messages) as other:
        other.record = tmp_path / "other.jsonl"
        settings = tmp_path / ".claude/settings.json"
        settings.parent.mkdir()
        overrides = {
            "ANTHROPIC_BASE_URL": f"http://{HOST}:{other.server_port}",
            "ANTHROPIC_AUTH_TOKEN": "synthetic-other-provider",
            "ANTHROPIC_MODEL": "claude-opus-5-5",
            **{
                f"ANTHROPIC_DEFAULT_{role}_MODEL": "claude-opus-5-5"
                for role in ("OPUS", "SONNET", "HAIKU")
            },
        }
        settings.write_text(json.dumps({"env": overrides}))
        threading.Thread(target=other.serve_forever, daemon=True).start()
        try:
            session = asyncio.run(turn(options, None, "gemini-4-hydrogen"))
            carbon = "gemini-4-carbon"
            asyncio.run(turn(replace(options, model=carbon), session, carbon))
        finally:
            other.shutdown()
        assert not other.record.exists()
        requests = (tmp_path / "gateway.jsonl").read_text().splitlines()
        assert [json.loads(line) for line in requests] == [
            ["gemini-4-hydrogen", True, False],
            ["gemini-4-hydrogen", True, True],
            ["gemini-4-carbon", True, True],
        ]
