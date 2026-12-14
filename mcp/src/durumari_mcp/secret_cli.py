"""Pipe a newly issued value into the project vault without it reaching any output.

`secret put NAME --stdin` reads a pipe; `secret put NAME --from-cmd -- <cmd...>`
captures only the child's stdout while its stderr stays visible. `--replace` only
requests replacing a same-named secret you may write: the value is staged and a person
approves it on the secure screen (never applied directly). The value is never
printed, logged or placed in an error: output is the name, version and IDs only.
`--field NAME=<jsonpath>` (repeatable) stores several values from a JSON reply and shows
the rest of it with every value masked; `--capture-stderr` holds the issuer's stderr and
shows it masked. When the issuer fails or the upload fails, its output is sealed in this
computer's OS store (`secret_cache.PutOutbox`, 3 days) and `secret put --resume` retries
the same request keys; expired records are discarded with a notice.
`secret run`, `secret env` and `secret cache` use values locally (`secret_local`).
`secret generate|rotate|retire|add-target|key-status` ask the server to make and deliver
a value after approval; they send and print no value (`secret_keys`).
`secret account add|import` register login accounts after approval (`secret_accounts`).
`--kind token|file` stores a token with its expiry and issuance/rotation locations, or a
file, as the web form does (`secret_put_kind`, #389).
"""

import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any

from durumari_mcp.credentials import AdapterError
from durumari_mcp.json_output import emit_json

LABEL = r"[A-Za-z_][A-Za-z0-9_.-]{0,99}"
ID = r"[a-f0-9-]{36}"
MAX_CHARS = 64000
MAX_BYTES = 256000
ROUTE = "/api/v2/agent/secrets"
FOLDER_FALLBACK_WARNING = (
    "두루마리: 이 컴퓨터는 아직 폴더 연결로 비밀값을 쓰고 있어요. 곧 폴더 연결로는 "
    "비밀값을 쓸 수 없게 돼요. 'durumari-mcp device add'로 이 컴퓨터를 한 번 승인해 주세요."
)


def add_commands(subcommands: Any) -> None:
    parser = subcommands.add_parser(
        "secret", help="Register piped secrets and list value-free vault metadata"
    )
    actions = parser.add_subparsers(dest="secret_action", required=True, parser_class=type(parser))
    put = actions.add_parser("put", help="Store a new value read from a pipe or a command")
    put.add_argument("name", nargs="?", help="Secret name (omit with --field)")
    source = put.add_mutually_exclusive_group()
    source.add_argument("--stdin", action="store_true", help="Read the value from a pipe")
    source.add_argument(
        "--from-cmd", action="store_true", help="Capture the stdout of the command after --"
    )
    source.add_argument(
        "--resume",
        action="store_true",
        help="Retry values kept sealed in this computer's outbox after a failed put "
        "(same request key); NAME or --request-key picks one",
    )
    put.add_argument(
        "--field",
        action="append",
        default=[],
        metavar="NAME=JSONPATH",
        help="Store NAME from this path of the JSON output (repeatable, e.g. "
        "--field OPENAI_API_KEY=$.key); the rest of the output is shown masked",
    )
    put.add_argument(
        "--capture-stderr",
        action="store_true",
        help="With --from-cmd: hold the command's stderr and show it masked afterwards "
        "(it is never stored); without this, stderr passes through as it is",
    )
    put.add_argument(
        "--discard",
        action="store_true",
        help="With --resume: delete the kept values without storing them",
    )
    put.add_argument(
        "--keep-newline",
        action="store_true",
        help="Keep the final line break that is otherwise removed once",
    )
    put.add_argument("--timeout", type=int, default=120, help="Seconds for --from-cmd")
    put.add_argument(
        "--replace",
        action="store_true",
        help="Request replacing the same-named secret you may write; a person approves it "
        "on the secure screen (nothing changes before that)",
    )
    put.add_argument("--request-key", help="Reuse to retry an approval request safely")
    from durumari_mcp.secret_put_kind import add_arguments as add_kind_arguments

    add_kind_arguments(put)
    put.add_argument("source_command", nargs="*", help="Issuing command after --")
    listing = actions.add_parser("list", help="List names you may see; never values")
    listing.add_argument("--after", default="")
    info = actions.add_parser("info", help="Show one secret's value-free metadata")
    info.add_argument("id")
    status = actions.add_parser("status", help="Show an approval request's state")
    status.add_argument("operation_id")
    from durumari_mcp.secret_keys import add_commands as add_key_commands

    keys = add_key_commands(actions)
    from durumari_mcp.secret_accounts import add_commands as add_account_commands

    accounts = add_account_commands(actions)
    for action in (put, listing, info, status, *keys, *accounts):
        action.add_argument("--workspace", default=os.getcwd())
        action.add_argument("--profile")
        action.add_argument("--json", action="store_true", help="Print a JSON receipt")
    from durumari_mcp.secret_local import add_commands as add_local_commands

    add_local_commands(actions)
    for name, action in [*actions.choices.items(), *(("account", leaf) for leaf in accounts)]:
        if name == "cache" or (name == "account" and action not in accounts):
            continue
        action.add_argument(
            "--project", help="Space ID to use with this computer's approved CLI device"
        )
        action.add_argument("--server", help="Durumari server for the CLI device")
    device = subcommands.add_parser(
        "device", help="Approve this computer's CLI for secret use, without a folder connection"
    )
    choices = device.add_subparsers(dest="device_action", required=True, parser_class=type(device))
    add = choices.add_parser("add", help="Enter a code made on the secure screen (no browser)")
    add.add_argument("--code", help="Read the code from this argument instead of the prompt")
    current = choices.add_parser("status", help="Show this computer's CLI device")
    forget = choices.add_parser("forget", help="Remove this computer's device key and login")
    for action in (add, current, forget):
        action.add_argument("--server")
        action.add_argument("--json", action="store_true", help="Print JSON")


