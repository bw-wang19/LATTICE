"""Classify Codex protocol errors without forwarding provider text, URLs or credentials."""

import re

_AUTH = "Codex 认证失败，请运行 codex login status 检查登录状态。"
_ACCESS = "Codex 服务拒绝访问，请检查账号的模型权限和网络访问限制。"
_MODEL = "所选 Codex 模型不可用，请核对模型 ID 和账号权限。"
_QUOTA = "Codex 请求受限或额度不足，请检查用量或稍后重试。"
_TIMEOUT = "Codex 网络请求超时，请检查代理设置和网络连接。"
_NETWORK = "Codex 网络连接失败或响应流中断，请检查代理设置和网络连接。"
_RETRIES = "Codex 多次重试后仍未收到完整响应，请检查代理和网络或稍后重试。"
_SERVICE = "Codex 服务暂时不可用，请稍后重试。"
_CONTEXT = "Codex 上下文超出模型上限，请新建对话并通过实验记录接续。"

_STATUS = {
    401: _AUTH,
    403: _ACCESS,
    407: _NETWORK,
    408: _TIMEOUT,
    429: _QUOTA,
    500: _SERVICE,
    502: _SERVICE,
    503: _SERVICE,
    504: _TIMEOUT,
}
# Both the CLI's snake_case and app-server's camelCase names are normalized below.
_INFO = {
    "unauthorized": _AUTH,
    "contextwindowexceeded": _CONTEXT,
    "modelnotfound": _MODEL,
    "sessionbudgetexceeded": _QUOTA,
    "usagelimitexceeded": _QUOTA,
    "ratelimitexceeded": _QUOTA,
    "apikeyspendlimitexceeded": _QUOTA,
    "projectspendlimitexceeded": _QUOTA,
    "organizationspendlimitexceeded": _QUOTA,
    "serveroverloaded": _SERVICE,
    "internalservererror": _SERVICE,
    "httpconnectionfailed": _NETWORK,
    "responsestreamconnectionfailed": _NETWORK,
    "responsestreamdisconnected": _NETWORK,
    "responsetoomanyfailedattempts": _RETRIES,
}

_TEXT = (
    (
        r"unauthorized|not logged in|invalid[_ ]api[_ ]key|authentication[_ ]failed|token expired",
        _AUTH,
    ),
    (r"permission denied for model|forbidden|access denied|do not have access to", _ACCESS),
    (
        r"model[_ ]not[_ ]found|unknown model|unsupported model|model .*?(?:not supported|does not exist)",
        _MODEL,
    ),
    (r"rate[_ ]limit|usage limit|quota exceeded|insufficient_quota|too many requests", _QUOTA),
    (r"context[_ ]length|context window|too many input tokens", _CONTEXT),
    (r"server overloaded|service unavailable|internal server error", _SERVICE),
    (r"timed? ?out|time-out|etimedout|error_is_timeout=true", _TIMEOUT),
    (
        r"stream disconnected|error sending request|connection (?:failed|reset|refused|closed)|"
        r"failed to connect|network error|econn(?:refused|reset)|dns error|proxy error|"
        r"transport error|i/?o error|error_kind=[\"']?io\b",
        _NETWORK,
    ),
    (
        r"too many (?:failed )?attempts|retry limit|retries exhausted|exceeded .*?retr(?:y|ies)",
        _RETRIES,
    ),
)


def codex_hint(value: object) -> str:
    """Return a fixed hint or an empty string when the cause is unknown."""
    if isinstance(value, bytes):
        value = value[:8192].decode("utf-8", errors="replace")
    if value is None:
        return ""
    text = str(value)[:8192].lower()
    # A response stream can fail *because* of a specific HTTP rejection.
    # Bare numbers embedded in session IDs or request metadata are not statuses.
    status = re.search(
        r'(?:^\s*|\b(?:https?(?:/[\d.]+)?|(?:http[_ ]?)?status(?:[_ ]?code)?)["\' :=]+)'
        r"(401|403|407|408|429|500|502|503|504)\b",
        text,
    )
    if status:
        return _STATUS[int(status[1])]
    compact = text.replace("_", "")
    hint = next((message for name, message in _INFO.items() if name in compact), "")
    if hint and hint not in (_NETWORK, _RETRIES):
        return hint
    return next((message for pattern, message in _TEXT if re.search(pattern, text)), hint)
