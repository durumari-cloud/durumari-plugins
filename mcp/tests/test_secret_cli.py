"""`secret put` keeps a piped value out of every output; synthetic values only."""

import io
import json
import sys

import pytest
from mcp import Client
from test_continuity import project_store as project_store_fixture

from durumari_mcp import cli, secret_cli
from durumari_mcp.cloud_protocol import create_context_server
from durumari_mcp.credentials import AdapterError

project_store = project_store_fixture
VALUE = "synthetic-issued-token-7f3a9c1e5b"
SECRET_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
OPERATION_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
PROJECT_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"


class Gateway:
    def __init__(self, result=None):
        self.calls = []
        self.result = result

    def context_request(self, path, body=None, *, method="GET", idempotency_key=None):
        self.calls.append((path, dict(body) if body else None, method))
        if self.result is not None:
            return self.result
        return {
            "status": "created",
            "id": SECRET_ID,
            "project_id": "project",
            "label": body["label"],
            "revision": 1,
            "policy_revision": 1,
            "unexpected": VALUE,
        }


class MemoryStore:
    """An OS credential store stand-in that remembers every write."""

    def __init__(self):
        self.items = {}
        self.writes = []

    def get_password(self, service, account):
        return self.items.get((service, account))

    def set_password(self, service, account, value):
        self.items[(service, account)] = value
        self.writes.append((service, account, value))

    def delete_password(self, service, account):
        del self.items[(service, account)]


@pytest.fixture(autouse=True)
def outbox_store(monkeypatch):
    """`secret put` never reaches the real Keychain in tests: its outbox is in memory."""
    from durumari_mcp.secret_cache import PutOutbox

    store = MemoryStore()
    monkeypatch.setattr(secret_cli, "open_outbox", lambda: PutOutbox(store=store))
    return store


class Pipe(io.BytesIO):
    def isatty(self):
        return False


def run(monkeypatch, capfd, argv, *, stdin=None, gateway=None):
    gateway = gateway or Gateway()
    monkeypatch.setattr(secret_cli, "gateway_for", lambda args: gateway)
    if stdin is not None:
        monkeypatch.setattr(
            sys, "stdin", io.TextIOWrapper(Pipe(stdin), encoding="utf-8", newline="")
        )
    monkeypatch.setattr(sys, "argv", ["durumari-mcp", *argv])
    code = 0
    try:
        cli.main()
    except SystemExit as exit:
        code = exit.code or 0
    out, err = capfd.readouterr()
    return code, out, err, gateway


def child(script):
    return [sys.executable, "-c", script]


def test_stdin_value_is_sent_once_and_never_printed(monkeypatch, capfd):
    code, out, err, gateway = run(
        monkeypatch,
        capfd,
        ["secret", "put", "OPENAI_API_KEY", "--stdin"],
        stdin=VALUE.encode() + b"\n",
    )
    assert code == 0, err
    assert out == f"저장됨: OPENAI_API_KEY (revision 1, id {SECRET_ID})\n"
    [(path, body, method)] = gateway.calls
    assert (path, method) == ("/api/v2/agent/secrets", "POST")
    assert body["label"] == "OPENAI_API_KEY" and body["value"] == VALUE
    assert body["request_key"].startswith("secret-put:")
    assert VALUE not in out + err


def test_json_receipt_is_allowlisted(monkeypatch, capfd):
    code, out, err, _ = run(
        monkeypatch,
        capfd,
        ["secret", "put", "OPENAI_API_KEY", "--stdin", "--json"],
        stdin=VALUE.encode(),
    )
    assert code == 0, err
    assert json.loads(out) == {
        "status": "created",
        "label": "OPENAI_API_KEY",
        "id": SECRET_ID,
        "revision": 1,
        "project_id": "project",
    }
    assert VALUE not in out + err


def test_from_cmd_captures_stdout_only_and_shows_child_stderr(monkeypatch, capfd):
    script = (
        "import sys; sys.stderr.write('issuer progress\\n'); "
        f"sys.stdout.write({VALUE!r} + '\\r\\n')"
    )
    code, out, err, gateway = run(
        monkeypatch,
        capfd,
        ["secret", "put", "GH_TOKEN", "--from-cmd", "--", *child(script)],
    )
    assert code == 0, err
    assert "issuer progress" in err
    assert gateway.calls[0][1]["value"] == VALUE
    assert VALUE not in out + err


def test_from_cmd_separator_preserves_child_options_without_changing_the_gateway():
    command = [
        "issuer",
        "--profile",
        "child-profile",
        "--workspace",
        "child-workspace",
        "--stdin",
        "--timeout",
        "0",
        "--",
        "argument",
    ]
    args = cli.parse_arguments(
        cli.build_parser(),
        [
            "secret",
            "put",
            "KEY",
            "--profile",
            "approved-profile",
            "--workspace",
            "approved-workspace",
            "--timeout",
            "7",
            "--from-cmd",
            "--",
            *command,
        ],
    )
    assert args.from_cmd and not args.stdin and args.timeout == 7
    assert args.profile == "approved-profile" and args.workspace == "approved-workspace"
    assert args.source_command == command


