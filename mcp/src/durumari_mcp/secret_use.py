"""Resolve secret names to values for local use without printing or logging them.

Online, the value-free listing decides: a name must be visible with the "Agent 사용"
(`use_tool`) permission, and a cached value is reused only while its version and
grant revision match, it has not expired, and this target already received it.
Anything else is fetched by a signed one-use challenge and opened from an envelope
sealed to this connection's device key. Offline, unexpired cached values for an
already used target still work. Errors are fixed codes plus the names involved.
"""

import base64
import hashlib
import json
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from types import SimpleNamespace
from typing import Any
from urllib.parse import quote, urlencode, urlsplit

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import x25519
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from pydantic import SecretStr

from durumari_mcp.credentials import AdapterError
from durumari_mcp.secret_cache import SecretCache

DOMAIN = "durumari-agent-secret-v1"
ALGORITHM = "X25519-HKDF-SHA256-AES256GCM-v1"
LABEL = r"[A-Za-z_][A-Za-z0-9_.-]{0,99}"
ID = r"[a-f0-9-]{36}"
LISTING = "/api/v2/agent/secrets"
DEVICES = "/api/v2/agent/secret-devices"
MAX_PAGES = 20
# The server is unreachable or did not answer; cached values may be used.
OFFLINE = {"project_delivery_unknown", "project_unavailable"}
AGENT_FORBIDDEN_TIERS = frozenset({"recovery"})
ENV_ALLOWED_TIERS = frozenset({"development"})
DELIVERY_DENIED_CODES = frozenset(
    {
        "secret_use_denied",
        "target_approval_required",
        "secret_env_tier_forbidden",
        "secret_tier_forbidden",
        "secret_environment_denied",
    }
)


class SecretUseError(AdapterError):
    """A fixed code plus the secret names it concerns; never a value.

    `secure_urls` are the secure-screen links of the targets waiting for a person's
    approval (`target_approval_required`), one per waiting target (#467).
    """

    def __init__(
        self, code: str, names: list[str] | None = None, secure_urls: list[str] | None = None
    ) -> None:
        super().__init__(code)
        self.names = sorted(set(names or []))
        self.secure_urls = list(secure_urls or [])
        # The CLI already printed the names, hint and links (`secret_local.execute`).
        self.reported = False


MAX_APPROVAL_LINKS = 20
TARGET_PATH = re.compile(r"(/projects/" + ID + r"/secrets/targets/)(" + ID + r")")


def approval_urls(error: Exception) -> list[str]:
    """The secure-screen links a `target_approval_required` refusal names.

    The server sends `details.secure_url` for the first waiting target and
    `details.target_ids` for every one; each other link is the same page for its target.
    Anything that is not exactly that page of an https (or loopback http) origin is dropped.
    """
    failure = getattr(error, "error", None)
    details = failure.get("details") if isinstance(failure, dict) else None
    if str(error) != "target_approval_required" or not isinstance(details, dict):
        return []
    url = details.get("secure_url")
    if not isinstance(url, str) or len(url) > 500:
        return []
    try:
        parts = urlsplit(url)
        loopback = parts.hostname in {"localhost", "127.0.0.1", "::1"}
        valid = (
            (parts.scheme == "https" or (parts.scheme == "http" and loopback))
            and bool(parts.hostname)
            and parts.username is None
            and parts.password is None
            and not parts.query
            and not parts.fragment
        )
        _ = parts.port  # a malformed port raises ValueError
        parts.port  # noqa: B018 - a malformed port raises ValueError
    except ValueError:
        return []
    match = TARGET_PATH.fullmatch(parts.path)
    if not valid or match is None:
        return []
    base = url[: len(url) - len(match.group(2))]
    ids = details.get("target_ids")
    listed = (
        [item for item in ids if isinstance(item, str) and re.fullmatch(ID, item)]
        if isinstance(ids, list)
        else []
    )
    ordered = [match.group(2)] + [item for item in listed if item != match.group(2)]
    return [base + item for item in dict.fromkeys(ordered)][:MAX_APPROVAL_LINKS]


