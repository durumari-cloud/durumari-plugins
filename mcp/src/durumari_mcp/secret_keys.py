"""Ask Durumari to generate, rotate or retire a vault secret (durumari-cloud/durumari#259).

The server makes the value, keeps it in the vault and sends it to the secret's delivery
targets once a person approves on the secure screen. These commands send only a value-free
request and print a value-free receipt: the name, key IDs, per-target results and the
secure-screen link. No value is read, sent, printed or logged here.

`secret generate NAME --kind aes256-keyring --env live --target github:OWNER/REPO@ENV`
`secret rotate NAME [--leaked]`, `secret retire NAME`, `secret add-target NAME --target ...`,
`secret key-status REQUEST_ID`, `secret batch-rotate --by person|device|issuer VALUE` (#31).
"""

import re
import sys
import uuid
from typing import Any

from durumari_mcp.credentials import AdapterError
from durumari_mcp.json_output import emit_json

LABEL = r"[A-Za-z_][A-Za-z0-9_.-]{0,99}"
ID = r"[a-f0-9-]{36}"
NATIVE = "/api/v2/agent/secrets/keys"
KINDS = ("aes256-keyring", "random-bytes", "token", "password")
BATCH_BY = ("person", "device", "issuer")
# The server suffixes ":<secret id>" per secret, so a batch key stays at 88 characters.
BATCH_KEY = r"[A-Za-z0-9_.:-]{1,88}"
# github:OWNER/REPO[@ENVIRONMENT][#SECRET_NAME][!]   ("!" approves overwriting a same name)
GITHUB = re.compile(
    r"github:(?P<repo>[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}?)"
    r"(?:@(?P<env>[A-Za-z0-9_.-]{1,255}))?(?:#(?P<name>[A-Za-z_][A-Za-z0-9_]{0,199}))?"
    r"(?P<overwrite>!)?"
)
MANUAL = re.compile(r"manual:(?P<name>[^\x00-\x1f]{1,120})")
STATES = {
    "awaiting_approval": "승인 필요",
    "delivering": "전달 중",
    "awaiting_confirmation": "수동 확인 대기",
    "partial": "일부 실패",
    "ready_to_retire": "이전 값 폐기 대기",
    "completed": "완료",
    "denied": "거절됨",
    "expired": "만료됨",
    "superseded": "새 변경으로 대체됨",
}


def add_commands(actions: Any) -> list[Any]:
    generate = actions.add_parser(
        "generate", help="Have the server make a value, keep it and deliver it (after approval)"
    )
    generate.add_argument("name")
    generate.add_argument("--kind", choices=KINDS, default="aes256-keyring")
    generate.add_argument(
        "--env", choices=("live", "preview", "development"), default="development"
    )
    generate.add_argument("--tier", choices=("runtime", "development"), default="runtime")
    generate.add_argument(
        "--label", help="Vault name; default NAME, or NAME_<ENV> for live and preview"
    )
    generate.add_argument("--key-id", help="First keyring ID (aes256-keyring)")
    rotate = actions.add_parser("rotate", help="Request a new value for every target")
    rotate.add_argument("name", help="Vault name or secret ID")
    rotate.add_argument("--leaked", action="store_true", help="Record a leak and rotate now")
    retire = actions.add_parser("retire", help="Request dropping the previous value or keys")
    retire.add_argument("name", help="Vault name or secret ID")
    add_target = actions.add_parser("add-target", help="Request delivering to another place")
    add_target.add_argument("name", help="Vault name or secret ID")
    status = actions.add_parser("key-status", help="Show a key request's value-free receipt")
    status.add_argument("request_id")
    batch = actions.add_parser(
        "batch-rotate",
        help="Request a new value for every generated secret tied to a person, device or issuer",
    )
    batch.add_argument("--by", choices=BATCH_BY, required=True)
    batch.add_argument("value", help="User ID, CLI device or connection ID, or issuer host")
    batch.add_argument("--reason", choices=("leaked", "scheduled"), default="leaked")
    for action in (generate, add_target):
        action.add_argument(
            "--target",
            action="append",
            default=[],
            help="github:OWNER/REPO[@ENV][#SECRET_NAME][!] or manual:NAME (repeatable)",
        )
    for action in (generate, rotate, retire, add_target, batch):
        action.add_argument("--request-key", help="Reuse to retry the same request safely")
    return [generate, rotate, retire, add_target, status, batch]