def test_approval_receipt_prints_only_the_secure_link(monkeypatch, capfd):
    result = {
        "status": "approval_required",
        "label": "GH_TOKEN",
        "operation_id": OPERATION_ID,
        "project_id": "project",
        "state": "ready_for_review",
        "secure_url": "https://durumari.example/secure/secret-operations/" + OPERATION_ID,
        "expires_at": "2026-10-18T00:00:00+00:00",
    }
    code, out, err, _ = run(
        monkeypatch,
        capfd,
        ["secret", "put", "GH_TOKEN", "--stdin"],
        stdin=VALUE.encode(),
        gateway=Gateway(result),
    )
    assert code == 0, err
    assert result["secure_url"] in out and VALUE not in out + err


@pytest.mark.parametrize(
    "raw,keep,expected",
    [
        (b"abc\n", False, "abc"),
        (b"abc\r\n", False, "abc"),
        (b"abc\n\n", False, "abc\n"),
        (b"abc\r", False, "abc\r"),
        (b"abc\n", True, "abc\n"),
        (b"line1\nline2\n", False, "line1\nline2"),
        ("가나다\n".encode(), False, "가나다"),
    ],
)
def test_newline_rule_removes_one_final_line_break(raw, keep, expected):
    assert secret_cli.normalize(raw, keep_newline=keep) == expected


@pytest.mark.parametrize(
    "raw,code",
    [
        (b"", "secret_value_empty"),
        (b"\n", "secret_value_empty"),
        (b"  \t\n", "secret_value_empty"),
        (b"\xff\xfe" + VALUE.encode(), "secret_value_not_utf8"),
        (VALUE.encode() + b"\x00", "secret_value_invalid"),
        (b"v" * 64001, "secret_value_too_large"),
    ],
)
def test_invalid_values_fail_with_fixed_codes(monkeypatch, capfd, raw, code):
    status, out, err, gateway = run(
        monkeypatch, capfd, ["secret", "put", "OPENAI_API_KEY", "--stdin"], stdin=raw
    )
    assert status == 2 and err.strip() == "두루마리: " + code
    assert not gateway.calls and VALUE not in out + err


def test_oversized_pipe_stops_reading_at_the_byte_cap():
    with pytest.raises(AdapterError, match="secret_value_too_large"):
        secret_cli.read_capped(io.BytesIO(b"v" * (secret_cli.MAX_BYTES + 1)))
    assert secret_cli.read_capped(io.BytesIO(b"v" * secret_cli.MAX_BYTES)) == b"v" * 256000


@pytest.mark.parametrize(
    "argv,code",
    [
        (["secret", "put", "BAD NAME", "--stdin"], "invalid_secret_name"),
        (["secret", "put", "1KEY", "--stdin"], "invalid_secret_name"),
        (["secret", "put", "KEY"], "invalid_command_arguments"),
        (["secret", "put", "KEY", "--stdin", "--from-cmd"], "invalid_command_arguments"),
        (["secret", "put", "KEY", "--stdin", "--", "issuer"], "invalid_command_arguments"),
        (
            ["secret", "put", "KEY", "issuer", "--from-cmd", "--", "other"],
            "invalid_command_arguments",
        ),
        (["secret", "put", "KEY", "--from-cmd"], "source_command_required"),
        (
            ["secret", "put", "KEY", "--from-cmd", "--", "durumari-missing-cmd"],
            "source_command_not_found",
        ),
        (["secret", "put", VALUE + " --stdin"], "invalid_command_arguments"),
    ],
)
def test_argument_errors_never_echo_input(monkeypatch, capfd, argv, code):
    status, out, err, gateway = run(monkeypatch, capfd, argv, stdin=b"x")
    assert status == 2 and err.strip() == "두루마리: " + code
    assert not gateway.calls and VALUE not in out + err


def test_failing_or_slow_issuer_sends_nothing(monkeypatch, capfd, outbox_store):
    failed = child(f"import sys; sys.stdout.write({VALUE!r}); sys.exit(3)")
    status, out, err, gateway = run(
        monkeypatch, capfd, ["secret", "put", "KEY", "--from-cmd", "--", *failed]
    )
    assert status == 2 and "source_command_failed" in err and "종료 코드 3" in err
    slow = child(
        f"import sys, time; sys.stdout.write({VALUE!r}); sys.stdout.flush(); time.sleep(30)"
    )
    status, out2, err2, gateway2 = run(
        monkeypatch, capfd, ["secret", "put", "KEY", "--timeout", "1", "--from-cmd", "--", *slow]
    )
    assert status == 2 and "source_command_timeout" in err2
    huge = child("import sys; sys.stdout.write('v' * 300000)")
    status, out3, err3, gateway3 = run(
        monkeypatch, capfd, ["secret", "put", "KEY", "--from-cmd", "--", *huge]
    )
    assert status == 2 and "secret_value_too_large" in err3
    assert not (gateway.calls or gateway2.calls or gateway3.calls)
    assert VALUE not in out + err + out2 + err2 + out3 + err3
    # What the failed and the slow issuer printed is kept sealed for --resume.
    assert "봉인" in err and "봉인" in err2 and "봉인" not in err3
    assert len(secret_cli.open_outbox().entries()) == 2
    assert_sealed(outbox_store, VALUE)


