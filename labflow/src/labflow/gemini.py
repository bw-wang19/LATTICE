"""A short-lived, loopback-only Claude Code → LiteLLM → Gemini launcher."""

from __future__ import annotations

import argparse
import http.client
import json
import os
import re
import secrets
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

PROXY_PACKAGE = "litellm[proxy]==1.113.0"
API_BASE = "https://generativelanguage.googleapis.com/v1beta"
_KEY_ENV = "LABFLOW_GEMINI_UPSTREAM_KEY"
_HOST = "127.0.0.1"


def _key_file() -> Path:
    path = Path.home() / ".config" / "claude-gemini" / "gemini-api-key"
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or not info.st_size or not os.access(path, os.R_OK):
            raise ValueError
    except (OSError, ValueError):
        raise ValueError("请配置 ~/.config/claude-gemini/gemini-api-key。") from None
    if info.st_mode & 0o077:
        raise ValueError("请对 gemini-api-key 执行 chmod 600。")
    return path


def problem() -> str:
    """Safe to call when listing runtimes, without loading the Google credential."""
    for exe in ("uv", os.getenv("LABFLOW_CLAUDE", "claude")):
        if not shutil.which(exe):
            return "请安装 uv 和 Claude Code。"
    try:
        _key_file()
    except ValueError as exc:
        return str(exc)
    return ""


def _proxy_env() -> dict[str, str]:
    # Keep provider secrets and Claude-specific configuration out of the uv process.
    env = {
        k: v
        for k, v in os.environ.items()
        if k.startswith(("UV_", "LC_", "XDG_"))
        or k.lower().endswith("_proxy")
        or k
        in {
            "PATH",
            "HOME",
            "USER",
            "LANG",
            "TMPDIR",
            "SSL_CERT_FILE",
            "SSL_CERT_DIR",
            "REQUESTS_CA_BUNDLE",
            "SYSTEMROOT",
            "LOCALAPPDATA",
            "USERPROFILE",
        }
    }
    env.update(LITELLM_TELEMETRY="false", LITELLM_LOCAL_MODEL_COST_MAP="True")
    if not any(env.get(k) for k in ("https_proxy", "HTTPS_PROXY", "all_proxy", "ALL_PROXY")):
        path = _key_file().with_name("proxy-port")
        if path.is_file():
            try:
                port = int(path.read_text(encoding="ascii").strip())
                if not 1 <= port <= 65535:
                    raise ValueError
            except (OSError, ValueError):
                raise ValueError("proxy-port 应为本机 HTTP 代理端口（1–65535）。") from None
            try:
                with socket.create_connection((_HOST, port), timeout=2):
                    pass
            except OSError:
                raise ValueError(
                    "无法连接本机代理，请检查 proxy-port 或设置 HTTPS_PROXY。"
                ) from None
            env["https_proxy"] = env["HTTPS_PROXY"] = f"http://{_HOST}:{port}"
    return env


def _claude_env(port: int, token: str, model: str) -> dict[str, str]:
    env = os.environ.copy()
    for k in list(env):
        if k.startswith(
            ("ANTHROPIC_", "CLAUDE_CODE_USE_", "CLAUDE_CODE_OAUTH_", "GEMINI_")
        ) or k in {
            _KEY_ENV,
            "CLAUDE_GEMINI_UPSTREAM_TOKEN",
            "GOOGLE_API_KEY",
            "LITELLM_MASTER_KEY",
        }:
            del env[k]
    env.update(
        ANTHROPIC_BASE_URL=f"http://{_HOST}:{port}",
        ANTHROPIC_AUTH_TOKEN=token,
        ANTHROPIC_API_KEY="",
        ANTHROPIC_MODEL=model,
        ANTHROPIC_DEFAULT_OPUS_MODEL=model,
        ANTHROPIC_DEFAULT_SONNET_MODEL=model,
        ANTHROPIC_DEFAULT_HAIKU_MODEL=model,
        ANTHROPIC_SMALL_FAST_MODEL=model,
        CLAUDE_CODE_SUBAGENT_MODEL=model,
    )
    return env


