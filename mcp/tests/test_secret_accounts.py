"""`secret account add|import` (#277) keeps passwords out of argv, output and errors.

Synthetic values only. The gateway is a stub, so no OS credential store or HOME is touched.
"""

import hashlib
import io
import json
import sys

import pytest

from durumari_mcp import cli, cli_device, secret_cli, secret_use
from durumari_mcp.credentials import AdapterError

PASSWORD = "synthetic-Password-4e1f9b2c7d"
MEMO = "synthetic-memo-6b2d"
LOGIN = "synthetic-admin"
OPERATION_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
PROJECT_ID = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
SECURE = (
    "https://durumari.example/connect/secret-operation?space="
    + PROJECT_ID
    + "&operation="
    + OPERATION_ID
)
URL = "https://123456789012.signin.aws.amazon.com/console"


def staged(total=1, create=1, replace=0):
    return {
        "status": "approval_required",
        "operation_id": OPERATION_ID,
        "project_id": PROJECT_ID,
        "state": "ready_for_review",
        "total": total,
        "create": create,
        "replace": replace,
        "secure_url": SECURE,
        "expires_at": "2026-12-04T00:00:00+00:00",
        "unexpected": PASSWORD,
    }


class Gateway:
    def __init__(self, result=None, error=None):
        self.calls = []
        self.result = result or staged()
        self.error = error

    def context_request(self, path, body=None, *, method="GET", idempotency_key=None):
        # A deep copy: the command wipes its own copy of the rows after sending.
        self.calls.append((path, json.loads(json.dumps(body)) if body else None, method))
        if self.error is not None:
            raise self.error
        return self.result


class DeviceGateway(Gateway):
    cli_device = True
    project_id = PROJECT_ID

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.signed = []

    def challenge(self):
        return {"id": "dddddddd-dddd-4ddd-8ddd-dddddddddddd", "message": "{}"}

    def sign(self, proof, purpose, fields):
        self.signed.append((purpose, dict(fields)))
        return "s" * 88


class Pipe(io.BytesIO):
    def isatty(self):
        return False


class Terminal(io.StringIO):
    def isatty(self):
        return True


def run(monkeypatch, capfd, argv, *, stdin=None, gateway=None, terminal=False):
    gateway = gateway or Gateway()
    monkeypatch.setattr(secret_cli, "gateway_for", lambda args: gateway)
    if stdin is not None:
        monkeypatch.setattr(
            sys, "stdin", io.TextIOWrapper(Pipe(stdin), encoding="utf-8", newline="")
        )
    elif terminal:
        monkeypatch.setattr(sys, "stdin", Terminal())
    else:
        monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(Pipe(b""), encoding="utf-8"))
    monkeypatch.setattr(sys, "argv", ["durumari-mcp", *argv])
    code = 0
    try:
        cli.main()
    except SystemExit as exit:
        code = exit.code or 0
    out, err = capfd.readouterr()
    return code, out, err, gateway


ADD = ["secret", "account", "add", "AWS", "--login-url", URL, "--login-id", LOGIN]


def assert_clean(*texts):
    for text in texts:
        assert PASSWORD not in text and MEMO not in text


def test_add_reads_the_password_from_a_pipe_and_prints_only_the_link(monkeypatch, capfd):
    code, out, err, gateway = run(
        monkeypatch, capfd, [*ADD, "--password-stdin"], stdin=PASSWORD.encode() + b"\n"
    )
    assert code == 0, err
    [(path, body, method)] = gateway.calls
    assert (path, method) == ("/api/v2/agent/secrets/accounts", "POST")
    assert body["replace"] is False and body["request_key"].startswith("secret-account:")
    assert body["items"] == [
        {
            "account": {"service": "AWS", "login_url": URL, "auth_method": "password"},
            "login_id": LOGIN,
            "password": PASSWORD,
            "memo": None,
        }
    ]
    assert out.splitlines() == [
        f"승인 필요: 계정 1개 (새 1, 갱신 0) · 요청 {OPERATION_ID}",
        "보안 화면에서 확인·승인해 주세요: " + SECURE,
        f"상태 확인: durumari-mcp secret status {OPERATION_ID}",
    ]
    assert_clean(out, err)


def test_json_receipt_is_allowlisted(monkeypatch, capfd):
    code, out, err, _ = run(
        monkeypatch, capfd, [*ADD, "--password-stdin", "--json"], stdin=PASSWORD.encode()
    )
    assert code == 0, err
    receipt = json.loads(out)
    assert "unexpected" not in receipt and receipt["secure_url"] == SECURE
    assert_clean(out, err)


def test_password_manager_command_output_is_captured_not_shown(monkeypatch, capfd):
    script = f"import sys; sys.stderr.write('unlock ok\\n'); sys.stdout.write({PASSWORD!r})"
    code, out, err, gateway = run(
        monkeypatch,
        capfd,
        [*ADD, "--password-from-cmd", "--", sys.executable, "-c", script],
    )
    assert code == 0, err
    assert "unlock ok" in err
    assert gateway.calls[0][1]["items"][0]["password"] == PASSWORD
    assert_clean(out, err)