def test_terminal_stdin_is_refused(monkeypatch, capfd):
    class Terminal(io.BytesIO):
        def isatty(self):
            return True

    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(Terminal(VALUE.encode())))
    status, out, err, gateway = run(monkeypatch, capfd, ["secret", "put", "KEY", "--stdin"])
    assert status == 2 and err.strip() == "두루마리: secret_stdin_requires_pipe"
    assert not gateway.calls


def test_server_rejection_and_unexpected_receipt_never_echo(monkeypatch, capfd):
    from durumari_mcp.project_gateway import ContextFailure

    class Rejecting(Gateway):
        def context_request(self, path, body=None, **kwargs):
            raise ContextFailure(409, {"code": "label_exists", "message": VALUE})

    status, out, err, _ = run(
        monkeypatch,
        capfd,
        ["secret", "put", "KEY", "--stdin"],
        stdin=VALUE.encode(),
        gateway=Rejecting(),
    )
    assert status == 2 and err.strip().endswith("두루마리: label_exists")
    status, out2, err2, _ = run(
        monkeypatch,
        capfd,
        ["secret", "put", "KEY", "--stdin"],
        stdin=VALUE.encode(),
        gateway=Gateway({"status": "created", "label": "OTHER", "value": VALUE}),
    )
    assert status == 2 and err2.strip().endswith("두루마리: invalid_secret_receipt")
    # Both rejected values stay sealed for --resume rather than being lost.
    assert "봉인" in err and "봉인" in err2
    assert VALUE not in out + err + out2 + err2


@pytest.mark.parametrize("platform", ["win32", "darwin", "linux"])
def test_put_never_touches_os_credential_stores_or_local_files(
    monkeypatch, capfd, tmp_path, platform, outbox_store
):
    """A put that succeeds writes no store entry and no file (the outbox is only read)."""
    from durumari_mcp import credentials, project_credentials, skill_cli

    def forbidden():
        raise AssertionError("secret put must not open an OS credential store")

    for module in (credentials, project_credentials, skill_cli):
        monkeypatch.setattr(module, "os_store", forbidden)
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData"))
    monkeypatch.chdir(tmp_path)
    code, out, err, _ = run(
        monkeypatch, capfd, ["secret", "put", "KEY", "--stdin"], stdin=VALUE.encode()
    )
    assert code == 0, err
    assert list(tmp_path.rglob("*")) == [] and outbox_store.writes == []


def test_read_commands_use_value_free_routes(monkeypatch, capfd):
    gateway = Gateway({"items": []})
    for argv, path in [
        (["secret", "list"], "/api/v2/agent/secrets"),
        (["secret", "list", "--after", SECRET_ID], "/api/v2/agent/secrets?after=" + SECRET_ID),
        (["secret", "info", SECRET_ID], "/api/v2/agent/secrets/" + SECRET_ID),
        (["secret", "status", OPERATION_ID], "/api/v2/agent/secrets/operations/" + OPERATION_ID),
    ]:
        code, out, err, _ = run(monkeypatch, capfd, argv, gateway=gateway)
        assert code == 0, err
        assert gateway.calls[-1] == (path, None, "GET")
    code, out, err, _ = run(monkeypatch, capfd, ["secret", "info", "../x"], gateway=gateway)
    assert code == 2 and len(gateway.calls) == 4


@pytest.mark.parametrize(
    "path,allowed",
    [
        ("/api/v2/agent/secrets", True),
        ("/api/v2/agent/secrets?after=" + SECRET_ID, True),
        ("/api/v2/agent/secrets/" + SECRET_ID, True),
        ("/api/v2/agent/secrets/operations/" + OPERATION_ID, True),
        ("/api/v2/agent/secrets/" + SECRET_ID + "/reveal", False),
        ("/api/v2/agent/secrets/operations/" + OPERATION_ID + "/approve", False),
        ("/api/v2/agent/secrets/keys", True),
        ("/api/v2/agent/secrets/keys/" + OPERATION_ID, True),
        ("/api/v2/agent/secrets/keys/" + OPERATION_ID + "/decision", False),
        ("/api/v2/projects/project/skill-secrets", False),
    ],
)
def test_gateway_allows_only_the_agent_secret_routes(
    project_store, tmp_path, monkeypatch, path, allowed
):
    from test_context_v2_adapter import context_profile

    from durumari_mcp.project_credentials import save_project_profile
    from durumari_mcp.project_gateway import ProjectGateway

    monkeypatch.chdir(tmp_path)
    save_project_profile("synthetic", context_profile(tmp_path))
    gateway = ProjectGateway("synthetic", "mcp", root=tmp_path / "state")
    seen = []
    gateway.transport.request = lambda route, **kwargs: seen.append(route) or {"ok": True}
    if allowed:
        assert gateway.context_request(path) == {"ok": True} and seen == [path]
    else:
        with pytest.raises(AdapterError, match="invalid_project_operation"):
            gateway.context_request(path, {}, method="POST")
        assert seen == []


class Operations:
    def __init__(self):
        self.calls = []

    def read(self, suffix="", **query):
        return {}

    def mutate(self, method, suffix, body, key):
        return {}

    def operation(self, key):
        return {}

    def status(self):
        return {}

    def policies(self, after=None):
        return {}

    def secrets(self, suffix="", **query):
        self.calls.append((suffix, query))
        return {"items": [{"id": SECRET_ID, "label": "GH_TOKEN"}], "next_after": None}


