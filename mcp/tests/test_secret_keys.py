"""`secret generate|rotate|retire|add-target|key-status`: value-free requests (#259)."""

import json
import sys

import pytest
from test_continuity import project_store as store_fixture

from durumari_mcp import cli, secret_cli, secret_keys
from durumari_mcp.credentials import AdapterError

# An in-memory store: never the person's real OS keychain.
project_store = store_fixture

SECRET_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
REQUEST_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
PROJECT = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
LEAK = "synthetic-generated-keyring-value"


def answer(**over):
    return {
        "status": "approval_required",
        "request_id": REQUEST_ID,
        "action": "generate",
        "state": "awaiting_approval",
        "reason": None,
        "secret_id": None,
        "secret_label": "RAW_KEYS_LIVE",
        "key_ids": [],
        "results": [],
        "proposed_targets": [{"kind": "github_actions", "label": "GitHub o/r · live · RAW_KEYS"}],
        "secure_url": f"https://app.example.invalid/connect/secret-key?space={PROJECT}&request={REQUEST_ID}",
        "expires_at": "2026-12-04T00:00:00+00:00",
        # A server that wrongly echoed a value must not reach the output.
        "value": LEAK,
        **over,
    }


class Gateway:
    def __init__(self, *, device=False, items=None, result=None):
        self.calls = []
        self.cli_device = device
        self.project_id = PROJECT
        self.items = items if items is not None else [{"id": SECRET_ID, "label": "RAW_KEYS_LIVE"}]
        self.result = result or answer()

    def listing_path(self, after=""):
        return "/api/v2/agent/cli-devices/secrets?project_id=" + PROJECT

    def item_path(self, kind, item_id):
        return f"/api/v2/agent/cli-devices/{kind}/{item_id}?project_id={PROJECT}"

    def context_request(self, path, body=None, *, method="GET", idempotency_key=None):
        self.calls.append((path, dict(body) if body else None, method))
        if method == "GET" and "/secrets" in path and "/keys" not in path:
            return {"items": self.items, "next_after": None}
        return self.result


def run(monkeypatch, capfd, argv, gateway):
    monkeypatch.setattr(secret_cli, "gateway_for", lambda args: gateway)
    monkeypatch.setattr(sys, "argv", ["durumari-mcp", *argv])
    code = 0
    try:
        cli.main()
    except SystemExit as exit:
        code = exit.code or 0
    out, err = capfd.readouterr()
    return code, out, err


def test_generate_sends_a_value_free_request_and_prints_the_secure_link(monkeypatch, capfd):
    gateway = Gateway()
    code, out, err = run(
        monkeypatch,
        capfd,
        [
            "secret",
            "generate",
            "DURUMARI_WORK_LOG_RAW_KEYS",
            "--env",
            "live",
            "--target",
            "github:durumari-cloud/durumari@live",
            "--target",
            "manual:결제사 콘솔",
        ],
        gateway,
    )
    assert code == 0, err
    [(path, body, method)] = gateway.calls
    assert (path, method) == ("/api/v2/agent/secrets/keys", "POST")
    assert body["request_key"].startswith("secret-generate:")
    assert body == {
        "action": "generate",
        "request_key": body["request_key"],
        "secret": {
            "label": "DURUMARI_WORK_LOG_RAW_KEYS_LIVE",
            "tier": "runtime",
            "environment": "live",
            "generator": {"kind": "aes256-keyring"},
        },
        "targets": [
            {
                "kind": "github_actions",
                "config": {
                    "repository": "durumari-cloud/durumari",
                    "secret_name": "DURUMARI_WORK_LOG_RAW_KEYS",
                    "environment": "live",
                },
            },
            {"kind": "manual", "config": {"name": "결제사 콘솔"}},
        ],
    }
    assert "승인 필요: RAW_KEYS_LIVE" in out
    assert "보안 화면에서 확인·승인해 주세요: https://app.example.invalid/connect/secret-key" in out
    assert LEAK not in out + err


def test_a_cli_device_names_its_space_and_json_is_allowlisted(monkeypatch, capfd):
    gateway = Gateway(device=True)
    code, out, err = run(
        monkeypatch,
        capfd,
        ["secret", "generate", "API_TOKEN", "--kind", "token", "--json", "--request-key", "k-1"],
        gateway,
    )
    assert code == 0, err
    [(path, body, _)] = gateway.calls
    assert path == "/api/v2/agent/cli-devices/secret-keys"
    assert body["project_id"] == PROJECT and body["request_key"] == "k-1"
    assert body["secret"]["label"] == "API_TOKEN" and body["targets"] == []
    printed = json.loads(out)
    assert "value" not in printed and LEAK not in out
    assert printed["request_id"] == REQUEST_ID