def read_capped(stream: IO[bytes]) -> bytes:
    data = bytearray()
    while len(data) <= MAX_BYTES:
        chunk = stream.read(min(65536, MAX_BYTES + 1 - len(data)))
        if not chunk:
            return bytes(data)
        data.extend(chunk)
    raise AdapterError("secret_value_too_large")


def from_stdin() -> bytes:
    stdin = sys.stdin
    if stdin is None or stdin.isatty():
        # Typing into a terminal would display the value; people use the secure screen.
        raise AdapterError("secret_stdin_requires_pipe")
    return read_capped(stdin.buffer)


@dataclass
class Issued:
    """What an issuing command left: its stdout (the value), held stderr, exit state."""

    stdout: bytes
    stderr: bytes | None
    code: int
    timed_out: bool


def run_issuer(command: list[str], timeout: int, *, capture_stderr: bool = False) -> Issued:
    if command[:1] == ["--"]:
        command = command[1:]
    if not command:
        raise AdapterError("source_command_required")
    if not 1 <= timeout <= 3600:
        raise AdapterError("invalid_command_arguments")
    executable = shutil.which(command[0])
    if executable is None:
        raise AdapterError("source_command_not_found")
    try:
        # No shell: arguments are passed as given. stdin stays attached so the issuing
        # tool can prompt; stderr stays visible unless the caller asked to hold it.
        process = subprocess.Popen(
            [executable, *command[1:]],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE if capture_stderr else None,
            shell=False,
        )
    except OSError:
        raise AdapterError("source_command_failed") from None
    expired = threading.Event()
    held = bytearray()
    reader = None
    if capture_stderr:
        assert process.stderr is not None
        errors = process.stderr

        def drain() -> None:
            # Keep reading past the cap so the child never blocks on a full pipe.
            while chunk := errors.read(65536):
                if len(held) < MAX_BYTES:
                    held.extend(chunk[: MAX_BYTES - len(held)])

        reader = threading.Thread(target=drain, daemon=True)
        reader.start()

    def stop() -> None:
        expired.set()
        process.kill()

    timer = threading.Timer(timeout, stop)
    timer.start()
    assert process.stdout is not None
    try:
        data = read_capped(process.stdout)
        code = process.wait()
    except AdapterError:
        process.kill()
        process.wait()
        raise
    finally:
        timer.cancel()
        process.stdout.close()
        if reader is not None:
            reader.join(5)
            assert process.stderr is not None
            process.stderr.close()
    return Issued(data, bytes(held) if capture_stderr else None, code, expired.is_set())


def from_command(command: list[str], timeout: int) -> bytes:
    issued = run_issuer(command, timeout)
    if issued.timed_out:
        raise AdapterError("source_command_timeout")
    if issued.code != 0:
        print("두루마리: 발급 명령 종료 코드 " + str(issued.code), file=sys.stderr)
        raise AdapterError("source_command_failed")
    return issued.stdout


def check(value: str) -> str:
    """Never empty, NUL or over the size cap."""
    if not value.strip():
        raise AdapterError("secret_value_empty")
    if "\x00" in value:
        raise AdapterError("secret_value_invalid")
    if len(value) > MAX_CHARS:
        raise AdapterError("secret_value_too_large")
    return value


