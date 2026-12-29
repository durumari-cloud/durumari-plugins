"""Obsidian vault notes and a code folder's documents become document drafts.

A note keeps its own text (front matter removed). Front matter `tags`, inline `#tags`,
`type`/`category` and `date` become tags, a document type and the decision date; wiki
links and embeds between notes of the vault become relations. A folder contributes its
agent instructions (CLAUDE.md, AGENTS.md, GEMINI.md), README and the Markdown under
docs/, where ADRs become decisions and specifications become specs. Notes that hold a
credential-looking line are left out whole; nothing is rewritten silently.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import yaml

from durumari_mcp.local_import.drafts import relative_key, short_hash
from durumari_mcp.local_import.secrets import secret_file, sensitive

MAX_NOTE_BYTES = 200_000
MAX_FILES = 2000
SKIP_DIRS = {
    ".git",
    ".obsidian",
    ".trash",
    "node_modules",
    ".venv",
    "venv",
    "vendor",
    "dist",
    "build",
    "target",
    "__pycache__",
    ".next",
}
FRONT_MATTER = re.compile(r"\A---\r?\n(.*?)\r?\n---\r?\n?", re.DOTALL)
# Without `]]` at the next `]`, the text up to there holds no link: the second choice takes it
# at once, with an empty target.
WIKI_LINK = re.compile(
    r"(!?)\[\[([^\]\|#\^]++)(?:[#\^][^\]\|]*+)?(?:\|[^\]]*+)?\]\]|\[\[[^\]\|#\^][^\]]*+"
)
INLINE_TAG = re.compile(r"(?<![\w/&#])#([A-Za-z0-9가-힣_/-]{1,40})")
CODE = re.compile(r"```.*?```|`[^`\n]*`", re.DOTALL)
DECISION_TYPES = {"decision", "결정", "adr"}
SPEC_TYPES = {"spec", "specification", "명세", "design", "설계"}
ADR_PATH = re.compile(r"(?:^|/)(?:adr|adrs|decisions?|결정)(?:/|$)", re.IGNORECASE)
SPEC_PATH = re.compile(r"(?:^|/)(?:specs?|specifications?|design|rfcs?|명세)(?:/|$)", re.IGNORECASE)
INSTRUCTIONS = {"CLAUDE.md", "AGENTS.md", "GEMINI.md"}


def walk_markdown(root: Path) -> Iterator[Path]:
    count = 0
    for folder, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith("."))
        for name in sorted(files):
            path = Path(folder) / name
            if secret_file(path) or path.is_symlink():
                continue
            if name.lower().endswith((".md", ".markdown")):
                count += 1
                if count > MAX_FILES:
                    return
                yield path


def read_note(path: Path) -> str | None:
    try:
        if path.stat().st_size > MAX_NOTE_BYTES:
            return None
        return path.read_text("utf-8")
    except (OSError, UnicodeError):
        return None


def front_matter(text: str) -> tuple[dict[str, Any], str]:
    match = FRONT_MATTER.match(text)
    if not match:
        return {}, text
    try:
        meta = yaml.safe_load(match[1])
    except yaml.YAMLError:
        return {}, text
    return (meta if isinstance(meta, dict) else {}), text[match.end() :]


def _values(value: Any) -> list[str]:
    if isinstance(value, str):
        return [part.strip().lstrip("#") for part in re.split(r"[,\s]+", value) if part.strip()]
    if isinstance(value, list):
        return [str(item).strip().lstrip("#") for item in value if str(item).strip()]
    return []


def _tags(meta: dict[str, Any], body: str, extra: list[str]) -> list[str]:
    tags = [*extra, *_values(meta.get("tags")), *_values(meta.get("tag"))]
    tags += INLINE_TAG.findall(CODE.sub("", body))
    result: list[str] = []
    for tag in tags:
        tag = tag.strip()[:40]
        if tag and tag.casefold() not in {t.casefold() for t in result} and not sensitive(tag):
            result.append(tag)
    return result[:10]


def _date(meta: dict[str, Any]) -> str | None:
    for key in ("date", "decided", "created"):
        value = meta.get(key)
        text = str(value) if value is not None else ""
        match = re.match(r"\d{4}-\d{2}-\d{2}", text)
        if match:
            return match[0]
    return None


def _classify(meta: dict[str, Any], key: str) -> tuple[str, str | None]:
    declared = {v.casefold() for v in _values(meta.get("type")) + _values(meta.get("category"))}
    if declared & DECISION_TYPES or ADR_PATH.search(key):
        return "decision", None
    if declared & SPEC_TYPES or SPEC_PATH.search(key):
        return "document", "spec"
    return "document", None


def _draft(
    source_id: str,
    title: str,
    body: str,
    meta: dict[str, Any],
    key: str,
    tags: list[str],
    provider: str,
    label: str,
    occurred_at: str | None,
) -> dict[str, Any]:
    kind, document_type = _classify(meta, key)
    draft: dict[str, Any] = {
        "source_id": source_id,
        "title": title[:200],
        "kind": kind,
        "body": body,
        "tags": tags,
        "origin": {"provider": provider, "label": label[:200]},
    }
    if occurred_at:
        draft["origin"]["occurred_at"] = occurred_at
    if document_type:
        draft["document_type"] = document_type
    date = _date(meta)
    if kind == "decision" and date:
        draft["properties"] = {"decision.date": date}
    return draft


def _modified(path: Path) -> str | None:
    from datetime import UTC, datetime

    try:
        return datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat(timespec="seconds")
    except OSError:
        return None


def vault_drafts(root: Path) -> tuple[list[dict[str, Any]], int]:
    """Drafts for a vault's notes and how many were left out for credentials."""
    root = root.resolve()
    vault = root.name
    notes: list[tuple[Path, str, dict[str, Any], str]] = []
    excluded = 0
    for path in walk_markdown(root):
        text = read_note(path)
        if text is None or not text.strip():
            continue
        meta, body = front_matter(text)
        if sensitive(text) or sensitive(meta):
            excluded += 1
            continue
        notes.append((path, relative_key(root, path), meta, body))
    by_name: dict[str, str] = {}
    ids = {}
    for path, key, _meta, _body in notes:
        source_id = f"obsidian:{short_hash(str(root), 12)}:{short_hash(key, 24)}"
        ids[key] = source_id
        by_name.setdefault(path.stem.casefold(), source_id)
        by_name.setdefault(key.casefold().removesuffix(".md"), source_id)
    drafts = []
    for path, key, meta, body in notes:
        relations = []
        for _embed, target in WIKI_LINK.findall(body):
            name = target.strip().casefold().removesuffix(".md")
            target_id = by_name.get(name) if name else None
            if target_id and target_id != ids[key] and target_id not in relations:
                relations.append(target_id)
        heading = next(
            (line.lstrip("# ").strip() for line in body.splitlines() if line.startswith("# ")),
            None,
        )
        title = meta.get("title") if isinstance(meta.get("title"), str) else heading or path.stem
        draft = _draft(
            ids[key],
            str(title).strip() or path.stem,
            body.strip() or f"# {path.stem}",
            meta,
            key,
            _tags(meta, body, ["obsidian"]),
            "obsidian",
            f"{vault}/{key}",
            _modified(path),
        )
        if relations:
            draft["relations"] = relations[:8]
        drafts.append(draft)
    return drafts, excluded


