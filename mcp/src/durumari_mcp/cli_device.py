"""This computer's CLI device: its key, its login and the approval that creates both.

A folder connection ties secret use to one repository. A CLI device ties it to a person and
this computer (Context 2de33c88): the person approves the device key once in the browser,
the server answers with a device login, and every later `secret run`, `env` and `put`
names its project and is signed by the device key. The key and the login live only in the
OS credential store. Nothing here prints, logs or returns a secret value.

Approval returns to this computer: the CLI listens on 127.0.0.1, sends the browser to the
server with its public key and a PKCE challenge, and exchanges the one-use code the
browser brings back. A terminal that cannot open a browser uses `device add` with a code
the person made on the secure screen. A code this CLI shows is never typed into the Web.
"""

import base64
import hashlib
import json
import os
import re
import secrets
import socket
import sys
import time
import webbrowser
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

from pydantic import SecretStr

from durumari_mcp.credentials import AdapterError, os_store
from durumari_mcp.secret_cache import DeviceKeys, digest
from durumari_mcp.server_aliases import request_origin

SERVICE = "DURUMARI.CliDevice.v1"
DOMAIN = "durumari-cli-device-v1"
ROOT = "/api/v2/agent/cli-devices"
DEFAULT_SERVER = "https://app.durumari.cloud"
ID = r"[a-f0-9-]{36}"
TOKEN = r"mpd_[A-Za-z0-9_-]{43}"
APPROVAL_SECONDS = 300
DONE_PAGE = (
    "<!doctype html><html lang='ko'><meta charset='utf-8'><title>Durumari</title>"
    "<body style='font-family:sans-serif;margin:3rem'><h1>{title}</h1><p>{text}</p></body></html>"
)


def canonical(value: dict[str, Any]) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def signed(purpose: str, request: dict[str, Any]) -> bytes:
    """What follows the challenge in a signature: the purpose and the exact request."""
    return canonical({"purpose": purpose, "request": request})


def platform_name() -> str:
    if sys.platform == "darwin":
        return "macos"
    if sys.platform == "win32":
        return "windows"
    return "linux" if sys.platform.startswith("linux") else "other"


def device_name() -> str:
    name = re.sub(r"[\x00-\x1f\x7f]", "", socket.gethostname()).strip()[:100]
    return name or "CLI"


def device_code(public: dict[str, str]) -> str:
    """The first 16 characters of the key fingerprint in fours; the approval page shows the same."""
    value = hashlib.sha256((public["signing_key"] + public["encryption_key"]).encode()).hexdigest()
    return " ".join(value[i : i + 4] for i in range(0, 16, 4))


def can_open_browser() -> bool:
    if os.environ.get("SSH_CONNECTION") or os.environ.get("SSH_TTY"):
        return False
    if sys.platform.startswith("linux"):
        return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
    return True


class DeviceStore:
    """The device key and login for one server, in the OS credential store only."""

    def __init__(self, origin: str, *, store: Any = None) -> None:
        self.origin = origin.rstrip("/")
        try:
            self.store = store if store is not None else os_store()
        except AdapterError:
            raise
        except Exception:
            raise AdapterError("protected_store_unavailable") from None
        self.account = digest(self.origin)

    def load(self) -> dict[str, str] | None:
        try:
            raw = self.store.get_password(SERVICE, self.account)
        except Exception:
            raise AdapterError("secret_cache_unavailable") from None
        if not raw:
            return None
        try:
            data = json.loads(raw)
            if not isinstance(data, dict) or data.get("origin") != self.origin:
                raise ValueError
            DeviceKeys(data).public()
            return {str(key): str(value) for key, value in data.items()}
        except (ValueError, KeyError, TypeError):
            raise AdapterError("invalid_device_store") from None

    def save(self, data: dict[str, str]) -> None:
        try:
            self.store.set_password(SERVICE, self.account, json.dumps(data))
        except Exception:
            raise AdapterError("secret_cache_unavailable") from None

    def clear(self) -> bool:
        try:
            if self.store.get_password(SERVICE, self.account) is None:
                return False
            self.store.delete_password(SERVICE, self.account)
            return True
        except Exception:
            raise AdapterError("secret_cache_unavailable") from None

    def keys(self) -> tuple[dict[str, str], DeviceKeys]:
        """This computer's key pair, made once and kept across approvals."""
        from cryptography.hazmat.primitives.asymmetric import ed25519, x25519

        data = self.load()
        if data is None:
            data = {
                "origin": self.origin,
                "signing_private": base64.b64encode(
                    ed25519.Ed25519PrivateKey.generate().private_bytes_raw()
                ).decode(),
                "encryption_private": base64.b64encode(
                    x25519.X25519PrivateKey.generate().private_bytes_raw()
                ).decode(),
                "device_id": "",
                "token": "",
            }
            self.save(data)
        return data, DeviceKeys(data)

    def signed_in(self) -> bool:
        data = self.load()
        return bool(data and data.get("token") and data.get("device_id"))