def normalize(raw: bytes, *, keep_newline: bool) -> str:
    """Strict UTF-8; one final line break removed by default; never empty or NUL."""
    try:
        value = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise AdapterError("secret_value_not_utf8") from None
    if not keep_newline:
        value = value.removesuffix("\r\n") if value.endswith("\r\n") else value.removesuffix("\n")
    return check(value)


# --field NAME=<jsonpath> ------------------------------------------------------------------

MAX_FIELDS = 20
SEGMENT = re.compile(
    r"\.([^.\[\]\s]+)|\[(\d+)\]|\[\s*\"((?:[^\"\\]|\\.)*)\"\s*\]|\[\s*'([^']*)'\s*\]"
)
MISSING = object()


def parse_path(text: str) -> tuple[str | int, ...]:
    """A small JSONPath subset: `$.a.b[0]`, `$["a.b"]`, jq-style `.a.b` or bare `a.b`."""
    path = text.strip()
    if path.startswith("$"):
        path = path[1:]
    elif path and path[0] not in ".[":
        path = "." + path
    segments: list[str | int] = []
    position = 0
    while position < len(path):
        found = SEGMENT.match(path, position)
        if found is None:
            raise AdapterError("invalid_field_path")
        name, index, quoted, single = found.groups()
        if name is not None:
            segments.append(name)
        elif index is not None:
            segments.append(int(index))
        elif quoted is not None:
            try:
                segments.append(json.loads('"' + quoted + '"'))
            except ValueError:
                raise AdapterError("invalid_field_path") from None
        else:
            segments.append(single)
        position = found.end()
    if not segments:
        raise AdapterError("invalid_field_path")
    return tuple(segments)


def parse_fields(specs: list[str]) -> list[tuple[str, str]]:
    fields: list[tuple[str, str]] = []
    for spec in specs:
        name, separator, path = spec.partition("=")
        if not separator or not re.fullmatch(LABEL, name):
            raise AdapterError("invalid_field")
        parse_path(path)
        fields.append((name, path.strip()))
    names = [name for name, _ in fields]
    if len(fields) > MAX_FIELDS or len(set(names)) != len(names):
        raise AdapterError("invalid_field")
    return fields


def pick(document: Any, segments: tuple[str | int, ...]) -> Any:
    node = document
    for segment in segments:
        if isinstance(segment, int) and isinstance(node, list) and segment < len(node):
            node = node[segment]
        elif isinstance(node, dict) and str(segment) in node:
            node = node[str(segment)]
        else:
            return MISSING
    return node


def masked(
    node: Any, picks: dict[tuple[str | int, ...], str], at: tuple[str | int, ...] = ()
) -> Any:
    """The output's shape with every scalar hidden; stored paths name their secret."""
    if at in picks:
        return f"<저장: {picks[at]}>"
    if isinstance(node, dict):
        return {
            (key if len(key) <= 64 else "<가린 키>"): masked(value, picks, (*at, key))
            for key, value in node.items()
        }
    if isinstance(node, list):
        shown = [masked(value, picks, (*at, index)) for index, value in enumerate(node[:20])]
        return shown + (["…"] if len(node) > 20 else [])
    if node is None or isinstance(node, bool):
        return node
    if isinstance(node, str):
        return f"<가림 {len(node)}자>"
    return "<가림 숫자>"


def string_leaves(node: Any) -> list[str]:
    if isinstance(node, dict):
        return [leaf for value in node.values() for leaf in string_leaves(value)]
    if isinstance(node, list):
        return [leaf for value in node for leaf in string_leaves(value)]
    return [node] if isinstance(node, str) else []


def parsed_output(raw: bytes) -> Any:
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return MISSING


def show_output(raw: bytes, fields: list[tuple[str, str]]) -> None:
    """The rest of a --field command's output, masked, so a person can choose paths."""
    document = parsed_output(raw)
    if document is MISSING:
        print(
            f"두루마리: 발급 명령 출력이 JSON이 아닙니다 ({len(raw)}바이트, 내용은 가림).",
            file=sys.stderr,
        )
        return
    picks = {parse_path(path): name for name, path in fields}
    print("두루마리: 발급 명령 출력 (값은 가림):", file=sys.stderr)
    print(json.dumps(masked(document, picks), ensure_ascii=False, indent=2), file=sys.stderr)