def target_of(spec: str, default_name: str) -> dict[str, Any]:
    found = GITHUB.fullmatch(spec)
    if found:
        config: dict[str, Any] = {
            "repository": found["repo"],
            "secret_name": (found["name"] or default_name).upper(),
        }
        if found["env"]:
            config["environment"] = found["env"]
        if found["overwrite"]:
            config["overwrite"] = True
        return {"kind": "github_actions", "config": config}
    manual = MANUAL.fullmatch(spec)
    if manual and manual["name"].strip():
        return {"kind": "manual", "config": {"name": manual["name"].strip()}}
    raise AdapterError("invalid_target")


def default_label(name: str, env: str) -> str:
    return name if env == "development" else f"{name}_{env.upper()}"


def request_key(args: Any, action: str) -> str:
    key = getattr(args, "request_key", None) or f"secret-{action}:" + uuid.uuid4().hex
    if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", key):
        raise AdapterError("invalid_request_key")
    return key


def resolve(gateway: Any, name: str) -> str:
    """The one secret this name (or ID) means among those the caller sees."""
    if re.fullmatch(ID, name):
        return name
    if not re.fullmatch(LABEL, name):
        raise AdapterError("invalid_secret_name")
    device = getattr(gateway, "cli_device", False)
    found: list[str] = []
    after = ""
    for _ in range(20):
        page = gateway.context_request(
            gateway.listing_path(after)
            if device
            else "/api/v2/agent/secrets" + ("?after=" + after if after else "")
        )
        found += [
            str(item["id"])
            for item in page.get("items", [])
            if isinstance(item, dict) and item.get("label") == name
        ]
        after = page.get("next_after") or ""
        if not after or not re.fullmatch(ID, str(after)):
            break
    if len(found) != 1:
        raise AdapterError("secret_not_found" if not found else "secret_ambiguous")
    return found[0]


def receipt(result: dict[str, Any]) -> dict[str, Any]:
    """Allowlisted, value-free fields only; anything else in a response is dropped."""
    if not isinstance(result.get("request_id"), str) or not isinstance(result.get("state"), str):
        raise AdapterError("invalid_secret_receipt")
    return {
        "status": result.get("status"),
        "request_id": result["request_id"],
        "action": result.get("action"),
        "state": result["state"],
        "reason": result.get("reason"),
        "secret_id": result.get("secret_id"),
        "secret_label": result.get("secret_label"),
        "key_ids": [str(key) for key in result.get("key_ids") or []],
        "results": [
            {
                "label": str(item.get("label")),
                "result": str(item.get("result")),
                "error_code": item.get("error_code"),
            }
            for item in result.get("results") or []
            if isinstance(item, dict)
        ],
        "proposed_targets": [
            str(item.get("label"))
            for item in result.get("proposed_targets") or []
            if isinstance(item, dict)
        ],
        "secure_url": result.get("secure_url"),
        "expires_at": result.get("expires_at"),
    }


def batch_body(by: str, value: str, reason: str, key: str) -> dict[str, Any]:
    if by not in BATCH_BY or not value.strip() or len(value) > 320 or "\x00" in value:
        raise AdapterError("invalid_command_arguments")
    if not re.fullmatch(BATCH_KEY, key):
        raise AdapterError("invalid_request_key")
    return {"by": by, "value": value.strip(), "reason": reason, "request_key": key}


def batch_send(gateway: Any, body: dict[str, Any]) -> dict[str, Any]:
    """File value-free rotation requests for every matched secret; a keeper approves each."""
    if getattr(gateway, "cli_device", False):
        from durumari_mcp import cli_device

        result = gateway.context_request(
            cli_device.ROOT + "/secret-keys/batch-rotate",
            {**body, "project_id": gateway.project_id},
            method="POST",
        )
    else:
        result = gateway.context_request(NATIVE + "/batch-rotate", body, method="POST")
    return batch_receipt(result)


def batch_receipt(result: dict[str, Any]) -> dict[str, Any]:
    """Allowlisted, value-free fields: each request's receipt and the skipped codes."""
    requests = result.get("requests")
    if not isinstance(requests, list):
        raise AdapterError("invalid_secret_receipt")
    return {
        "matched": len(requests),
        "requests": [receipt(item) for item in requests if isinstance(item, dict)],
        "skipped": [
            {
                "secret_id": item.get("secret_id"),
                "label": item.get("label"),
                "reason": item.get("reason"),
            }
            for item in result.get("skipped") or []
            if isinstance(item, dict)
        ],
    }