def test_terminal_prompt_is_hidden_and_a_bare_pipe_is_refused(monkeypatch, capfd):
    asked = []
    monkeypatch.setattr(
        "durumari_mcp.secret_accounts.getpass.getpass",
        lambda prompt: asked.append(prompt) or PASSWORD,
    )
    code, out, err, gateway = run(monkeypatch, capfd, ADD, terminal=True)
    assert code == 0, err and asked
    assert gateway.calls[0][1]["items"][0]["password"] == PASSWORD
    assert_clean(out, err)
    code, out, err, gateway = run(monkeypatch, capfd, ADD)
    assert code == 2 and "account_password_source_required" in err
    assert gateway.calls == []


def test_no_option_takes_a_password_or_memo_as_an_argument(monkeypatch, capfd):
    code, out, err, gateway = run(
        monkeypatch, capfd, [*ADD, "--password", PASSWORD], stdin=b"x"
    )
    assert code == 2 and gateway.calls == []
    parser = cli.build_parser()
    secret = next(
        action for action in parser._subparsers._group_actions[0].choices.items()  # noqa: SLF001
        if action[0] == "secret"
    )[1]
    account = secret._subparsers._group_actions[0].choices["account"]  # noqa: SLF001
    for leaf in account._subparsers._group_actions[0].choices.values():  # noqa: SLF001
        for option in leaf._actions:  # noqa: SLF001
            takes_value = option.nargs != 0
            names = " ".join(option.option_strings)
            if takes_value and ("password" in names or "memo" in names):
                pytest.fail(f"{names} would put a secret in argv")


def test_memo_comes_from_a_pipe_with_the_password_from_a_command(monkeypatch, capfd):
    script = f"import sys; sys.stdout.write({PASSWORD!r})"
    code, out, err, gateway = run(
        monkeypatch,
        capfd,
        [*ADD, "--memo-stdin", "--password-from-cmd", "--", sys.executable, "-c", script],
        stdin=MEMO.encode() + b"\n",
    )
    assert code == 0, err
    assert gateway.calls[0][1]["items"][0]["memo"] == MEMO
    code, _, err2, _ = run(
        monkeypatch, capfd, [*ADD, "--memo-stdin", "--password-stdin"], stdin=MEMO.encode()
    )
    assert code == 2 and "invalid_command_arguments" in err2
    assert_clean(out, err, err2)


def test_device_signs_the_exact_rows_it_sends(monkeypatch, capfd):
    gateway = DeviceGateway()
    code, out, err, _ = run(
        monkeypatch,
        capfd,
        [*ADD, "--password-stdin", "--replace", "--request-key", "acct-1"],
        stdin=PASSWORD.encode(),
        gateway=gateway,
    )
    assert code == 0, err
    [(path, body, _)] = gateway.calls
    assert path == cli_device.ROOT + "/accounts"
    [(purpose, fields)] = gateway.signed
    assert purpose == "account"
    assert fields == {
        "items_sha256": hashlib.sha256(
            cli_device.canonical({"items": body["items"]})
        ).hexdigest(),
        "project_id": PROJECT_ID,
        "replace": True,
        "request_key": "acct-1",
    }
    assert body["project_id"] == PROJECT_ID and body["signature"] == "s" * 88
    assert_clean(out, err)


def test_refusals_name_fixed_codes_and_never_the_password(monkeypatch, capfd):
    from durumari_mcp.project_gateway import ContextFailure

    for error, hint in (
        (ContextFailure(409, {"code": "account_exists", "message": PASSWORD}), "--replace"),
        (
            ContextFailure(
                422,
                {"code": "invalid_account", "details": {"row": 1, "fields": ["login_id"]}},
            ),
            "1번째 계정의 칸을 확인해 주세요: login_id",
        ),
    ):
        code, out, err, _ = run(
            monkeypatch,
            capfd,
            [*ADD, "--password-stdin"],
            stdin=PASSWORD.encode(),
            gateway=Gateway(error=error),
        )
        assert code == 2 and hint in err
        assert err.strip().endswith("두루마리: " + error.error["code"])
        assert_clean(out, err)
    code, out, err, _ = run(
        monkeypatch,
        capfd,
        [*ADD, "--password-stdin"],
        stdin=PASSWORD.encode(),
        gateway=Gateway({"status": "created", "label": PASSWORD}),
    )
    assert code == 2 and err.strip() == "두루마리: invalid_secret_receipt"
    assert_clean(out, err)


