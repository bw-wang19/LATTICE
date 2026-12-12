"""Resolve outbound proxies in child environments, never in browser config or argv."""

import socket
from pathlib import Path

PROXY_VARIABLES = (
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "ALL_PROXY",
    "NO_PROXY",
    "http_proxy",
    "https_proxy",
    "all_proxy",
    "no_proxy",
)


class ProxyError(ValueError):
    """A fixed, credential-free diagnostic safe for the UI and run journal."""


def bypass_loopback(env: dict[str, str]) -> None:
    entries = []
    for key in ("no_proxy", "NO_PROXY"):
        entries.extend(item.strip() for item in env.get(key, "").split(",") if item.strip())
    entries.extend(("127.0.0.1", "localhost", "::1"))
    env["NO_PROXY"] = env["no_proxy"] = ",".join(dict.fromkeys(entries))


def configure_proxy(env: dict[str, str]) -> str:
    """Use explicit proxy settings first, then the existing loopback port, else direct."""
    source = "环境变量"
    if not any(env.get(k) for k in ("https_proxy", "HTTPS_PROXY", "all_proxy", "ALL_PROXY")):
        # Codex also works without having configured or loaded a Gemini key.
        path = Path.home() / ".config" / "claude-gemini" / "proxy-port"
        if not path.is_file():
            if any(env.get(k) for k in ("http_proxy", "HTTP_PROXY")):
                bypass_loopback(env)
            return "未配置 HTTPS 代理"
        try:
            port = int(path.read_text(encoding="ascii").strip())
            if not 1 <= port <= 65535:
                raise ValueError
        except (OSError, ValueError):
            raise ProxyError("proxy-port 应为本机 HTTP 代理端口（1–65535）。") from None
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=2):
                pass
        except OSError:
            raise ProxyError("无法连接本机代理，请检查 proxy-port 或设置 HTTPS_PROXY。") from None
        address = f"http://127.0.0.1:{port}"
        env["https_proxy"] = env["HTTPS_PROXY"] = address
        if not (env.get("http_proxy") or env.get("HTTP_PROXY")):
            env["http_proxy"] = env["HTTP_PROXY"] = address
        source = "本机 proxy-port"
    bypass_loopback(env)
    return source
