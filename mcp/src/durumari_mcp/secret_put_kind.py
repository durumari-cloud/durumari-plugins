"""`secret put --kind text|token|file` (#389): what the value is, with its value-free metadata.

A token carries its expiry (`--expires-on YYYY-MM-DD` or `--no-expiry`) and where it is
issued and rotated (`--issuance-url`, `--rotation-url`): the web form's `TokenMetadata`.
A file carries its name (`--filename`); its bytes are sent base64-encoded. Mistakes stop
before anything is read or sent, each with a fixed code and a Korean hint on stderr.
"""

import base64
import re
import sys
from datetime import date
from typing import Any
from urllib.parse import urlsplit

from durumari_mcp.credentials import AdapterError

KINDS = ("text", "token", "file")
DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
MAX_FILE_BYTES = 192000
MAX_URL = 2048
HINTS = {
    "token_options_require_token_kind": (
        "--expires-on, --no-expiry, --issuance-url, --rotation-url은 --kind token에만 쓸 수 "
        "있습니다."
    ),
    "file_options_require_file_kind": "--filename은 --kind file에만 쓸 수 있습니다.",
    "token_metadata_required": (
        "토큰은 --issuance-url, --rotation-url과 --expires-on YYYY-MM-DD(또는 --no-expiry)가 "
        "필요합니다."
    ),
    "invalid_expiry_date": "만료일은 YYYY-MM-DD 형식의 실제 날짜여야 합니다 (예: 2027-12-05).",
    "expiry_in_past": "만료일이 이미 지났습니다. 새로 발급한 값의 만료일을 넣어 주세요.",
    "invalid_management_url": "발급·교체 위치는 로그인 정보가 없는 http(s) 주소여야 합니다.",
    "file_name_required": "파일은 --filename으로 파일 이름을 알려 주세요.",
    "invalid_secret_file": (
        "파일 이름(경로 구분자·제어 문자 불가, 180자 이하)과 내용(비어 있지 않고 "
        "192,000바이트 이하)을 확인해 주세요."
    ),
    "secret_type_conflict": "파일은 보안 화면(웹)에서 교체해 주세요.",
}
TOKEN_OPTIONS = ("expires_on", "no_expiry", "issuance_url", "rotation_url")
KIND_OPTIONS = (*TOKEN_OPTIONS, "kind", "filename")


def refuse(code: str) -> AdapterError:
    """A fixed code; the hint names options only, never a value or a URL."""
    print("두루마리: " + HINTS[code], file=sys.stderr)
    return AdapterError(code)


def add_arguments(put: Any) -> None:
    put.add_argument(
        "--kind",
        choices=KINDS,
        help="What the value is: text (default), token (needs expiry and locations) or file",
    )
    expiry = put.add_mutually_exclusive_group()
    expiry.add_argument("--expires-on", metavar="YYYY-MM-DD", help="Token expiry date")
    expiry.add_argument("--no-expiry", action="store_true", help="The token never expires")
    put.add_argument("--issuance-url", help="Where the token is issued (http/https)")
    put.add_argument("--rotation-url", help="Where the token is rotated (http/https)")
    put.add_argument("--filename", help="With --kind file: the file's name in the vault")


def given(args: Any, option: str) -> bool:
    value = getattr(args, option, None)
    return value not in (None, False, "")


def management_url(text: str) -> str:
    try:
        parts = urlsplit(text)
        port = parts.port  # Raises on a malformed port.
    except ValueError:
        raise refuse("invalid_management_url") from None
    if (
        len(text) > MAX_URL
        or parts.scheme not in {"http", "https"}
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
        or any(ord(char) < 33 for char in text)
        or (port is not None and not 0 < port < 65536)
    ):
        raise refuse("invalid_management_url")
    return text


def expiration(args: Any, today: date | None = None) -> dict[str, str]:
    if args.no_expiry:
        return {"mode": "none"}
    text = args.expires_on
    try:
        if not isinstance(text, str) or not DAY.fullmatch(text):
            raise ValueError
        day = date.fromisoformat(text)
    except ValueError:
        raise refuse("invalid_expiry_date") from None
    if day < (today or date.today()):
        raise refuse("expiry_in_past")
    return {"mode": "date", "expires_on": day.isoformat()}


def safe_filename(name: str) -> bool:
    return (
        1 <= len(name) <= 180
        and name not in {".", ".."}
        and name == name.strip()
        and not name.endswith(".")
        and not any(ord(char) < 32 or ord(char) == 127 or char in '/\\:<>"|?*' for char in name)
    )


def shape_of(args: Any, *, today: date | None = None) -> dict[str, Any]:
    """The kind and value-free metadata to send; `{}` is a plain text put."""
    kind = getattr(args, "kind", None) or "text"
    if getattr(args, "resume", False) and any(given(args, option) for option in KIND_OPTIONS):
        # A kept request resends the kind and metadata it was first asked with.
        raise AdapterError("invalid_command_arguments")
    if kind != "token" and any(given(args, option) for option in TOKEN_OPTIONS):
        raise refuse("token_options_require_token_kind")
    if kind != "file" and given(args, "filename"):
        raise refuse("file_options_require_file_kind")
    if kind == "token":
        if not (
            given(args, "issuance_url")
            and given(args, "rotation_url")
            and (given(args, "expires_on") or args.no_expiry)
        ):
            raise refuse("token_metadata_required")
        return {
            "kind": "token",
            "token": {
                "issuance_url": management_url(args.issuance_url),
                "rotation_url": management_url(args.rotation_url),
                "expiration": expiration(args, today),
            },
            "file": None,
        }
    if kind == "file":
        if getattr(args, "field", None) or getattr(args, "keep_newline", False):
            # A file is the issuer's whole output, byte for byte.
            raise AdapterError("invalid_command_arguments")
        if not given(args, "filename"):
            raise refuse("file_name_required")
        if not safe_filename(args.filename):
            raise refuse("invalid_secret_file")
        return {
            "kind": "file",
            "token": None,
            "file": {"filename": args.filename, "media_type": "application/octet-stream"},
        }
    return {}


def file_value(raw: bytes) -> str:
    """A file's bytes as sent: base64, never decoded or trimmed."""
    if not raw or len(raw) > MAX_FILE_BYTES:
        raise refuse("invalid_secret_file")
    return base64.b64encode(raw).decode("ascii")


def receipt_fields(result: dict[str, Any]) -> dict[str, Any]:
    """The kind and expiry a server receipt names; anything else is dropped."""
    kept: dict[str, Any] = {}
    kind = result.get("kind")
    if kind in KINDS:
        kept["kind"] = kind
    expires = result.get("expires_on")
    if isinstance(expires, str) and DAY.fullmatch(expires):
        kept["expires_on"] = expires
    elif "kind" in kept:
        kept["expires_on"] = None
    return kept


def describe(result: dict[str, Any]) -> str:
    """`토큰, 만료 2027-12-05, ` for a printed receipt; nothing for text."""
    kind = result.get("kind")
    if kind == "token":
        expires = result.get("expires_on")
        return "토큰, " + (f"만료 {expires}" if expires else "만료 없음") + ", "
    if kind == "file":
        return "파일, "
    return ""
