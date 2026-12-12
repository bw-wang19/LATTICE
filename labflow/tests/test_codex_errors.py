import pytest

from labflow.codex_errors import codex_hint


@pytest.mark.parametrize(
    ("event", "hint"),
    [
        (b'error_kind="io" endpoint=private', "代理"),
        ({"message": "private socket I/O error"}, "网络"),
        ({"error": {"message": "private timeout", "codexErrorInfo": "other"}}, "超时"),
        ({"codexErrorInfo": {"responseStreamDisconnected": {"httpStatusCode": None}}}, "网络"),
        ({"codexErrorInfo": {"httpConnectionFailed": {"httpStatusCode": 403}}}, "权限"),
        ({"codexErrorInfo": {"responseTooManyFailedAttempts": {"httpStatusCode": None}}}, "重试"),
        ({"codexErrorInfo": {"responseStreamConnectionFailed": {"httpStatusCode": 429}}}, "额度"),
        ('{"error":{"message":"private","codex_error_info":"rate_limit_exceeded"}}', "额度"),
        ("exceeded retry limit, last status: 401 Unauthorized private", "认证"),
        ("HTTP/1.1 503 private", "服务"),
        ({"codexErrorInfo": "contextWindowExceeded"}, "上下文"),
    ],
)
def test_only_public_error_labels(event, hint):
    safe = codex_hint(event)
    assert hint in safe and "private" not in safe
    if hint != "认证":
        assert "登录" not in safe


def test_unknown_errors_do_not_suggest_login():
    assert codex_hint({"message": "private", "threadId": "x-401-abc"}) == ""
    assert codex_hint(None) == ""
