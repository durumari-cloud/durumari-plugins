"""This computer's CLI device: what is stored, what is chosen and what is never asked."""

import argparse
import io
import json
from pathlib import Path

import pytest

from durumari_mcp import cli_device, secret_cli
from durumari_mcp.credentials import AdapterError

ORIGIN = "https://app.durumari.cloud"
PROJECT = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
DEVICE = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"
TOKEN = "mpd_" + "t" * 43


class Store:
    def __init__(self):
        self.items = {}

    def get_password(self, service, account):
        return self.items.get((service, account))

    def set_password(self, service, account, value):
        self.items[(service, account)] = value

    def delete_password(self, service, account):
        del self.items[(service, account)]


class Transport:
    def __init__(self, answer=None):
        self.sent, self.answer = [], answer

    def request(self, path, **kwargs):
        self.sent.append((path, kwargs))
        return self.answer or {"device": {"id": DEVICE, "state": "active"}, "token": TOKEN}


def test_key_is_made_once_and_kept_with_the_login_in_the_os_store_only():
    backing = Store()
    store = cli_device.DeviceStore(ORIGIN + "/", store=backing)
    assert store.load() is None and not store.signed_in()
    first, keys = store.keys()
    again, _ = store.keys()
    assert first == again and set(keys.public()) == {"signing_key", "encryption_key"}
    [(service, _)] = backing.items
    assert service == cli_device.SERVICE
    # Another server never sees this server's key.
    assert cli_device.DeviceStore("https://preview.durumari.cloud", store=backing).load() is None
    assert store.clear() is True and store.clear() is False


def test_exchange_remembers_only_a_well_formed_login():
    backing = Store()
    store = cli_device.DeviceStore(ORIGIN, store=backing)
    transport = Transport()
    added = cli_device.add_with_code(transport, store, "abcd-efgh jkmn")
    assert added["id"] == DEVICE and store.signed_in()
    path, sent = transport.sent[0]
    body = sent["body"]
    assert path == cli_device.ROOT and sent["method"] == "POST" and "token" not in sent
    assert body["code"] == "ABCDEFGHJKMN" and "code_verifier" not in body
    assert body["platform"] == cli_device.platform_name() and body["name"]
    assert len(body["signature"]) == 88
    for answer in (
        {"device": {"id": DEVICE, "state": "active"}, "token": "mpa_" + "t" * 43},
        {"device": {"id": DEVICE, "state": "revoked"}, "token": TOKEN},
        {"device": {"id": "not-an-id", "state": "active"}, "token": TOKEN},
    ):
        fresh = cli_device.DeviceStore(ORIGIN, store=Store())
        with pytest.raises(AdapterError, match="invalid_device_receipt"):
            cli_device.add_with_code(Transport(answer), fresh, "ABCDEFGHJKMN")
        assert not fresh.signed_in()
    with pytest.raises(AdapterError, match="invalid_device_code"):
        cli_device.add_with_code(transport, store, "too short")


def test_code_shown_in_the_terminal_matches_the_approval_page_rule():
    public = {"signing_key": "s" * 44, "encryption_key": "e" * 44}
    shown = cli_device.device_code(public)
    assert len(shown) == 19 and shown.count(" ") == 3
    import hashlib

    whole = hashlib.sha256(("s" * 44 + "e" * 44).encode()).hexdigest()
    assert shown.replace(" ", "") == whole[:16]


def test_a_terminal_without_a_browser_is_told_what_to_do_and_nothing_is_sent(monkeypatch, capsys):
    monkeypatch.setenv("SSH_TTY", "/dev/pts/1")
    transport = Transport()
    with pytest.raises(AdapterError, match="device_approval_required"):
        cli_device.approve(transport, cli_device.DeviceStore(ORIGIN, store=Store()))
    assert transport.sent == []
    assert "device add" in capsys.readouterr().err


def test_gateway_accepts_only_device_routes(tmp_path):
    backing = Store()
    store = cli_device.DeviceStore(ORIGIN, store=backing)
    data, _ = store.keys()
    store.save({**data, "device_id": DEVICE, "token": TOKEN})
    transport = Transport({"items": []})
    gateway = cli_device.DeviceGateway(
        ORIGIN, PROJECT, tmp_path, store=backing, transport=transport
    )
    assert gateway.profile.connection_id == "device:" + DEVICE
    assert gateway.listing_path() == f"{cli_device.ROOT}/secrets?project_id={PROJECT}&limit=50"
    gateway.context_request(gateway.listing_path())
    _, sent = transport.sent[0]
    assert sent["scheme"] == "Bearer" and sent["token"].get_secret_value() == TOKEN
    for path in ("/api/v2/agent/secrets", "/api/v2/agent/context/secrets", cli_device.ROOT):
        with pytest.raises(AdapterError, match="invalid_project_operation"):
            gateway.context_request(path)
    with pytest.raises(AdapterError, match="invalid_context_target"):
        cli_device.DeviceGateway(
            ORIGIN, "not-a-project", tmp_path, store=backing, transport=transport
        )


