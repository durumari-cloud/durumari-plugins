"""`secret run`, `secret env` and the OS-store cache never print a value; synthetic only."""

import base64
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ed25519, x25519
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from durumari_mcp import cli, secret_cache, secret_cli, secret_env, secret_local
from durumari_mcp.credentials import AdapterError
from durumari_mcp.project_gateway import ContextFailure
from durumari_mcp.secret_cache import CACHE, SecretCache, get_blob, put_blob

VALUE = "synthetic-run-token-5c1e9a7f3b"
OTHER = "synthetic-db-password-2d8b6f0a4e"
NEWER = "synthetic-rotated-token-8e4a2c6b0d"
CONNECTION = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
PROJECT = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
DEVICE = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"
API = "11111111-1111-4111-8111-111111111111"
DB = "22222222-2222-4222-8222-222222222222"
DOMAIN = b"durumari-agent-secret-v1"


class Store:
    """In-memory OS store; `limit` mimics Windows Credential Manager's blob size."""

    def __init__(self, limit=None):
        self.items = {}
        self.limit = limit

    def get_password(self, service, account):
        return self.items.get((service, account))

    def set_password(self, service, account, value):
        if self.limit is not None and len(value.encode("utf-16-le")) > self.limit:
            raise RuntimeError("credential too large")
        self.items[(service, account)] = value

    def delete_password(self, service, account):
        del self.items[(service, account)]

    def text(self):
        return json.dumps({"|".join(key): value for key, value in self.items.items()})