def show_stderr(held: bytes, raw: bytes) -> None:
    """Held issuer stderr with the value (and every string of a JSON value) masked."""
    if not held:
        return
    from durumari_mcp.secret_redact import StreamRedactor

    candidates = [raw.decode("utf-8", "replace").strip()]
    document = parsed_output(raw)
    if document is not MISSING:
        candidates.extend(string_leaves(document))
    redactor = StreamRedactor(candidates)
    text = (redactor.feed(held) + redactor.flush()).decode("utf-8", "replace")
    print("두루마리: 발급 명령 stderr (값은 가림):", file=sys.stderr)
    print(text.rstrip("\n"), file=sys.stderr)


def values_for(raw: bytes, header: dict[str, Any]) -> dict[str, str]:
    items = header["items"]
    if (header.get("shape") or {}).get("kind") == "file":
        from durumari_mcp.secret_put_kind import file_value

        return {items[0]["label"]: file_value(raw)}
    if not header.get("fields"):
        return {items[0]["label"]: normalize(raw, keep_newline=bool(header.get("keep_newline")))}
    document = parsed_output(raw)
    if document is MISSING:
        raise AdapterError("secret_output_not_json")
    values: dict[str, str] = {}
    for item in items:
        value = pick(document, parse_path(item["path"]))
        if value is MISSING:
            print(
                f"두루마리: 출력에 {item['label']} 경로({item['path']})가 없습니다.",
                file=sys.stderr,
            )
            raise AdapterError("secret_field_missing")
        if not isinstance(value, str):
            print(f"두루마리: {item['label']} 경로의 값이 문자열이 아닙니다.", file=sys.stderr)
            raise AdapterError("secret_field_not_string")
        values[item["label"]] = check(value)
    return values


PROJECT_LINE = re.compile(r"^#\s*durumari-project:\s*([a-f0-9-]{36})\s*$")


def template_project(args: Any, cwd: Path) -> str | None:
    """`# durumari-project: <space id>` in the .env template names the space for a CLI device."""
    path = Path(getattr(args, "template", None) or cwd / ".env.durumari")
    try:
        for line in path.read_text(encoding="utf-8").splitlines()[:50]:
            found = PROJECT_LINE.match(line.strip())
            if found:
                return found.group(1)
    except (OSError, UnicodeError):
        pass
    return None


def summary_of(args: Any) -> str:
    """What the approval page shows as this CLI's own words: the command, never a value."""
    action = getattr(args, "secret_action", "")
    if action == "run":
        child = [part for part in getattr(args, "child_command", []) if part != "--"]
        return ("secret run -- " + " ".join(child))[:80]
    if action == "account":
        return ("secret account " + str(getattr(args, "account_action", "")))[:80]
    return ("secret " + action)[:80]


def gateway_for(args: Any) -> Any:
    """The folder connection when this folder has one and this computer is not yet a CLI
    device; otherwise the CLI device, which works in any folder and names its space."""
    from durumari_mcp.cli_device import DEFAULT_SERVER, DeviceGateway, DeviceStore
    from durumari_mcp.context_binding import bound_profile
    from durumari_mcp.legacy import manifest_path
    from durumari_mcp.onboarding import read_manifest
    from durumari_mcp.project_credentials import load_project_profile
    from durumari_mcp.project_gateway import ProjectGateway
    from durumari_mcp.workspace_binding import binding_root

    cwd = Path(args.workspace).resolve(strict=True)
    root = binding_root(cwd)
    manifest = read_manifest(root) if manifest_path(root).exists() else None
    name = args.profile or (bound_profile(root, manifest) if manifest is not None else None)
    explicit = getattr(args, "project", None)
    server = getattr(args, "server", None) or (manifest or {}).get("server") or DEFAULT_SERVER
    use_device = bool(explicit) or not name
    if not use_device and not args.profile:
        use_device = DeviceStore(server).signed_in()
    if not use_device and name:
        load_project_profile(name).check_workspace(str(cwd))
        os.chdir(cwd)
        # The folder path is retiring (Context f96877fc, #159): warn until 0.4.106 stops
        # choosing it; the message never names a secret or a value.
        print(FOLDER_FALLBACK_WARNING, file=sys.stderr)
        return ProjectGateway(name, "mcp")
    project = explicit or template_project(args, cwd) or (manifest or {}).get("project_id")
    if not project:
        print(
            "두루마리: 어느 공간의 비밀값인지 --project <공간 ID>로 알려 주세요. "
            ".env.durumari에 '# durumari-project: <공간 ID>' 줄을 두면 생략할 수 있습니다.",
            file=sys.stderr,
        )
        raise AdapterError("project_required")
    os.chdir(cwd)
    device = DeviceGateway(server, project, cwd, summary=summary_of(args))
    if name and not explicit:
        try:
            load_project_profile(name).check_workspace(str(cwd))
            device.legacy = ProjectGateway(name, "mcp")
        except AdapterError:
            pass  # No usable folder connection here: nothing to bring along.
    return device