def test_rotate_resolves_the_name_and_records_a_leak(monkeypatch, capfd):
    gateway = Gateway(
        result=answer(
            action="rotate",
            state="partial",
            reason="leaked",
            secret_id=SECRET_ID,
            key_ids=["raw-live-20261203-2"],
            results=[
                {"label": "GitHub live", "result": "confirmed", "error_code": None},
                {
                    "label": "GitHub preview",
                    "result": "failed",
                    "error_code": "github_app_not_installed",
                },
            ],
        )
    )
    code, out, err = run(
        monkeypatch, capfd, ["secret", "rotate", "RAW_KEYS_LIVE", "--leaked"], gateway
    )
    assert code == 0, err
    listing, (path, body, method) = gateway.calls
    assert listing[2] == "GET"
    assert (path, method) == ("/api/v2/agent/secrets/keys", "POST")
    assert body["action"] == "rotate" and body["reason"] == "leaked"
    assert body["secret_id"] == SECRET_ID
    assert "일부 실패" in out and "키 id: raw-live-20261203-2" in out
    assert "- GitHub preview: failed (github_app_not_installed)" in out


def test_retire_add_target_and_status(monkeypatch, capfd):
    gateway = Gateway(device=True)
    assert run(monkeypatch, capfd, ["secret", "retire", SECRET_ID], gateway)[0] == 0
    assert gateway.calls[-1][1]["action"] == "retire"
    code, _, err = run(
        monkeypatch,
        capfd,
        ["secret", "add-target", "RAW_KEYS_LIVE", "--target", "github:o/r@live!"],
        gateway,
    )
    assert code == 0, err
    body = gateway.calls[-1][1]
    assert body["action"] == "add_target" and body["targets"] == [
        {
            "kind": "github_actions",
            "config": {
                "repository": "o/r",
                "secret_name": "RAW_KEYS",
                "environment": "live",
                "overwrite": True,
            },
        }
    ]
    assert run(monkeypatch, capfd, ["secret", "key-status", REQUEST_ID], gateway)[0] == 0
    assert gateway.calls[-1][0] == (
        f"/api/v2/agent/cli-devices/secret-keys/{REQUEST_ID}?project_id={PROJECT}"
    )


@pytest.mark.parametrize(
    "argv",
    [
        ["secret", "generate", "bad name"],
        ["secret", "generate", "X", "--target", "github:not a repo"],
        ["secret", "generate", "X", "--target", "ftp://x"],
        ["secret", "generate", "X", "--kind", "token", "--key-id", "k1"],
        ["secret", "add-target", "RAW_KEYS_LIVE"],
        ["secret", "key-status", "../x"],
    ],
)
def test_bad_arguments_send_nothing(monkeypatch, capfd, argv):
    gateway = Gateway()
    code, out, err = run(monkeypatch, capfd, argv, gateway)
    assert code != 0
    assert [call for call in gateway.calls if call[2] == "POST"] == []


def test_a_missing_or_ambiguous_name_is_refused():
    with pytest.raises(AdapterError, match="secret_not_found"):
        secret_keys.resolve(Gateway(items=[]), "NOPE")
    twice = [{"id": SECRET_ID, "label": "X"}, {"id": REQUEST_ID, "label": "X"}]
    with pytest.raises(AdapterError, match="secret_ambiguous"):
        secret_keys.resolve(Gateway(items=twice), "X")


@pytest.mark.anyio
async def test_mcp_key_tools_send_value_free_requests(
    project_store, tmp_path, monkeypatch
):
    from mcp import Client
    from test_context_v2_adapter import context_profile

    from durumari_mcp.cloud_protocol import create_context_server
    from durumari_mcp.context_client import ContextClient
    from durumari_mcp.project_credentials import save_project_profile
    from durumari_mcp.skill_gateway import SkillGateway

    monkeypatch.chdir(tmp_path)
    save_project_profile("synthetic", context_profile(tmp_path))
    gateway = SkillGateway("synthetic", "cursor", root=tmp_path / "state")
    sent = []

    def record(path, body=None, *, method="GET", idempotency_key=None):
        sent.append((path, body, method))
        return answer()

    monkeypatch.setattr(gateway, "context_request", record)
    async with Client(create_context_server(ContextClient(gateway, "native-test"))) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
        tool = tools["durumari_secret_key_request"]
        assert tool.meta["securitySchemes"][0]["scopes"] == ["secrets:create"]
        assert not {"value", "password", "token"} & set(tool.input_schema["properties"])
        result = await client.call_tool(
            "durumari_secret_key_request",
            {
                "action": "generate",
                "request_key": "mcp-1",
                "secret": {
                    "label": "RAW_KEYS_LIVE",
                    "environment": "live",
                    "generator": {"kind": "aes256-keyring"},
                },
                "targets": [
                    {"kind": "github_actions", "config": {"repository": "o/r", "secret_name": "K"}}
                ],
            },
        )
        assert not result.is_error
        assert sent[-1] == (
            "/api/v2/agent/secrets/keys",
            {
                "action": "generate",
                "request_key": "mcp-1",
                "secret": {
                    "label": "RAW_KEYS_LIVE",
                    "tier": "runtime",
                    "environment": "live",
                    "generator": {"kind": "aes256-keyring"},
                },
                "targets": [
                    {"kind": "github_actions", "config": {"repository": "o/r", "secret_name": "K"}}
                ],
            },
            "POST",
        )
        bad = await client.call_tool(
            "durumari_secret_key_request",
            {"action": "rotate", "request_key": "mcp-2", "secret_id": SECRET_ID, "value": LEAK},
        )
        assert bad.is_error and len(sent) == 1
        await client.call_tool("durumari_secret_key_status", {"request_id": REQUEST_ID})
        assert sent[-1] == ("/api/v2/agent/secrets/keys/" + REQUEST_ID, None, "GET")


