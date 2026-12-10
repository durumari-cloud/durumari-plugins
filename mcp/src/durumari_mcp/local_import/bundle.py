"""Collect drafts from the places the person approved, bound and encrypt them.

`discover` only lists places and counts files by name and time, so an agent can ask the
person which ones to read. `collect` reads only the places it is given. `seal` encrypts
the bundle with a fresh AES-256-GCM key bound to the import task; the key goes in the
browser address fragment and never to the server.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from durumari_mcp.local_import import documents
from durumari_mcp.local_import.drafts import home_label, parse_time, session_drafts
from durumari_mcp.local_import.secrets import sensitive
from durumari_mcp.local_import.sessions import LABELS, READERS, locations, session_files

MAX_DRAFTS = 50  # The server's preview limit for one import.
MAX_BUNDLE_BYTES = 480_000  # Below the server's 500 kB preview input.
SESSION_SHARE = 30
PROVIDERS = tuple(READERS)


def discover(
    since_days: int = 14, folders: list[Path] | None = None, home: Path | None = None
) -> dict[str, Any]:
    """Places that could be read, with file counts; no file content is opened."""
    since = time.time() - since_days * 86400
    places = []
    for location in locations(home):
        files = session_files(location, since)
        places.append(
            {
                "source": location.provider,
                "label": LABELS[location.provider] + " 세션",
                "path": home_label(location.root),
                "found": location.root.is_dir(),
                "files": len(files),
            }
        )
    for vault in documents.obsidian_vaults(home):
        notes = sum(1 for _ in documents.walk_markdown(vault))
        places.append(
            {
                "source": "obsidian",
                "label": "Obsidian 볼트 " + vault.name,
                "path": str(vault),
                "found": True,
                "files": notes,
            }
        )
    for folder in folders or []:
        places.append(
            {
                "source": "folder",
                "label": "코드 폴더 " + folder.name,
                "path": str(folder),
                "found": folder.is_dir(),
                "files": len(documents.folder_files(folder)) if folder.is_dir() else 0,
            }
        )
    return {"since_days": since_days, "places": places}


@dataclass
class Collected:
    drafts: list[dict[str, Any]] = field(default_factory=list)
    sessions: Counter[str] = field(default_factory=Counter)
    excluded: int = 0
    left_out: int = 0
    first: str | None = None
    last: str | None = None

    def summary(self) -> dict[str, Any]:
        kinds = Counter(draft["kind"] for draft in self.drafts)
        by_origin = Counter(draft["origin"]["provider"] for draft in self.drafts)
        return {
            "decisions": kinds["decision"],
            "work_logs": kinds["work_log"],
            "documents": kinds["document"],
            "total": len(self.drafts),
            "sessions_read": dict(self.sessions),
            "by_origin": dict(by_origin),
            "excluded_for_credentials": self.excluded,
            "left_out_for_size": self.left_out,
            "period": {"from": self.first, "to": self.last},
            "titles": [
                {"kind": d["kind"], "title": d["title"], "origin": d["origin"]["label"]}
                for d in self.drafts
            ],
        }


def _within(folder: Path | None, cwd: str | None) -> bool:
    if folder is None:
        return True
    if not cwd:
        return False
    try:
        Path(cwd).resolve().relative_to(folder.resolve())
    except (ValueError, OSError):
        return False
    return True


def collect(
    sources: list[str],
    since_days: int = 14,
    vaults: list[Path] | None = None,
    folders: list[Path] | None = None,
    session_folder: Path | None = None,
    home: Path | None = None,
    now: datetime | None = None,
) -> Collected:
    """Drafts from the approved places only, newest sessions first, within the limits."""
    now = now or datetime.now(UTC)
    since = time.time() - since_days * 86400
    result = Collected()
    session_items: list[tuple[str, dict[str, Any]]] = []
    for location in locations(home):
        if location.provider not in sources:
            continue
        for path in session_files(location, since):
            try:
                digest = READERS[location.provider](path)
            except (OSError, UnicodeError, RecursionError):
                continue
            if digest is None or not _within(session_folder, digest.cwd):
                continue
            drafts = session_drafts(digest, now)
            if not drafts:
                continue
            result.sessions[location.provider] += 1
            for draft in drafts:
                session_items.append((digest.ended or digest.started or "", draft))
            for moment in (digest.started, digest.ended):
                stamp = parse_time(moment)
                if stamp:
                    text = stamp.date().isoformat()
                    result.first = min(result.first or text, text)
                    result.last = max(result.last or text, text)
    session_items.sort(key=lambda pair: pair[0], reverse=True)
    # Unfinished work first, then decisions; both newest first.
    session_items.sort(key=lambda pair: pair[1]["kind"] != "work_log")
    document_items: list[dict[str, Any]] = []
    for vault in vaults or []:
        drafts, excluded = documents.vault_drafts(vault)
        document_items.extend(drafts)
        result.excluded += excluded
    for folder in folders or []:
        drafts, excluded = documents.folder_drafts(folder)
        document_items.extend(drafts)
        result.excluded += excluded
    sessions = [draft for _, draft in session_items]
    # Sessions keep up to SESSION_SHARE places when documents are plenty, and the reverse.
    document_room = min(len(document_items), MAX_DRAFTS - min(len(sessions), SESSION_SHARE))
    chosen = sessions[: MAX_DRAFTS - document_room] + document_items[:document_room]
    result.left_out = len(sessions) + len(document_items) - len(chosen)
    size = 0
    for draft in chosen:
        if sensitive({k: v for k, v in draft.items() if k != "body"}) or sensitive(draft["body"]):
            result.excluded += 1
            continue
        weight = len(json.dumps(draft, ensure_ascii=False).encode()) + 2
        if size + weight > MAX_BUNDLE_BYTES:
            result.left_out += 1
            continue
        size += weight
        result.drafts.append(draft)
    known = {draft["source_id"] for draft in result.drafts}
    for draft in result.drafts:
        if "relations" in draft:
            # A link to a note left out stays in the text; an earlier import may still match.
            draft["relations"] = [
                r for r in draft["relations"] if r in known or r.startswith("obsidian:")
            ]
    return result


def bundle_json(drafts: list[dict[str, Any]]) -> str:
    return json.dumps({"version": 1, "drafts": drafts}, ensure_ascii=False, separators=(",", ":"))


def source_for(drafts: list[dict[str, Any]], stamp: str | None = None) -> dict[str, Any]:
    """The single preview source the browser sends after decrypting the bundle."""
    stamp = stamp or datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    return {
        "source_id": f"local-candidates:{stamp}",
        "title": "이 기기에서 찾은 후보",
        "format": "draft_bundle",
        "content": bundle_json(drafts),
    }


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def seal(source: dict[str, Any], task_ref: str) -> tuple[dict[str, str], str]:
    """Encrypt the preview source for one task; returns (upload body, fragment key)."""
    key = AESGCM.generate_key(bit_length=256)
    nonce = os.urandom(12)
    plain = json.dumps(source, ensure_ascii=False, separators=(",", ":")).encode()
    blob = nonce + AESGCM(key).encrypt(nonce, plain, task_ref.encode())
    upload = {
        "task_ref": task_ref,
        "ciphertext": b64(blob),
        "sha256": hashlib.sha256(blob).hexdigest(),
    }
    return upload, b64(key)


def _pad(value: str) -> str:
    return value + "=" * (-len(value) % 4)


def open_sealed(ciphertext: str, key: str, task_ref: str) -> dict[str, Any]:
    """The browser's side of `seal`, for tests and the CLI's self-check."""
    blob = base64.urlsafe_b64decode(_pad(ciphertext))
    plain = AESGCM(base64.urlsafe_b64decode(_pad(key))).decrypt(
        blob[:12], blob[12:], task_ref.encode()
    )
    value: dict[str, Any] = json.loads(plain)
    return value