@pytest.mark.anyio
async def test_mcp_secret_tools_are_read_only_titled_and_take_no_value():
    operations = Operations()
    async with Client(create_context_server(operations)) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
        for name in ("durumari_secret_list", "durumari_secret_status"):
            tool = tools[name]
            assert tool.title and tool.annotations.title == tool.title
            assert tool.annotations.read_only_hint and not tool.annotations.destructive_hint
            assert not {"value", "secret", "token", "password"} & set(
                tool.input_schema.get("properties", {})
            )
        assert tools["durumari_secret_list"].title == "List secret names and metadata"
        assert "never returns a secret value" in tools["durumari_secret_list"].description.lower()
        listed = await client.call_tool("durumari_secret_list", {})
        assert json.loads(listed.content[0].text)["items"][0]["label"] == "GH_TOKEN"
        await client.call_tool("durumari_secret_list", {"secret_id": SECRET_ID})
        await client.call_tool("durumari_secret_status", {"operation_id": OPERATION_ID})
        assert operations.calls == [
            ("", {"after": ""}),
            ("/" + SECRET_ID, {}),
            ("/operations/" + OPERATION_ID, {}),
        ]
        rejected = await client.call_tool(
            "durumari_secret_list", {"secret_id": SECRET_ID, "value": VALUE}
        )
        assert rejected.is_error and VALUE not in json.dumps(rejected.model_dump(mode="json"))
        bad = await client.call_tool("durumari_secret_status", {"operation_id": "../approve"})
        assert bad.is_error and len(operations.calls) == 3


class LocalOperations(Operations):
    """A local plugin connection: it can show the secure screen of a waiting target (#467)."""

    def secret_target_links(self, target_ids):
        from durumari_mcp.secret_use import target_approval_card

        self.calls.append(("targets", list(target_ids)))
        return target_approval_card("https://app.durumari.test", PROJECT_ID, target_ids)


def test_the_waiting_target_card_reads_each_state_back_without_values():
    # #468: the card shows what the value-free read path says; what it cannot read stays
    # "approval_required", and nothing in the card decides or carries a value.
    from durumari_mcp.credentials import AdapterError
    from durumari_mcp.secret_use import local_target_reader, target_approval_card

    first, second, third = (
        "33333333-3333-4333-8333-333333333333",
        "44444444-4444-4444-8444-444444444444",
        "55555555-5555-4555-8555-555555555555",
    )
    states = {first: "approved", second: "expired"}

    def read(target_id):
        if target_id not in states:
            raise AdapterError("target_not_found")
        return states[target_id]

    origin = "https://app.durumari.test"
    card = target_approval_card(origin, PROJECT_ID, [first, second, third], read)
    assert card["state"] == "approval_required" and card["count"] == 3
    assert [item["state"] for item in card["items"]] == [
        "approved",
        "approval_required",
        "approval_required",
    ]
    assert all(set(item) == {"id", "state", "secure_url"} for item in card["items"])
    assert target_approval_card(origin, PROJECT_ID, [first], read)["state"] == "approved"
    states[second] = "denied"
    assert target_approval_card(origin, PROJECT_ID, [first, second], read)["state"] == "denied"

    # The folder connection's own read path; a server before #468 (404) reads nothing.
    asked = []

    class Folder:
        def context_request(self, path):
            asked.append(path)
            return {"target_id": first, "state": "approved"}

    class NoStore:
        def get_password(self, service, account):
            return None

    import durumari_mcp.cli_device as cli_device

    original = cli_device.os_store
    cli_device.os_store = lambda: NoStore()
    try:
        reader = local_target_reader(origin, PROJECT_ID, Folder())
        assert reader(first) == "approved"
        assert reader(second) is None  # an answer for another target is not believed
    finally:
        cli_device.os_store = original
    assert asked[0] == "/api/v2/agent/secret-devices/targets/" + first


@pytest.mark.anyio
async def test_secret_status_shows_waiting_targets_only_on_a_local_connection():
    first, second = "33333333-3333-4333-8333-333333333333", "44444444-4444-4444-8444-444444444444"
    async with Client(create_context_server(Operations())) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
        assert "target_ids" not in tools["durumari_secret_status"].input_schema["properties"]
    operations = LocalOperations()
    async with Client(create_context_server(operations)) as client:
        tools = {tool.name: tool for tool in (await client.list_tools()).tools}
        status = tools["durumari_secret_status"]
        assert {"operation_id", "target_ids"} <= set(status.input_schema["properties"])
        assert status.annotations.read_only_hint and "보안 화면 열기" in status.description
        shown = await client.call_tool("durumari_secret_status", {"target_ids": [first, second]})
        card = json.loads(shown.content[0].text)
        base = f"https://app.durumari.test/projects/{PROJECT_ID}/secrets/targets/"
        assert card["kind"] == "target_approval" and card["count"] == 2
        assert [item["secure_url"] for item in card["items"]] == [base + first, base + second]
        await client.call_tool("durumari_secret_status", {"operation_id": OPERATION_ID})
        assert operations.calls == [
            ("targets", [first, second]),
            ("/operations/" + OPERATION_ID, {}),
        ]
        for arguments in (
            {},
            {"operation_id": OPERATION_ID, "target_ids": [first]},
            {"target_ids": ["../approve"]},
            {"target_ids": [first] * 21},
        ):
            refused = await client.call_tool("durumari_secret_status", arguments)
            assert refused.is_error
        assert len(operations.calls) == 2