def show_batch(result: dict[str, Any], as_json: bool) -> None:
    if as_json:
        emit_json(result)
        return
    print(f"재발급 요청 {result['matched']}건, 건너뜀 {len(result['skipped'])}건")
    for item in result["requests"]:
        state = STATES.get(item["state"], item["state"])
        print(f"- {item.get('secret_label') or ''}: {state} (요청 {item['request_id']})")
        if item["state"] == "awaiting_approval":
            print("  담당자가 보안 화면에서 확인·승인해야 합니다: " + str(item.get("secure_url")))
    for item in result["skipped"]:
        print(f"- {item.get('label') or item.get('secret_id')}: 건너뜀 ({item.get('reason')})")


def show(result: dict[str, Any], as_json: bool) -> None:
    if as_json:
        emit_json(result)
        return
    state = STATES.get(result["state"], result["state"])
    print(f"{state}: {result.get('secret_label') or ''} (요청 {result['request_id']})")
    if result["key_ids"]:
        print("키 id: " + ", ".join(result["key_ids"]))
    for item in result["results"]:
        code = f" ({item['error_code']})" if item.get("error_code") else ""
        print(f"- {item['label']}: {item['result']}{code}")
    if result["state"] == "awaiting_approval":
        for label in result["proposed_targets"]:
            print(f"- 전달 대상: {label}")
        print("보안 화면에서 확인·승인해 주세요: " + str(result.get("secure_url")))


def send(gateway: Any, body: dict[str, Any]) -> dict[str, Any]:
    if getattr(gateway, "cli_device", False):
        from durumari_mcp import cli_device

        return gateway.context_request(  # type: ignore[no-any-return]
            cli_device.ROOT + "/secret-keys",
            {**body, "project_id": gateway.project_id},
            method="POST",
        )
    return gateway.context_request(NATIVE, body, method="POST")  # type: ignore[no-any-return]


def execute(args: Any, gateway: Any) -> None:
    action = args.secret_action
    if action == "key-status":
        if not re.fullmatch(ID, args.request_id):
            raise AdapterError("invalid_command_arguments")
        path = (
            gateway.item_path("secret-keys", args.request_id)
            if getattr(gateway, "cli_device", False)
            else NATIVE + "/" + args.request_id
        )
        show(receipt(gateway.context_request(path)), args.json)
        return
    if action == "batch-rotate":
        key = getattr(args, "request_key", None) or "secret-batch:" + uuid.uuid4().hex
        batch = batch_body(args.by, args.value, args.reason, key)
        show_batch(batch_send(gateway, batch), args.json)
        return
    body: dict[str, Any]
    if action == "generate":
        if not re.fullmatch(LABEL, args.name):
            raise AdapterError("invalid_secret_name")
        label = args.label or default_label(args.name, args.env)
        if not re.fullmatch(LABEL, label):
            raise AdapterError("invalid_secret_name")
        generator: dict[str, Any] = {"kind": args.kind}
        if args.key_id:
            if args.kind != "aes256-keyring" or not re.fullmatch(
                r"[A-Za-z0-9_-]{1,64}", args.key_id
            ):
                raise AdapterError("invalid_command_arguments")
            generator["key_id"] = args.key_id
        body = {
            "action": "generate",
            "request_key": request_key(args, "generate"),
            "secret": {
                "label": label,
                "tier": args.tier,
                "environment": args.env,
                "generator": generator,
            },
            "targets": [target_of(spec, args.name) for spec in args.target],
        }
    else:
        secret_id = resolve(gateway, args.name)
        kind = "add_target" if action == "add-target" else action
        body = {"action": kind, "request_key": request_key(args, kind), "secret_id": secret_id}
        if action == "rotate":
            body["reason"] = "leaked" if args.leaked else "scheduled"
        if action == "add-target":
            if not args.target:
                raise AdapterError("invalid_target")
            base = re.sub(r"_(LIVE|PREVIEW|DEVELOPMENT)$", "", args.name)
            body["targets"] = [target_of(spec, base) for spec in args.target]
    from durumari_mcp.project_gateway import ContextFailure

    try:
        result = receipt(send(gateway, body))
    except ContextFailure as failure:
        hint = {
            "label_exists": "같은 이름이 있습니다. 'secret rotate NAME'으로 갱신을 요청해 주세요.",
            "generator_required": "두루마리가 만든 값만 자동으로 갱신할 수 있어요.",
            "rotation_in_progress": "값을 보내는 중이에요. 끝난 뒤 다시 요청해 주세요.",
            "target_kind_unsupported": "이 서버에서 쓸 수 없는 전달 대상이에요.",
        }.get(failure.error["code"])
        if hint:
            print("두루마리: " + hint, file=sys.stderr)
        raise
    show(result, args.json)
