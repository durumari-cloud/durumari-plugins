"""Read local agent sessions for a few structured signals; never keep the conversation.

Each reader returns a `Digest`: the session's title, folder and time, its last plan, its
closing recap, the questions a person answered, approved plans and explicit
"결정:"/"Decision:" lines. Tool output, file contents and command results are skipped.

Formats, checked against real files on 2026-12-04 (durumari#352):
- Claude Code: ~/.claude/projects/<folder>/<session>.jsonl, records `user`/`assistant`
  (`message.content` blocks), `custom-title`. Plans come from TodoWrite and the desktop
  app's update_plan; recaps from wrap_up; answers from AskUserQuestion's toolUseResult.
- Codex: ~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl, `session_meta`, `response_item`
  (`message`, `function_call` update_plan) and `event_msg` item_completed AgentMessage.
- Gemini CLI: ~/.gemini/tmp/<project>/chats/session-*.json(l): metadata then messages
  (`type` user/gemini, `content`, `toolCalls` with write_todos).
- Grok Build: ~/.grok/sessions/<folder>/<uuid>/summary.json + updates.jsonl (ACP
  `sessionUpdate`: agent_message_chunk, user_message_chunk, plan).
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

MAX_SESSION_BYTES = 64 * 1024 * 1024
MAX_LINE_BYTES = 4 * 1024 * 1024
DECISION_LINE = re.compile(
    r"^\s*(?:[-*]\s+)?(?:\*\*)?(?:결정|Decision|Decided)(?:\*\*)?\s*(?:[:：]|—|-)\s*(?:\*\*)?"
    r"(?P<text>\S.{4,300}?)(?<!\s)\s*$",
    re.IGNORECASE,
)
AMBIENT = re.compile(r"<([a-z-]++)")
AMBIENT_END = re.compile(r"</([a-z-]++)>")


@dataclass
class Decision:
    title: str
    body: str
    when: str | None
    key: str


@dataclass
class Digest:
    provider: str
    session_id: str
    path: Path
    cwd: str | None = None
    title: str | None = None
    first_prompt: str | None = None
    started: str | None = None
    ended: str | None = None
    plan: list[tuple[str, str]] = field(default_factory=list)
    recap: str | None = None
    decisions: list[Decision] = field(default_factory=list)

    @property
    def name(self) -> str:
        title = self.title or self.first_prompt or ""
        title = re.sub(r"\s+", " ", title).strip()
        if title:
            return title[:120]
        folder = Path(self.cwd).name if self.cwd else ""
        return f"{folder or self.provider} 세션 {self.session_id[:8]}"


def _lines(path: Path) -> Iterator[dict[str, Any]]:
    if path.stat().st_size > MAX_SESSION_BYTES:
        return
    with path.open("rb") as handle:
        for raw in handle:
            if len(raw) > MAX_LINE_BYTES:
                continue
            try:
                value = json.loads(raw)
            except ValueError:
                continue
            if isinstance(value, dict):
                yield value


def _text(value: Any) -> str:
    """Plain text of a message content: a string, or text blocks only."""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts = []
        for block in value:
            if isinstance(block, dict) and block.get("type") in {
                "text",
                "Text",
                "output_text",
                "input_text",
            }:
                text = block.get("text")
                if isinstance(text, str):
                    parts.append(text)
            elif isinstance(block, str):
                parts.append(block)
        return "\n".join(parts)
    if isinstance(value, dict) and isinstance(value.get("text"), str):
        return str(value["text"])
    return ""


def _without_ambient(text: str) -> str:
    """The text without `<tag ...>...</tag>` blocks. A tag that is never closed stays, and
    costs a lookup instead of a reading of the rest of the text (#992)."""
    last = {found[1]: found.start() for found in AMBIENT_END.finditer(text)}
    kept: list[str] = []
    done = position = 0
    bracket = -1
    while found := AMBIENT.search(text, position):
        if bracket < found.end():
            bracket = text.find(">", found.end())
            if bracket < 0:
                break
        if last.get(found[1], -1) < bracket:
            position = found.end()
            continue
        kept.append(text[done : found.start()])
        done = position = text.index(f"</{found[1]}>", bracket) + len(found[1]) + 3
    return "".join([*kept, text[done:]])


def _prompt(text: str) -> str | None:
    """A person's first request, without host-injected context blocks."""
    text = _without_ambient(text).strip()
    if not text or text.startswith(("<", "[", "{", "/")) or "Caveat:" in text[:40]:
        return None
    return text.splitlines()[0][:200]


def _status(value: Any) -> str:
    value = str(value or "").lower()
    if value in {"completed", "complete", "done"}:
        return "completed"
    if value in {"in_progress", "in-progress", "active", "doing"}:
        return "in_progress"
    if value in {"cancelled", "canceled", "skipped"}:
        return "cancelled"
    return "pending"


def _explicit(digest: Digest, text: str, when: str | None) -> None:
    for line in text.splitlines():
        match = DECISION_LINE.match(line)
        if match:
            statement = match["text"].strip(" *`")
            digest.decisions.append(
                Decision(title=statement[:200], body=statement, when=when, key="line:" + statement)
            )


def _answers(digest: Digest, questions: Any, answers: Any, when: str | None) -> None:
    if not isinstance(answers, dict) or not isinstance(questions, list):
        return
    for question in questions:
        if not isinstance(question, dict):
            continue
        asked = question.get("question")
        if not isinstance(asked, str):
            continue
        answer = answers.get(asked)
        if not isinstance(answer, str) or not answer.strip():
            continue
        options = [
            option
            for option in question.get("options") or []
            if isinstance(option, dict) and isinstance(option.get("label"), str)
        ]
        lines = [f"## 질문\n{asked}", f"## 결정\n{answer}"]
        chosen = [o for o in options if o["label"] == answer]
        if chosen and isinstance(chosen[0].get("description"), str):
            lines.append(f"## 근거\n{chosen[0]['description']}")
        others = [o["label"] for o in options if o["label"] != answer]
        if others:
            lines.append("## 고르지 않은 선택지\n" + "\n".join(f"- {label}" for label in others))
        header = question.get("header") if isinstance(question.get("header"), str) else None
        subject = (header or asked).strip()
        clean = answer.strip().removesuffix("(Recommended)").strip()
        digest.decisions.append(
            Decision(
                title=f"{subject}: {clean}"[:200],
                body="\n\n".join(lines),
                when=when,
                key="answer:" + asked,
            )
        )


def _approved_plan(digest: Digest, plan: Any, when: str | None) -> None:
    if not isinstance(plan, str) or not plan.strip():
        return
    heading = next((line.lstrip("# ").strip() for line in plan.splitlines() if line.strip()), "")
    digest.decisions.append(
        Decision(
            title=("계획 승인 — " + heading)[:200],
            body=plan[:12000],
            when=when,
            key="plan:" + heading,
        )
    )


def _todo_plan(value: Any, key: str, text_keys: tuple[str, ...]) -> list[tuple[str, str]] | None:
    items = value.get(key) if isinstance(value, dict) else None
    if not isinstance(items, list):
        return None
    plan = []
    for item in items:
        if not isinstance(item, dict):
            continue
        text = next((item[k] for k in text_keys if isinstance(item.get(k), str)), None)
        if text and text.strip():
            plan.append((text.strip()[:300], _status(item.get("status"))))
    return plan


def _app_plan(plan: list[tuple[str, str]], value: dict[str, Any]) -> list[tuple[str, str]]:
    """The desktop app's update_plan: a whole list, or advance/done/start on the last one."""
    items = _todo_plan(value, "items", ("content",))
    if items is not None and items:
        return items
    plan = list(plan)
    if value.get("advance"):
        for index, (text, status) in enumerate(plan):
            if status == "in_progress":
                plan[index] = (text, "completed")
                for later in range(index + 1, len(plan)):
                    if plan[later][1] == "pending":
                        plan[later] = (plan[later][0], "in_progress")
                        break
                break
    for number in value.get("done") or []:
        if isinstance(number, int) and 1 <= number <= len(plan):
            plan[number - 1] = (plan[number - 1][0], "completed")
    start = value.get("start")
    if isinstance(start, int) and 1 <= start <= len(plan):
        plan[start - 1] = (plan[start - 1][0], "in_progress")
    return plan


def claude_code(path: Path) -> Digest | None:
    digest = Digest("claude_code", path.stem, path)
    asked: dict[str, tuple[str, Any]] = {}
    # Newer Claude Code keeps its list with TaskCreate/TaskUpdate (numbered from 1).
    tasks: dict[str, tuple[str, str]] = {}
    for record in _lines(path):
        kind = record.get("type")
        if kind == "custom-title" and isinstance(record.get("customTitle"), str):
            digest.title = record["customTitle"]
            continue
        if kind not in {"user", "assistant"} or record.get("isSidechain"):
            continue
        when = record.get("timestamp") if isinstance(record.get("timestamp"), str) else None
        digest.started = digest.started or when
        digest.ended = when or digest.ended
        if isinstance(record.get("cwd"), str):
            digest.cwd = record["cwd"]
        if isinstance(record.get("sessionId"), str):
            digest.session_id = record["sessionId"]
        message = record.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        if kind == "user":
            if isinstance(content, str) or (
                isinstance(content, list)
                and not any(isinstance(b, dict) and b.get("type") == "tool_result" for b in content)
            ):
                digest.first_prompt = digest.first_prompt or _prompt(_text(content))
                continue
            result = record.get("toolUseResult")
            for block in content if isinstance(content, list) else []:
                if not isinstance(block, dict) or block.get("type") != "tool_result":
                    continue
                name, value = asked.pop(str(block.get("tool_use_id")), ("", None))
                if block.get("is_error"):
                    continue
                if name == "AskUserQuestion" and isinstance(result, dict):
                    _answers(digest, result.get("questions"), result.get("answers"), when)
                elif name == "ExitPlanMode" and "approved your plan" in _text(block.get("content")):
                    _approved_plan(digest, value.get("plan") if value else None, when)
            continue
        for block in content if isinstance(content, list) else []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "text":
                _explicit(digest, str(block.get("text") or ""), when)
            if block.get("type") != "tool_use" or not isinstance(block.get("input"), dict):
                continue
            name, value = str(block.get("name") or ""), block["input"]
            short = name.rsplit("__", 1)[-1]
            if name in {"AskUserQuestion", "ExitPlanMode"}:
                asked[str(block.get("id"))] = (name, value)
            elif name == "TodoWrite":
                digest.plan = _todo_plan(value, "todos", ("content",)) or digest.plan
            elif short == "update_plan":
                digest.plan = _app_plan(digest.plan, value)
            elif name == "TaskCreate" and isinstance(value.get("subject"), str):
                tasks[str(len(tasks) + 1)] = (value["subject"].strip()[:300], "pending")
                digest.plan = [item for item in tasks.values() if item[1] != "deleted"]
            elif name == "TaskUpdate" and str(value.get("taskId")) in tasks:
                key = str(value.get("taskId"))
                subject = value.get("subject")
                text = subject.strip()[:300] if isinstance(subject, str) else tasks[key][0]
                status = value.get("status")
                kept = "deleted" if status == "deleted" else _status(status or tasks[key][1])
                tasks[key] = (text, kept)
                digest.plan = [item for item in tasks.values() if item[1] != "deleted"]
            elif short == "wrap_up":
                # The desktop app's wrap_up also checks off the task list.
                digest.plan = [(text, "completed") for text, _status in digest.plan]
                if isinstance(value.get("recap"), str):
                    digest.recap = value["recap"]
    return digest if digest.started else None


def codex(path: Path) -> Digest | None:
    digest = Digest("codex", path.stem.rsplit("-", 5)[-1] if "-" in path.stem else path.stem, path)
    match = re.search(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})", path.stem)
    if match:
        digest.session_id = match[1]
    for record in _lines(path):
        when = record.get("timestamp") if isinstance(record.get("timestamp"), str) else None
        payload = record.get("payload")
        if not isinstance(payload, dict):
            continue
        kind = record.get("type")
        if kind == "session_meta":
            if isinstance(payload.get("cwd"), str):
                digest.cwd = payload["cwd"]
            if isinstance(payload.get("id"), str):
                digest.session_id = payload["id"]
            digest.started = digest.started or payload.get("timestamp") or when
            continue
        if when:
            digest.started = digest.started or when
            digest.ended = when
        if kind == "response_item":
            if payload.get("type") == "function_call" and payload.get("name") == "update_plan":
                try:
                    arguments = json.loads(payload.get("arguments") or "{}")
                except ValueError:
                    continue
                digest.plan = _todo_plan(arguments, "plan", ("step",)) or digest.plan
                continue
            if payload.get("type") == "message":
                text = _text(payload.get("content"))
                if payload.get("role") == "user":
                    digest.first_prompt = digest.first_prompt or _prompt(text)
                elif payload.get("role") == "assistant":
                    _explicit(digest, text, when)
                    digest.recap = text.strip()[:2000] or digest.recap
            continue
        if kind == "event_msg" and payload.get("type") == "item_completed":
            item = payload.get("item")
            if isinstance(item, dict) and item.get("type") == "UserMessage":
                digest.first_prompt = digest.first_prompt or _prompt(_text(item.get("content")))
    return digest if digest.started else None