def test_target_approval_card_stays_on_the_connection_server():
    from durumari_mcp.secret_use import target_approval_card

    target = "33333333-3333-4333-8333-333333333333"
    card = target_approval_card("https://app.durumari.test/", PROJECT_ID, [target, target])
    assert card["items"] == [
        {
            "id": target,
            "state": "approval_required",
            "secure_url": f"https://app.durumari.test/projects/{PROJECT_ID}/secrets/targets/{target}",
        }
    ]
    for bad in (["../x"], [], ["33333333-3333-4333-8333-33333333333" + str(i) for i in range(21)]):
        with pytest.raises(AdapterError):
            target_approval_card("https://app.durumari.test", PROJECT_ID, bad)
    with pytest.raises(AdapterError):
        target_approval_card("https://app.durumari.test", "../other", [target])


@pytest.mark.anyio
async def test_secret_tools_are_hidden_and_refused_per_request():
    operations = Operations()
    allowed = {"value": False}
    server = create_context_server(operations, secret_tools=lambda: allowed["value"])
    async with Client(server) as client:
        names = {tool.name for tool in (await client.list_tools()).tools}
        assert "durumari_context_search" in names and not any("secret" in n for n in names)
        refused = await client.call_tool("durumari_secret_list", {})
        assert json.loads(refused.content[0].text) == {"error": {"code": "tool_unavailable"}}
        assert operations.calls == []
        allowed["value"] = True
        names = {tool.name for tool in (await client.list_tools()).tools}
        assert {"durumari_secret_list", "durumari_secret_status"} <= names


def test_replace_sends_flag_and_prints_only_the_secure_link(monkeypatch, capfd):
    result = {
        "status": "approval_required",
        "label": "GH_TOKEN",
        "operation_id": OPERATION_ID,
        "project_id": "project",
        "state": "ready_for_review",
        "secure_url": "https://durumari.example/secure/secret-operations/" + OPERATION_ID,
        "expires_at": "2026-10-18T00:00:00+00:00",
    }
    code, out, err, gateway = run(
        monkeypatch,
        capfd,
        ["secret", "put", "GH_TOKEN", "--stdin", "--replace"],
        stdin=VALUE.encode(),
        gateway=Gateway(result),
    )
    assert code == 0, err
    assert out.startswith("교체 승인 필요: GH_TOKEN") and OPERATION_ID in out
    assert gateway.calls[0][1]["replace"] is True
    assert VALUE not in out + err


def test_replace_refuses_a_direct_created_receipt(monkeypatch, capfd):
    code, out, err, _ = run(
        monkeypatch,
        capfd,
        ["secret", "put", "KEY", "--stdin", "--replace"],
        stdin=VALUE.encode(),
    )
    assert code == 2 and err.strip().endswith("두루마리: invalid_secret_receipt")
    assert VALUE not in out + err


def test_label_exists_without_replace_hints_at_replace(monkeypatch, capfd):
    from durumari_mcp.project_gateway import ContextFailure

    class Rejecting(Gateway):
        def context_request(self, path, body=None, **kwargs):
            raise ContextFailure(409, {"code": "label_exists"})

    code, out, err, gateway = run(
        monkeypatch,
        capfd,
        ["secret", "put", "KEY", "--stdin"],
        stdin=VALUE.encode(),
        gateway=Rejecting(),
    )
    assert code == 2 and "--replace" in err and "두루마리: label_exists" in err
    assert VALUE not in out + err


def test_token_secret_replace_hints_at_the_secure_screen(monkeypatch, capfd):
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
    # The hint now says how to ask from the terminal (#389).
    assert code == 2 and "--kind token" in err and "두루마리: token_metadata_required" in err
    assert VALUE not in out + err


# Outbox, --resume, --field and --capture-stderr (#303) ----------------------------------

SECOND = "synthetic-org-token-0c4d2b9e81"
OTHER = "synthetic-unpicked-secret-5e6f"


def assert_sealed(store, *values):
    """No value, in any common encoding, in anything ever written to the store."""
    import base64

    from durumari_mcp.secret_redact import variants

    written = [str(part) for write in store.writes for part in write]
    written += [str(part) for item in store.items.items() for part in (*item[0], item[1])]
    patterns = [p.decode() for p in variants(values)]
    for value in values:
        for raw in (value, value + "\n"):
            patterns.append(base64.b64encode(raw.encode()).decode().rstrip("="))
    for text in written:
        for pattern in patterns:
            assert pattern not in text


class Failing(Gateway):
    """Fails the first `failures` uploads, then accepts."""

    def __init__(self, failures=1, *, labels=None):
        super().__init__()
        self.failures, self.labels = failures, labels

    def context_request(self, path, body=None, *, method="GET", idempotency_key=None):
        from durumari_mcp.project_gateway import ContextFailure

        if self.failures and (self.labels is None or body["label"] in self.labels):
            self.failures -= 1
            self.calls.append((path, dict(body), method))
            raise ContextFailure(503, {"code": "service_unavailable", "message": VALUE})
        return super().context_request(path, body, method=method)


