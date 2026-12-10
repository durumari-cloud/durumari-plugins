"""Register login accounts in the project vault from a terminal (durumari-cloud/durumari#277).

`secret account add SERVICE --login-url URL --login-id ID` reads the password from a pipe
(`--password-stdin`), from a password manager's command (`--password-from-cmd -- <cmd>`) or,
in an interactive terminal, from a hidden prompt. There is no option that takes the password
as an argument. `secret account import --csv FILE` reads an AWS console credentials file
(User name, Password, Console sign-in URL) or a generic one (service, login_url, login_id,
password[, memo, label, auth_method]); every row becomes one account.

Nothing is stored until a person approves on the secure screen: the request carries the
values once, the server keeps them encrypted until then, and this command prints only the
request ID, counts and the secure-screen link. No login ID, password or memo is printed,
logged or placed in an error. With a CLI device the device key signs the digest of the exact
rows sent, so a device login alone registers nothing.
"""

import csv
import getpass
import hashlib
import io
import re
import sys
import uuid
from datetime import date
from pathlib import Path
from typing import Any

from durumari_mcp.credentials import AdapterError
from durumari_mcp.json_output import emit_json

ROUTE = "/api/v2/agent/secrets/accounts"
MAX_ITEMS = 100
MAX_CSV_BYTES = 1024 * 1024
MAX_PASSWORD = 4096
MAX_MEMO = 4000
AUTH_METHODS = ("password", "sso", "passkey")
# AWS IAM console credentials files have used each of these for the sign-in address.
AWS_URL_COLUMNS = ("console sign-in url", "console login link", "console sign-in link")
AWS_KEY_COLUMNS = ("access key id", "secret access key")
# The console downloads the same files with headers in the account's language (#277). Each
# localized name maps to the English column it stands for; unknown names stay as they are.
AWS_HEADER_ALIASES = {
    "사용자 이름": "user name",
    "암호": "password",
    "비밀번호": "password",
    "콘솔 로그인 url": "console sign-in url",
    "콘솔 로그인 링크": "console sign-in link",
    "액세스 키 id": "access key id",
    "비밀 액세스 키": "secret access key",
    "보안 액세스 키": "secret access key",
}
GENERIC_COLUMNS = ("service", "login_url", "login_id")
RECEIPT = (
    "status",
    "operation_id",
    "project_id",
    "state",
    "total",
    "create",
    "replace",
    "secure_url",
    "expires_at",
)


def add_commands(actions: Any) -> list[Any]:
    """`secret account add|import`; returns the leaf parsers for the shared options."""
    account = actions.add_parser(
        "account", help="Register login accounts; a person approves on the secure screen"
    )
    choices = account.add_subparsers(
        dest="account_action", required=True, parser_class=type(account)
    )
    add = choices.add_parser("add", help="Register one account (password never as an argument)")
    add.add_argument("service", help="Service name shown in the vault, e.g. AWS")
    add.add_argument("--label", help="Vault name; default SERVICE")
    add.add_argument("--login-url", required=True, help="Login page (https://...)")
    add.add_argument("--login-id", required=True, help="User name or e-mail used to log in")
    add.add_argument("--auth-method", choices=AUTH_METHODS, default="password")
    add.add_argument(
        "--allowed-origin", action="append", default=[], help="Extra exact origin (repeatable)"
    )
    add.add_argument("--change-url", help="Where the password is changed")
    add.add_argument("--recovery-url", help="Where the account is recovered")
    expiry = add.add_mutually_exclusive_group()
    expiry.add_argument("--expires-on", help="Password expiry date YYYY-MM-DD")
    expiry.add_argument("--no-expiry", action="store_true", help="The password does not expire")
    source = add.add_mutually_exclusive_group()
    source.add_argument(
        "--password-stdin", action="store_true", help="Read the password from a pipe"
    )
    source.add_argument(
        "--password-from-cmd",
        action="store_true",
        help="Capture the stdout of the password manager command after --",
    )
    add.add_argument("--memo-stdin", action="store_true", help="Read a memo from a pipe")
    add.add_argument("--timeout", type=int, default=120, help="Seconds for --password-from-cmd")
    add.add_argument("source_command", nargs="*", help="Password manager command after --")
    imported = choices.add_parser("import", help="Register every row of a credentials CSV file")
    imported.add_argument("--csv", required=True, type=Path, help="AWS console or generic CSV")
    imported.add_argument("--service", help="Service name for AWS rows (default AWS)")
    for leaf in (add, imported):
        leaf.add_argument(
            "--replace",
            action="store_true",
            help="Update an account of the same service and login ID you may write "
            "(after approval); without it such a row is refused",
        )
        leaf.add_argument("--request-key", help="Reuse to retry an approval request safely")
    return [add, imported]