class Server:
    """Value-free listing plus the signed-challenge, sealed-envelope delivery contract."""

    def __init__(self):
        self.secrets = {
            API: {"label": "API_KEY", "value": VALUE, "revision": 1, "policy_revision": 1},
            DB: {"label": "DB_PASSWORD", "value": OTHER, "revision": 1, "policy_revision": 1},
        }
        self.permissions = {API: ["metadata", "use_tool"], DB: ["metadata", "use_tool"]}
        self.tiers: dict[str, str] = {}
        self.env_allowed: dict[str, bool] = {}
        self.cache_seconds = 3600
        self.calls = []
        self.offline = False
        self.missing_space = False
        self.keys = None
        self.challenges = {}
        self.tamper = False
        self.deny = None
        self.deny_details = None
        # #468: the value-free state of each waiting target; None = a server before it.
        self.target_states: dict[str, str] | None = {}
        self.on_state_read = None
        self.profile = SimpleNamespace(connection_id=CONNECTION, project_id=PROJECT, workspace="")

    def context_request(self, path, body=None, *, method="GET", idempotency_key=None):
        route = path.split("?", 1)[0]
        self.calls.append((method, route))
        if self.offline:
            raise AdapterError("project_delivery_unknown")
        if self.missing_space:
            raise ContextFailure(404, {"code": "project_unavailable"})
        if route == "/api/v2/agent/secrets":
            items = []
            for secret_id, row in self.secrets.items():
                item = {
                    "id": secret_id,
                    "label": row["label"],
                    "kind": "text",
                    "revision": row["revision"],
                    "policy_revision": row["policy_revision"],
                    "owned": True,
                    "permissions": self.permissions[secret_id],
                    "expires_on": None,
                }
                if secret_id in self.tiers:
                    item["tier"] = self.tiers[secret_id]
                if secret_id in self.env_allowed:
                    item["env_allowed"] = self.env_allowed[secret_id]
                items.append(item)
            return {"items": items, "next_after": None}
        if route == "/api/v2/agent/secret-devices":
            self.keys = body
            return {"id": DEVICE, "connection_id": CONNECTION, "state": "active", "revision": 1}
        device = "/api/v2/agent/secret-devices/" + DEVICE
        if route == device + "/challenges":
            challenge_id = f"eeeeeeee-eeee-4eee-8eee-{len(self.challenges):012d}"
            message = json.dumps(
                {
                    "challenge_id": challenge_id,
                    "connection_id": CONNECTION,
                    "device_id": DEVICE,
                    "domain": DOMAIN.decode(),
                    "nonce": "n",
                    "revision": 1,
                },
                sort_keys=True,
                separators=(",", ":"),
            )
            self.challenges[challenge_id] = message
            return {"id": challenge_id, "message": message, "revision": 1}
        if route == device + "/deliveries":
            return self.deliver(body)
        if route.startswith("/api/v2/agent/secret-devices/targets/"):
            assert method == "GET" and body is None
            if self.target_states is None:
                raise ContextFailure(404, {})
            target_id = route.rsplit("/", 1)[1]
            if self.on_state_read:
                self.on_state_read(self.state_reads())
            if target_id not in self.target_states:
                raise ContextFailure(404, {"code": "target_not_found"})
            return {"target_id": target_id, "state": self.target_states[target_id]}
        raise AssertionError(route)

    def deliver(self, body):
        message = self.challenges.pop(body["challenge_id"])
        request = json.dumps(
            body["request"], sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode()
        ed25519.Ed25519PublicKey.from_public_bytes(
            base64.b64decode(self.keys["signing_key"])
        ).verify(base64.b64decode(body["signature"]), message.encode() + b"\n" + request)
        if self.deny and self.deny_details is not None:
            raise ContextFailure(403, {"code": self.deny, "details": self.deny_details})
        if self.deny:
            raise AdapterError(self.deny)
        entries = []
        for ref in body["request"]["secrets"]:
            row = self.secrets[ref["secret_id"]]
            assert (ref["revision"], ref["policy_revision"]) == (
                row["revision"],
                row["policy_revision"],
            )
            entries.append(
                {
                    "secret_id": ref["secret_id"],
                    "label": row["label"],
                    "revision": row["revision"],
                    "policy_revision": row["policy_revision"],
                    "value": row["value"],
                    "receipt_id": "r",
                }
            )
        binding = {
            "challenge_id": body["challenge_id"],
            "connection_id": CONNECTION,
            "device_id": DEVICE,
            "project_id": PROJECT,
            "request_sha256": hashlib.sha256(request).hexdigest(),
            "revision": 1,
        }
        if self.tamper:
            binding["device_id"] = API
        aad = json.dumps(binding, sort_keys=True, separators=(",", ":")).encode()
        ephemeral = x25519.X25519PrivateKey.generate()
        shared = ephemeral.exchange(
            x25519.X25519PublicKey.from_public_bytes(base64.b64decode(self.keys["encryption_key"]))
        )
        key = HKDF(hashes.SHA256(), 32, None, DOMAIN + aad).derive(shared)
        nonce = os.urandom(12)
        payload = json.dumps({"secrets": entries, "cache_seconds": self.cache_seconds}).encode()
        return {
            "algorithm": "X25519-HKDF-SHA256-AES256GCM-v1",
            "binding": binding,
            "ephemeral_key": base64.b64encode(ephemeral.public_key().public_bytes_raw()).decode(),
            "nonce": base64.b64encode(nonce).decode(),
            "ciphertext": base64.b64encode(AESGCM(key).encrypt(nonce, payload, aad)).decode(),
        }

    def deliveries(self):
        return sum(1 for _, route in self.calls if route.endswith("/deliveries"))

    def state_reads(self):
        return sum(1 for _, route in self.calls if "/targets/" in route)


@pytest.fixture
def env(monkeypatch, tmp_path):
    store = Store()
    server = Server()
    server.profile.workspace = str(tmp_path)
    monkeypatch.setattr(secret_cache, "os_store", lambda: store)
    monkeypatch.setattr(secret_cli, "gateway_for", lambda args: server)
    monkeypatch.chdir(tmp_path)
    return SimpleNamespace(store=store, server=server, root=tmp_path)


def main(monkeypatch, capfd, argv):
    monkeypatch.setattr(sys, "argv", ["durumari-mcp", *argv])
    code = 0
    try:
        cli.main()
    except SystemExit as exit:
        code = exit.code or 0
    out, err = capfd.readouterr()
    return code, out, err


def probe(**expected):
    """A child that exits 0 only when each variable has the expected value's digest."""
    digests = {k: hashlib.sha256(v.encode()).hexdigest() for k, v in expected.items()}
    script = (
        "import hashlib, json, os, sys\n"
        "want = json.loads(sys.argv[1])\n"
        "ok = all(hashlib.sha256(os.environ.get(k, '').encode()).hexdigest() == v "
        "for k, v in want.items())\n"
        "sys.exit(0 if ok else 9)"
    )
    return [sys.executable, "-c", script, json.dumps(digests)]


def assert_value_free(data, *texts):
    for value in (VALUE, OTHER, NEWER):
        assert all(value not in text for text in texts)
        for path in data.root.rglob("*"):
            if path.is_file() and path.name != ".env":
                assert value.encode() not in path.read_bytes()


# run --------------------------------------------------------------------------------


def test_run_injects_only_into_the_child_and_prints_nothing(env, monkeypatch, capfd):
    code, out, err = main(
        monkeypatch,
        capfd,
        ["secret", "run", "--env", "API_KEY", "--env", "PGPASSWORD=DB_PASSWORD", "--"]
        + probe(API_KEY=VALUE, PGPASSWORD=OTHER),
    )
    assert code == 0, err
    assert out == err == ""
    assert env.server.deliveries() == 1
    assert "API_KEY" not in os.environ and "PGPASSWORD" not in os.environ
    assert_value_free(env, out, err)
    # Device keys and cached values live only in the OS store, bound to the connection.
    services = {service for service, _ in env.store.items}
    assert services == {"DURUMARI.AgentSecretDevice.v1", CACHE}


def test_run_passes_the_child_exit_code_and_its_own_output(env, monkeypatch, capfd):
    script = "import sys; print('child output'); sys.exit(7)"
    code, out, err = main(
        monkeypatch,
        capfd,
        ["secret", "run", "--env", "API_KEY", "--", sys.executable, "-c", script],
    )
    assert code == 7
    assert out == "child output\n" and VALUE not in out + err


def test_second_run_uses_the_cache_and_a_new_version_refetches(env, monkeypatch, capfd):
    argv = ["secret", "run", "--env", "API_KEY", "--"]
    assert main(monkeypatch, capfd, argv + probe(API_KEY=VALUE))[0] == 0
    assert main(monkeypatch, capfd, argv + probe(API_KEY=VALUE))[0] == 0
    assert env.server.deliveries() == 1
    env.server.secrets[API].update(value=NEWER, revision=2)
    code, out, err = main(monkeypatch, capfd, argv + probe(API_KEY=NEWER))
    assert code == 0, err
    assert env.server.deliveries() == 2
    assert VALUE not in env.store.text()
    assert_value_free(env, out, err)


def test_after_a_replace_offline_keeps_the_old_value_only_until_online(env, monkeypatch, capfd):
    # a replace approved on the secure screen raises the revision.
    # Offline, the device cannot learn that, so the unexpired cached value is still used
    # (bounded by the cache lifetime); the first online use refetches and drops it.
    argv = ["secret", "run", "--env", "API_KEY", "--"]
    assert main(monkeypatch, capfd, argv + probe(API_KEY=VALUE))[0] == 0
    env.server.secrets[API].update(value=NEWER, revision=2)
    env.server.offline = True
    code, out, err = main(monkeypatch, capfd, argv + probe(API_KEY=VALUE))
    assert code == 0, err
    env.server.offline = False
    code, out, err = main(monkeypatch, capfd, argv + probe(API_KEY=NEWER))
    assert code == 0, err
    assert VALUE not in env.store.text()
    assert_value_free(env, out, err)


def test_grant_change_and_lost_permission_invalidate_the_cache(env, monkeypatch, capfd):
    argv = ["secret", "run", "--env", "API_KEY", "--"]
    assert main(monkeypatch, capfd, argv + probe(API_KEY=VALUE))[0] == 0
    env.server.secrets[API]["policy_revision"] = 2
    assert main(monkeypatch, capfd, argv + probe(API_KEY=VALUE))[0] == 0
    assert env.server.deliveries() == 2
    env.server.permissions[API] = ["metadata"]
    code, out, err = main(monkeypatch, capfd, argv + probe(API_KEY=VALUE))
    assert code == 2
    assert "secret_use_denied" in err and "API_KEY" in err
    assert VALUE not in env.store.text()
    assert_value_free(env, out, err)


def test_offline_uses_unexpired_cache_for_a_known_target_only(env, monkeypatch, capfd):
    argv = ["secret", "run", "--env", "API_KEY", "--"]
    assert main(monkeypatch, capfd, argv + probe(API_KEY=VALUE))[0] == 0
    env.server.offline = True
    code, out, err = main(monkeypatch, capfd, argv + probe(API_KEY=VALUE))
    assert code == 0, err
    # Another command is another target: its first use needs the server.
    other = ["secret", "run", "--env", "API_KEY", "--", "git", "--version"]
    code, out, err = main(monkeypatch, capfd, other)
    assert code == 2 and "secret_offline_unavailable" in err
    # Expired entries are removed, not used.
    cache = SecretCache(CONNECTION, PROJECT, store=env.store)
    index = cache.index()
    index[API]["expires_at"] = int(time.time()) - 1
    cache._save_index(index)
    code, out, err = main(monkeypatch, capfd, argv + probe(API_KEY=VALUE))
    assert code == 2 and "secret_offline_unavailable" in err
    assert VALUE not in env.store.text()
    assert_value_free(env, out, err)


def test_a_space_the_server_refuses_is_not_reported_as_offline(env, monkeypatch, capfd):
    # 404 project_unavailable is the server's answer for a wrong or unreadable space ID.
    # It shares its code with the client's own "server down" error, so it used to read as
    # "cannot reach the server" and even fell back to the cache.
    argv = ["secret", "run", "--env", "API_KEY", "--"] + probe(API_KEY=VALUE)
    assert main(monkeypatch, capfd, argv)[0] == 0  # fills the cache for this target
    env.server.missing_space = True
    code, out, err = main(monkeypatch, capfd, argv)
    assert code == 2 and "secret_space_unavailable" in err
    assert "secret_offline_unavailable" not in err and "--project" in err
    assert_value_free(env, out, err)
    # A lost connection still uses the cache.
    env.server.missing_space = False
    env.server.offline = True
    assert main(monkeypatch, capfd, argv)[0] == 0


def test_explicit_offline_never_calls_the_server(env, monkeypatch, capfd):
    code, out, err = main(
        monkeypatch, capfd, ["secret", "run", "--offline", "--env", "API_KEY", "--", "true"]
    )
    assert code == 2 and "secret_offline_unavailable" in err
    assert env.server.calls == []


def test_server_refusals_and_tampered_envelopes_fail_closed(env, monkeypatch, capfd):
    argv = ["secret", "run", "--env", "API_KEY", "--"] + probe(API_KEY=VALUE)
    env.server.deny = "target_approval_required"
    code, out, err = main(monkeypatch, capfd, argv)
    assert code == 2 and "target_approval_required" in err and "API_KEY" in err
    env.server.deny = None
    env.server.tamper = True
    code, out, err = main(monkeypatch, capfd, argv)
    assert code == 2 and "invalid_device_envelope" in err
    assert VALUE not in env.store.text()
    assert_value_free(env, out, err)


def test_run_reads_the_template_and_rejects_reserved_names(env, monkeypatch, capfd):
    (env.root / ".env.durumari").write_text(
        "# synthetic\nAPI_KEY=durumari://API_KEY\nMODE=development\n", encoding="utf-8"
    )
    code, out, err = main(
        monkeypatch, capfd, ["secret", "run", "--"] + probe(API_KEY=VALUE, MODE="development")
    )
    assert code == 0, err
    for name in (
        "PATH=API_KEY",
        "LD_PRELOAD=API_KEY",
        "DURUMARI_MCP_X=API_KEY",
        "DURUMARI_UV_EXECUTABLE=API_KEY",
        "1BAD",
    ):
        code, out, err = main(monkeypatch, capfd, ["secret", "run", "--env", name, "--", "true"])
        assert code == 2 and "invalid_env_name" in err
    assert_value_free(env, out, err)


def test_unknown_names_and_missing_command_are_fixed_errors(env, monkeypatch, capfd):
    code, out, err = main(monkeypatch, capfd, ["secret", "run", "--env", "NOPE", "--", "true"])
    assert code == 2 and "secret_not_found" in err and "NOPE" in err
    code, out, err = main(monkeypatch, capfd, ["secret", "run", "--env", "API_KEY"])
    assert code == 2 and "run_command_required" in err
    assert env.server.deliveries() == 0


# cache ------------------------------------------------------------------------------


def test_long_values_are_split_under_the_windows_credential_limit():
    store = Store(limit=2560)
    text = "w" * 5000 + "한글" * 300
    put_blob(store, CACHE, "value:x", text)
    assert get_blob(store, CACHE, "value:x") == text
    assert all(len(v.encode("utf-16-le")) <= 2560 for v in store.items.values())
    # A torn write (one part replaced) reads as a miss, never as another value.
    store.items[(CACHE, "value:x#1")] = "z" * 1000
    assert get_blob(store, CACHE, "value:x") is None


def test_cache_status_and_clear_show_names_only(env, monkeypatch, capfd):
    assert main(monkeypatch, capfd, ["secret", "run", "--env", "API_KEY", "--", "true"])[0] == 0
    code, out, err = main(monkeypatch, capfd, ["secret", "cache", "status"])
    assert code == 0, err
    status = json.loads(out)
    assert status["device_id"] == DEVICE
    assert [(i["label"], i["revision"], i["targets"]) for i in status["items"]] == [
        ("API_KEY", 1, 1)
    ]
    code, out, err = main(monkeypatch, capfd, ["secret", "cache", "clear", "--json"])
    assert json.loads(out) == {"status": "cleared", "removed": 1}
    assert VALUE not in env.store.text()
    assert_value_free(env, out, err)


@pytest.mark.parametrize(
    "platform,module,name",
    [
        ("win32", "keyring.backends.Windows", "WinVaultKeyring"),
        ("darwin", "keyring.backends.macOS", "Keyring"),
        ("linux", "keyring.backends.SecretService", "Keyring"),
    ],
)
def test_cache_uses_only_the_platform_os_store(monkeypatch, platform, module, name):
    import importlib
    import importlib.util

    created = []

    class Backend(Store):
        priority = 5

        def __init__(self):
            super().__init__()
            created.append(self)

    monkeypatch.setattr(sys, "platform", platform)
    if platform == "darwin" and importlib.util.find_spec("durumari_mcp.macos_credentials"):
        module = "durumari_mcp.macos_credentials"
    monkeypatch.setattr(importlib.import_module(module), name, Backend)
    SecretCache(CONNECTION, PROJECT).device_keys(create=True)
    [store] = created
    assert [service for service, _ in store.items] == ["DURUMARI.AgentSecretDevice.v1"]
    monkeypatch.setattr(sys, "platform", "freebsd")
    with pytest.raises(AdapterError, match="protected_store_unavailable"):
        SecretCache(CONNECTION, PROJECT)


# env --------------------------------------------------------------------------------


def git(root, *args):
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="git required")