def receipt(result: dict[str, Any], name: str) -> dict[str, Any]:
    """Allowlisted fields only; a response is never echoed as received."""
    status = result.get("status")
    keys = {
        "created": ("status", "label", "id", "revision", "project_id"),
        "approval_required": (
            "status",
            "label",
            "operation_id",
            "state",
            "secure_url",
            "expires_at",
            "project_id",
        ),
    }.get(status if isinstance(status, str) else "")
    if keys is None or result.get("label") != name:
        raise AdapterError("invalid_secret_receipt")
    kept = {key: result.get(key) for key in keys}
    from durumari_mcp.secret_put_kind import receipt_fields

    # The kind and expiry the server stored or staged (#389), checked like every field.
    kept.update(receipt_fields(result))
    # Only the one known reason passes; anything else is dropped, never echoed.
    if status == "approval_required" and result.get("reason") == "shadows_shared":
        kept["reason"] = "shadows_shared"
    return kept


def execute(args: Any) -> None:
    action = args.secret_action
    if action in {"run", "env", "cache"}:
        from durumari_mcp.secret_local import execute as execute_local

        execute_local(args, gateway_for)
        return
    if action == "put":
        execute_put(args)
        return
    if action == "account":
        from durumari_mcp.secret_accounts import execute as execute_accounts

        execute_accounts(args, gateway_for)
        return
    if action in {"generate", "rotate", "retire", "add-target", "key-status", "batch-rotate"}:
        from durumari_mcp.secret_keys import execute as execute_keys

        execute_keys(args, gateway_for(args))
        return
    gateway = gateway_for(args)
    device = getattr(gateway, "cli_device", False)
    if action == "list":
        if args.after and not re.fullmatch(ID, args.after):
            raise AdapterError("invalid_command_arguments")
        result = gateway.context_request(
            gateway.listing_path(args.after)
            if device
            else ROUTE + ("?after=" + args.after if args.after else "")
        )
    elif action == "info":
        if not re.fullmatch(ID, args.id):
            raise AdapterError("invalid_command_arguments")
        result = gateway.context_request(
            gateway.item_path("secrets", args.id) if device else ROUTE + "/" + args.id
        )
    else:
        if not re.fullmatch(ID, args.operation_id):
            raise AdapterError("invalid_command_arguments")
        result = gateway.context_request(
            gateway.item_path("operations", args.operation_id)
            if device
            else ROUTE + "/operations/" + args.operation_id
        )
    emit_json(result)


# secret put ---------------------------------------------------------------------------------

REQUEST_KEY = r"[A-Za-z0-9_.:-]{1,128}"


def open_outbox() -> Any:
    from durumari_mcp.secret_cache import PutOutbox

    return PutOutbox()


def project_of(gateway: Any) -> str:
    project = getattr(gateway, "project_id", None) or getattr(
        getattr(gateway, "profile", None), "project_id", None
    )
    return project if isinstance(project, str) else ""


def item_key(base: str, label: str, path: str | None, replace: bool) -> str:
    """One request key per stored item, the same every time the same put is retried."""
    if path is None and not replace:
        return base
    seed = "\x00".join((base, label, path or "", "replace" if replace else "create"))
    return "secret-put:" + hashlib.sha256(seed.encode()).hexdigest()[:40]


def items_for(
    base: str, name: str | None, fields: list[tuple[str, str]], replace: bool
) -> list[dict[str, Any]]:
    if not fields:
        assert name is not None
        pairs: list[tuple[str, str | None]] = [(name, None)]
    else:
        pairs = [(label, path) for label, path in fields]
    return [
        {
            "label": label,
            "path": path,
            "replace": replace,
            "request_key": item_key(base, label, path, replace),
            "done": False,
        }
        for label, path in pairs
    ]


PUT_DEFAULTS = {
    "resume": False,
    "discard": False,
    "field": [],
    "capture_stderr": False,
    # #389: a Namespace built before --kind is a text put.
    "kind": None,
    "expires_on": None,
    "no_expiry": False,
    "issuance_url": None,
    "rotation_url": None,
    "filename": None,
}