def _bypass_loopback(env: dict[str, str]) -> None:
    bypass = [env.get("no_proxy", ""), env.get("NO_PROXY", ""), _HOST, "localhost", "::1"]
    env["NO_PROXY"] = env["no_proxy"] = ",".join(filter(None, bypass))


def _proxy_config(models: dict[str, str]) -> dict:
    return {
        "model_list": [
            {
                "model_name": model,
                "litellm_params": {
                    "model": f"gemini/{model}",
                    "api_base": API_BASE,
                    "api_key": f"os.environ/{_KEY_ENV}",
                },
            }
            for model in models
        ],
        "litellm_settings": {"drop_params": True, "num_retries": 0, "request_timeout": 120},
        "general_settings": {"master_key": "os.environ/LITELLM_MASTER_KEY"},
    }


def _pin_effort(data: dict, effort: str) -> None:
    # LiteLLM translates Claude's adaptive thinking without output_config.effort
    # to medium, overriding even a deployment-level reasoning_effort default.
    if effort and "messages" in data:
        data["thinking"] = {"type": "adaptive"}
        data["output_config"] = {**(data.get("output_config") or {}), "effort": effort}


def _run_proxy(config: str, port: str, effort: str) -> None:
    # Only this isolated uv subprocess imports LiteLLM and reads the key.
    import litellm
    from litellm.integrations.custom_logger import CustomLogger
    from litellm.proxy.proxy_cli import run_server

    class GeminiEffort(CustomLogger):
        async def async_pre_call_hook(self, user_api_key_dict, cache, data, call_type):
            _pin_effort(data, effort)
            return data

    if effort:
        litellm.callbacks.append(GeminiEffort())
    key = _key_file().read_text(encoding="utf-8").strip()
    if not key or any(ch.isspace() for ch in key):
        raise ValueError("gemini-api-key 只能包含一个密钥。")
    os.environ[_KEY_ENV] = key
    run_server(["--config", config, "--host", _HOST, "--port", port])


def _wait_for_proxy(process: subprocess.Popen, port: int) -> None:
    deadline = time.monotonic() + 90
    while process.poll() is None and time.monotonic() < deadline:
        client = http.client.HTTPConnection(_HOST, port, timeout=1)
        try:
            client.request("GET", "/health/liveliness")
            if client.getresponse().status == 200 and process.poll() is None:
                return
        except (OSError, http.client.HTTPException):
            pass
        finally:
            client.close()
        time.sleep(0.2)
    raise RuntimeError("Gemini 网关未启动，请检查密钥文件、uv 下载和代理设置。")


def _stop(process: subprocess.Popen, *, group: bool = False) -> None:
    def terminate(force: bool):
        try:
            if group and os.name == "posix":
                os.killpg(process.pid, signal.SIGKILL if force else signal.SIGTERM)
            elif force:
                process.kill()
            else:
                process.terminate()
        except ProcessLookupError:
            pass

    terminate(False)
    try:
        # The LabFlow host escalates a cancellation after 300 ms. Stop
        # both Claude and the separate gateway session within that window.
        process.wait(timeout=0.1)
    except subprocess.TimeoutExpired:
        terminate(True)
        process.wait()
    else:
        # uv may exit first while its server is draining an in-flight request.
        if group and os.name == "posix":
            terminate(True)


def _options(args: list[str]) -> tuple[str, str, dict[str, str]]:
    from labflow.catalog import GEMINI_MODELS, validate_effort

    parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    parser.add_argument("--model")
    parser.add_argument("--effort", default="")
    parser.add_argument("--settings", "--setting-sources", "--fallback-model", dest="override")
    opts, _ = parser.parse_known_args(args)
    if opts.override is not None:
        raise ValueError("Gemini 启动器不接受额外的路由配置或回退模型。")
    model = opts.model if opts.model is not None else GEMINI_MODELS[0][0]
    if not re.fullmatch(r"gemini-[A-Za-z0-9][A-Za-z0-9._-]{0,119}", model):
        raise ValueError("请填写 gemini- 开头的模型 ID，不含提供商前缀。")
    validate_effort("claude-gemini", model, opts.effort)
    models = {
        name: label
        for name, label, levels in GEMINI_MODELS
        if not opts.effort or opts.effort in levels
    }
    models.setdefault(model, model)
    return model, opts.effort, models