def template(root, text=None):
    (root / ".env.durumari").write_text(
        text
        or "# synthetic\nexport API_KEY=durumari://API_KEY\n"
        "DB_PASSWORD='durumari://DB_PASSWORD'  # db\nMODE=development\n",
        encoding="utf-8",
    )


@needs_git
def test_env_writes_a_gitignored_owner_only_file(env, monkeypatch, capfd):
    git(env.root, "init", "-q")
    (env.root / ".gitignore").write_text(".env\n")
    template(env.root)
    code, out, err = main(monkeypatch, capfd, ["secret", "env", "--json"])
    assert code == 0, err
    receipt = json.loads(out)
    assert receipt["names"] == ["API_KEY", "DB_PASSWORD"] and receipt["gitignore"] == "ignored"
    written = (env.root / ".env").read_text(encoding="utf-8")
    assert written == (
        f"# synthetic\nexport API_KEY={VALUE}\nDB_PASSWORD={OTHER}\nMODE=development\n"
    )
    if sys.platform != "win32":
        assert stat.S_IMODE((env.root / ".env").stat().st_mode) == 0o600
    assert list(env.root.glob(".*.tmp")) == []
    assert_value_free(env, out, err)


@needs_git
def test_env_refuses_a_file_git_would_commit(env, monkeypatch, capfd):
    git(env.root, "init", "-q")
    template(env.root)
    code, out, err = main(monkeypatch, capfd, ["secret", "env"])
    assert code == 2 and "env_not_gitignored" in err
    assert not (env.root / ".env").exists()
    (env.root / ".env").write_text("TRACKED=1\n")
    git(env.root, "add", ".env")
    (env.root / ".gitignore").write_text(".env\n")
    code, out, err = main(monkeypatch, capfd, ["secret", "env", "--force"])
    assert code == 2 and "env_tracked_by_git" in err
    assert (env.root / ".env").read_text() == "TRACKED=1\n"
    assert env.server.deliveries() == 0