def validate_put(args: Any) -> tuple[list[tuple[str, str]], dict[str, Any]]:
    # Callers that build their own Namespace (tests, other entry points) predate the
    # --resume/--field/--capture-stderr options (#303): treat a missing one as unset.
    for option, default in PUT_DEFAULTS.items():
        if not hasattr(args, option):
            setattr(args, option, list(default) if isinstance(default, list) else default)
    sources = [args.stdin, args.from_cmd, args.resume]
    if sum(sources) != 1:
        raise AdapterError("invalid_command_arguments")
    if args.source_command and not args.from_cmd:
        raise AdapterError("invalid_command_arguments")
    if (args.capture_stderr and not args.from_cmd) or (args.discard and not args.resume):
        raise AdapterError("invalid_command_arguments")
    if args.field and args.name and not args.resume:
        # --field names each secret; a positional name would be ambiguous.
        raise AdapterError("invalid_command_arguments")
    if not args.resume and not args.field and not args.name:
        raise AdapterError("invalid_command_arguments")
    if args.name and not re.fullmatch(LABEL, args.name):
        raise AdapterError("invalid_secret_name")
    if args.request_key and not re.fullmatch(REQUEST_KEY, args.request_key):
        raise AdapterError("invalid_request_key")
    from durumari_mcp.secret_put_kind import shape_of

    fields = parse_fields(args.field)
    return fields, shape_of(args)


def register(
    gateway: Any, item: dict[str, Any], value: str, shape: dict[str, Any] | None = None
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "label": item["label"],
        "value": value,
        "request_key": item["request_key"],
    }
    if item["replace"]:
        body["replace"] = True
    # The kind and value-free metadata (#389); a text put sends and signs nothing more.
    shape = shape or {}
    body.update(shape)
    try:
        if getattr(gateway, "cli_device", False):
            # A device login alone registers nothing: the device key signs the space,
            # the name and the value's digest (never the value itself).
            from durumari_mcp import cli_device

            proof = gateway.challenge()
            fields = {
                "label": item["label"],
                "project_id": gateway.project_id,
                "replace": bool(item["replace"]),
                "request_key": item["request_key"],
                "value_sha256": hashlib.sha256(
                    body["value"].encode("utf-8", "surrogatepass")
                ).hexdigest(),
                **shape,
            }
            body.update(
                project_id=gateway.project_id,
                challenge_id=proof["id"],
                signature=gateway.sign(proof, "put", fields),
            )
            sent = gateway.context_request(cli_device.ROOT + "/secrets", body, method="POST")
        else:
            sent = gateway.context_request(ROUTE, body, method="POST")
        result = receipt(sent, item["label"])
    finally:
        body.clear()
    if item["replace"] and result["status"] != "approval_required":
        raise AdapterError("invalid_secret_receipt")
    return result


def hint(error: BaseException, replace: bool) -> None:
    from durumari_mcp.project_gateway import ContextFailure

    if not isinstance(error, ContextFailure):
        return
    if error.error["code"] == "label_exists" and not replace:
        print(
            "두루마리: 같은 이름이 있습니다. 교체하려면 --replace를 붙여 요청하고 "
            "보안 화면에서 승인해 주세요.",
            file=sys.stderr,
        )
    from durumari_mcp.secret_put_kind import HINTS

    code = error.error["code"]
    if code == "token_metadata_required" and replace:
        print(
            "두루마리: 이 이름은 토큰입니다. --kind token과 --expires-on YYYY-MM-DD(또는 "
            "--no-expiry), --issuance-url, --rotation-url을 함께 주어 교체를 요청해 주세요.",
            file=sys.stderr,
        )
    elif code in HINTS:
        print("두루마리: " + HINTS[code], file=sys.stderr)


def upload(
    gateway: Any, header: dict[str, Any], values: dict[str, str]
) -> tuple[list[dict[str, Any]], list[BaseException]]:
    """Register every item not yet stored; an item that fails stays for --resume."""
    results: list[dict[str, Any]] = []
    failures: list[BaseException] = []
    for item in header["items"]:
        if item["done"]:
            continue
        try:
            results.append(register(gateway, item, values[item["label"]], header.get("shape")))
            item["done"] = True
        except KeyboardInterrupt as error:
            failures.append(error)
            break
        except Exception as error:  # noqa: BLE001 - every failure keeps the value
            hint(error, item["replace"])
            failures.append(error)
    return results, failures


def when(seconds: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(seconds))


def keep(header: dict[str, Any], raw: bytes, box: Any = None) -> bool:
    """Seal what the issuer gave so `--resume` can retry it; say where it is."""
    secret = {"raw": base64.b64encode(raw).decode()}
    try:
        (box or open_outbox()).seal(header, secret)
    except AdapterError as error:
        print(
            f"두루마리: OS 보안 저장소에 발급값을 보관하지 못했습니다 ({error}). "
            "발급처에서 이 값을 폐기하고 다시 발급해 주세요.",
            file=sys.stderr,
        )
        return False
    finally:
        secret.clear()
    pending = ", ".join(item["label"] for item in header["items"] if not item["done"])
    print(
        f"두루마리: 저장하지 못한 발급값({pending})을 이 컴퓨터의 OS 보안 저장소에 봉인해 "
        f"두었습니다 (보관 {header['record_id'][:8]}, {when(header['expires_at'])}까지). "
        "'durumari-mcp secret put --resume'으로 같은 요청 키로 다시 저장하세요.",
        file=sys.stderr,
    )
    return True


