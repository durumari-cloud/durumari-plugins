"""Turn session digests into decision and work-log drafts with their origin.

A draft names where it came from (tool, session file relative to home, time) and is
built from structured signals only; no message history is copied. Every text passes the
secret filter; a draft whose title still looks like a credential is dropped.
"""

from __future__ import annotations

import hashlib
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from durumari_mcp.local_import.secrets import scrub, sensitive
from durumari_mcp.local_import.sessions import LABELS, Digest

RECENT = timedelta(days=3)


def short_hash(value: str, size: int = 16) -> str:
    return hashlib.sha256(value.encode("utf-8", "replace")).hexdigest()[:size]


def home_label(path: Path) -> str:
    """A readable location without the person's home folder name."""
    try:
        return "~/" + str(path.relative_to(Path.home()))
    except ValueError:
        return str(path)


def when_label(value: str | None) -> str:
    moment = parse_time(value)
    return moment.astimezone().strftime("%Y-%m-%d %H:%M") if moment else "시각 모름"


def parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def origin(digest: Digest, when: str | None) -> dict[str, Any]:
    result: dict[str, Any] = {
        "provider": digest.provider,
        "label": home_label(digest.path)[:200],
        "session_id": digest.session_id[:128],
    }
    if when:
        result["occurred_at"] = when[:40]
    return result


def source_footer(digest: Digest, when: str | None) -> str:
    folder = f" · 폴더 `{Path(digest.cwd).name}`" if digest.cwd else ""
    return (
        f"## 출처\n- {LABELS[digest.provider]} 세션 `{home_label(digest.path)}`{folder}"
        f" · {when_label(when)}\n"
        "- 대화 원문은 저장하지 않았어요. 이 초안은 세션의 구조 신호에서 추렸어요."
    )


def clean(text: str) -> tuple[str, int]:
    text, dropped = scrub(text)
    return text.strip(), dropped


def _draft(
    digest: Digest, kind: str, key: str, title: str, body: str, when: str | None
) -> dict[str, Any] | None:
    title, dropped_title = clean(title)
    body, _dropped = clean(body)
    if not title or not body or dropped_title or sensitive(title):
        return None
    draft: dict[str, Any] = {
        "source_id": f"{digest.provider}:{digest.session_id[:40]}:{kind}:{short_hash(key)}",
        "title": " ".join(title.split())[:200],
        "kind": kind,
        "body": body[:60000],
        "tags": [digest.provider.replace("_", "-")],
        "origin": origin(digest, when),
    }
    if digest.cwd:
        folder = Path(digest.cwd).name
        if folder and len(folder) <= 40 and not sensitive(folder):
            draft["tags"].append(folder)
    return draft


def work_log_title(digest: Digest, current: str) -> str:
    """The session's own title, else its folder and the step in progress.

    A person's first request is often a long instruction, so it never becomes the title.
    """
    if digest.title and digest.title.strip():
        return " ".join(digest.title.split())[:120]
    folder = Path(digest.cwd).name if digest.cwd else LABELS[digest.provider]
    step = " ".join(current.split())
    return f"{folder} — {step[:100]}"


def session_drafts(digest: Digest, now: datetime | None = None) -> list[dict[str, Any]]:
    """Decisions the session settled and, when its plan is unfinished, one work log."""
    now = now or datetime.now(UTC)
    drafts = []
    seen: set[str] = set()
    for decision in digest.decisions[:12]:
        if decision.key in seen:
            continue
        seen.add(decision.key)
        body = f"{decision.body}\n\n{source_footer(digest, decision.when)}"
        draft = _draft(digest, "decision", decision.key, decision.title, body, decision.when)
        if draft is None:
            continue
        moment = parse_time(decision.when)
        if moment:
            draft["properties"] = {"decision.date": moment.date().isoformat()}
        drafts.append(draft)
    unfinished = [text for text, status in digest.plan if status in {"pending", "in_progress"}]
    if unfinished:
        done = [text for text, status in digest.plan if status == "completed"]
        current = next((t for t, s in digest.plan if s == "in_progress"), unfinished[0])
        label = LABELS[digest.provider]
        summary = digest.recap or f"{digest.name} — {label} 세션의 계획에서 남은 일."
        sections = [summary.strip()]
        if done:
            sections.append("## 완료한 일\n" + "\n".join(f"- {t}" for t in done))
        sections.append("## 남은 일\n" + "\n".join(f"- {t}" for t in unfinished))
        sections.append(f"## 다음 작업\n- {current}")
        sections.append(source_footer(digest, digest.ended))
        draft = _draft(
            digest,
            "work_log",
            "work-log",
            work_log_title(digest, current),
            "\n\n".join(sections),
            digest.ended,
        )
        if draft is not None:
            ended = parse_time(digest.ended)
            draft["work_log_status"] = (
                "in_progress" if ended and now - ended <= RECENT else "waiting"
            )
            drafts.append(draft)
    return drafts


def relative_key(root: Path, path: Path) -> str:
    return os.path.relpath(path, root).replace(os.sep, "/")