@needs_git
def test_env_asks_before_overwriting_and_never_follows_links(env, monkeypatch, capfd):
    git(env.root, "init", "-q")
    (env.root / ".gitignore").write_text(".env\n")
    template(env.root)
    (env.root / ".env").write_text("OLD=1\n")
    code, out, err = main(monkeypatch, capfd, ["secret", "env"])
    assert code == 2 and "env_exists_confirm_required" in err
    assert (env.root / ".env").read_text() == "OLD=1\n"
    code, out, err = main(monkeypatch, capfd, ["secret", "env", "--force"])
    assert code == 0, err
    assert VALUE in (env.root / ".env").read_text()
    if sys.platform != "win32":
        (env.root / ".env").unlink()
        (env.root / "elsewhere").write_text("keep\n")
        (env.root / ".env").symlink_to(env.root / "elsewhere")
        code, out, err = main(monkeypatch, capfd, ["secret", "env", "--force"])
        assert code == 2 and "env_output_unsafe" in err
        assert (env.root / "elsewhere").read_text() == "keep\n"
    assert_value_free(env, out, err)


@pytest.mark.parametrize(
    "text",
    [
        "URL=https://x@durumari://API_KEY\n",
        "API_KEY=durumari://API_KEY extra\n",
        "API_KEY=\"durumari://API_KEY'\n",
    ],
)
def test_partial_references_are_rejected(env, monkeypatch, capfd, text):
    template(env.root, text)
    code, out, err = main(monkeypatch, capfd, ["secret", "env", "--output", "out.env"])
    assert code == 2 and "invalid_template_line" in err and "line 1" in err
    assert env.server.calls == []


def test_dotenv_quoting_keeps_values_literal():
    assert secret_env.quote("abc-123_./:@+=") == "abc-123_./:@+="
    assert secret_env.quote("a b$HOME") == "'a b$HOME'"
    assert secret_env.quote("it's\nmulti") == '"it\'s\\nmulti"'
    assert secret_env.quote('q"\\') == "'q\"\\'"


# Values only for the shell round trip below (#568): each carries a command that, if
# the shell ran it, would create the marker file next to the rendered `.env`.
SHELL_UNSAFE = [
    "x'$(touch MARKER)",
    "x'`touch MARKER`",
    "line1\n$(touch MARKER)",
    "x'${MARKER:=$(touch MARKER)}",
    "a\r`touch MARKER`",
]
SHELL_SAFE = ["it's fine", "a b$HOME", "x$(touch MARKER)", "q\"\\'z", "tab\there's"]


@pytest.mark.parametrize("value", SHELL_UNSAFE)
def test_dotenv_refuses_values_a_shell_would_run(value):
    with pytest.raises(secret_env.UnsafeDotenvValue):
        secret_env.quote(value)
    line = secret_env.Line(text="", key="KEY", name="S", prefix="export ")
    with pytest.raises(secret_env.SecretUseError) as error:
        secret_env.render([line], {"S": value})
    assert str(error.value) == "env_value_unsafe" and error.value.names == ["S"]
    assert value not in repr(error.value)


@pytest.mark.skipif(not Path("/bin/sh").exists(), reason="needs a POSIX shell")
@pytest.mark.parametrize("value", SHELL_UNSAFE + SHELL_SAFE)
def test_sourcing_a_rendered_env_never_runs_a_command(value, tmp_path):
    # The rendered `.env` is sourced by /bin/sh the way a reader would (`set -a; . .env`):
    # no value may run a command, and a one-line value comes back unchanged.
    line = secret_env.Line(text="", key="KEY", name="S", prefix="export ")
    try:
        text = secret_env.render([line], {"S": value})
    except secret_env.SecretUseError:
        assert value in SHELL_UNSAFE
        return
    (tmp_path / ".env").write_text(text, encoding="utf-8")
    result = subprocess.run(
        ["/bin/sh", "-c", 'set -a; . ./.env; printf %s "$KEY"'],
        cwd=tmp_path,
        capture_output=True,
        env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")},
        check=True,
    )
    assert not (tmp_path / "MARKER").exists()
    if "\n" not in value and "\r" not in value:
        assert result.stdout.decode() == value


