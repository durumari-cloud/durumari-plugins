"""What to do after a folder-scope or legacy-state refusal (durumari#260).

The CLI prints these lines on the person's own stderr beside the fixed error code. They
name local paths, so nothing here is used on the MCP boundary or sent to a server.
"""

import json
import os
import shlex
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from durumari_mcp.legacy import ambiguous_pairs

DEFAULT_SERVER = "https://app.durumari.cloud"
RELEASE_TIMEOUT = 2.0


def _root(args: Any) -> Path:
    cwd = Path(getattr(args, "workspace", None) or os.getcwd())
    try:
        cwd = cwd.resolve()
        from durumari_mcp.workspace_binding import binding_root

        return binding_root(cwd)
    except Exception:  # noqa: BLE001 - guidance never replaces the reported error
        return cwd


def _manifest(root: Path) -> dict[str, Any]:
    try:
        from durumari_mcp.legacy import manifest_path
        from durumari_mcp.onboarding import read_manifest

        return read_manifest(root) if manifest_path(root).exists() else {}
    except Exception:  # noqa: BLE001
        return {}


def stored_workspace(args: Any, root: Path) -> str | None:
    """The folder this connection was approved for, read from the OS profile."""
    try:
        from durumari_mcp.context_binding import bound_profile
        from durumari_mcp.project_credentials import load_project_profile

        name = getattr(args, "profile", None) or bound_profile(root, _manifest(root))
        if not name:
            return None
        workspace = load_project_profile(name).workspace
        return workspace if isinstance(workspace, str) and workspace else None
    except Exception:  # noqa: BLE001
        return None


def workspace_lines(args: Any) -> list[str]:
    """Stored and current folder, then the exact command that connects this folder."""
    root = _root(args)
    stored = stored_workspace(args, root)
    lines = [f"현재 폴더: {root}"]
    if stored is None:
        lines.append("이 폴더의 연결 정보가 현재 경로와 맞지 않습니다.")
    else:
        gone = "" if Path(stored).is_dir() else " (지금은 없는 경로)"
        lines.append(f"연결에 저장된 폴더: {stored}{gone}")
        if root == Path(stored) or Path(stored) in root.parents:
            lines.append(
                "이 폴더는 연결된 폴더 안에 있지만 별도 저장소·worktree이거나 따로 연결된 "
                "하위 폴더입니다. 또는 폴더 식별 정보가 승인 때와 달라졌습니다."
            )
        else:
            lines.append(
                "폴더를 옮기거나 복사한 것으로 보입니다. 연결은 승인받은 폴더에서만 쓸 수 있습니다."
            )
    lines.append(
        "이 폴더에서 다시 연결해 주세요. 브라우저 승인이 한 번 필요하고, 옛 연결과 기존 기록은 "
        "그대로 남습니다:"
    )
    lines.append(shlex.join(["durumari-mcp", "context-connect", "--workspace", str(root)]))
    if getattr(args, "command", None) == "secret":
        project = _manifest(root).get("project_id")
        named = (
            "이 폴더의 durumari.yaml에 공간 ID가 있어 --project는 생략할 수 있습니다."
            if isinstance(project, str) and project
            else "공간은 --project <공간 ID>로 알려 주세요."
        )
        lines.append(
            "비밀값 명령은 폴더 연결 없이도 쓸 수 있습니다. 웹 비밀값 화면 > 기기 설정에서 "
            "기기 추가 코드를 만들어 durumari-mcp device add로 이 컴퓨터를 한 번 등록하면 "
            "어느 폴더에서든 같은 secret 명령이 실행됩니다. " + named
        )
    return lines


def _changed(path: Path) -> str:
    try:
        return datetime.fromtimestamp(path.lstat().st_mtime).strftime("%Y-%m-%d")
    except OSError:
        return "알 수 없음"


def legacy_lines(args: Any) -> list[str]:
    """The pairs of old and new names that exist together, and how to settle them."""
    pairs = ambiguous_pairs([Path.home(), _root(args)])
    lines = [
        "이전 이름(malmoa)과 현재 이름(durumari)의 설정이 함께 있어 어느 쪽이 현재 것인지 "
        "정할 수 없습니다. 아무것도 바꾸지 않았습니다."
    ]
    for latest, old in pairs:
        lines.append(f"- {latest} (수정 {_changed(latest)}) 와 {old} (수정 {_changed(old)})")
    if not pairs:
        lines.append(
            "- 홈 폴더의 .durumari 와 .malmoa, 작업 폴더의 durumari.yaml 과 malmoa.yaml, "
            ".durumari 와 .malmoa 가 함께 있는지 확인해 주세요."
        )
    lines.append(
        "쓰지 않는 쪽을 다른 이름으로 옮겨 보관한 뒤(지우지 않아도 됩니다) 같은 명령을 다시 "
        "실행해 주세요. Git 상태나 커밋하지 않은 변경은 이 오류의 원인이 아닙니다."
    )
    return lines


def release(origin: str, installed: str) -> dict[str, Any] | None:
    """The public release announcement; one short request that sends only the version."""
    from durumari_mcp.version_info import parse_version, user_agent

    query = "?" + urlencode({"client_version": installed}) if parse_version(installed) else ""
    request = urllib.request.Request(
        origin + "/api/v2/release" + query, headers={"User-Agent": user_agent()}
    )
    with urllib.request.urlopen(request, timeout=RELEASE_TIMEOUT) as response:  # noqa: S310
        value = json.loads(response.read(32769)[:32768])
    return value if isinstance(value, dict) else None


def update_line(args: Any) -> str | None:
    """Name the update first when this CLI is older than the server announces."""
    try:
        from durumari_mcp.credentials import Profile
        from durumari_mcp.version_info import client_update, runtime_version

        server = getattr(args, "server", None) or _manifest(_root(args)).get("server")
        origin = Profile.trusted_origin(server if isinstance(server, str) else DEFAULT_SERVER)
        update = client_update(release(origin, runtime_version()), runtime_version())
    except Exception:  # noqa: BLE001 - offline or an older server: say nothing
        return None
    if update.get("state") not in {"update_available", "update_required"}:
        return None
    needed = "서버가 요구하는 최소 버전" if update["state"] == "update_required" else "최신 버전"
    target = update.get("required_version") or (
        update.get("minimum_version")
        if update["state"] == "update_required"
        else update.get("latest_version")
    )
    return (
        f"설치된 CLI {update.get('installed_version')}이(가) {needed} {target}보다 낮습니다. "
        "먼저 durumari-mcp update로 업데이트한 뒤 다시 실행해 주세요. 연결과 기록은 유지됩니다."
    )