def sweep(project: str) -> None:
    """Discard expired outbox records and mention pending ones; never blocks a put."""
    try:
        box = open_outbox()
        expired = box.purge()
        pending = [h for h in box.entries().values() if h.get("project_id") == project]
    except AdapterError:
        return
    days = outbox_days()
    for header in expired:
        labels = ", ".join(
            str(item.get("label")) for item in header.get("items", []) if not item.get("done")
        )
        print(
            f"두루마리: 보관 기간({days}일)이 지나 저장하지 못한 발급값을 폐기했습니다: {labels} "
            f"(보관 {str(header.get('record_id', ''))[:8]}). 발급처에서 그 값을 폐기하고 "
            "필요하면 다시 발급해 주세요.",
            file=sys.stderr,
        )
    if pending:
        print(
            f"두루마리: 이 공간에 아직 저장하지 못한 발급값 보관분이 {len(pending)}개 있습니다. "
            "'durumari-mcp secret put --resume'으로 다시 저장하세요.",
            file=sys.stderr,
        )


def outbox_days() -> int:
    from durumari_mcp.secret_cache import OUTBOX_SECONDS

    return OUTBOX_SECONDS // 86_400


def print_receipts(args: Any, results: list[dict[str, Any]], *, many: bool) -> None:
    from durumari_mcp.secret_put_kind import describe

    if args.json:
        if results:
            emit_json({"items": results} if many else results[0])
        return
    for result in results:
        if result["status"] == "created":
            print(
                f"저장됨: {result['label']} ({describe(result)}revision {result['revision']}, "
                f"id {result['id']})"
            )
        else:
            label = "교체 승인 필요" if args.replace else "승인 필요"
            if result.get("reason") == "shadows_shared":
                print("같은 이름의 공유 비밀값이 있어, 사람이 승인해야 내 비밀값으로 저장됩니다.")
            print(f"{label}: {result['label']} ({describe(result)}요청 {result['operation_id']})")
            print("보안 화면에서 확인·승인해 주세요: " + str(result["secure_url"]))


def execute_put(args: Any) -> None:
    fields, shape = validate_put(args)
    # Resolve the approved device connection before running an issuing command.
    gateway = gateway_for(args)
    project = project_of(gateway)
    if args.resume:
        resume(args, gateway, project, fields)
        return
    sweep(project)
    base = args.request_key or "secret-put:" + uuid.uuid4().hex
    now = time.time()
    from durumari_mcp.secret_cache import OUTBOX_SECONDS

    header: dict[str, Any] = {
        "v": 1,
        "record_id": uuid.uuid4().hex,
        "project_id": project,
        "created_at": int(now),
        "expires_at": int(now) + OUTBOX_SECONDS,
        "base_key": base,
        "fields": bool(fields),
        "keep_newline": bool(args.keep_newline),
        "items": items_for(base, args.name, fields, bool(args.replace)),
        # Value-free, so it is kept with the header and resent by --resume (#389).
        "shape": shape,
    }
    if args.stdin:
        raw = from_stdin()
        issued = Issued(raw, None, 0, False)
    else:
        issued = run_issuer(args.source_command, args.timeout, capture_stderr=args.capture_stderr)
        raw = issued.stdout
    if issued.stderr is not None:
        show_stderr(issued.stderr, raw)
    if fields:
        show_output(raw, fields)
    if issued.timed_out or issued.code != 0:
        if issued.code != 0 and not issued.timed_out:
            print("두루마리: 발급 명령 종료 코드 " + str(issued.code), file=sys.stderr)
        if raw.strip():
            # A one-time value may already exist at the issuer: keep it, never send it.
            keep(header, raw)
        raise AdapterError(
            "source_command_timeout" if issued.timed_out else "source_command_failed"
        )
    try:
        values = values_for(raw, header)
    except AdapterError:
        if fields and raw.strip():
            keep(header, raw)
        raise
    results, failures = upload(gateway, header, values)
    values.clear()
    if failures:
        keep(header, raw)
    del raw
    print_receipts(args, results, many=bool(fields))
    if failures:
        raise failures[0]