def batch_answer():
    return {
        "matched": 1,
        "requests": [answer(action="rotate", reason="leaked", secret_id=SECRET_ID)],
        "skipped": [
            {"secret_id": REQUEST_ID, "label": "OTHER_KEY", "reason": "rotation_in_progress"}
        ],
        "value": LEAK,
    }


def test_batch_rotate_from_a_cli_device_lists_requests_and_skipped(monkeypatch, capfd):
    gateway = Gateway(device=True, result=batch_answer())
    code, out, err = run(
        monkeypatch,
        capfd,
        ["secret", "batch-rotate", "--by", "issuer", "api.example.com", "--request-key", "b-1"],
        gateway,
    )
    assert code == 0, err
    [(path, body, method)] = gateway.calls
    assert (path, method) == ("/api/v2/agent/cli-devices/secret-keys/batch-rotate", "POST")
    assert body == {
        "by": "issuer",
        "value": "api.example.com",
        "reason": "leaked",
        "request_key": "b-1",
        "project_id": PROJECT,
    }
    assert "재발급 요청 1건, 건너뜀 1건" in out
    assert "담당자가 보안 화면에서 확인·승인해야 합니다" in out
    assert "OTHER_KEY: 건너뜀 (rotation_in_progress)" in out
    assert LEAK not in out + err


@pytest.mark.anyio
async def test_mcp_batch_tool_files_value_free_requests_for_a_keeper(
    project_store, tmp_path, monkeypatch
):
    from mcp import Client
    from test_context_v2_adapter import context_profile

    from durumari_mcp.cloud_protocol import create_context_server
    from durumari_mcp.context_client import ContextClient
    from durumari_mcp.project_credentials import save_project_profile
    from durumari_mcp.project_gateway import ContextFailure
    from durumari_mcp.skill_gateway import SkillGateway

    monkeypatch.chdir(tmp_path)
    save_project_profile("synthetic", context_profile(tmp_path))
    gateway = SkillGateway("synthetic", "cursor", root=tmp_path / "state")
    sent = []
    replies = [batch_answer(), ContextFailure(403, {"code": "human_approval_required"})]

    def record(path, body=None, *, method="GET", idempotency_key=None):
        sent.append((path, body, method))
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(gateway, "context_request", record)
    async with Client(create_context_server(ContextClient(gateway, "native-test"))) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
        tool = tools["durumari_secret_key_batch_request"]
        assert tool.meta["securitySchemes"][0]["scopes"] == ["secrets:create"]
        assert not tool.annotations.read_only_hint
        assert not {"password", "token", "secret"} & set(tool.input_schema["properties"])
        result = await client.call_tool(
            "durumari_secret_key_batch_request",
            {"by": "person", "value": " user-1 ", "request_key": "mcp-b1"},
        )
        assert not result.is_error
        assert sent[-1] == (
            "/api/v2/agent/secrets/keys/batch-rotate",
            {"by": "person", "value": "user-1", "reason": "leaked", "request_key": "mcp-b1"},
            "POST",
        )
        text = result.content[0].text
        printed = json.loads(text)
        assert LEAK not in text and "value" not in printed
        assert printed["skipped"] == [
            {"secret_id": REQUEST_ID, "label": "OTHER_KEY", "reason": "rotation_in_progress"}
        ]
        [made] = printed["requests"]
        assert made["status"] == "approval_required" and "value" not in made
        assert made["secure_url"].startswith("https://app.example.invalid/connect/secret-key")

        denied = await client.call_tool(
            "durumari_secret_key_batch_request",
            {"by": "device", "value": SECRET_ID, "request_key": "mcp-b2", "reason": "scheduled"},
        )
        assert denied.is_error
        assert sent[-1][1]["reason"] == "scheduled"
        error = json.loads(denied.content[0].text)
        assert error["status"] == 403 and error["error"]["code"] == "human_approval_required"

        bad = await client.call_tool(
            "durumari_secret_key_batch_request",
            {"by": "team", "value": "x", "request_key": "mcp-b3"},
        )
        assert bad.is_error and len(sent) == 2
