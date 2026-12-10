"""`secret put --kind token|file` (#389): metadata travels with the value, never the value
into an output. Synthetic values only."""

import argparse
import base64
import json
from datetime import date, timedelta

import pytest
from test_secret_cli import OPERATION_ID, SECRET_ID, VALUE, Gateway, run
from test_secret_cli import outbox_store as outbox_store_fixture

from durumari_mcp import secret_cli, secret_put_kind
from durumari_mcp.credentials import AdapterError

outbox_store = outbox_store_fixture
ISSUE = "https://github.com/settings/personal-access-tokens"
ROTATE = "https://github.com/settings/personal-access-tokens/rotate"
FUTURE = (date.today() + timedelta(days=365)).isoformat()
TOKEN = [
    "--kind",
    "token",
    "--expires-on",
    FUTURE,
    "--issuance-url",
    ISSUE,
    "--rotation-url",
    ROTATE,
]
METADATA = {
    "kind": "token",
    "token": {
        "issuance_url": ISSUE,
        "rotation_url": ROTATE,
        "expiration": {"mode": "date", "expires_on": FUTURE},
    },
    "file": None,
}
FILE_BYTES = b"-----BEGIN SYNTHETIC KEY-----\nnot-a-real-key\n-----END SYNTHETIC KEY-----\n"


class Typed(Gateway):
    """Answers like the server: the receipt names the kind and the expiry."""

    def __init__(self, status="created"):
        super().__init__()
        self.status = status

    def context_request(self, path, body=None, *, method="GET", idempotency_key=None):
        self.calls.append((path, dict(body) if body else None, method))
        expires = ((body.get("token") or {}).get("expiration") or {}).get("expires_on")
        common = {"label": body["label"], "project_id": "project", "kind": body.get("kind", "text")}
        if self.status == "created":
            return {
                **common,
                "status": "created",
                "id": SECRET_ID,
                "revision": 1,
                "expires_on": expires,
            }
        return {
            **common,
            "status": "approval_required",
            "operation_id": OPERATION_ID,
            "state": "ready_for_review",
            "secure_url": "https://durumari.example/connect/secret-operation?operation=x",
            "expires_at": "2026-12-06T00:00:00+00:00",
            "expires_on": expires,
        }


def test_token_put_sends_the_metadata_and_prints_kind_and_expiry(monkeypatch, capfd):
    code, out, err, gateway = run(
        monkeypatch,
        capfd,
        ["secret", "put", "RELEASES_REPO_TOKEN", "--stdin", *TOKEN],
        stdin=VALUE.encode() + b"\n",
        gateway=Typed(),
    )
    assert code == 0, err
    [(path, body, method)] = gateway.calls
    assert (path, method) == ("/api/v2/agent/secrets", "POST")
    assert body["value"] == VALUE
    assert {key: body[key] for key in ("kind", "token", "file")} == METADATA
    assert out == (
        f"저장됨: RELEASES_REPO_TOKEN (토큰, 만료 {FUTURE}, revision 1, id {SECRET_ID})\n"
    )
    assert VALUE not in out + err


def test_token_approval_receipt_keeps_kind_and_expiry_in_json(monkeypatch, capfd):
    code, out, err, _ = run(
        monkeypatch,
        capfd,
        ["secret", "put", "RELEASES_REPO_TOKEN", "--stdin", "--no-expiry", "--json"]
        + ["--kind", "token", "--issuance-url", ISSUE, "--rotation-url", ROTATE],
        stdin=VALUE.encode(),
        gateway=Typed("approval_required"),
    )
    assert code == 0, err
    receipt = json.loads(out)
    assert (receipt["status"], receipt["kind"], receipt["expires_on"]) == (
        "approval_required",
        "token",
        None,
    )
    assert VALUE not in out + err


def test_text_put_sends_nothing_new(monkeypatch, capfd):
    code, _, err, gateway = run(
        monkeypatch, capfd, ["secret", "put", "PLAIN", "--stdin"], stdin=VALUE.encode()
    )
    assert code == 0, err
    [(_, body, _)] = gateway.calls
    assert set(body) == {"label", "value", "request_key"}