@needs_git
def test_env_refuses_a_shell_unsafe_value_without_writing(env, monkeypatch, capfd):
    git(env.root, "init", "-q")
    (env.root / ".gitignore").write_text(".env\n", encoding="utf-8")
    template(env.root, "API_KEY=durumari://API_KEY\nDB_PASSWORD=durumari://DB_PASSWORD\n")
    unsafe = "x'$(touch MARKER)"
    env.server.secrets[API]["value"] = unsafe
    code, out, err = main(monkeypatch, capfd, ["secret", "env"])
    assert code == 2 and "env_value_unsafe" in err and "API_KEY" in err
    assert "secret run" in err
    assert unsafe not in out + err
    assert not (env.root / ".env").exists()
    assert not (env.root / "MARKER").exists()


def test_env_outside_a_repository_is_allowed_and_noted(env, monkeypatch, capfd, tmp_path):
    monkeypatch.setattr(secret_env, "inside_repository", lambda directory: False)
    monkeypatch.setattr(secret_env, "git", lambda directory, *args: None)
    template(env.root, "API_KEY=durumari://API_KEY\n")
    code, out, err = main(monkeypatch, capfd, ["secret", "env"])
    assert code == 0, err
    assert "gitignore" in err
    assert (env.root / ".env").read_text() == f"API_KEY={VALUE}\n"
    # git missing inside a repository cannot prove the file is ignored.
    monkeypatch.setattr(secret_env, "inside_repository", lambda directory: True)
    code, out, err = main(monkeypatch, capfd, ["secret", "env", "--force"])
    assert code == 2 and "gitignore_check_unavailable" in err


def test_target_identity_hides_command_arguments(tmp_path):
    first = secret_env.run_target(tmp_path, ["--", "npm", "run", "deploy", "--token=x"])
    second = secret_env.run_target(tmp_path, ["npm", "test"])
    assert first == second and first.label == "run: npm"
    assert secret_env.env_target(tmp_path, tmp_path / ".env").label == "env: .env"
    assert (
        len({first.fingerprint, secret_env.env_target(tmp_path, tmp_path / ".env").fingerprint})
        == 2
    )


def test_resolved_repr_never_contains_values():
    from durumari_mcp.secret_use import Resolved

    resolved = Resolved(values={"API_KEY": VALUE})
    assert VALUE not in repr(resolved) and VALUE not in str(resolved)


def test_devices_route_is_allowed_for_the_gateway():
    import re

    from durumari_mcp import project_gateway

    source = Path(project_gateway.__file__).read_text()
    assert "secret-devices" in source
    assert re.fullmatch(
        r"/api/v2/agent/secret-devices(?:/[a-f0-9-]{36}/(?:challenges|deliveries))?",
        "/api/v2/agent/secret-devices/" + DEVICE + "/deliveries",
    )


def test_a_forgotten_device_id_re_enrolls_the_same_keys_once(env, monkeypatch, capfd):
    argv = ["secret", "run", "--env", "API_KEY", "--"] + probe(API_KEY=VALUE)
    assert main(monkeypatch, capfd, argv)[0] == 0
    first = dict(env.server.keys)
    real = env.server.context_request
    lost = {"done": False}

    def forget_once(path, body=None, *, method="GET", idempotency_key=None):
        if path.endswith("/challenges") and not lost["done"]:
            lost["done"] = True
            raise AdapterError("device_access_denied")
        return real(path, body, method=method, idempotency_key=idempotency_key)

    env.server.context_request = forget_once
    SecretCache(CONNECTION, PROJECT, store=env.store).clear()
    code, out, err = main(monkeypatch, capfd, argv)
    assert code == 0, err
    assert env.server.keys == first
    assert_value_free(env, out, err)


# redaction & tier restrictions (#30) ------------------------------------------------


def test_run_redacts_secret_raw_base64_and_url_from_stdout_and_stderr(env, monkeypatch, capfd):
    special = "synth/run+secret=value 99"
    env.server.secrets[API]["value"] = special
    script = (
        "import base64, os, sys, urllib.parse\n"
        "v = os.environ['API_KEY']\n"
        "print('raw:' + v)\n"
        "print('b64:' + base64.b64encode(v.encode()).decode())\n"
        "print('url:' + urllib.parse.quote(v, safe=''))\n"
        "print('safe:ok')\n"
        "sys.stderr.write('err:' + v + '\\n')\n"
        "u = base64.urlsafe_b64encode(v.encode()).decode().rstrip('=')\n"
        "sys.stderr.write('err_b64:' + u + '\\n')\n"
    )
    code, out, err = main(
        monkeypatch,
        capfd,
        ["secret", "run", "--env", "API_KEY", "--", sys.executable, "-c", script],
    )
    assert code == 0
    assert out == "raw:[REDACTED]\nb64:[REDACTED]\nurl:[REDACTED]\nsafe:ok\n"
    assert err == "err:[REDACTED]\nerr_b64:[REDACTED]\n"
    assert special not in out + err
    assert base64.b64encode(special.encode()).decode() not in out + err


def test_run_redacts_secret_written_in_tiny_flushed_chunks(env, monkeypatch, capfd):
    script = (
        "import os, sys\n"
        "v = 'prefix-' + os.environ['API_KEY'] + '-suffix\\n'\n"
        "for ch in v:\n"
        "    sys.stdout.write(ch)\n"
        "    sys.stdout.flush()\n"
    )
    code, out, err = main(
        monkeypatch,
        capfd,
        ["secret", "run", "--env", "API_KEY", "--", sys.executable, "-c", script],
    )
    assert code == 0, err
    assert out == "prefix-[REDACTED]-suffix\n"
    assert VALUE not in out + err


@pytest.mark.parametrize("tier", ["recovery", "runtime", "unknown"])
@needs_git
def test_env_refuses_non_development_tiers_without_delivering_or_writing(
    env, monkeypatch, capfd, tier
):
    git(env.root, "init", "-q")
    (env.root / ".gitignore").write_text(".env\n", encoding="utf-8")
    template(env.root, "API_KEY=durumari://API_KEY\n")
    env.server.tiers[API] = tier
    code, out, err = main(monkeypatch, capfd, ["secret", "env"])
    assert code == 2
    expected_code = "secret_tier_forbidden" if tier == "recovery" else "secret_env_tier_forbidden"
    assert expected_code in err and "API_KEY" in err
    assert not (env.root / ".env").exists()
    assert env.server.deliveries() == 0
    assert_value_free(env, out, err)