def exchange(
    transport: Any, store: DeviceStore, code: str, *, verifier: str | None, named: bool
) -> dict[str, Any]:
    """Trade the one-use code for the device login and remember it."""
    data, keys = store.keys()
    body: dict[str, Any] = {
        **keys.public(),
        "code": code,
        "signature": base64.b64encode(
            keys.signing().sign(f"{DOMAIN}\nenroll\n{code}".encode())
        ).decode(),
    }
    if verifier is not None:
        body["code_verifier"] = verifier
    if named:
        body["name"], body["platform"] = device_name(), platform_name()
    result = transport.request(ROOT, body=body, method="POST")
    device, token = result.get("device"), result.get("token")
    if (
        not isinstance(device, dict)
        or not isinstance(device.get("id"), str)
        or not re.fullmatch(ID, device["id"])
        or device.get("state") != "active"
        or not isinstance(token, str)
        or not re.fullmatch(TOKEN, token)
    ):
        raise AdapterError("invalid_device_receipt")
    store.save({**data, "device_id": device["id"], "token": token})
    return {key: device.get(key) for key in ("id", "name", "platform", "state")}


def typed_code(code: str) -> str:
    short = re.sub(r"[\s-]", "", code).upper()
    if not re.fullmatch(r"[A-Z0-9]{12}", short):
        raise AdapterError("invalid_device_code")
    return short


def add_with_code(transport: Any, store: DeviceStore, code: str) -> dict[str, Any]:
    """`device add`: a code the person made on the secure screen, for a terminal with no browser."""
    return exchange(transport, store, typed_code(code), verifier=None, named=True)


class _Callback(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802 (http.server's name)
        target = urlsplit(self.path)
        query = parse_qs(target.query)
        server: Any = self.server
        if target.path != "/callback" or query.get("state") != [server.expected_state]:
            self.send_error(404)
            return
        code = query.get("code", [""])[0]
        if query.get("error"):
            server.outcome = ("denied", "")
            page = DONE_PAGE.format(
                title="승인하지 않았습니다", text="터미널의 명령은 실행되지 않습니다."
            )
        elif re.fullmatch(r"[A-Za-z0-9_-]{20,128}", code):
            server.outcome = ("approved", code)
            page = DONE_PAGE.format(
                title="승인했습니다", text="이 탭을 닫고 터미널로 돌아가세요."
            )
        else:
            self.send_error(400)
            return
        body = page.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: Any) -> None:
        return  # The callback address carries the one-use code; nothing is logged.


def approve(
    transport: Any,
    store: DeviceStore,
    *,
    summary: str = "",
    opener: Callable[[str], bool] | None = None,
    wait: int = APPROVAL_SECONDS,
    out: Any = None,
) -> dict[str, Any]:
    """Ask the person to approve this computer in their browser, then sign the device in."""
    out = out if out is not None else sys.stderr
    _, keys = store.keys()
    public = keys.public()
    # The store keeps the origin the device was made with (its OS credential entry); the
    # person is sent to the host the server announces, as requests are, so a device made
    # with durumari.kr opens app.durumari.cloud (#346).
    browser = request_origin(store.origin)
    if opener is None and not can_open_browser():
        print(
            "두루마리: 이 컴퓨터의 CLI 승인이 필요합니다. 브라우저를 열 수 없는 터미널이므로 "
            f"{browser} 의 비밀값 화면 > 기기 설정에서 '기기 추가 코드 만들기'로 "
            "코드를 받은 뒤 `durumari-mcp device add`를 실행해 주세요.",
            file=out,
        )
        raise AdapterError("device_approval_required")
    verifier = secrets.token_urlsafe(48)
    state = secrets.token_urlsafe(24)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    )
    server = HTTPServer(("127.0.0.1", 0), _Callback)
    server.timeout = 1
    server.expected_state = state  # type: ignore[attr-defined]
    server.outcome = None  # type: ignore[attr-defined]
    try:
        query: dict[str, Any] = {
            **public,
            "name": device_name(),
            "platform": platform_name(),
            "code_challenge": challenge,
            "redirect_port": server.server_address[1],
            "state": state,
        }
        if summary:
            query["summary"] = summary[:80]
        url = browser + ROOT + "/authorize?" + urlencode(query)
        print(
            "두루마리: 이 컴퓨터의 CLI 승인이 필요해 브라우저를 엽니다.\n"
            f"  기기 확인 코드: {device_code(public)}\n"
            f"  브라우저가 열리지 않으면 이 주소를 여세요: {url}",
            file=out,
        )
        (opener or webbrowser.open)(url)
        deadline = time.monotonic() + wait
        while server.outcome is None and time.monotonic() < deadline:  # type: ignore[attr-defined]
            server.handle_request()
        outcome = server.outcome  # type: ignore[attr-defined]
    finally:
        server.server_close()
    if outcome is None:
        print("두루마리: 승인을 기다리다 시간이 지났습니다. 명령을 다시 실행해 주세요.", file=out)
        raise AdapterError("device_approval_required")
    if outcome[0] != "approved":
        raise AdapterError("device_approval_denied")
    return exchange(transport, store, outcome[1], verifier=verifier, named=False)