def json_issuer(document, *, code=0):
    return child(f"import json, sys; print(json.dumps({document!r})); sys.exit({code})")


def test_upload_failure_keeps_value_sealed_and_resume_stores_the_same_request(
    monkeypatch, capfd, tmp_path, outbox_store
):
    monkeypatch.chdir(tmp_path)
    gateway = Failing()
    code, out, err, _ = run(
        monkeypatch,
        capfd,
        ["secret", "put", "OPENAI_API_KEY", "--stdin"],
        stdin=VALUE.encode() + b"\n",
        gateway=gateway,
    )
    assert code == 2 and "service_unavailable" in err
    assert "봉인" in err and "--resume" in err
    [(_, first, _)] = gateway.calls
    assert_sealed(outbox_store, VALUE)
    assert VALUE not in out + err and list(tmp_path.rglob("*")) == []

    # A later put notices what is still waiting, without touching it.
    code, out, err, _ = run(
        monkeypatch, capfd, ["secret", "put", "OTHER_KEY", "--stdin"], stdin=b"another-value"
    )
    assert code == 0 and "보관분이 1개" in err

    retry = Gateway()
    code, out, err, _ = run(monkeypatch, capfd, ["secret", "put", "--resume"], gateway=retry)
    assert code == 0, err
    [(_, body, _)] = retry.calls
    assert body["value"] == VALUE and body["label"] == "OPENAI_API_KEY"
    assert body["request_key"] == first["request_key"]
    assert out == f"저장됨: OPENAI_API_KEY (revision 1, id {SECRET_ID})\n"
    assert VALUE not in out + err
    # Stored: the record, its index and the outbox key are all gone.
    assert outbox_store.items == {}
    code, out, err, _ = run(monkeypatch, capfd, ["secret", "put", "--resume"])
    assert code == 2 and err.strip().endswith("두루마리: secret_outbox_empty")


def test_failed_issuer_output_is_kept_and_resumable(monkeypatch, capfd, outbox_store):
    failed = child(f"import sys; sys.stdout.write({VALUE!r}); sys.exit(4)")
    code, out, err, gateway = run(
        monkeypatch,
        capfd,
        ["secret", "put", "KEY", "--request-key", "issue-303:attempt", "--from-cmd", "--", *failed],
    )
    assert code == 2 and "source_command_failed" in err and not gateway.calls
    assert_sealed(outbox_store, VALUE)
    code, out, err, gateway = run(
        monkeypatch, capfd, ["secret", "put", "KEY", "--resume", "--request-key", "nope"]
    )
    assert code == 2 and "secret_outbox_empty" in err and not gateway.calls
    code, out, err, gateway = run(
        monkeypatch,
        capfd,
        ["secret", "put", "KEY", "--resume", "--request-key", "issue-303:attempt"],
    )
    assert code == 0, err
    [(_, body, _)] = gateway.calls
    assert body == {"label": "KEY", "value": VALUE, "request_key": "issue-303:attempt"}
    assert VALUE not in out + err


def test_field_stores_several_json_keys_and_masks_the_rest(monkeypatch, capfd, outbox_store):
    document = {
        "id": "key_live_19",
        "secret": VALUE,
        "org": {"token": SECOND, "scopes": ["read", "write"]},
        "note": OTHER,
        "uses": 1234567,
        "active": True,
    }
    code, out, err, gateway = run(
        monkeypatch,
        capfd,
        [
            "secret",
            "put",
            "--from-cmd",
            "--field",
            "OPENAI_API_KEY=$.secret",
            "--field",
            "ORG_TOKEN=.org.token",
            "--json",
            "--",
            *json_issuer(document),
        ],
    )
    assert code == 0, err
    sent = {body["label"]: body for _, body, _ in gateway.calls}
    assert sent["OPENAI_API_KEY"]["value"] == VALUE and sent["ORG_TOKEN"]["value"] == SECOND
    keys = {body["request_key"] for body in sent.values()}
    assert len(keys) == 2 and all(key.startswith("secret-put:") for key in keys)
    assert [item["label"] for item in json.loads(out)["items"]] == ["OPENAI_API_KEY", "ORG_TOKEN"]
    # The rest of the output: its shape stays readable, every value is hidden.
    assert "<저장: OPENAI_API_KEY>" in err and "<저장: ORG_TOKEN>" in err
    assert '"scopes"' in err and "<가림 4자>" in err and "<가림 숫자>" in err and "true" in err
    for shown in (VALUE, SECOND, OTHER, "key_live_19", "1234567", "read"):
        assert shown not in out + err
    assert outbox_store.writes == []