TODAY = date.today()


@pytest.mark.parametrize(
    ("options", "expected"),
    [
        (
            ["--kind", "token", "--issuance-url", ISSUE, "--rotation-url", ROTATE],
            "token_metadata_required",
        ),
        (["--kind", "token", "--no-expiry", "--rotation-url", ROTATE], "token_metadata_required"),
        (["--kind", "token", "--no-expiry", "--issuance-url", ISSUE], "token_metadata_required"),
        ([*TOKEN[:2], "--expires-on", "2027-13-01", *TOKEN[4:]], "invalid_expiry_date"),
        ([*TOKEN[:2], "--expires-on", "20271205", *TOKEN[4:]], "invalid_expiry_date"),
        ([*TOKEN[:2], "--expires-on", "2020-01-01", *TOKEN[4:]], "expiry_in_past"),
        (
            [*TOKEN[:2], "--expires-on", (TODAY - timedelta(days=1)).isoformat(), *TOKEN[4:]],
            "expiry_in_past",
        ),
        ([*TOKEN[:6], "--rotation-url", "ftp://example.invalid/x"], "invalid_management_url"),
        (
            [*TOKEN[:6], "--rotation-url", "https://user:pass@example.invalid/"],
            "invalid_management_url",
        ),
        ([*TOKEN[:6], "--rotation-url", "https:///no-host"], "invalid_management_url"),
        (["--kind", "text", "--expires-on", FUTURE], "token_options_require_token_kind"),
        (["--no-expiry"], "token_options_require_token_kind"),
        (["--issuance-url", ISSUE], "token_options_require_token_kind"),
        (
            ["--kind", "file", "--filename", "a.pem", "--no-expiry"],
            "token_options_require_token_kind",
        ),
        (["--filename", "a.pem"], "file_options_require_file_kind"),
        (["--kind", "file"], "file_name_required"),
        (["--kind", "file", "--filename", "../a.pem"], "invalid_secret_file"),
        ([*TOKEN, "--no-expiry"], "invalid_command_arguments"),
        (["--kind", "secret"], "invalid_command_arguments"),
    ],
)
def test_mistakes_stop_with_fixed_codes_before_reading_or_sending(
    monkeypatch, capfd, options, expected
):
    code, out, err, gateway = run(
        monkeypatch,
        capfd,
        ["secret", "put", "RELEASES_REPO_TOKEN", "--stdin", *options],
        stdin=VALUE.encode(),
    )
    assert code == 2 and "두루마리: " + expected in err
    assert gateway.calls == []
    assert VALUE not in out + err


def test_today_is_not_past():
    args = argparse.Namespace(no_expiry=False, expires_on=TODAY.isoformat())
    assert secret_put_kind.expiration(args) == {"mode": "date", "expires_on": TODAY.isoformat()}


def test_file_put_sends_bytes_as_base64_untrimmed(monkeypatch, capfd):
    raw = FILE_BYTES + b"\xff\x00"
    code, out, err, gateway = run(
        monkeypatch,
        capfd,
        ["secret", "put", "DEPLOY_KEY", "--stdin", "--kind", "file", "--filename", "deploy.pem"],
        stdin=raw,
        gateway=Typed(),
    )
    assert code == 0, err
    [(_, body, _)] = gateway.calls
    assert base64.b64decode(body["value"]) == raw
    assert (body["kind"], body["token"], body["file"]) == (
        "file",
        None,
        {"filename": "deploy.pem", "media_type": "application/octet-stream"},
    )
    assert out == f"저장됨: DEPLOY_KEY (파일, revision 1, id {SECRET_ID})\n"
    assert body["value"] not in out + err


@pytest.mark.parametrize("raw", [b"", b"x" * (secret_put_kind.MAX_FILE_BYTES + 1)])
def test_empty_or_large_file_is_refused(monkeypatch, capfd, raw):
    code, _, err, gateway = run(
        monkeypatch,
        capfd,
        ["secret", "put", "DEPLOY_KEY", "--stdin", "--kind", "file", "--filename", "k.pem"],
        stdin=raw,
    )
    assert code == 2 and "두루마리: invalid_secret_file" in err and gateway.calls == []