def args_for(tmp_path: Path, **extra):
    return argparse.Namespace(
        workspace=str(tmp_path),
        profile=None,
        project=None,
        server=None,
        secret_action="run",
        child_command=["--", "npm", "run", "deploy"],
        template=None,
        **extra,
    )


def test_a_folder_without_a_connection_uses_the_device_and_must_name_its_space(
    tmp_path, monkeypatch, capsys
):
    made = {}

    def gateway(server, project, cwd, *, summary):
        made.update(server=server, project=project, cwd=cwd, summary=summary)
        return argparse.Namespace(legacy=None, cli_device=True)

    monkeypatch.setattr(cli_device, "DeviceGateway", gateway)
    with pytest.raises(AdapterError, match="project_required"):
        secret_cli.gateway_for(args_for(tmp_path))
    assert "--project" in capsys.readouterr().err
    (tmp_path / ".env.durumari").write_text(
        f"# durumari-project: {PROJECT}\nAPI_KEY=durumari://API_KEY\n", encoding="utf-8"
    )
    secret_cli.gateway_for(args_for(tmp_path))
    assert made == {
        "server": cli_device.DEFAULT_SERVER,
        "project": PROJECT,
        "cwd": tmp_path.resolve(),
        "summary": "secret run -- npm run deploy",
    }
    other = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
    explicit = args_for(tmp_path)
    explicit.project, explicit.server = other, "https://preview.durumari.cloud"
    secret_cli.gateway_for(explicit)
    assert (made["project"], made["server"]) == (other, "https://preview.durumari.cloud")


def test_the_folder_connection_path_warns_once_and_the_device_path_does_not(
    tmp_path, monkeypatch, capsys
):
    from durumari_mcp import project_credentials, project_gateway

    checked = []
    monkeypatch.setattr(
        project_credentials,
        "load_project_profile",
        lambda name: argparse.Namespace(check_workspace=checked.append),
    )
    monkeypatch.setattr(project_gateway, "ProjectGateway", lambda name, kind: ("folder", name))
    folder = args_for(tmp_path)
    folder.profile = "team"
    assert secret_cli.gateway_for(folder) == ("folder", "team")
    assert checked == [str(tmp_path.resolve())]
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and err.strip() == secret_cli.FOLDER_FALLBACK_WARNING
    assert "device add" in err and "요" in err

    monkeypatch.setattr(
        cli_device,
        "DeviceGateway",
        lambda server, project, cwd, *, summary: argparse.Namespace(legacy=None),
    )
    device = args_for(tmp_path)
    device.project = PROJECT
    secret_cli.gateway_for(device)
    assert capsys.readouterr().err == ""


def test_summary_never_carries_more_than_the_command_line(tmp_path):
    long = args_for(tmp_path)
    long.child_command = ["--", "x" * 200]
    assert len(secret_cli.summary_of(long)) == 80
    put = args_for(tmp_path)
    put.secret_action = "put"
    assert secret_cli.summary_of(put) == "secret put"
    assert json.dumps(secret_cli.summary_of(put))


def test_a_device_made_with_the_former_host_is_approved_on_the_announced_host(monkeypatch):
    """#346: the approval page opens on the host the server announces (durumari.cloud), while
    the device keeps the OS credential entry it was made with, so nothing is approved twice."""
    import threading
    import urllib.request
    from urllib.parse import parse_qs, urlsplit

    from durumari_mcp import server_aliases
    from durumari_mcp.secret_cache import digest

    monkeypatch.delenv("SSH_TTY", raising=False)
    monkeypatch.delenv("SSH_CONNECTION", raising=False)
    monkeypatch.setattr(
        server_aliases, "fetch_app_origin", lambda host: "https://app.durumari.cloud"
    )
    backing = Store()
    store = cli_device.DeviceStore("https://durumari.kr", store=backing)
    opened = []

    def opener(url):
        opened.append(url)
        query = parse_qs(urlsplit(url).query)
        callback = (
            f"http://127.0.0.1:{query['redirect_port'][0]}/callback?state={query['state'][0]}"
            "&code=" + "c" * 32
        )
        threading.Thread(target=lambda: urllib.request.urlopen(callback, timeout=5).read()).start()
        return True

    cli_device.approve(Transport(), store, opener=opener, wait=10, out=io.StringIO())
    assert opened and opened[0].startswith(
        "https://app.durumari.cloud" + cli_device.ROOT + "/authorize?"
    )
    assert "durumari.kr" not in opened[0]
    assert store.signed_in()
    assert set(backing.items) == {(cli_device.SERVICE, digest("https://durumari.kr"))}