def gemini(path: Path) -> Digest | None:
    records: list[dict[str, Any]]
    if path.suffix == ".json":
        try:
            if path.stat().st_size > MAX_SESSION_BYTES:
                return None
            whole = json.loads(path.read_text("utf-8"))
        except (OSError, ValueError, UnicodeError):
            return None
        if not isinstance(whole, dict):
            return None
        records = [whole, *[m for m in whole.get("messages") or [] if isinstance(m, dict)]]
    else:
        records = list(_lines(path))
    digest = Digest("gemini", path.stem, path)
    root = path.parent.parent / ".project_root"
    try:
        digest.cwd = root.read_text("utf-8").strip() or None
    except (OSError, UnicodeError):
        pass
    for record in records:
        if isinstance(record.get("sessionId"), str):
            digest.session_id = record["sessionId"]
            digest.started = digest.started or record.get("startTime")
            if isinstance(record.get("summary"), str):
                digest.title = record["summary"]
            continue
        kind = record.get("type")
        when = record.get("timestamp") if isinstance(record.get("timestamp"), str) else None
        if kind not in {"user", "gemini"}:
            continue
        digest.started = digest.started or when
        digest.ended = when or digest.ended
        text = _text(record.get("content"))
        if kind == "user":
            digest.first_prompt = digest.first_prompt or _prompt(text)
            continue
        _explicit(digest, text, when)
        digest.recap = text.strip()[:2000] or digest.recap
        for call in record.get("toolCalls") or []:
            if isinstance(call, dict) and call.get("name") == "write_todos":
                digest.plan = _todo_plan(call.get("args"), "todos", ("description",)) or digest.plan
    return digest if digest.started else None