def test_file_with_field_is_refused(monkeypatch, capfd):
    code, _, err, gateway = run(
        monkeypatch,
        capfd,
        ["secret", "put", "--stdin", "--field", "A=$.a", "--kind", "file", "--filename", "a"],
        stdin=b"{}",
    )
    assert code == 2 and "invalid_command_arguments" in err and gateway.calls == []


class Device(Typed):
    """A CLI device gateway: it signs the request before sending it."""

    cli_device = True
    project_id = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"

    def __init__(self):
        super().__init__()
        self.signed = []

    def challenge(self):
        return {"id": "dddddddd-dddd-4ddd-8ddd-dddddddddddd", "message": "m"}

    def sign(self, proof, purpose, fields):
        self.signed.append((purpose, dict(fields)))
        return "s" * 88


def test_cli_device_signs_the_metadata_it_sends(monkeypatch, capfd):
    device = Device()
    code, out, err, _ = run(
        monkeypatch,
        capfd,
        ["secret", "put", "RELEASES_REPO_TOKEN", "--stdin", *TOKEN],
        stdin=VALUE.encode(),
        gateway=device,
    )
    assert code == 0, err
    [(path, body, _)] = device.calls
    assert path.endswith("/secrets")
    [(purpose, fields)] = device.signed
    assert purpose == "put"
    assert {key: fields[key] for key in ("kind", "token", "file")} == METADATA
    assert {key: body[key] for key in ("kind", "token", "file")} == METADATA
    assert VALUE not in json.dumps(fields) + out + err


def test_failed_token_put_is_resumed_with_the_same_metadata(monkeypatch, capfd, outbox_store):
    from durumari_mcp.project_gateway import ContextFailure

    class Down(Typed):
        def context_request(self, path, body=None, **kwargs):
            raise ContextFailure(503, {"code": "service_unavailable"})

    code, _, err, _ = run(
        monkeypatch,
        capfd,
        ["secret", "put", "RELEASES_REPO_TOKEN", "--stdin", *TOKEN],
        stdin=VALUE.encode(),
        gateway=Down(),
    )
    assert code == 2 and "--resume" in err
    # The kept request carries its kind; --resume refuses to change it.
    code, _, err, gateway = run(
        monkeypatch, capfd, ["secret", "put", "--resume", "--no-expiry"], gateway=Typed()
    )
    assert code == 2 and "invalid_command_arguments" in err and gateway.calls == []
    code, out, err, gateway = run(
        monkeypatch, capfd, ["secret", "put", "--resume"], gateway=Typed()
    )
    assert code == 0, err
    [(_, body, _)] = gateway.calls
    assert {key: body[key] for key in ("kind", "token", "file")} == METADATA
    assert body["value"] == VALUE and VALUE not in out + err


def test_token_replace_hint_names_the_options(monkeypatch, capfd):
    from durumari_mcp.project_gateway import ContextFailure

    class Rejecting(Gateway):
        def context_request(self, path, body=None, **kwargs):
            raise ContextFailure(422, {"code": "token_metadata_required"})

    code, out, err, _ = run(
        monkeypatch,
        capfd,
        ["secret", "put", "KEY", "--stdin", "--replace"],
        stdin=VALUE.encode(),
        gateway=Rejecting(),
    )
    assert code == 2 and "--kind token" in err and "--expires-on" in err
    assert VALUE not in out + err


def test_receipt_drops_unknown_kinds_and_malformed_dates():
    kept = secret_cli.receipt(
        {
            "status": "created",
            "label": "K",
            "id": SECRET_ID,
            "revision": 1,
            "project_id": "p",
            "kind": VALUE,
            "expires_on": VALUE,
        },
        "K",
    )
    assert "kind" not in kept and "expires_on" not in kept


def test_validate_put_rejects_options_with_resume_directly():
    args = argparse.Namespace(
        stdin=False,
        from_cmd=False,
        resume=True,
        source_command=[],
        name=None,
        request_key=None,
        kind="token",
    )
    with pytest.raises(AdapterError, match="invalid_command_arguments"):
        secret_cli.validate_put(args)