@needs_git
def test_env_refuses_policy_forbidden_secret_and_allows_development_tier(env, monkeypatch, capfd):
    git(env.root, "init", "-q")
    (env.root / ".gitignore").write_text(".env\n", encoding="utf-8")
    template(env.root, "API_KEY=durumari://API_KEY\n")
    env.server.tiers[API] = "development"
    env.server.env_allowed[API] = False
    code, out, err = main(monkeypatch, capfd, ["secret", "env"])
    assert code == 2 and "secret_env_tier_forbidden" in err and "API_KEY" in err
    assert not (env.root / ".env").exists()
    assert env.server.deliveries() == 0

    env.server.env_allowed[API] = True
    code, out, err = main(monkeypatch, capfd, ["secret", "env", "--json"])
    assert code == 0, err
    assert (env.root / ".env").read_text(encoding="utf-8") == f"API_KEY={VALUE}\n"


@needs_git
def test_env_offline_refuses_cached_runtime_secret(env, monkeypatch, capfd):
    git(env.root, "init", "-q")
    (env.root / ".gitignore").write_text(".env\n", encoding="utf-8")
    template(env.root, "API_KEY=durumari://API_KEY\n")
    env.server.tiers[API] = "runtime"
    # Runtime secrets may still be used via `secret run`, which may populate cache if server allows.
    assert main(monkeypatch, capfd, ["secret", "run", "--env", "API_KEY", "--", "true"])[0] == 0
    code, out, err = main(monkeypatch, capfd, ["secret", "env", "--offline"])
    assert code == 2 and "secret_env_tier_forbidden" in err and "API_KEY" in err
    assert not (env.root / ".env").exists()


def test_run_refuses_recovery_tier_and_clears_cache(env, monkeypatch, capfd):
    assert main(monkeypatch, capfd, ["secret", "run", "--env", "API_KEY", "--", "true"])[0] == 0
    assert VALUE in env.store.text()
    env.server.tiers[API] = "recovery"
    code, out, err = main(monkeypatch, capfd, ["secret", "run", "--env", "API_KEY", "--", "true"])
    assert code == 2 and "secret_tier_forbidden" in err and "API_KEY" in err
    assert VALUE not in env.store.text()
    assert_value_free(env, out, err)


def test_zero_cache_seconds_never_persists_value_in_os_store(env, monkeypatch, capfd):
    env.server.cache_seconds = 0
    code, out, err = main(
        monkeypatch, capfd, ["secret", "run", "--env", "API_KEY", "--"] + probe(API_KEY=VALUE)
    )
    assert code == 0, err
    assert VALUE not in env.store.text()
    assert SecretCache(CONNECTION, PROJECT, store=env.store).index() == {}


# #371: repository scope and requester ----------------------------------------------


def test_a_run_target_names_its_repository_and_who_asked(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDECODE", "1")
    first = secret_env.run_target(tmp_path, ["python3", "x.py"], scope="git:abc")
    second = secret_env.run_target(tmp_path, ["sh", "-c", "true"], scope="git:abc")
    elsewhere = secret_env.run_target(tmp_path, ["python3"], scope="git:other")
    body = first.request()
    assert body["scope"] == {
        "fingerprint": first.scope_fingerprint,
        "label": "git: " + tmp_path.name,
    }
    assert body["requester"] == "Claude Code · " + tmp_path.name
    # Every command of one repository shares its scope; another repository does not.
    assert first.scope_fingerprint == second.scope_fingerprint != elsewhere.scope_fingerprint
    # The command's own identity is unchanged, so earlier approvals still match.
    assert first.fingerprint == secret_env.Target.of("run", "git:abc", "python3").fingerprint
    assert set(first.bare().request()) == {"kind", "fingerprint", "label"}
    # `.env` files are approved one by one: no repository scope.
    assert "scope" not in secret_env.env_target(tmp_path, tmp_path / ".env").request()


@pytest.mark.parametrize(
    "remote",
    [
        "https://user:synthetic-token@github.com/acme/app.git",
        "git@github.com:acme/app.git",
        "ssh://git@example.org:2222/acme/app",
    ],
)
def test_the_repository_label_drops_host_and_credentials(tmp_path, remote):
    if shutil.which("git") is None:
        pytest.skip("git required")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "remote", "add", "origin", remote], check=True)
    assert secret_env.repository_name(tmp_path) == "acme/app"
    assert secret_env.scope_label(tmp_path, "git:abc") == "git: acme/app"


def test_an_older_server_is_asked_again_without_the_new_fields(env, monkeypatch, capfd):
    seen = []
    deliver = env.server.deliver

    def old_server(body):
        target = body["request"]["target"]
        seen.append(sorted(target))
        if "scope" in target or "requester" in target:
            # Request validation refuses unknown fields before the challenge is spent.
            raise ContextFailure(422, {"code": "invalid_request"})
        return deliver(body)

    monkeypatch.setattr(env.server, "deliver", old_server)
    code, out, err = main(
        monkeypatch, capfd, ["secret", "run", "--env", "API_KEY", "--"] + probe(API_KEY=VALUE)
    )
    assert code == 0, err
    assert seen == [
        ["fingerprint", "kind", "label", "requester", "scope"],
        ["fingerprint", "kind", "label"],
    ]


TARGET = "33333333-3333-4333-8333-333333333333"
SECOND = "44444444-4444-4444-8444-444444444444"
SECURE = f"https://app.durumari.test/projects/{PROJECT}/secrets/targets/"


@pytest.fixture
def waiting(env, monkeypatch):
    """A first use the server refuses with the secure-screen link of each waiting target."""
    opened = []
    env.server.deny = "target_approval_required"
    env.server.deny_details = {
        "target_id": TARGET,
        "state": "pending",
        "interpreter": False,
        "secure_url": SECURE + TARGET,
        "target_ids": [TARGET, SECOND],
    }
    monkeypatch.setattr("durumari_mcp.cli_device.can_open_browser", lambda: True)
    monkeypatch.setattr("webbrowser.open", lambda url: opened.append(url) or True)
    return opened