TARGET_STATES = ("pending", "approved", "denied", "expired")


def target_state(gateway: Any, target_id: str) -> str | None:
    """A waiting target's state from the value-free read path (#468), or None when this
    server has no such path (before #468): the caller then waits the old way.

    The read counts no request and changes nothing; only this device's or connection's own
    target answers. `target_not_found` and every other refusal are raised as they are.
    """
    from durumari_mcp.project_gateway import ContextFailure

    if not re.fullmatch(ID, target_id):
        raise AdapterError("invalid_tool_arguments")
    if getattr(gateway, "cli_device", False):
        from durumari_mcp import cli_device

        path = f"{cli_device.ROOT}/targets/{target_id}?" + urlencode(
            {"project_id": gateway.project_id}
        )
    else:
        path = f"{DEVICES}/targets/{target_id}"
    try:
        result = gateway.context_request(path)
    except ContextFailure as failure:
        if failure.status in {404, 405} and str(failure) != "target_not_found":
            return None
        raise
    state = result.get("state") if isinstance(result, dict) else None
    if result.get("target_id") != target_id or state not in TARGET_STATES:
        raise AdapterError("invalid_project_response")
    return str(state)


def target_approval_card(
    origin: str,
    project_id: str,
    target_ids: list[str],
    read: Callable[[str], str | None] | None = None,
) -> dict[str, Any]:
    """The card for first-use targets `secret run`/`secret env` reported as waiting (#467).

    Built from this connection's own server and space, so a link never points elsewhere.
    `read` gives a target's current state from the value-free read path (#468); a target it
    cannot read keeps `approval_required` and the command run again tells. The person
    approves or denies on the secure screen only; the card never answers for them.
    """
    from durumari_mcp.server_aliases import request_origin

    if not re.fullmatch(ID, project_id):
        raise AdapterError("invalid_context_target")
    ids = list(dict.fromkeys(target_ids))
    if not ids or len(ids) > MAX_APPROVAL_LINKS or not all(re.fullmatch(ID, i) for i in ids):
        raise AdapterError("invalid_tool_arguments")
    base = request_origin(origin).rstrip("/") + "/projects/" + project_id + "/secrets/targets/"
    items = []
    for item in ids:
        state = None
        if read is not None:
            try:
                state = read(item)
            except AdapterError:
                state = None  # unreadable here: the secure screen still shows it
        shown = state if state in {"approved", "denied"} else "approval_required"
        items.append({"id": item, "state": shown, "secure_url": base + item})
    states = {item["state"] for item in items}
    overall = (
        "approved"
        if states == {"approved"}
        else "denied"
        if "approval_required" not in states
        else "approval_required"
    )
    return {"kind": "target_approval", "state": overall, "count": len(ids), "items": items}


def local_target_reader(
    origin: str, project_id: str, folder: Any = None
) -> Callable[[str], str | None]:
    """How the local MCP card reads a target's state: this computer's CLI device when it is
    signed in to that server, then the folder connection. Never starts an approval or a
    login; whatever cannot be read is None."""

    def read(target_id: str) -> str | None:
        from durumari_mcp import cli_device
        from durumari_mcp.project_gateway import ProjectTransport

        gateways: list[Any] = []
        try:
            store = cli_device.DeviceStore(origin)
            data = store.load() if store.signed_in() else None
            if data and data.get("token"):
                transport = ProjectTransport(store.origin)
                transport.via = "cli"
                token = data["token"]
                gateways.append(
                    SimpleNamespace(
                        cli_device=True,
                        project_id=project_id,
                        context_request=lambda path: transport.request(
                            path, token=SecretStr(token), scheme="Bearer", method="GET"
                        ),
                    )
                )
        except AdapterError:
            pass
        if folder is not None:
            gateways.append(folder)
        for gateway in gateways:
            try:
                state = target_state(gateway, target_id)
            except AdapterError:
                continue
            if state is not None:
                return state
        return None

    return read


def plain(text: str) -> str:
    """A short, single-line, control-free label the server accepts."""
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())[:80]


