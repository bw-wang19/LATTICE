"""No provider account required, including for the optional real LiteLLM conversion."""

import http.client
import json
import os
import socket
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from labflow import gemini


def _fixture_key(home):
    path = home / ".config/claude-gemini/gemini-api-key"
    path.parent.mkdir(parents=True)
    path.write_text("synthetic-fixture-only\n", encoding="utf-8")
    path.chmod(0o600)
    return path


@pytest.fixture
def configured(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(gemini.shutil, "which", lambda name: name)
    for key in ("LABFLOW_CLAUDE", "HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.delenv(key, raising=False)
    return _fixture_key(tmp_path)


def test_problem_checks_without_reading_secret(configured, monkeypatch):
    assert not gemini.problem()
    configured.chmod(0o644)
    assert "chmod 600" in gemini.problem()
    configured.unlink()
    assert "gemini-api-key" in gemini.problem()
    assert str(configured.parent) not in gemini.problem()
    monkeypatch.setattr(gemini.shutil, "which", lambda name: None if name == "uv" else name)
    assert "uv" in gemini.problem()


def test_loopback_proxy_fallback(configured, monkeypatch):
    setting = configured.with_name("proxy-port")
    setting.write_text("0")
    with pytest.raises(ValueError, match="proxy-port"):
        gemini._proxy_env()
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        port = s.getsockname()[1]
        setting.write_text(str(port))
        assert gemini._proxy_env()["HTTPS_PROXY"] == f"http://127.0.0.1:{port}"
        assert "HTTPS_PROXY" not in os.environ
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:1")
    assert gemini._proxy_env()["HTTPS_PROXY"] == os.environ["HTTPS_PROXY"]


def test_options_preserve_custom_model_and_prompt():
    args = ["--model=gemini-custom-1.2", "--effort", "high", "--", "--model", "ignored"]
    model, effort, models = gemini._options(args)
    assert model == "gemini-custom-1.2" and effort == "high" and model in models
    assert gemini._options([])[0] == "gemini-4-hydrogen"
    for name in ("--settings", "--setting-sources", "--fallback-model"):
        with pytest.raises(ValueError):
            gemini._options([name, "override"])
    assert gemini._options(["--", "--settings", "prompt"])[0] == "gemini-4-hydrogen"
    _, _, models = gemini._options(["--model", "gemini-4-neon", "--effort=xhigh"])
    assert "gemini-4-carbon" not in models
    with pytest.raises(ValueError):
        gemini._options(["--model", "gemini-4-carbon", "--effort=xhigh"])
    with pytest.raises(ValueError):
        gemini._options(["--model", "gemini-x/../../example"])


def test_private_launcher_forwards_args_and_tears_down(configured, monkeypatch):
    calls, stopped = [], []
    monkeypatch.setenv("GEMINI_API_KEY", configured.read_text().strip())
    monkeypatch.setenv("GOOGLE_API_KEY", configured.read_text().strip())
    monkeypatch.setenv("ANTHROPIC_API_KEY", "unrelated-provider")
    monkeypatch.setenv("CLAUDE_CODE_USE_VERTEX", "1")

    class FakeProcess:
        def __init__(self, cmd, **kw):
            self.cmd, self.kw = cmd, kw
            calls.append(self)
            if cmd[0] == "uv":
                self.config = Path(cmd[-3])
                assert self.config.stat().st_mode & 0o777 == 0o600
                assert self.config.parent.stat().st_mode & 0o077 == 0
                self.text = self.config.read_text()
            else:
                self.settings = Path(cmd[cmd.index("--settings") + 1])
                assert self.settings.stat().st_mode & 0o777 == 0o600
                self.route = json.loads(self.settings.read_text())["env"]
            assert "synthetic-fixture-only" not in repr((cmd, kw["env"]))

        def wait(self):
            return 17

        def poll(self):
            return 17

    monkeypatch.setattr(gemini.subprocess, "Popen", FakeProcess)
    monkeypatch.setattr(gemini, "_wait_for_proxy", lambda *_: None)
    monkeypatch.setattr(gemini, "_stop", lambda proc, group: stopped.append((proc, group)))
    args = ["--model", "gemini-4-carbon", "--effort", "high", "-p", "--", "prompt"]
    assert gemini.launch(args) == 17
    proxy, claude = calls
    assert proxy.cmd[-1] == "high" and gemini.PROXY_PACKAGE in proxy.cmd
    assert proxy.kw["start_new_session"]
    assert proxy.kw["stderr"] == proxy.kw["stdout"] == subprocess.DEVNULL
    assert not proxy.config.exists() and "synthetic-fixture-only" not in proxy.text
    assert stopped == [(proxy, True)]
    assert claude.cmd[-len(args) :] == args
    env = claude.kw["env"]
    assert not claude.settings.exists()
    assert claude.cmd[claude.cmd.index("--setting-sources") + 1] == ""
    for key in ("ANTHROPIC_BASE_URL", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_MODEL"):
        assert claude.route[key] == env[key]
    assert env["ANTHROPIC_MODEL"] == "gemini-4-carbon"
    assert env["ANTHROPIC_BASE_URL"].startswith("http://127.0.0.1:")
    assert env["ANTHROPIC_AUTH_TOKEN"] == proxy.kw["env"]["LITELLM_MASTER_KEY"]
    assert env["ANTHROPIC_AUTH_TOKEN"] not in repr((claude.cmd, proxy.cmd, proxy.text))
    assert not env["ANTHROPIC_API_KEY"] and "CLAUDE_CODE_USE_VERTEX" not in env
    assert "127.0.0.1" in env["NO_PROXY"]


def test_effort_preserves_structured_output_and_default():
    body = {"messages": [], "output_config": {"format": {"type": "json_schema"}}}
    gemini._pin_effort(body, "")
    assert "thinking" not in body and "effort" not in body["output_config"]
    gemini._pin_effort(body, "xhigh")
    assert body["thinking"] == {"type": "adaptive"}
    assert body["output_config"] == {"effort": "xhigh", "format": {"type": "json_schema"}}


@pytest.mark.skipif(os.getenv("LABFLOW_TEST_LITELLM") != "1", reason="Opt in with cached LiteLLM")
@pytest.mark.parametrize(
    "model,effort",
    [
        ("gemini-4-hydrogen", "low"),
        ("gemini-4-carbon", "medium"),
        ("gemini-4-neon", "high"),
        ("gemini-4-hydrogen", "xhigh"),
    ],
)
def test_offline_messages_to_gemini(tmp_path, monkeypatch, model, effort):
    """Real /v1/messages → local fake Google API. uv --offline never downloads."""
    _fixture_key(tmp_path)
    received = []

    class GeminiStub(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            received.append((self.path.split("?")[0], body["generationConfig"]))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(
                json.dumps(
                    {
                        "candidates": [
                            {
                                "content": {"role": "model", "parts": [{"text": "ok"}]},
                                "finishReason": "STOP",
                            }
                        ],
                        "usageMetadata": {
                            "promptTokenCount": 2,
                            "candidatesTokenCount": 1,
                            "totalTokenCount": 3,
                        },
                    }
                ).encode()
            )

    host = "127.0.0.1"
    with socket.socket() as listener:
        listener.bind((host, 0))
        port = listener.getsockname()[1]
    with ThreadingHTTPServer((host, 0), GeminiStub) as upstream:
        monkeypatch.setattr(gemini, "API_BASE", f"http://{host}:{upstream.server_port}/v1beta")
        config = tmp_path / "proxy.yaml"
        config.write_text(json.dumps(gemini._proxy_config({model: model})))
        for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"):
            for alias in (key, key.lower()):
                monkeypatch.setenv(alias, host if key == "NO_PROXY" else f"http://{host}:1")
        env = gemini._proxy_env()
        env["LITELLM_MASTER_KEY"] = "sk-synthetic-fixture-only"
        # uv resolves from its real local cache. Redirect HOME before the launcher
        # imports any module, so the test cannot open a developer's actual key.
        bootstrap = (
            "import os,runpy,sys; os.environ['HOME']=os.getcwd(); "
            "del sys.argv[0]; runpy.run_path(sys.argv[0],run_name='__main__')"
        )
        cmd = [
            "uv",
            "run",
            "--offline",
            "--no-project",
            "--with",
            gemini.PROXY_PACKAGE,
            "python",
            "-I",
            "-c",
            bootstrap,
            gemini.__file__,
            "_proxy",
            str(config),
            str(port),
            effort,
        ]
        worker = subprocess.Popen(
            cmd,
            cwd=tmp_path,
            env=env,
            start_new_session=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        threading.Thread(target=upstream.serve_forever, daemon=True).start()
        try:
            gemini._wait_for_proxy(worker, port)
            for extra in (
                {},
                {"thinking": {"type": "adaptive"}},
                {"thinking": {"type": "enabled", "budget_tokens": 2048}},
            ):
                received.clear()
                body = {
                    "model": model,
                    "messages": [{"role": "user", "content": "ping"}],
                    "max_tokens": 4096,
                    **extra,
                }
                client = http.client.HTTPConnection(host, port, timeout=10)
                try:
                    client.request(
                        "POST",
                        "/v1/messages",
                        json.dumps(body),
                        {
                            "x-api-key": env["LITELLM_MASTER_KEY"],
                            "content-type": "application/json",
                            "anthropic-version": "2023-06-01",
                        },
                    )
                    response = client.getresponse()
                    assert response.status == 200
                    assert json.load(response)["content"][0]["text"] == "ok"
                finally:
                    client.close()
                [(path, generation)] = received
                assert f"/models/{model}:" in path
                assert generation["thinkingConfig"]["thinkingLevel"] == effort
        finally:
            gemini._stop(worker, group=True)
            upstream.shutdown()