def test_field_partial_failure_resumes_only_the_missing_one(monkeypatch, capfd, outbox_store):
    document = {"secret": VALUE, "org": {"token": SECOND}}
    argv = ["--field", "A_KEY=$.secret", "--field", "B_KEY=$.org.token"]
    gateway = Failing(labels={"B_KEY"})
    code, out, err, _ = run(
        monkeypatch,
        capfd,
        ["secret", "put", "--from-cmd", *argv, "--", *json_issuer(document)],
        gateway=gateway,
    )
    assert code == 2 and out.startswith("저장됨: A_KEY") and "B_KEY" in err and "봉인" in err
    failed_key = gateway.calls[-1][1]["request_key"]
    assert_sealed(outbox_store, VALUE, SECOND)
    retry = Gateway()
    code, out, err, _ = run(monkeypatch, capfd, ["secret", "put", "--resume"], gateway=retry)
    assert code == 0, err
    [(_, body, _)] = retry.calls
    assert (body["label"], body["value"], body["request_key"]) == ("B_KEY", SECOND, failed_key)
    assert VALUE not in out + err and SECOND not in out + err and outbox_store.items == {}


def test_wrong_field_path_keeps_output_and_resume_picks_again(monkeypatch, capfd, outbox_store):
    document = {"data": {"api_key": VALUE}}
    code, out, err, gateway = run(
        monkeypatch,
        capfd,
        ["secret", "put", "--from-cmd", "--field", "KEY=$.api_key", "--", *json_issuer(document)],
    )
    assert code == 2 and "secret_field_missing" in err and not gateway.calls
    assert '"data"' in err and '"api_key"' in err and VALUE not in out + err
    assert_sealed(outbox_store, VALUE)
    code, out, err, gateway = run(
        monkeypatch, capfd, ["secret", "put", "--resume", "--field", 'KEY=$["data"]["api_key"]']
    )
    assert code == 0, err
    [(_, body, _)] = gateway.calls
    assert body["value"] == VALUE and VALUE not in out + err and outbox_store.items == {}


def test_capture_stderr_holds_and_masks_the_issuer_stderr(monkeypatch, capfd):
    script = (
        "import sys; sys.stderr.write('issued ' + "
        f"{VALUE!r} + ' for you\\n'); sys.stdout.write({VALUE!r})"
    )
    code, out, err, gateway = run(
        monkeypatch,
        capfd,
        ["secret", "put", "KEY", "--from-cmd", "--capture-stderr", "--", *child(script)],
    )
    assert code == 0, err
    assert "issued [REDACTED] for you" in err and VALUE not in out + err
    assert gateway.calls[0][1]["value"] == VALUE
    document = {"key": VALUE, "other": OTHER}
    script = f"import json, sys; sys.stderr.write({OTHER!r}); print(json.dumps({document!r}))"
    code, out, err, _ = run(
        monkeypatch,
        capfd,
        [
            "secret",
            "put",
            "--from-cmd",
            "--capture-stderr",
            "--field",
            "K=$.key",
            "--",
            *child(script),
        ],
    )
    assert code == 0, err
    assert "[REDACTED]" in err and OTHER not in out + err and VALUE not in out + err


def test_outbox_expires_and_says_what_was_discarded(monkeypatch, capfd, outbox_store):
    import time

    from durumari_mcp import secret_cache

    code, *_ = run(
        monkeypatch,
        capfd,
        ["secret", "put", "KEY", "--stdin"],
        stdin=VALUE.encode(),
        gateway=Failing(),
    )
    assert code == 2 and outbox_store.items
    later = time.time() + secret_cache.OUTBOX_SECONDS + 1
    monkeypatch.setattr(secret_cache.time, "time", lambda: later)
    code, out, err, _ = run(
        monkeypatch, capfd, ["secret", "put", "OTHER", "--stdin"], stdin=b"fresh-value"
    )
    assert code == 0, err
    assert "보관 기간(3일)이 지나" in err and "KEY" in err and VALUE not in out + err
    assert outbox_store.items == {}


def test_resume_discard_deletes_without_storing(monkeypatch, capfd, outbox_store):
    run(
        monkeypatch,
        capfd,
        ["secret", "put", "KEY", "--stdin"],
        stdin=VALUE.encode(),
        gateway=Failing(),
    )
    code, out, err, gateway = run(monkeypatch, capfd, ["secret", "put", "--resume", "--discard"])
    assert code == 0 and out.startswith("폐기됨: 보관 ") and not gateway.calls
    assert outbox_store.items == {}


def test_resume_replace_switches_to_a_new_replace_request(monkeypatch, capfd):
    from durumari_mcp.project_gateway import ContextFailure

    class Exists(Gateway):
        def context_request(self, path, body=None, **kwargs):
            self.calls.append((path, dict(body), "POST"))
            raise ContextFailure(409, {"code": "label_exists", "message": "exists"})

    first = Exists()
    code, out, err, _ = run(
        monkeypatch, capfd, ["secret", "put", "KEY", "--stdin"], stdin=VALUE.encode(), gateway=first
    )
    assert code == 2 and "--replace" in err and "봉인" in err
    approval = {
        "status": "approval_required",
        "label": "KEY",
        "operation_id": OPERATION_ID,
        "project_id": "project",
        "state": "ready_for_review",
        "secure_url": "https://durumari.example/secure/secret-operations/" + OPERATION_ID,
        "expires_at": "2026-12-08T00:00:00+00:00",
    }
    code, out, err, gateway = run(
        monkeypatch, capfd, ["secret", "put", "--resume", "--replace"], gateway=Gateway(approval)
    )
    assert code == 0, err
    [(_, body, _)] = gateway.calls
    assert body["replace"] is True and body["value"] == VALUE
    assert body["request_key"] != first.calls[0][1]["request_key"]
    assert "교체 승인 필요: KEY" in out and VALUE not in out + err