@dataclass(frozen=True)
class Target:
    """A local destination: `run` (the command name) or `env` (the output file).

    `scope_*` names the repository (or folder) a `run` target belongs to, so a person can
    allow every command there at once; `requester` says which Agent and working folder
    asked. Both are shown on the secure screen as this device's own words (#371).
    """

    kind: str
    fingerprint: str
    label: str
    scope_fingerprint: str | None = None
    scope_label: str | None = None
    requester: str | None = None

    @classmethod
    def of(cls, kind: str, workspace: str, name: str) -> "Target":
        identity = json.dumps(
            {"kind": kind, "name": name, "workspace": workspace},
            sort_keys=True,
            separators=(",", ":"),
        )
        return cls(kind, hashlib.sha256(identity.encode()).hexdigest(), (kind + ": " + name)[:80])

    def described(
        self, *, workspace: str | None = None, scope_label: str = "", requester: str = ""
    ) -> "Target":
        scope = None
        if workspace is not None and self.kind == "run":
            scope = hashlib.sha256(
                json.dumps(
                    {"kind": "scope", "workspace": workspace},
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode()
            ).hexdigest()
        return replace(
            self,
            scope_fingerprint=scope,
            scope_label=(plain(scope_label) or None) if scope else None,
            requester=plain(requester) or None,
        )

    def bare(self) -> "Target":
        """What a server before #371 accepts: no scope, no requester."""
        return replace(self, scope_fingerprint=None, scope_label=None, requester=None)

    def request(self) -> dict[str, Any]:
        body: dict[str, Any] = {
            "kind": self.kind,
            "fingerprint": self.fingerprint,
            "label": self.label,
        }
        if self.scope_fingerprint and self.scope_label:
            body["scope"] = {"fingerprint": self.scope_fingerprint, "label": self.scope_label}
        if self.requester:
            body["requester"] = self.requester
        return body


@dataclass
class Resolved:
    values: dict[str, str] = field(default_factory=dict, repr=False)
    cached: list[str] = field(default_factory=list)
    fetched: list[str] = field(default_factory=list)
    offline: bool = False

    def __repr__(self) -> str:
        return f"Resolved(names={sorted(self.values)}, offline={self.offline})"


def canonical(value: dict[str, Any]) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def visible(gateway: Any) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    after = ""
    for _ in range(MAX_PAGES):
        page = gateway.context_request(
            gateway.listing_path(after)
            if getattr(gateway, "cli_device", False)
            else LISTING + "?limit=50" + ("&after=" + after if after else "")
        )
        rows = page.get("items")
        if not isinstance(rows, list):
            raise AdapterError("invalid_project_response")
        # Accounts (#277) are listed too but never become environment values.
        items.extend(row for row in rows if isinstance(row, dict) and row.get("kind") != "account")
        after = page.get("next_after") or ""
        if not after:
            return items
        if not re.fullmatch(ID, after):
            raise AdapterError("invalid_project_response")
    raise SecretUseError("secret_listing_too_large")


def choose(items: list[dict[str, Any]], name: str) -> dict[str, Any]:
    """Names are unique per owner: one's own secret wins, otherwise exactly one shared."""
    matches = [row for row in items if row.get("label") == name]
    owned = [row for row in matches if row.get("owned") is True]
    if len(owned) == 1:
        return owned[0]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise SecretUseError("secret_not_found", [name])
    raise SecretUseError("secret_name_ambiguous", [name])


def device(gateway: Any, cache: SecretCache, *, refresh: bool = False) -> tuple[str, Any]:
    keys = cache.device_keys(create=True)
    assert keys is not None
    if keys.device_id and not refresh:
        return keys.device_id, keys
    platform = (
        "macos"
        if sys.platform == "darwin"
        else "windows"
        if sys.platform == "win32"
        else "linux"
        if sys.platform.startswith("linux")
        else "other"
    )
    enrolled = gateway.context_request(
        DEVICES, {"platform": platform, **keys.public()}, method="POST"
    )
    device_id = enrolled.get("id")
    if (
        not isinstance(device_id, str)
        or not re.fullmatch(ID, device_id)
        or enrolled.get("connection_id") != cache.connection_id
        or enrolled.get("state") != "active"
    ):
        raise AdapterError("invalid_device_receipt")
    cache.save_keys({**keys.data, "device_id": device_id})
    return device_id, keys


def fetch(
    gateway: Any, cache: SecretCache, refs: list[dict[str, Any]], target: Target
) -> tuple[list[dict[str, Any]], int]:
    try:
        return fetch_once(gateway, cache, refs, target)
    except AdapterError as error:
        # A server before #371 refuses the new optional fields as a malformed request
        # (before it spends the challenge); ask once more the old way.
        if str(error) != "invalid_request" or target == target.bare():
            raise
    return fetch_once(gateway, cache, refs, target.bare())


def fetch_once(
    gateway: Any, cache: SecretCache, refs: list[dict[str, Any]], target: Target
) -> tuple[list[dict[str, Any]], int]:
    if getattr(gateway, "cli_device", False):
        return fetch_cli(gateway, cache, refs, target)
    device_id, keys = device(gateway, cache)
    path = DEVICES + "/" + quote(device_id, safe="")
    try:
        proof = gateway.context_request(path + "/challenges", {}, method="POST")
    except AdapterError as error:
        if str(error) != "device_access_denied":
            raise
        # The server no longer knows this ID; the same keys re-enroll once (a key
        # change is refused there and needs the connection approved again).
        device_id, keys = device(gateway, cache, refresh=True)
        path = DEVICES + "/" + quote(device_id, safe="")
        proof = gateway.context_request(path + "/challenges", {}, method="POST")
    request = {
        "secrets": [
            {k: ref[k] for k in ("secret_id", "revision", "policy_revision")} for ref in refs
        ],
        "target": target.request(),
    }
    request_bytes = canonical(request)
    try:
        message = json.loads(proof["message"])
        if (
            message["domain"] != DOMAIN
            or message["device_id"] != device_id
            or message["connection_id"] != cache.connection_id
            or message["challenge_id"] != proof["id"]
        ):
            raise ValueError
        signature = keys.signing().sign(proof["message"].encode() + b"\n" + request_bytes)
    except (KeyError, ValueError, TypeError):
        raise AdapterError("invalid_device_challenge") from None
    envelope = gateway.context_request(
        path + "/deliveries",
        {
            "challenge_id": proof["id"],
            "signature": base64.b64encode(signature).decode(),
            "request": request,
        },
        method="POST",
    )
    return open_delivery(envelope, keys, cache, device_id, proof, request_bytes, refs)


def fetch_cli(
    gateway: Any, cache: SecretCache, refs: list[dict[str, Any]], target: Target
) -> tuple[list[dict[str, Any]], int]:
    """The same delivery for this computer's CLI device: the signed request names its
    project, and the envelope is bound to the person, the device and that project."""

    try:
        return _fetch_cli(gateway, cache, refs, target)
    except AdapterError as error:
        name = target.label[len(target.kind) + 2 :]
        if (
            str(error) != "target_approval_required"
            or len(target.label) >= 80
            or not gateway.move_targets(target.kind, name, target.fingerprint)
        ):
            raise
    # What this folder's connection was approved for now belongs to this device too.
    return _fetch_cli(gateway, cache, refs, target)


def _fetch_cli(
    gateway: Any, cache: SecretCache, refs: list[dict[str, Any]], target: Target
) -> tuple[list[dict[str, Any]], int]:
    from durumari_mcp import cli_device

    proof = gateway.challenge()
    request = {
        "project_id": gateway.project_id,
        "secrets": [
            {k: ref[k] for k in ("secret_id", "revision", "policy_revision")} for ref in refs
        ],
        "target": target.request(),
    }
    request_bytes = cli_device.signed("deliver", request)
    envelope = gateway.context_request(
        cli_device.ROOT + "/deliveries",
        {
            "challenge_id": proof["id"],
            "signature": gateway.sign(proof, "deliver", request),
            "request": request,
        },
        method="POST",
    )
    binding = {
        "actor_id": proof["actor_id"],
        "challenge_id": proof["id"],
        "device_id": gateway.device_id,
        "project_id": gateway.project_id,
        "request_sha256": hashlib.sha256(request_bytes).hexdigest(),
        "revision": proof.get("revision"),
    }
    return open_delivery(
        envelope,
        gateway.keys(),
        cache,
        gateway.device_id,
        proof,
        request_bytes,
        refs,
        binding=binding,
        domain=cli_device.DOMAIN,
    )


def open_delivery(
    envelope: dict[str, Any],
    keys: Any,
    cache: SecretCache,
    device_id: str,
    proof: dict[str, Any],
    request_bytes: bytes,
    refs: list[dict[str, Any]],
    *,
    binding: dict[str, Any] | None = None,
    domain: str = DOMAIN,
) -> tuple[list[dict[str, Any]], int]:
    binding = binding or {
        "challenge_id": proof["id"],
        "connection_id": cache.connection_id,
        "device_id": device_id,
        "project_id": cache.project_id,
        "request_sha256": hashlib.sha256(request_bytes).hexdigest(),
        "revision": proof.get("revision"),
    }
    try:
        if envelope["algorithm"] != ALGORITHM or envelope["binding"] != binding:
            raise ValueError
        aad = json.dumps(binding, sort_keys=True, separators=(",", ":")).encode()
        shared = keys.encryption().exchange(
            x25519.X25519PublicKey.from_public_bytes(
                base64.b64decode(envelope["ephemeral_key"], validate=True)
            )
        )
        key = HKDF(
            algorithm=hashes.SHA256(), length=32, salt=None, info=domain.encode() + aad
        ).derive(shared)
        payload = json.loads(
            AESGCM(key).decrypt(
                base64.b64decode(envelope["nonce"], validate=True),
                base64.b64decode(envelope["ciphertext"], validate=True),
                aad,
            )
        )
        entries = payload["secrets"]
        seconds = payload["cache_seconds"]
        if (
            set(payload) != {"secrets", "cache_seconds"}
            or not isinstance(entries, list)
            or not isinstance(seconds, int)
            or isinstance(seconds, bool)
        ):
            raise ValueError
        expected = {ref["secret_id"]: (ref["revision"], ref["policy_revision"]) for ref in refs}
        for entry in entries:
            pinned = expected.pop(entry["secret_id"], None)
            if pinned != (entry["revision"], entry["policy_revision"]) or not isinstance(
                entry["value"], str
            ):
                raise ValueError
        if expected:
            raise ValueError
    except (KeyError, ValueError, TypeError, InvalidTag):
        raise AdapterError("invalid_device_envelope") from None
    return entries, seconds


def _env_forbidden(meta: dict[str, Any]) -> bool:
    if meta.get("env_allowed") is False:
        return True
    tier = meta.get("tier")
    return tier is not None and tier not in ENV_ALLOWED_TIERS


def _check_policy(chosen: dict[str, dict[str, Any]], target: Target, cache: SecretCache) -> None:
    tier_denied = [name for name, row in chosen.items() if row.get("tier") in AGENT_FORBIDDEN_TIERS]
    for name in tier_denied:
        cache.forget(chosen[name]["id"])
    if tier_denied:
        raise SecretUseError("secret_tier_forbidden", tier_denied)
    if target.kind == "env":
        env_denied = [name for name, row in chosen.items() if _env_forbidden(row)]
        if env_denied:
            raise SecretUseError("secret_env_tier_forbidden", env_denied)


def resolve(
    gateway: Any, cache: SecretCache, names: list[str], target: Target, *, offline: bool = False
) -> Resolved:
    """Return {name: value} for the requested names, using the cache where valid."""
    for name in names:
        if not re.fullmatch(LABEL, name):
            raise SecretUseError("invalid_secret_name", [name])
    wanted = sorted(set(names))
    result = Resolved()
    items: list[dict[str, Any]] | None = None
    if not offline:
        try:
            items = visible(gateway)
        except AdapterError as error:
            if str(error) not in OFFLINE:
                raise
            if getattr(error, "status", None) is not None:
                # The server answered (ContextFailure): it refused this space. That is not
                # a lost connection, so the cache must not stand in and the hint differs.
                raise SecretUseError("secret_space_unavailable") from None
    if items is None:
        return from_cache(cache, wanted, target, result)
    chosen = {name: choose(items, name) for name in wanted}
    _check_policy(chosen, target, cache)
    denied = [n for n, row in chosen.items() if "use_tool" not in (row.get("permissions") or [])]
    for name in denied:
        cache.forget(chosen[name]["id"])
    if denied:
        raise SecretUseError("secret_use_denied", denied)
    for row in chosen.values():
        if row.get("kind") not in {"text", "token"}:
            raise SecretUseError("secret_kind_not_usable", [row["label"]])
    missing: list[dict[str, Any]] = []
    for name, row in chosen.items():
        entry = cache.get(row["id"])
        if (
            entry is not None
            and (entry["revision"], entry["policy_revision"])
            == (row["revision"], row["policy_revision"])
            and target.fingerprint in entry["targets"]
        ):
            result.values[name] = entry["value"]
            result.cached.append(name)
        else:
            if entry is not None and (entry["revision"], entry["policy_revision"]) != (
                row["revision"],
                row["policy_revision"],
            ):
                cache.forget(row["id"])
            missing.append({"secret_id": row["id"], "name": name, **row})
    if missing:
        try:
            entries, seconds = fetch(gateway, cache, missing, target)
        except AdapterError as error:
            if str(error) in DELIVERY_DENIED_CODES:
                raise SecretUseError(
                    str(error), [ref["name"] for ref in missing], approval_urls(error)
                ) from None
            raise
        by_id = {ref["secret_id"]: ref["name"] for ref in missing}
        for entry in entries:
            name = by_id[entry["secret_id"]]
            row = chosen[name]
            if "tier" not in entry and isinstance(row.get("tier"), str):
                entry["tier"] = row["tier"]
            if "env_allowed" not in entry and isinstance(row.get("env_allowed"), bool):
                entry["env_allowed"] = row["env_allowed"]
            entry_seconds = entry.get("cache_seconds", seconds)
            if not isinstance(entry_seconds, int) or isinstance(entry_seconds, bool):
                entry_seconds = seconds
            result.values[name] = entry["value"]
            result.fetched.append(name)
            cache.put(entry, target.fingerprint, min(seconds, entry_seconds))
            entry.pop("value", None)
    return result


def from_cache(cache: SecretCache, wanted: list[str], target: Target, result: Resolved) -> Resolved:
    result.offline = True
    index = cache.index()
    by_label: dict[str, list[str]] = {}
    for secret_id, meta in index.items():
        by_label.setdefault(str(meta.get("label")), []).append(secret_id)
    tier_denied = []
    env_denied = []
    unavailable = []
    for name in wanted:
        ids = by_label.get(name, [])
        if len(ids) != 1:
            unavailable.append(name)
            continue
        secret_id = ids[0]
        meta = index[secret_id]
        if meta.get("tier") in AGENT_FORBIDDEN_TIERS:
            cache.forget(secret_id)
            tier_denied.append(name)
            continue
        if target.kind == "env" and _env_forbidden(meta):
            env_denied.append(name)
            continue
        entry = cache.get(secret_id)
        if entry is None or target.fingerprint not in entry["targets"]:
            unavailable.append(name)
            continue
        result.values[name] = entry["value"]
        result.cached.append(name)
    if tier_denied:
        result.values.clear()
        raise SecretUseError("secret_tier_forbidden", tier_denied)
    if env_denied:
        result.values.clear()
        raise SecretUseError("secret_env_tier_forbidden", env_denied)
    if unavailable:
        result.values.clear()
        raise SecretUseError("secret_offline_unavailable", unavailable)
    return result