def grok(path: Path) -> Digest | None:
    """`path` is a session's updates.jsonl; summary.json sits next to it."""
    digest = Digest("grok", path.parent.name, path)
    try:
        summary = json.loads((path.parent / "summary.json").read_text("utf-8"))
    except (OSError, ValueError, UnicodeError):
        summary = {}
    if isinstance(summary, dict):
        for key in ("title", "cwd"):
            if isinstance(summary.get(key), str):
                setattr(digest, key, summary[key])
        for key in ("created_at", "createdAt", "started_at"):
            if isinstance(summary.get(key), str):
                digest.started = summary[key]
        for key in ("updated_at", "updatedAt", "last_active_at"):
            if isinstance(summary.get(key), str):
                digest.ended = summary[key]
    agent: list[str] = []
    user: list[str] = []
    for record in _lines(path):
        params = record.get("params")
        update = params.get("update") if isinstance(params, dict) else record.get("update")
        if not isinstance(update, dict):
            continue
        kind = update.get("sessionUpdate")
        when = record.get("timestamp") if isinstance(record.get("timestamp"), str) else None
        if when:
            digest.started = digest.started or when
            digest.ended = when
        if kind == "user_message_chunk":
            if agent:
                _explicit(digest, "".join(agent), when)
                digest.recap = "".join(agent).strip()[:2000] or digest.recap
                agent = []
            user.append(_text(update.get("content")))
        elif kind == "agent_message_chunk":
            if user and not digest.first_prompt:
                digest.first_prompt = _prompt("".join(user))
            user = []
            agent.append(_text(update.get("content")))
        elif kind == "plan":
            digest.plan = _todo_plan(update, "entries", ("content",)) or digest.plan
    if agent:
        _explicit(digest, "".join(agent), digest.ended)
        digest.recap = "".join(agent).strip()[:2000] or digest.recap
    if not digest.started:
        modified = datetime.fromtimestamp(path.stat().st_mtime, UTC).isoformat()
        digest.started = digest.ended = modified
    return digest