def test_first_use_prints_and_opens_every_secure_screen_link(env, waiting, monkeypatch, capfd):
    code, out, err = main(
        monkeypatch, capfd, ["secret", "run", "--env", "API_KEY", "--"] + probe(API_KEY=VALUE)
    )
    assert code == 2 and "target_approval_required" in err and "API_KEY" in err
    for target in (TARGET, SECOND):
        assert f"보안 화면에서 확인·승인해 주세요: {SECURE}{target}" in err
    assert waiting == [SECURE + TARGET, SECURE + SECOND]
    # Run by an Agent (no terminal): the MCP tool that shows the same button is named.
    assert f'durumari_secret_status(target_ids=["{TARGET}", "{SECOND}"])' in err
    assert err.count("API_KEY") == 1 and err.count("처음 쓰는 비밀값") == 1
    assert_value_free(env, out, err)


def test_no_open_and_headless_print_the_link_without_a_browser(env, waiting, monkeypatch, capfd):
    argv = ["secret", "run", "--no-open", "--env", "API_KEY", "--", "true"]
    code, out, err = main(monkeypatch, capfd, argv)
    assert code == 2 and SECURE + TARGET in err and waiting == []
    monkeypatch.setattr("durumari_mcp.cli_device.can_open_browser", lambda: False)
    code, out, err = main(monkeypatch, capfd, ["secret", "run", "--env", "API_KEY", "--", "true"])
    assert code == 2 and SECURE + SECOND in err and waiting == []


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "http://app.durumari.test/projects/" + PROJECT + "/secrets/targets/" + TARGET,
        "https://app.durumari.test/projects/" + PROJECT + "/secrets/targets/" + TARGET + "?x=1",
        "https://user@app.durumari.test/projects/" + PROJECT + "/secrets/targets/" + TARGET,
        "https://app.durumari.test/login?next=/projects/" + PROJECT,
        "https://app.durumari.test:99999/projects/" + PROJECT + "/secrets/targets/" + TARGET,
    ],
)
def test_an_unexpected_link_is_neither_printed_nor_opened(env, waiting, monkeypatch, capfd, url):
    env.server.deny_details["secure_url"] = url
    code, out, err = main(monkeypatch, capfd, ["secret", "run", "--env", "API_KEY", "--", "true"])
    assert code == 2 and "target_approval_required" in err and "API_KEY" in err
    assert "보안 화면에서 확인·승인해 주세요" not in err and waiting == []


def test_env_prints_the_link_too(env, waiting, monkeypatch, capfd):
    (env.root / ".env.durumari").write_text("API_KEY=durumari://API_KEY\n", encoding="utf-8")
    code, out, err = main(monkeypatch, capfd, ["secret", "env", "--no-open", "--force"])
    assert code == 2 and SECURE + TARGET in err and SECURE + SECOND in err
    assert not (env.root / ".env").exists()


class Terminal:
    """A terminal stdin: each Enter runs `on_enter` (the person approving meanwhile)."""

    def __init__(self, on_enter):
        self.on_enter = on_enter
        self.presses = 0

    def isatty(self):
        return True

    def readline(self):
        self.presses += 1
        self.on_enter(self.presses)
        return "\n"


@pytest.fixture
def clock(monkeypatch):
    """No real sleeping: each pause only moves the clock."""
    state = SimpleNamespace(now=0.0, pauses=[])

    def sleep(seconds):
        state.pauses.append(seconds)
        state.now += seconds

    monkeypatch.setattr(secret_local, "SLEEP", sleep)
    monkeypatch.setattr(secret_local, "CLOCK", lambda: state.now)
    return state


WAIT_RUN = ["secret", "run", "--wait", "--no-open", "--env", "API_KEY", "--"]


def test_wait_continues_by_itself_once_every_target_is_approved(
    env, waiting, clock, monkeypatch, capfd
):
    # #468: no terminal, no Enter. The command reads the targets' state, which counts no
    # request, and asks for the value again only after a person approved.
    server = env.server
    server.target_states = {TARGET: "pending", SECOND: "pending"}

    def decide(reads):
        if reads == 3:
            server.target_states[TARGET] = "approved"
        if reads == 7:
            server.target_states[SECOND] = "approved"
            server.deny = None

    server.on_state_read = decide
    code, out, err = main(monkeypatch, capfd, WAIT_RUN + probe(API_KEY=VALUE))
    assert code == 0, err
    assert server.deliveries() == 2  # the refused first use and the one after approval
    assert server.state_reads() >= 7 and clock.pauses and set(clock.pauses) == {2.0}
    assert err.count("승인을 기다립니다(최대 10분)") == 1 and err.count(SECURE + TARGET) == 1
    assert "Enter" not in err and "target_approval_required" not in err
    assert_value_free(env, out, err)


def test_wait_ends_when_a_person_denies_or_nobody_decides(env, waiting, clock, monkeypatch, capfd):
    server = env.server
    server.target_states = {TARGET: "approved", SECOND: "denied"}
    code, out, err = main(monkeypatch, capfd, WAIT_RUN + ["true"])
    assert code == 2 and "거절되어 실행하지 않았습니다" in err
    assert "target_approval_required" in err and server.deliveries() == 1

    # Nobody decides (an old request reads `expired`): the wait ends at its limit, slower
    # after the first minute, and never asks for the value again.
    server.calls.clear()
    server.target_states = {TARGET: "pending", SECOND: "expired"}
    argv = ["secret", "run", "--wait=3", "--no-open", "--env", "API_KEY", "--", "true"]
    code, out, err = main(monkeypatch, capfd, argv)
    assert code == 2 and "기다리는 동안 승인되지 않았습니다" in err
    assert "최대 3분" in err and server.deliveries() == 1
    assert 5.0 in clock.pauses and clock.now >= 180
    assert_value_free(env, out, err)