def folder_files(root: Path) -> list[Path]:
    root = root.resolve()
    found = []
    for name in sorted(os.listdir(root)) if root.is_dir() else []:
        path = root / name
        if (
            path.is_file()
            and not path.is_symlink()
            and (name in INSTRUCTIONS or re.fullmatch(r"README(?:\.[a-z-]+)?\.md", name, re.I))
        ):
            found.append(path)
    for folder in ("docs", "doc", "adr", "decisions"):
        if (root / folder).is_dir():
            found.extend(walk_markdown(root / folder))
    return found[:300]


def folder_drafts(root: Path) -> tuple[list[dict[str, Any]], int]:
    root = root.resolve()
    drafts, excluded = [], 0
    for path in folder_files(root):
        text = read_note(path)
        if text is None or not text.strip():
            continue
        meta, body = front_matter(text)
        if sensitive(text) or sensitive(meta):
            excluded += 1
            continue
        key = relative_key(root, path)
        heading = next(
            (line.lstrip("# ").strip() for line in body.splitlines() if line.startswith("# ")),
            None,
        )
        title = f"{root.name} — {path.name}" if path.name in INSTRUCTIONS else heading or path.stem
        extra = [root.name[:40]]
        if path.name in INSTRUCTIONS:
            extra.append("agent-instructions")
        draft = _draft(
            f"folder:{short_hash(str(root), 12)}:{short_hash(key, 24)}",
            title,
            body.strip(),
            meta,
            key,
            _tags(meta, "", extra),
            "folder",
            f"{root.name}/{key}",
            _modified(path),
        )
        drafts.append(draft)
    return drafts, excluded


def obsidian_vaults(home: Path | None = None) -> list[Path]:
    """Vaults the Obsidian app knows, from its own settings file (paths only)."""
    home = home or Path.home()
    roaming = Path(os.environ.get("APPDATA", home / "AppData" / "Roaming"))
    candidates = [
        home / "Library" / "Application Support" / "obsidian" / "obsidian.json",
        home / ".config" / "obsidian" / "obsidian.json",
        roaming / "obsidian" / "obsidian.json",
    ]
    for settings in candidates:
        try:
            data = json.loads(settings.read_text("utf-8"))
        except (OSError, ValueError, UnicodeError):
            continue
        vaults = data.get("vaults") if isinstance(data, dict) else None
        if isinstance(vaults, dict):
            paths = [
                Path(v["path"])
                for v in vaults.values()
                if isinstance(v, dict) and isinstance(v.get("path"), str)
            ]
            return [path for path in paths if path.is_dir()][:10]
    return []