def clean(value: str | None, code: str, limit: int) -> str | None:
    if value is None:
        return None
    if "\x00" in value or len(value) > limit:
        raise AdapterError(code)
    return value


def password_of(args: Any) -> str | None:
    from durumari_mcp.secret_cli import from_command, from_stdin, normalize

    if args.password_stdin and args.source_command:
        raise AdapterError("invalid_command_arguments")
    if args.password_stdin:
        return clean(
            normalize(from_stdin(), keep_newline=False), "account_password_invalid", MAX_PASSWORD
        )
    if args.password_from_cmd:
        raw = from_command(args.source_command, args.timeout)
        return clean(normalize(raw, keep_newline=False), "account_password_invalid", MAX_PASSWORD)
    if args.source_command:
        raise AdapterError("invalid_command_arguments")
    if args.auth_method != "password":
        return None
    stdin = sys.stdin
    if stdin is None or not stdin.isatty():
        # A password must come from a pipe flag, a command or a hidden prompt, never argv.
        raise AdapterError("account_password_source_required")
    value = getpass.getpass("비밀번호(화면에 나오지 않아요): ")
    if not value:
        raise AdapterError("account_password_required")
    return clean(value, "account_password_invalid", MAX_PASSWORD)


def memo_of(args: Any) -> str | None:
    from durumari_mcp.secret_cli import from_stdin

    if not args.memo_stdin:
        return None
    if args.password_stdin:
        # One pipe cannot carry both; the password goes through a command or the prompt.
        raise AdapterError("invalid_command_arguments")
    raw = from_stdin()
    try:
        value = raw.decode("utf-8").removesuffix("\n")
    except UnicodeDecodeError:
        raise AdapterError("account_memo_invalid") from None
    return clean(value, "account_memo_invalid", MAX_MEMO) or None


def account_fields(args: Any) -> dict[str, Any]:
    account: dict[str, Any] = {
        "service": args.service,
        "login_url": args.login_url,
        "auth_method": args.auth_method,
    }
    if args.allowed_origin:
        account["allowed_origins"] = list(args.allowed_origin)
    if args.change_url:
        account["change_url"] = args.change_url
    if args.recovery_url:
        account["recovery_url"] = args.recovery_url
    if args.expires_on:
        try:
            date.fromisoformat(args.expires_on)
        except ValueError:
            raise AdapterError("invalid_command_arguments") from None
        account["expiration"] = {"mode": "date", "expires_on": args.expires_on}
    elif args.no_expiry:
        account["expiration"] = {"mode": "none"}
    return account


def one_item(args: Any) -> dict[str, Any]:
    if not args.service.strip() or not args.login_id or len(args.login_id) > 320:
        raise AdapterError("invalid_command_arguments")
    item: dict[str, Any] = {
        "account": account_fields(args),
        "login_id": args.login_id,
        "password": password_of(args),
        "memo": memo_of(args),
    }
    if args.label:
        item["label"] = args.label
    return item


def column(name: str | None) -> str:
    key = " ".join((name or "").split()).lower()
    return AWS_HEADER_ALIASES.get(key, key)