@dataclass(frozen=True)
class Location:
    provider: str
    root: Path
    pattern: str


def locations(home: Path | None = None) -> list[Location]:
    home = home or Path.home()
    codex_home = Path(os.environ.get("CODEX_HOME") or home / ".codex")
    grok_home = Path(os.environ.get("GROK_HOME") or home / ".grok")
    return [
        Location("claude_code", home / ".claude" / "projects", "*/*.jsonl"),
        Location("codex", codex_home / "sessions", "*/*/*/rollout-*.jsonl"),
        Location("gemini", home / ".gemini" / "tmp", "*/chats/session-*.json*"),
        Location("grok", grok_home / "sessions", "*/*/updates.jsonl"),
    ]


READERS = {"claude_code": claude_code, "codex": codex, "gemini": gemini, "grok": grok}
LABELS = {"claude_code": "Claude Code", "codex": "Codex", "gemini": "Gemini CLI", "grok": "Grok"}


def session_files(location: Location, since: float, limit: int = 200) -> list[Path]:
    """Session files modified after `since`, newest first; only names and times are read."""
    if not location.root.is_dir():
        return []
    found = []
    for path in location.root.glob(location.pattern):
        try:
            modified = path.stat().st_mtime
        except OSError:
            continue
        if modified >= since and path.is_file() and not path.is_symlink():
            found.append((modified, path))
    found.sort(reverse=True)
    return [path for _, path in found[:limit]]
