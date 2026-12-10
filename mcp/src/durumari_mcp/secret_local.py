"""CLI for local secret use: `secret run`, `secret env` and `secret cache`.

Local commands only; no MCP tool runs them, and Chat connections cannot use values.
"""

import json
import os
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from durumari_mcp.secret_use import SecretUseError

HINTS = {
    "secret_use_denied": "보안 화면에서 이 비밀값의 'Agent 사용' 권한과 현재 버전을 확인해 주세요.",
    "secret_not_found": "이 연결에서 볼 수 있는 이름인지 secret list로 확인해 주세요.",
    "secret_name_ambiguous": "같은 이름의 공유 비밀값이 여럿입니다. 내 비밀값으로 등록해 주세요.",
    "secret_offline_unavailable": (
        "서버에 연결할 수 없고 이 대상의 유효한 캐시가 없습니다. "
        "연결된 상태에서 한 번 실행해 주세요."
    ),
    "secret_space_unavailable": (
        "서버에 연결됐지만 이 공간을 찾을 수 없거나 볼 권한이 없습니다. "
        "--project의 공간 ID와 --server 주소가 맞는지 확인해 주세요."
    ),
    "target_approval_required": (
        "이 대상에서 처음 쓰는 비밀값입니다. "
        "보안 화면에서 승인한 뒤 같은 명령을 다시 실행해 주세요(--wait를 주면 승인을 기다립니다)."
    ),
    "env_not_gitignored": ".gitignore에 출력 파일을 추가한 뒤 다시 실행해 주세요.",
    "env_tracked_by_git": "git이 추적 중인 파일에는 비밀값을 쓰지 않습니다. 추적을 해제해 주세요.",
    "env_exists_confirm_required": "--force로 덮어쓰거나 터미널에서 실행해 확인해 주세요.",
    "env_value_unsafe": (
        "이 값은 셸이 명령으로 실행할 수 있는 글자($·백틱)와 작은따옴표·줄바꿈을 함께 담고 있어 "
        ".env에 쓰지 않았습니다. `secret run --template .env.durumari -- <명령>`으로 실행해 주세요."
    ),
    "invalid_template_line": "durumari://NAME 참조는 값 전체여야 합니다(KEY=durumari://NAME).",
    "tool_unavailable": "이 연결에서는 비밀값을 쓸 수 없습니다. Agent 기기 연결에서 실행해 주세요.",
    "device_approval_required": "브라우저에서 이 컴퓨터의 CLI를 승인한 뒤 다시 실행해 주세요.",
    "device_approval_denied": "승인하지 않아 실행하지 않았습니다.",
    "project_required": "--project <공간 ID>로 공간을 알려 주세요.",
    "insufficient_scope": "웹의 연결된 앱에서 'CLI 기기'의 비밀값 사용(SECURE)을 켜 주세요.",
    "secret_refs_required": "--env VAR[=NAME]를 주거나 .env.durumari 템플릿을 만들어 주세요.",
    "secret_env_tier_forbidden": (
        "복구용·실행용 또는 정책상 금지된 비밀값은 .env 평문 파일로 내보낼 수 없습니다. "
        "secret run을 사용해 주세요."
    ),
    "secret_tier_forbidden": "이 등급의 비밀값은 Agent에서 사용할 수 없습니다.",
    "secret_environment_denied": "이 연결의 환경 범위에서 사용할 수 없는 비밀값입니다.",
}


WAIT_MINUTES = 10
MAX_WAIT_MINUTES = 120
# How often the waiting command reads its targets' state (value-free, uncounted; #468).
POLL_SECONDS = (2.0, 5.0)
POLL_SLOWER_AFTER = 60.0
SLEEP = time.sleep
CLOCK = time.monotonic


def wait_minutes(text: str) -> int:
    """`--wait[=MINUTES]`: a whole number of minutes from 1 to `MAX_WAIT_MINUTES`."""
    import argparse

    if not text.isascii() or not text.isdigit() or not 1 <= int(text) <= MAX_WAIT_MINUTES:
        raise argparse.ArgumentTypeError(f"--wait takes 1 to {MAX_WAIT_MINUTES} minutes")
    return int(text)