def test_aws_console_csv_becomes_one_account_per_row(monkeypatch, capfd, tmp_path):
    source = tmp_path / "synthetic_credentials.csv"
    source.write_text(
        "﻿User name,Password,Access key ID,Secret access key,Console sign-in URL\n"
        f"{LOGIN},{PASSWORD},AKIASYNTHETIC,synthetic-secret-key,{URL}\n"
        f"synthetic-reader,{PASSWORD}2,,,{URL}\n",
        encoding="utf-8",
    )
    code, out, err, gateway = run(
        monkeypatch,
        capfd,
        ["secret", "account", "import", "--csv", str(source)],
        gateway=Gateway(staged(total=2, create=2)),
    )
    assert code == 0, err
    [(_, body, _)] = gateway.calls
    assert [(i["account"]["service"], i["login_id"], i["password"]) for i in body["items"]] == [
        ("AWS", LOGIN, PASSWORD),
        ("AWS", "synthetic-reader", PASSWORD + "2"),
    ]
    assert all(i["account"]["login_url"] == URL for i in body["items"])
    sent = json.dumps(body)
    assert "AKIASYNTHETIC" not in sent and "synthetic-secret-key" not in sent
    assert "액세스 키 열은 가져오지 않았어요" in err
    assert "지우지 않아요" in err and str(source) in err
    assert source.exists()
    assert_clean(out, err)


@pytest.mark.parametrize(
    ("header", "keys"),
    [
        # The Korean console's file as downloaded: BOM, CRLF, three columns.
        ("사용자 이름,암호,콘솔 로그인 URL", False),
        ("사용자 이름,암호,액세스 키 ID,비밀 액세스 키,콘솔 로그인 링크", True),
    ],
)
def test_korean_aws_console_csv_is_recognised(monkeypatch, capfd, tmp_path, header, keys):
    source = tmp_path / "synthetic_credentials.csv"
    cells = [LOGIN, PASSWORD, URL]
    if keys:
        cells[2:2] = ["AKIASYNTHETIC", "synthetic-secret-key"]
    source.write_bytes(("\ufeff" + header + "\r\n" + ",".join(cells) + "\r\n").encode("utf-8"))
    code, out, err, gateway = run(
        monkeypatch,
        capfd,
        ["secret", "account", "import", "--csv", str(source)],
        gateway=Gateway(staged(total=1, create=1)),
    )
    assert code == 0, err
    [item] = gateway.calls[0][1]["items"]
    assert item["account"] == {"service": "AWS", "login_url": URL, "auth_method": "password"}
    assert (item["login_id"], item["password"]) == (LOGIN, PASSWORD)
    sent = json.dumps(gateway.calls[0][1])
    assert "AKIASYNTHETIC" not in sent and "synthetic-secret-key" not in sent
    assert ("액세스 키 열은 가져오지 않았어요" in err) is keys
    assert_clean(out, err)


def test_generic_csv_and_a_named_service(monkeypatch, capfd, tmp_path):
    source = tmp_path / "accounts.csv"
    source.write_text(
        "service,login_url,login_id,password,memo,label\n"
        f"DURUMARI_E2E_SYNTHETIC,https://synthetic.example.invalid,{LOGIN},{PASSWORD},{MEMO},E2E\n",
        encoding="utf-8",
    )
    code, out, err, gateway = run(
        monkeypatch, capfd, ["secret", "account", "import", "--csv", str(source)]
    )
    assert code == 0, err
    [item] = gateway.calls[0][1]["items"]
    assert item["label"] == "E2E" and item["memo"] == MEMO
    assert item["account"]["service"] == "DURUMARI_E2E_SYNTHETIC"
    assert_clean(out, err)


@pytest.mark.parametrize(
    ("content", "code"),
    [
        ("name,secret\nx,y\n", "account_csv_format_unknown"),
        ("User name,Password,Console sign-in URL\n", "account_csv_empty"),
        (f"User name,Password,Console sign-in URL\n,{PASSWORD},{URL}\n", "account_csv_invalid_row"),
    ],
)
def test_unusable_csv_is_refused_before_sending(monkeypatch, capfd, tmp_path, content, code):
    source = tmp_path / "bad.csv"
    source.write_text(content, encoding="utf-8")
    status, out, err, gateway = run(
        monkeypatch, capfd, ["secret", "account", "import", "--csv", str(source)]
    )
    assert status == 2 and err.strip().endswith("두루마리: " + code)
    assert gateway.calls == []
    assert_clean(out, err)


def test_secret_run_never_takes_an_account_as_an_environment_value():
    class Listing:
        def context_request(self, path):
            return {
                "items": [
                    {"id": "a", "label": "AWS", "kind": "account"},
                    {"id": "b", "label": "AWS_TOKEN", "kind": "text"},
                ],
                "next_after": None,
            }

    assert [row["label"] for row in secret_use.visible(Listing())] == ["AWS_TOKEN"]


def test_wrong_value_codes_are_fixed():
    from durumari_mcp.secret_accounts import clean

    with pytest.raises(AdapterError) as raised:
        clean("x" * 5000, "account_password_invalid", 4096)
    assert str(raised.value) == "account_password_invalid"