def target_scope(workspace: Path) -> str:
    """What a first-use approval is tied to: the repository when there is a remote, so every
    worktree and clone of it on this computer is one target, otherwise this folder."""
    import subprocess

    try:
        remote = subprocess.check_output(
            ["git", "-C", str(workspace), "config", "--get", "remote.origin.url"],
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
        ).strip()
    except (subprocess.CalledProcessError, OSError, ValueError):
        remote = ""
    if not remote:
        return str(workspace)
    from durumari_mcp.onboarding import repository_identity

    return "git:" + repository_identity(workspace)


class DeviceGateway:
    """What the secret commands talk to when this computer is a CLI device.

    It answers the same `context_request` the folder gateway does, for the device routes
    only, and asks for approval once when the server no longer knows the login.
    """

    cli_device = True

    def __init__(
        self,
        origin: str,
        project_id: str,
        workspace: Path,
        *,
        store: Any = None,
        transport: Any = None,
        summary: str = "",
        opener: Callable[[str], bool] | None = None,
    ) -> None:
        if not re.fullmatch(ID, project_id):
            raise AdapterError("invalid_context_target")
        self.store = DeviceStore(origin, store=store)
        if transport is None:
            from durumari_mcp.project_gateway import ProjectTransport

            transport = ProjectTransport(self.store.origin)
            transport.via = "cli"
        self.transport = transport
        self.project_id = project_id
        self.workspace = workspace
        self.summary = summary
        self.opener = opener
        self.target_scope = target_scope(workspace)
        # A folder connection of this same folder, when there is one: what the person
        # approved for it can follow to this device (`move_targets`).
        self.legacy: Any = None
        if not self.store.signed_in():
            approve(transport, self.store, summary=summary, opener=opener)
        self.profile = SimpleNamespace(
            connection_id="device:" + self.device_id,
            project_id=project_id,
            workspace=str(workspace),
        )

    @property
    def device_id(self) -> str:
        data = self.store.load()
        if not data or not data.get("device_id"):
            raise AdapterError("device_approval_required")
        return data["device_id"]

    def keys(self) -> DeviceKeys:
        return self.store.keys()[1]

    def listing_path(self, after: str = "") -> str:
        query = {"project_id": self.project_id, "limit": "50"}
        if after:
            query["after"] = after
        return ROOT + "/secrets?" + urlencode(query)

    def item_path(self, kind: str, item_id: str) -> str:
        if kind not in {"secrets", "operations", "secret-keys"} or not re.fullmatch(ID, item_id):
            raise AdapterError("invalid_project_operation")
        return f"{ROOT}/{kind}/{item_id}?" + urlencode({"project_id": self.project_id})

    def context_request(
        self,
        path: str,
        body: dict[str, Any] | None = None,
        *,
        method: str = "GET",
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        if not re.fullmatch(
            re.escape(ROOT)
            + r"/(?:current|challenges|deliveries|accounts|secrets(?:/[a-f0-9-]{36})?"
            + r"|targets/[a-f0-9-]{36}"
            + r"|operations/[a-f0-9-]{36}|skills|secret-keys(?:/[a-f0-9-]{36}|/batch-rotate)?"
            + r"|skill-devices(?:/[a-f0-9-]{36}/(?:challenges|deliveries))?)",
            path.split("?", 1)[0],
        ):
            raise AdapterError("invalid_project_operation")
        from durumari_mcp.project_gateway import ContextFailure

        for attempt in (1, 2):
            data = self.store.load() or {}
            token = data.get("token") or ""
            try:
                return self.transport.request(  # type: ignore[no-any-return]
                    path, body=body, token=SecretStr(token), scheme="Bearer", method=method
                )
            except ContextFailure as failure:
                if failure.error["code"] != "device_approval_required" or attempt == 2:
                    raise
                # A password change or a long idle time ended the login; the same key is
                # approved again and keeps what the person allowed it before.
                approve(self.transport, self.store, summary=self.summary, opener=self.opener)
        raise AssertionError("unreachable")

    def challenge(self) -> dict[str, Any]:
        proof = self.context_request(ROOT + "/challenges", {}, method="POST")
        try:
            message = json.loads(proof["message"])
            if (
                message["domain"] != DOMAIN
                or message["device_id"] != self.device_id
                or message["challenge_id"] != proof["id"]
                or not isinstance(message["actor_id"], str)
            ):
                raise ValueError
        except (KeyError, ValueError, TypeError):
            raise AdapterError("invalid_device_challenge") from None
        return {**proof, "actor_id": message["actor_id"]}

    def move_targets(self, kind: str, name: str, new_fingerprint: str) -> bool:
        """Bring along what the person approved for this folder's connection.

        A folder device named a target by its folder, this device names it by its
        repository. Both device keys sign the pair, and the server copies only targets a
        person already approved. Nothing to move, or no folder connection: False."""
        from durumari_mcp.project_gateway import ContextFailure
        from durumari_mcp.secret_cache import SecretCache
        from durumari_mcp.secret_use import DEVICES, Target

        legacy = self.legacy
        if legacy is None or legacy.profile.project_id != self.project_id:
            return False
        try:
            old = SecretCache(
                legacy.profile.connection_id, legacy.profile.project_id, store=self.store.store
            ).device_keys(create=False)
            if old is None or not old.device_id:
                return False
            path = DEVICES + "/" + old.device_id
            proof = legacy.context_request(path + "/challenges", {}, method="POST")
            request = {
                "cli_device_id": self.device_id,
                "targets": [
                    {
                        "kind": kind,
                        "old_fingerprint": Target.of(
                            kind, str(legacy.profile.workspace), name
                        ).fingerprint,
                        "new_fingerprint": new_fingerprint,
                    }
                ],
            }
            payload = proof["message"].encode() + b"\n" + signed("target-export", request)
            result = legacy.context_request(
                path + "/target-exports",
                {
                    "challenge_id": proof["id"],
                    "signature": base64.b64encode(old.signing().sign(payload)).decode(),
                    "cli_signature": base64.b64encode(
                        self.keys().signing().sign(payload)
                    ).decode(),
                    "request": request,
                },
                method="POST",
            )
        except (AdapterError, ContextFailure, KeyError, TypeError, ValueError):
            # Moving approvals is a convenience; without it the person approves again.
            return False
        return bool(result.get("moved"))

    def sign(self, proof: dict[str, Any], purpose: str, request: dict[str, Any]) -> str:
        payload = proof["message"].encode() + b"\n" + signed(purpose, request)
        return base64.b64encode(self.keys().signing().sign(payload)).decode()


class DeviceSkillGateway:
    """The Skill commands' gateway when this computer's CLI device holds the Skill device.

    It speaks the folder gateway's routes and turns them into the CLI device's, so the
    enrollment, challenge and delivery code is the same for both holders."""

    name = "cli-device"

    def __init__(self, device: DeviceGateway) -> None:
        self.device = device
        self.profile = device.profile
        # What a delivered envelope is bound to instead of a folder connection.
        self.binding_holder = ("cli_device_id", device.device_id)

    def request(
        self, path: str, body: dict[str, Any] | None = None, *, method: str = "GET"
    ) -> dict[str, Any]:
        project = urlencode({"project_id": self.device.project_id})
        if path == "/api/v2/agent/skills" and method == "GET":
            found = self.device.context_request(f"{ROOT}/skills?{project}")
            items = found.get("items")
            if not isinstance(items, list):
                raise AdapterError("invalid_project_response")
            return {"items": [{**row, "project_id": self.device.project_id} for row in items]}
        if path == "/api/v2/agent/skills/devices":
            if method == "GET":
                return self.device.context_request(f"{ROOT}/skill-devices?{project}")
            return self.device.context_request(
                f"{ROOT}/skill-devices",
                {**(body or {}), "project_id": self.device.project_id},
                method="POST",
            )
        found_path = re.fullmatch(
            r"/api/v2/agent/skills/devices/(" + ID + r")/(challenges|deliveries)", path
        )
        if found_path and method == "POST":
            return self.device.context_request(
                f"{ROOT}/skill-devices/{found_path.group(1)}/{found_path.group(2)}?{project}",
                body or {},
                method="POST",
            )
        # Installing, importing and syncing a Skill need a connection that reads Context.
        raise AdapterError("project_credential_missing")