def add_commands(actions: Any) -> None:
    run = actions.add_parser(
        "run", help="Run a command with secrets injected as environment variables only"
    )
    run.add_argument(
        "--env",
        action="append",
        metavar="VAR[=NAME]",
        help="Inject secret NAME (default: VAR) as VAR; repeatable",
    )
    run.add_argument("--template", help="Read durumari:// references from this .env template")
    run.add_argument("--offline", action="store_true", help="Use only the local cache")
    run.add_argument(
        "--verbose", action="store_true", help="Print the injected names (never values)"
    )
    run.add_argument("child_command", nargs="*", help="Command after --")
    env = actions.add_parser(
        "env", help="Write .env from a .env.durumari template (gitignored, owner-only)"
    )
    env.add_argument("--template", help="Template path (default: .env.durumari)")
    env.add_argument("--output", help="Output path (default: .env)")
    env.add_argument("--force", action="store_true", help="Overwrite an existing file")
    env.add_argument("--offline", action="store_true", help="Use only the local cache")
    env.add_argument("--json", action="store_true", help="Print a JSON receipt")
    for action in (run, env):
        action.add_argument(
            "--no-open",
            dest="open_browser",
            action="store_false",
            help="Print the secure-screen link of a first use but do not open the browser",
        )
        action.add_argument(
            "--wait",
            nargs="?",
            type=wait_minutes,
            const=WAIT_MINUTES,
            default=None,
            metavar="MINUTES",
            help="Wait for a person to approve a first use on the secure screen, then "
            f"continue (default {WAIT_MINUTES} minutes, at most {MAX_WAIT_MINUTES})",
        )
    cache = actions.add_parser("cache", help="Show or clear the local OS-store secret cache")
    cache.add_argument("operation", choices=["status", "clear"])
    cache.add_argument("--json", action="store_true", help="Print JSON")
    for action in (run, env, cache):
        action.add_argument("--workspace", default=os.getcwd())
        action.add_argument("--profile")


def cache_status(cache: Any) -> dict[str, Any]:
    now = time.time()
    keys = cache.device_keys(create=False)
    items = [
        {
            "id": secret_id,
            "label": meta.get("label"),
            "revision": meta.get("revision"),
            "policy_revision": meta.get("policy_revision"),
            "targets": len(meta.get("targets", [])),
            "expires_in": max(0, int(meta.get("expires_at", 0) - now)),
        }
        for secret_id, meta in sorted(cache.index().items(), key=lambda kv: str(kv[1].get("label")))
    ]
    return {
        "device_id": keys.device_id if keys else None,
        "items": items,
    }


MAX_OPENED = 5


def show_approval(
    error: SecretUseError, args: Any, opener: Callable[[str], Any] | None = None
) -> None:
    """Print every waiting target's secure-screen link and open them where a browser can.

    Only a person approves, on that screen; this command never answers for them (#467).
    """
    from durumari_mcp.cli_device import can_open_browser

    for url in error.secure_urls:
        print("보안 화면에서 확인·승인해 주세요: " + url, file=sys.stderr)
    if error.secure_urls and (sys.stdin is None or not sys.stdin.isatty()):
        # Run by an Agent: its MCP tool can show the person the same button.
        ids = ", ".join('"' + url.rsplit("/", 1)[1] + '"' for url in error.secure_urls)
        print(
            f"두루마리: Agent는 durumari_secret_status(target_ids=[{ids}])로 "
            "「보안 화면 열기」 버튼을 보일 수 있습니다.",
            file=sys.stderr,
        )
    if not error.secure_urls or not getattr(args, "open_browser", True):
        return
    if opener is None:
        if not can_open_browser():
            return
        import webbrowser

        opener = webbrowser.open
    for url in error.secure_urls[:MAX_OPENED]:
        try:
            opener(url)
        except Exception:  # noqa: BLE001 - the printed link is the fallback
            return
    print("두루마리: 브라우저에서 보안 화면을 열었습니다.", file=sys.stderr)


def wait_for_enter() -> bool:
    """A server before #468 cannot say when a person approved: in a terminal, True once
    the person presses Enter to try again."""
    stdin, stderr = sys.stdin, sys.stderr
    if stdin is None or not stdin.isatty() or stderr is None or not stderr.isatty():
        print(
            "두루마리: 이 서버는 승인 여부를 알려 주지 않아 --wait는 터미널에서만 "
            "기다릴 수 있습니다.",
            file=sys.stderr,
        )
        return False
    print(
        "두루마리: 보안 화면에서 승인한 뒤 Enter를 누르면 이어서 실행합니다. 그만두려면 Ctrl+C.",
        end="",
        file=stderr,
    )
    stderr.flush()
    try:
        stdin.readline()
    except (KeyboardInterrupt, EOFError):
        print(file=stderr)
        return False
    return True