def _private_json(path: Path, data: dict) -> None:
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as stream:
        json.dump(data, stream)


def launch(arguments: list[str]) -> int:
    model, effort, models = _options(arguments)
    if error := problem():
        raise ValueError(error)
    with socket.socket() as listener:
        listener.bind((_HOST, 0))
        port = listener.getsockname()[1]
    token = "sk-" + secrets.token_hex(32)
    gateway_env = _proxy_env()
    gateway_env["LITELLM_MASTER_KEY"] = token
    claude_env = _claude_env(port, token, model)
    for env in (gateway_env, claude_env):
        _bypass_loopback(env)
    # Claude Code settings.env can override inherited variables, including
    # ANTHROPIC_BASE_URL. Isolate the Gemini invocation from other providers
    # and pin its route in the highest-priority per-invocation settings file.
    # The short-lived gateway token must never appear in argv.
    settings = {
        "env": {
            k: v
            for k, v in claude_env.items()
            if k.startswith("ANTHROPIC_") or k == "CLAUDE_CODE_SUBAGENT_MODEL"
        },
        "model": model,
        "modelPicker": {
            "replaceBuiltInOptions": True,
            "options": [{"model": key, "label": label} for key, label in models.items()],
        },
    }
    with tempfile.TemporaryDirectory(prefix="labflow-gemini-") as folder:
        config = Path(folder) / "litellm.yaml"
        _private_json(config, _proxy_config(models))
        settings_path = Path(folder) / "claude-settings.json"
        _private_json(settings_path, settings)
        gateway = subprocess.Popen(
            [
                "uv",
                "run",
                "--no-project",
                "--with",
                PROXY_PACKAGE,
                "python",
                "-I",
                str(Path(__file__).resolve()),
                "_proxy",
                str(config),
                str(port),
                effort,
            ],
            cwd=folder,
            env=gateway_env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        try:
            _wait_for_proxy(gateway, port)
            cmd = [
                os.getenv("LABFLOW_CLAUDE", "claude"),
                "--setting-sources",
                "",
                "--settings",
                str(settings_path),
            ]
            flags = arguments[: arguments.index("--")] if "--" in arguments else arguments
            if not any(arg == "--model" or arg.startswith("--model=") for arg in flags):
                cmd.extend(["--model", model])
            # Ctrl-C reaches Claude in the foreground. Keep the gateway up until Claude exits.
            old = signal.signal(signal.SIGINT, lambda *_: None)
            try:
                client = subprocess.Popen([*cmd, *arguments], env=claude_env)
                try:
                    status = client.wait()
                finally:
                    if client.poll() is None:
                        _stop(client)
            finally:
                signal.signal(signal.SIGINT, old)
            return status if status >= 0 else 128 - status
        finally:
            _stop(gateway, group=True)


def main() -> int:
    def interrupted(signum, _frame):
        raise SystemExit(128 + signum)

    signal.signal(signal.SIGTERM, interrupted)
    if hasattr(signal, "SIGHUP"):
        signal.signal(signal.SIGHUP, interrupted)
    try:
        return launch(sys.argv[1:])
    except (RuntimeError, ValueError) as exc:
        print(f"LabFlow · {exc}", file=sys.stderr)
    except OSError:
        print("LabFlow · 无法启动 uv 或 Claude Code，请检查安装与权限。", file=sys.stderr)
    except KeyboardInterrupt:
        return 130
    return 1


if __name__ == "__main__":
    if not __package__ and sys.argv[1:2] == ["_proxy"]:
        _run_proxy(*sys.argv[2:])
    else:
        sys.exit(main())