def test_wait_never_asks_in_a_loop_or_past_a_refusal(env, waiting, clock, monkeypatch, capfd):
    server = env.server
    # Approved, yet the delivery still refuses the same targets: one more try, then stop.
    server.target_states = {TARGET: "approved", SECOND: "approved"}
    code, out, err = main(monkeypatch, capfd, WAIT_RUN + ["true"])
    assert code == 2 and "승인된 뒤에도 서버가 값을 주지 않았습니다" in err
    assert server.deliveries() == 2

    # A target that is not this device's (or is gone) ends the wait with its fixed code.
    server.calls.clear()
    server.target_states = {}
    code, out, err = main(monkeypatch, capfd, WAIT_RUN + ["true"])
    assert code == 2 and "target_not_found" in err and server.deliveries() == 1

    # A network hiccup while waiting is not a decision.
    server.calls.clear()
    server.target_states = {TARGET: "pending", SECOND: "approved"}
    real = server.context_request

    def flaky(path, body=None, **options):
        if "/targets/" in path and server.state_reads() == 1:
            server.calls.append(("GET", path))
            raise AdapterError("project_delivery_unknown")
        return real(path, body, **options)

    def decide(reads):
        if reads >= 4:
            server.target_states[TARGET] = "approved"
            server.deny = None

    server.on_state_read = decide
    monkeypatch.setattr(server, "context_request", flaky)
    code, out, err = main(monkeypatch, capfd, WAIT_RUN + probe(API_KEY=VALUE))
    assert code == 0 and server.deliveries() == 2
    assert_value_free(env, out, err)


@pytest.mark.parametrize("value", ["0", "121", "-1", "1.5", "soon"])
def test_wait_takes_whole_minutes_only(env, waiting, monkeypatch, capfd, value):
    argv = ["secret", "run", "--wait=" + value, "--env", "API_KEY", "--", "true"]
    code, out, err = main(monkeypatch, capfd, argv)
    assert code == 2 and env.server.calls == [] and waiting == []


def test_env_waits_the_same_way(env, waiting, clock, monkeypatch, capfd):
    (env.root / ".gitignore").write_text(".env\n", encoding="utf-8")
    (env.root / ".env.durumari").write_text("API_KEY=durumari://API_KEY\n", encoding="utf-8")
    server = env.server
    server.target_states = {TARGET: "pending", SECOND: "approved"}

    def decide(reads):
        if reads == 4:
            server.target_states[TARGET] = "approved"
            server.deny = None

    server.on_state_read = decide
    argv = ["secret", "env", "--wait", "5", "--no-open", "--force"]
    code, out, err = main(monkeypatch, capfd, argv)
    assert code == 0, err
    assert (env.root / ".env").exists() and server.deliveries() == 2
    assert "최대 5분" in err


def test_a_cli_device_reads_its_target_with_the_space(monkeypatch):
    from durumari_mcp import secret_use

    asked = []

    def request(path):
        asked.append(path)
        return {"target_id": TARGET, "state": "approved"}

    device = SimpleNamespace(cli_device=True, project_id=PROJECT, context_request=request)
    assert secret_use.target_state(device, TARGET) == "approved"
    assert asked == [f"/api/v2/agent/cli-devices/targets/{TARGET}?project_id={PROJECT}"]
    # Anything but the fixed shape is refused, and an ID is never built into another path.
    device.context_request = lambda path: {"target_id": SECOND, "state": "approved"}
    with pytest.raises(AdapterError, match="invalid_project_response"):
        secret_use.target_state(device, TARGET)
    device.context_request = lambda path: {"target_id": TARGET, "state": "approved", "value": 1}
    assert secret_use.target_state(device, TARGET) == "approved"
    with pytest.raises(AdapterError, match="invalid_tool_arguments"):
        secret_use.target_state(device, "../deliveries")


def test_an_older_server_waits_for_enter_in_a_terminal(env, waiting, monkeypatch, capfd):
    env.server.target_states = None  # no read path (before #468)

    def approve(presses):
        if presses == 2:
            env.server.deny = None

    terminal = Terminal(approve)
    monkeypatch.setattr(sys, "stdin", terminal)
    monkeypatch.setattr(sys.stderr, "isatty", lambda: True, raising=False)
    argv = ["secret", "run", "--wait", "--env", "API_KEY", "--"] + probe(API_KEY=VALUE)
    code, out, err = main(monkeypatch, capfd, argv)
    assert code == 0 and terminal.presses == 2
    assert env.server.state_reads() == 1  # asked once, then the old way
    assert "아직 승인되지 않았습니다" in err and err.count(SECURE + TARGET) == 1
    assert "durumari_secret_status" not in err  # a person at a terminal, not an Agent
    assert_value_free(env, out, err)


def test_an_older_server_outside_a_terminal_ends_as_before(env, waiting, monkeypatch, capfd):
    env.server.target_states = None
    argv = ["secret", "run", "--wait", "--no-open", "--env", "API_KEY", "--", "true"]
    code, out, err = main(monkeypatch, capfd, argv)
    assert code == 2 and "--wait는 터미널에서만" in err and SECURE + TARGET in err
    assert env.server.deliveries() == 1


@needs_git
@pytest.mark.skipif(not Path("/bin/sh").exists(), reason="needs a POSIX shell")
@pytest.mark.parametrize(
    "value", ["plain-token_./:@+=", "it's fine", "a b$HOME", "x$(touch MARKER)", "two\nlines"]
)
def test_safe_values_reach_env_and_run_unchanged(env, monkeypatch, capfd, value):
    # #568 normal path: a value the shell cannot run is written by `secret env`, read back
    # literally by `set -a; . .env` (compared in the shell, never printed), and handed
    # unchanged to a `secret run` child.
    git(env.root, "init", "-q")
    (env.root / ".gitignore").write_text(".env\n", encoding="utf-8")
    template(env.root, "export API_KEY=durumari://API_KEY\n")
    env.server.secrets[API]["value"] = value
    code, out, err = main(monkeypatch, capfd, ["secret", "env"])
    assert code == 0, err
    assert value not in out + err
    expected = value if "\n" not in value else ""
    same = subprocess.run(
        ["/bin/sh", "-c", 'set -a; . ./.env; [ -z "$WANT" ] || [ "$API_KEY" = "$WANT" ]'],
        cwd=env.root,
        capture_output=True,
        env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "WANT": expected},
    )
    assert same.returncode == 0 and same.stdout == same.stderr == b""
    assert not (env.root / "MARKER").exists()
    code, out, err = main(
        monkeypatch, capfd, ["secret", "run", "--env", "API_KEY", "--"] + probe(API_KEY=value)
    )
    assert code == 0, err
    assert out == err == ""