def resume(args: Any, gateway: Any, project: str, fields: list[tuple[str, str]]) -> None:
    box = open_outbox()
    for header in box.purge():
        labels = ", ".join(str(item.get("label")) for item in header.get("items", []))
        print(
            f"두루마리: 보관 기간({outbox_days()}일)이 지나 폐기했습니다: {labels} "
            f"(보관 {str(header.get('record_id', ''))[:8]}).",
            file=sys.stderr,
        )
    entries = box.entries()
    selected = [
        record_id
        for record_id, header in sorted(
            entries.items(), key=lambda pair: pair[1].get("created_at", 0)
        )
        if header.get("project_id") == project
        and (not args.request_key or header.get("base_key") == args.request_key)
        and (
            not args.name or any(item.get("label") == args.name for item in header.get("items", []))
        )
    ]
    others = sum(1 for header in entries.values() if header.get("project_id") != project)
    if others:
        print(
            f"두루마리: 다른 공간의 보관분 {others}개는 건너뜁니다 "
            "(--project로 그 공간을 고르세요).",
            file=sys.stderr,
        )
    if not selected:
        raise AdapterError("secret_outbox_empty")
    if fields and len(selected) != 1:
        raise AdapterError("secret_outbox_ambiguous")
    if args.discard:
        for record_id in selected:
            box.discard(record_id)
            print(f"폐기됨: 보관 {record_id[:8]}")
        return
    results: list[dict[str, Any]] = []
    failures: list[BaseException] = []
    many = False
    for record_id in selected:
        header, secret = box.open(record_id)
        try:
            raw = base64.b64decode(secret.pop("raw"), validate=True)
        except (KeyError, ValueError, TypeError):
            raise AdapterError("secret_outbox_invalid") from None
        if fields:
            # A wrong path the first time: pick again from the same kept output.
            kept = [item for item in header["items"] if item["done"]]
            taken = {item["label"] for item in kept}
            remaining = [field for field in fields if field[0] not in taken]
            header["fields"] = True
            header["items"] = kept + (
                items_for(header["base_key"], None, remaining, bool(args.replace))
                if remaining
                else []
            )
        elif args.replace:
            for item in header["items"]:
                if not item["done"] and not item["replace"]:
                    item["replace"] = True
                    item["request_key"] = item_key(
                        header["base_key"], item["label"], item["path"], True
                    )
        many = many or bool(header.get("fields"))
        if header.get("fields"):
            show_output(raw, [(item["label"], item["path"]) for item in header["items"]])
        values = values_for(raw, header)
        stored, failed = upload(gateway, header, values)
        values.clear()
        results.extend(stored)
        if failed:
            keep(header, raw, box)
            failures.extend(failed)
        else:
            box.discard(record_id)
        del raw
        if failed and isinstance(failed[-1], KeyboardInterrupt):
            break
    print_receipts(args, results, many=many or len(results) > 1)
    if failures:
        raise failures[0]


def execute_device(args: Any) -> None:
    """`device add|status|forget`: this computer's CLI device, apart from any folder."""
    from pydantic import SecretStr

    from durumari_mcp import cli_device
    from durumari_mcp.project_gateway import ProjectTransport

    store = cli_device.DeviceStore(args.server or cli_device.DEFAULT_SERVER)
    transport = ProjectTransport(store.origin)
    transport.via = "cli"
    if args.device_action == "forget":
        removed = store.clear()
        result: dict[str, Any] = {"status": "forgotten" if removed else "absent"}
        if args.json:
            emit_json(result)
        else:
            print(
                "이 컴퓨터의 CLI 기기 키와 로그인을 지웠습니다. 서버의 기기는 웹에서 회수해 주세요."
                if removed
                else "이 컴퓨터에 CLI 기기가 없습니다."
            )
        return
    if args.device_action == "add":
        code = args.code
        if not code:
            if not sys.stdin.isatty():
                raise AdapterError("device_code_required")
            code = input("웹 비밀값 화면 > 기기 설정에서 만든 기기 추가 코드: ")
        result = cli_device.add_with_code(transport, store, code)
    else:
        data = store.load() or {}
        if not data.get("token"):
            raise AdapterError("device_approval_required")
        result = transport.request(
            cli_device.ROOT + "/current", token=SecretStr(data["token"]), scheme="Bearer"
        )
        result = {
            key: result.get(key)
            for key in ("id", "name", "platform", "state", "signed_in", "approval_expires_at")
        }
    if args.json:
        emit_json(result)
    else:
        print(f"CLI 기기: {result.get('name')} ({result.get('platform')}) · {result.get('state')}")