def wait_for_decision(gateway: Any, target_ids: list[str], minutes: int) -> str:
    """Read the waiting targets' state until a person decided or the time is up (#468).

    `approved` once every target is approved, `denied` as soon as one is refused,
    `timeout`, `stopped` (Ctrl+C), or `unsupported` when the server has no read path.
    Reading asks for no value and counts no request; nothing here decides anything.
    """
    from durumari_mcp.credentials import AdapterError
    from durumari_mcp.project_gateway import ContextFailure
    from durumari_mcp.secret_use import target_state

    started = CLOCK()
    deadline = started + minutes * 60
    announced = False
    try:
        while True:
            states = []
            for target_id in target_ids:
                try:
                    state = target_state(gateway, target_id)
                except ContextFailure:
                    raise  # a refusal (login ended, target gone): waiting cannot help
                except AdapterError:
                    state = "pending"  # the network hiccuped: keep waiting
                if state is None:
                    return "unsupported"
                if state == "denied":
                    return "denied"
                states.append(state)
            if all(state == "approved" for state in states):
                return "approved"
            if not announced:
                print(
                    f"두루마리: 보안 화면의 승인을 기다립니다(최대 {minutes}분). "
                    "승인되면 이어서 실행합니다. 그만두려면 Ctrl+C.",
                    file=sys.stderr,
                )
                announced = True
            at = CLOCK()
            if at >= deadline:
                return "timeout"
            pause = POLL_SECONDS[0] if at - started < POLL_SLOWER_AFTER else POLL_SECONDS[1]
            SLEEP(min(pause, max(0.0, deadline - at)))
    except KeyboardInterrupt:
        print(file=sys.stderr)
        return "stopped"


WAIT_ENDED = {
    "denied": "두루마리: 보안 화면에서 거절되어 실행하지 않았습니다.",
    "timeout": (
        "두루마리: 기다리는 동안 승인되지 않았습니다. 승인한 뒤 같은 명령을 다시 실행해 주세요."
    ),
    "again": (
        "두루마리: 승인된 뒤에도 서버가 값을 주지 않았습니다. "
        "보안 화면에서 대상 상태를 확인해 주세요."
    ),
}


def execute(args: Any, gateway_for: Callable[[Any], Any]) -> None:
    from durumari_mcp.secret_cache import SecretCache
    from durumari_mcp.secret_env import execute_env, execute_run

    gateway = gateway_for(args)
    profile = gateway.profile
    cache = SecretCache(profile.connection_id, profile.project_id)
    workspace = Path(profile.workspace).resolve()
    try:
        if args.secret_action in {"run", "env"}:
            command = execute_run if args.secret_action == "run" else execute_env
            minutes = getattr(args, "wait", None)
            # Targets a person already approved while this command waited: a second
            # refusal for the same ones ends, so the wait never asks in a loop.
            waited: set[str] = set()
            manual = False
            while True:
                try:
                    command(args, gateway, cache, workspace)
                    return
                except SecretUseError as error:
                    if str(error) != "target_approval_required" or not error.secure_urls:
                        raise
                    error.reported = True
                    ids = [url.rsplit("/", 1)[1] for url in error.secure_urls]
                    if set(ids) <= waited:
                        print(WAIT_ENDED["again"], file=sys.stderr)
                        raise
                    if manual:
                        print("두루마리: 아직 승인되지 않았습니다.", file=sys.stderr)
                    else:
                        print("두루마리: 대상 " + ", ".join(error.names), file=sys.stderr)
                        print(HINTS[str(error)], file=sys.stderr)
                        show_approval(error, args)
                    if not minutes:
                        raise
                    outcome = "unsupported" if manual else wait_for_decision(gateway, ids, minutes)
                    if outcome == "approved":
                        waited.update(ids)
                        continue
                    if outcome == "unsupported":
                        manual = True
                        if wait_for_enter():
                            continue
                    elif outcome in WAIT_ENDED:
                        print(WAIT_ENDED[outcome], file=sys.stderr)
                    raise
        elif args.operation == "status":
            print(json.dumps(cache_status(cache), ensure_ascii=False))
        else:
            removed = cache.clear()
            result = {"status": "cleared", "removed": removed}
            print(json.dumps(result) if args.json else f"로컬 캐시 {removed}개를 지웠습니다.")
    except SecretUseError as error:
        if getattr(error, "reported", False):
            raise
        if error.names:
            print("두루마리: 대상 " + ", ".join(error.names), file=sys.stderr)
        hint = HINTS.get(str(error))
        if hint:
            print(hint, file=sys.stderr)
        raise
    except Exception as error:
        hint = HINTS.get(str(error))
        if hint:
            print(hint, file=sys.stderr)
        raise