def csv_rows(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    try:
        with path.open("rb") as handle:
            raw = handle.read(MAX_CSV_BYTES + 1)
    except OSError:
        raise AdapterError("account_csv_unreadable") from None
    if len(raw) > MAX_CSV_BYTES:
        raise AdapterError("account_csv_too_large")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise AdapterError("account_csv_not_utf8") from None
    try:
        reader = csv.DictReader(io.StringIO(text))
        headers = [column(name) for name in reader.fieldnames or []]
        rows = [
            {column(key): (value or "") for key, value in row.items() if isinstance(value, str)}
            for row in reader
        ]
    except csv.Error:
        raise AdapterError("account_csv_invalid") from None
    return headers, rows


def csv_items(path: Path, service: str | None) -> tuple[list[dict[str, Any]], bool]:
    """Rows as account items, and whether the file also held access keys (not imported)."""
    headers, rows = csv_rows(path)
    items: list[dict[str, Any]] = []
    aws_url = next((name for name in AWS_URL_COLUMNS if name in headers), None)
    if "user name" in headers and "password" in headers and aws_url:
        for row in rows:
            if not any(value.strip() for value in row.values()):
                continue
            items.append(
                {
                    "account": {
                        "service": service or "AWS",
                        "login_url": row.get(aws_url, "").strip(),
                        "auth_method": "password",
                    },
                    "login_id": row.get("user name", "").strip(),
                    "password": row.get("password") or None,
                    "memo": None,
                }
            )
        keys = any(name in headers for name in AWS_KEY_COLUMNS)
    elif all(name in headers for name in GENERIC_COLUMNS):
        for row in rows:
            if not any(value.strip() for value in row.values()):
                continue
            method = row.get("auth_method", "").strip() or "password"
            item: dict[str, Any] = {
                "account": {
                    "service": row.get("service", "").strip() or (service or ""),
                    "login_url": row.get("login_url", "").strip(),
                    "auth_method": method,
                },
                "login_id": row.get("login_id", "").strip(),
                "password": row.get("password") or None,
                "memo": row.get("memo") or None,
            }
            if row.get("label", "").strip():
                item["label"] = row["label"].strip()
            items.append(item)
        keys = False
    else:
        raise AdapterError("account_csv_format_unknown")
    if not items:
        raise AdapterError("account_csv_empty")
    if len(items) > MAX_ITEMS:
        raise AdapterError("account_csv_too_many")
    for number, item in enumerate(items, start=1):
        if (
            not item["login_id"]
            or not item["account"]["service"]
            or not item["account"]["login_url"]
            or item["account"]["auth_method"] not in AUTH_METHODS
        ):
            # The row number only: the row itself may hold a password.
            print(f"두루마리: CSV {number}번째 계정 행의 칸을 확인해 주세요.", file=sys.stderr)
            raise AdapterError("account_csv_invalid_row")
        clean(item["password"], "account_password_invalid", MAX_PASSWORD)
        clean(item["memo"], "account_memo_invalid", MAX_MEMO)
    return items, keys


def receipt(result: dict[str, Any]) -> dict[str, Any]:
    """Allowlisted fields only; a response is never echoed as received."""
    if result.get("status") != "approval_required" or not isinstance(result.get("total"), int):
        raise AdapterError("invalid_secret_receipt")
    return {key: result.get(key) for key in RECEIPT}


def send(args: Any, gateway: Any, items: list[dict[str, Any]]) -> dict[str, Any]:
    from durumari_mcp.project_gateway import ContextFailure

    key = args.request_key or "secret-account:" + uuid.uuid4().hex
    if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", key):
        raise AdapterError("invalid_request_key")
    body: dict[str, Any] = {"items": items, "request_key": key, "replace": bool(args.replace)}
    try:
        if getattr(gateway, "cli_device", False):
            from durumari_mcp import cli_device

            proof = gateway.challenge()
            fields = {
                "items_sha256": hashlib.sha256(cli_device.canonical({"items": items})).hexdigest(),
                "project_id": gateway.project_id,
                "replace": bool(args.replace),
                "request_key": key,
            }
            body.update(
                project_id=gateway.project_id,
                challenge_id=proof["id"],
                signature=gateway.sign(proof, "account", fields),
            )
            sent = gateway.context_request(cli_device.ROOT + "/accounts", body, method="POST")
        else:
            sent = gateway.context_request(ROUTE, body, method="POST")
        return receipt(sent)
    except ContextFailure as failure:
        code = failure.error.get("code")
        details = failure.error.get("details") or {}
        if code == "account_exists":
            print(
                "두루마리: 같은 서비스와 로그인 ID의 계정이 있습니다. 바꾸려면 --replace를 "
                "붙여 요청하고 보안 화면에서 승인해 주세요.",
                file=sys.stderr,
            )
        elif code == "invalid_account" and isinstance(details.get("row"), int):
            named = [f for f in details.get("fields", []) if isinstance(f, str)][:10]
            print(
                f"두루마리: {details['row']}번째 계정의 칸을 확인해 주세요: {', '.join(named)}",
                file=sys.stderr,
            )
        elif code == "duplicate_account_rows":
            print("두루마리: 같은 서비스와 로그인 ID가 두 번 들어 있습니다.", file=sys.stderr)
        raise
    finally:
        for item in items:
            item.clear()
        items.clear()
        body.clear()


def execute(args: Any, gateway_for: Any) -> None:
    # Resolve the approved device connection before reading or running anything.
    gateway = gateway_for(args)
    keys = False
    if args.account_action == "add":
        items = [one_item(args)]
    else:
        items, keys = csv_items(args.csv, args.service)
    result = send(args, gateway, items)
    if args.json:
        emit_json(result)
    else:
        print(
            f"승인 필요: 계정 {result['total']}개 (새 {result['create']}, "
            f"갱신 {result['replace']}) · 요청 {result['operation_id']}"
        )
        print("보안 화면에서 확인·승인해 주세요: " + str(result["secure_url"]))
        print(f"상태 확인: durumari-mcp secret status {result['operation_id']}")
    if args.account_action == "import":
        if keys:
            print(
                "두루마리: 이 파일의 액세스 키 열은 가져오지 않았어요. 필요하면 "
                "'durumari-mcp secret put'으로 따로 등록해 주세요.",
                file=sys.stderr,
            )
        print(
            "두루마리: 원본 CSV에는 비밀번호가 평문으로 남아 있어요. 승인과 저장을 확인한 뒤 "
            f"지울지 정해 주세요(이 명령은 지우지 않아요): {args.csv}",
            file=sys.stderr,
        )