def test_outbox_store_unavailable_says_the_value_could_not_be_kept(monkeypatch, capfd):
    def unavailable():
        raise AdapterError("protected_store_unavailable")

    monkeypatch.setattr(secret_cli, "open_outbox", unavailable)
    code, out, err, _ = run(
        monkeypatch, capfd, ["secret", "put", "KEY", "--stdin"], stdin=b"ok-value"
    )
    assert code == 0, err
    code, out, err, _ = run(
        monkeypatch,
        capfd,
        ["secret", "put", "KEY", "--stdin"],
        stdin=VALUE.encode(),
        gateway=Failing(),
    )
    assert code == 2 and "보관하지 못했습니다" in err and "다시 발급" in err
    assert VALUE not in out + err


@pytest.mark.parametrize(
    "argv,code",
    [
        (["secret", "put", "KEY", "--stdin", "--field", "A=$.a"], "invalid_command_arguments"),
        (["secret", "put", "KEY", "--stdin", "--capture-stderr"], "invalid_command_arguments"),
        (["secret", "put", "KEY", "--stdin", "--discard"], "invalid_command_arguments"),
        (["secret", "put", "--stdin"], "invalid_command_arguments"),
        (["secret", "put", "--resume", "--stdin"], "invalid_command_arguments"),
        (["secret", "put", "--resume", "--", "issuer"], "invalid_command_arguments"),
        (["secret", "put", "--stdin", "--field", "A"], "invalid_field"),
        (["secret", "put", "--stdin", "--field", "1A=$.a"], "invalid_field"),
        (["secret", "put", "--stdin", "--field", "A=$.a", "--field", "A=$.b"], "invalid_field"),
        (["secret", "put", "--stdin", "--field", "A=$..a"], "invalid_field_path"),
        (["secret", "put", "--stdin", "--field", "A=$"], "invalid_field_path"),
        (["secret", "put", "--stdin", "--field", f"A=$.a{VALUE} x"], "invalid_field_path"),
    ],
)
def test_new_argument_errors_never_echo_input(monkeypatch, capfd, argv, code):
    status, out, err, gateway = run(monkeypatch, capfd, argv, stdin=b"x")
    assert status == 2 and err.strip() == "두루마리: " + code
    assert not gateway.calls and VALUE not in out + err


@pytest.mark.parametrize(
    "path,segments",
    [
        ("$.a.b[0]", ("a", "b", 0)),
        (".a.b", ("a", "b")),
        ("a.b", ("a", "b")),
        ('$["a.b"][2]', ("a.b", 2)),
        ("$['x y']", ("x y",)),
        ('$["\\u0041"]', ("A",)),
    ],
)
def test_field_path_subset(path, segments):
    assert secret_cli.parse_path(path) == segments


def test_outbox_record_is_bound_to_its_header_and_key():
    from durumari_mcp.secret_cache import OUTBOX, PutOutbox

    store = MemoryStore()
    box = PutOutbox(store=store)
    header = {"record_id": "r1", "project_id": "p", "expires_at": 9_999_999_999, "items": []}
    box.seal(header, {"raw": VALUE})
    assert_sealed(store, VALUE)
    assert box.open("r1") == (header, {"raw": VALUE})
    record = json.loads(store.items[(OUTBOX, "record:r1#0")])
    record["header"]["expires_at"] = 9_999_999_999 + 1  # extended expiry: refused
    store.items[(OUTBOX, "record:r1#0")] = json.dumps(record)
    import hashlib

    text = json.dumps(record)
    store.items[(OUTBOX, "record:r1")] = json.dumps(
        {"parts": 1, "sha256": hashlib.sha256(text.encode()).hexdigest()}
    )
    with pytest.raises(AdapterError, match="secret_outbox_invalid"):
        box.open("r1")
    box.discard("r1")
    assert store.items == {}


def test_shadowing_receipt_says_why_a_person_must_approve(monkeypatch, capfd):
    result = {
        "status": "approval_required",
        "label": "GH_TOKEN",
        "operation_id": OPERATION_ID,
        "project_id": "project",
        "state": "ready_for_review",
        "secure_url": "https://durumari.example/secure/secret-operations/" + OPERATION_ID,
        "expires_at": "2026-10-18T00:00:00+00:00",
        "reason": "shadows_shared",
    }
    code, out, err, _ = run(
        monkeypatch,
        capfd,
        ["secret", "put", "GH_TOKEN", "--stdin"],
        stdin=VALUE.encode(),
        gateway=Gateway(result),
    )
    assert code == 0, err
    assert "같은 이름의 공유 비밀값" in out and result["secure_url"] in out
    code, out, err, _ = run(
        monkeypatch,
        capfd,
        ["secret", "put", "GH_TOKEN", "--stdin", "--json"],
        stdin=VALUE.encode(),
        gateway=Gateway({**result, "reason": VALUE}),
    )
    assert code == 0, err
    assert "reason" not in json.loads(out) and VALUE not in out + err
